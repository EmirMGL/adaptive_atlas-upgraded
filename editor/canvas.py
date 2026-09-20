"""Pure navigation and allocator-action controller for the Atlas canvas."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import textwrap

from ..core.allocation_models import NodeState, RegionStatus
from .bridge import (
    BlenderRegionBridge,
    BreadcrumbItem,
    BridgeActionResult,
    RegionRecord,
)
from .analysis import AtlasStatistics, compute_atlas_statistics, validate_atlas_project
from .layout import EditorGeometry, EditorLayout, compute_editor_layout
from .messages import MESSAGE_PAGE_SIZE, MessageCenterSnapshot, build_message_center
from .state import EditorState, get_editor_state


@dataclass(frozen=True, slots=True)
class CanvasSnapshot:
    """Visible bridge records paired with their one canonical UI layout."""

    layout: EditorLayout
    breadcrumbs: tuple[BreadcrumbItem, ...]
    view_region_id: str
    visible_regions: tuple[RegionRecord, ...]
    selected_region: RegionRecord | None
    assign_enabled: bool
    split_enabled: bool
    merge_enabled: bool
    merge_target_region_id: str
    lock_enabled: bool
    unlock_enabled: bool
    free_enabled: bool
    pack_enabled: bool
    pack_all_enabled: bool
    include_manual: bool
    statistics: AtlasStatistics
    validation_issue_count: int
    validation_issue_details: tuple[str, ...]
    message_center: MessageCenterSnapshot
    active_object_region_id: str
    active_object_region_is_ancestor: bool
    object_highlights: tuple["RegionObjectHighlight", ...]
    selected_free_region_ids: tuple[str, ...]
    merge_selected_summary: str
    status_message: str


class ObjectHighlightKind(str, Enum):
    """One strongest-wins Blender object indication for a visible region."""

    CONTEXTUAL = "CONTEXTUAL"
    SELECTED = "SELECTED"
    ACTIVE = "ACTIVE"


OBJECT_HIGHLIGHT_STRENGTH = {
    ObjectHighlightKind.CONTEXTUAL: 0.25,
    ObjectHighlightKind.SELECTED: 0.60,
    ObjectHighlightKind.ACTIVE: 1.00,
}


@dataclass(frozen=True, slots=True)
class RegionObjectHighlight:
    """Derived object-selection display for one visible exact/ancestor cell."""

    region_id: str
    kind: ObjectHighlightKind
    strength: float
    is_ancestor: bool


class EditorSelectionKind(str, Enum):
    """One resolved Atlas-editor selection treatment for a visible region."""

    PRIMARY = "PRIMARY"
    FREE_GROUP = "FREE_GROUP"


@dataclass(frozen=True, slots=True)
class ResolvedRegionSelection:
    """One non-duplicated render record for a visible region."""

    region_id: str
    editor_kind: EditorSelectionKind | None
    object_kind: ObjectHighlightKind | None
    object_strength: float
    object_is_ancestor: bool


def resolve_region_selection_presentations(
    snapshot: CanvasSnapshot,
) -> tuple[ResolvedRegionSelection, ...]:
    """Resolve every semantic selection layer once per visible region."""
    object_by_id = {}
    for highlight in snapshot.object_highlights:
        current = object_by_id.get(highlight.region_id)
        if current is None or highlight.strength > current.strength:
            object_by_id[highlight.region_id] = highlight
    selected_region_id = (
        ""
        if snapshot.selected_region is None
        else snapshot.selected_region.region_id
    )
    selected_free_ids = set(snapshot.selected_free_region_ids)
    resolved = []
    for region in snapshot.visible_regions:
        object_highlight = object_by_id.get(region.region_id)
        if region.region_id in selected_free_ids:
            editor_kind = EditorSelectionKind.FREE_GROUP
        elif region.region_id == selected_region_id:
            editor_kind = EditorSelectionKind.PRIMARY
        else:
            editor_kind = None
        if object_highlight is None and editor_kind is None:
            continue
        resolved.append(
            ResolvedRegionSelection(
                region_id=region.region_id,
                editor_kind=editor_kind,
                object_kind=(
                    None
                    if object_highlight is None
                    else object_highlight.kind
                ),
                object_strength=(
                    0.0
                    if object_highlight is None
                    else object_highlight.strength
                ),
                object_is_ancestor=bool(
                    object_highlight is not None
                    and object_highlight.is_ancestor
                ),
            )
        )
    return tuple(resolved)


def region_display_label(region: RegionRecord) -> str:
    """Return compact structural-first artist-facing hierarchy status."""
    status = region.propagated_status
    if region.structural_state is NodeState.SPLIT:
        if status in {RegionStatus.ERROR, RegionStatus.ERROR_DESCENDANT}:
            return "S-!"
        if status in {RegionStatus.LOCKED, RegionStatus.LOCKED_DESCENDANT}:
            return "S-L"
        if status in {RegionStatus.OCCUPIED, RegionStatus.OCCUPIED_DESCENDANT}:
            return "S-O"
        return "S"
    if status in {RegionStatus.ERROR, RegionStatus.ERROR_DESCENDANT}:
        return "!"
    if status in {RegionStatus.LOCKED, RegionStatus.LOCKED_DESCENDANT}:
        return "L"
    if region.structural_state is NodeState.OCCUPIED:
        return "O"
    return "F"


def region_info_lines(region: RegionRecord) -> tuple[str, str, str, str]:
    """Return the canonical detailed tier/address/geometry presentation."""
    return (
        f"Resolution tier: {region.size}",
        f"Cell {region.cell_number} · R{region.row} C{region.column}",
        f"Pixel: x={region.x}, y={region.y} · Size: {region.size}",
        (
            f"State: {region.structural_state.value} · "
            f"Status: {region_display_label(region)}"
        ),
    )


def validation_issue_detail_lines(
    issues,
    *,
    width: int = 42,
    max_lines: int = 2,
) -> tuple[str, ...]:
    """Expose the first canonical validation reason in compact readable lines."""
    issues = tuple(issues)
    if not issues or max_lines <= 0:
        return ()
    first = issues[0]
    wrapped = textwrap.wrap(
        str(first.message),
        width=max(12, int(width)),
        break_long_words=False,
        break_on_hyphens=False,
    )
    return tuple(wrapped[:max_lines])


class AtlasCanvasController:
    """Build snapshots and route actions using stable transient IDs."""

    def __init__(self, scene, state: EditorState | None = None) -> None:
        self.scene = scene
        self.state = get_editor_state(scene) if state is None else state
        self.bridge = BlenderRegionBridge(scene)

    def _current_view_region(self) -> RegionRecord | None:
        if not self.state.view_region_id:
            return None
        view_region = self.bridge.find_region(self.state.view_region_id)
        if (
            view_region is None
            or view_region.structural_state is not NodeState.SPLIT
        ):
            self.state.view_region_id = ""
            self.state.selected_free_region_ids = ()
            self.state.request_refresh()
            return None
        return view_region

    def _current_visible_regions(self) -> tuple[RegionRecord, ...]:
        self._current_view_region()
        return self.bridge.get_visible_regions(self.state.view_region_id)

    def _selected_visible_region(
        self,
        visible_regions: tuple[RegionRecord, ...],
    ) -> RegionRecord | None:
        visible_ids = tuple(region.region_id for region in visible_regions)
        selected_id = self.state.canvas_selected_region_id
        if selected_id in visible_ids:
            if not self.state.canvas_selection_initialized:
                self.state.canvas_selection_initialized = True
                self.state.request_refresh()
        elif selected_id or not self.state.canvas_selection_initialized:
            selected_id = visible_ids[0] if visible_ids else ""
            self.state.canvas_selected_region_id = selected_id
            self.state.canvas_selection_initialized = True
            self.state.request_refresh()
        return next(
            (
                region
                for region in visible_regions
                if region.region_id == selected_id
            ),
            None,
        )

    @staticmethod
    def _is_free_merge_cell(region: RegionRecord) -> bool:
        return bool(
            region.structural_state is NodeState.FREE
            and region.is_leaf
            and not region.locked
            and not region.error_message
            and region.propagated_status is RegionStatus.FREE
        )

    def _normalize_free_selection(
        self,
        visible_regions: tuple[RegionRecord, ...],
    ) -> tuple[RegionRecord, ...]:
        by_id = {region.region_id: region for region in visible_regions}
        selected = tuple(
            by_id[region_id]
            for region_id in self.state.selected_free_region_ids
            if region_id in by_id
            and self._is_free_merge_cell(by_id[region_id])
        )
        normalized_ids = tuple(region.region_id for region in selected)
        if normalized_ids != self.state.selected_free_region_ids:
            self.state.selected_free_region_ids = normalized_ids
            self.state.request_refresh()
        return selected

    def _selected_free_merge_target(
        self,
        selected_free: tuple[RegionRecord, ...],
    ) -> RegionRecord | None:
        if len(selected_free) != 4:
            return None
        first = selected_free[0]
        if (
            not first.parent_region_id
            or any(region.size != first.size for region in selected_free)
            or any(
                region.parent_region_id != first.parent_region_id
                for region in selected_free
            )
        ):
            return None
        children = self.bridge.get_children(first.parent_region_id)
        if (
            len(children) != 4
            or {child.region_id for child in children}
            != {region.region_id for region in selected_free}
            or not all(self._is_free_merge_cell(child) for child in children)
        ):
            return None
        parent = self.bridge.find_region(first.parent_region_id)
        return parent if self._can_merge(parent) else None

    def _merge_selection_summary(
        self,
        selected_free: tuple[RegionRecord, ...],
        target: RegionRecord | None,
    ) -> str:
        if not selected_free:
            return ""
        if target is not None:
            return (
                f"4 × {selected_free[0].size} FREE · "
                f"Merge target: {target.size}"
            )
        return (
            f"{len(selected_free)} FREE selected · "
            "Merge Selected unavailable"
        )

    def _synchronize_active_owner(self, active_object) -> RegionRecord | None:
        active_region = self.bridge.resolve_object_to_region(active_object)
        active_uuid = "" if active_region is None else active_region.owner_uuid
        if active_uuid != self.state.active_owner_uuid:
            self.state.active_owner_uuid = active_uuid
            self.state.request_refresh()
        return active_region

    def _object_highlights(
        self,
        visible_regions: tuple[RegionRecord, ...],
        active_object,
        selected_objects,
    ) -> tuple[RegionObjectHighlight, ...]:
        visible_ids = tuple(region.region_id for region in visible_regions)
        selected_objects = tuple(selected_objects)
        active_is_selected = any(obj is active_object for obj in selected_objects)
        if not active_is_selected:
            active_object = None
        active_region = self._synchronize_active_owner(active_object)
        highlights: dict[str, RegionObjectHighlight] = {}
        ranks = {
            ObjectHighlightKind.CONTEXTUAL: 0,
            ObjectHighlightKind.SELECTED: 1,
            ObjectHighlightKind.ACTIVE: 2,
        }

        def add(obj, kind: ObjectHighlightKind) -> bool:
            visible, is_ancestor = self.bridge.visible_region_for_object(
                obj,
                visible_ids,
            )
            if visible is None:
                return False
            current = highlights.get(visible.region_id)
            if current is None or ranks[kind] > ranks[current.kind]:
                highlights[visible.region_id] = RegionObjectHighlight(
                    region_id=visible.region_id,
                    kind=kind,
                    strength=OBJECT_HIGHLIGHT_STRENGTH[kind],
                    is_ancestor=is_ancestor,
                )
            return True

        contextual_uuid = self.state.contextual_owner_uuid
        if contextual_uuid:
            contextual = self.bridge.resolve_uuid_to_object(contextual_uuid)
            if contextual is None or not add(
                contextual,
                ObjectHighlightKind.CONTEXTUAL,
            ):
                self.state.contextual_owner_uuid = ""
                self.state.request_refresh()

        active_uuid = "" if active_region is None else active_region.owner_uuid
        for obj in selected_objects:
            data = getattr(obj, "adaptive_atlas", None)
            owner_uuid = "" if data is None else data.allocation_id.strip()
            if owner_uuid and owner_uuid != active_uuid:
                add(obj, ObjectHighlightKind.SELECTED)
        if active_region is not None:
            add(active_object, ObjectHighlightKind.ACTIVE)

        return tuple(
            highlights[region_id]
            for region_id in visible_ids
            if region_id in highlights
        )

    def snapshot(
        self,
        viewport_width: float,
        viewport_height: float,
        active_object=None,
        selected_objects=None,
        geometry: EditorGeometry | None = None,
        message_panel_side: str = "RIGHT",
    ) -> CanvasSnapshot:
        view_region = self._current_view_region()
        visible_regions = self.bridge.get_visible_regions(
            self.state.view_region_id
        )
        selected_region = self._selected_visible_region(visible_regions)
        selected_free = self._normalize_free_selection(visible_regions)
        free_merge_target = self._selected_free_merge_target(selected_free)
        if selected_objects is None:
            active_region, active_is_ancestor = self.bridge.visible_region_for_object(
                active_object,
                (region.region_id for region in visible_regions),
            )
            object_highlights = (
                ()
                if active_region is None
                else (
                    RegionObjectHighlight(
                        active_region.region_id,
                        ObjectHighlightKind.ACTIVE,
                        OBJECT_HIGHLIGHT_STRENGTH[ObjectHighlightKind.ACTIVE],
                        active_is_ancestor,
                    ),
                )
            )
        else:
            object_highlights = self._object_highlights(
                visible_regions,
                active_object,
                tuple(selected_objects),
            )
            active_highlight = next(
                (
                    item
                    for item in object_highlights
                    if item.kind is ObjectHighlightKind.ACTIVE
                ),
                None,
            )
            active_region = (
                None
                if active_highlight is None
                else next(
                    region
                    for region in visible_regions
                    if region.region_id == active_highlight.region_id
                )
            )
            active_is_ancestor = bool(
                active_highlight is not None and active_highlight.is_ancestor
            )
        merge_target = self._merge_target(
            selected_region,
            view_region,
            selected_free,
            free_merge_target,
        )
        allocator = self.bridge._load_allocator()
        statistics = compute_atlas_statistics(allocator)
        validation = validate_atlas_project(self.scene, allocator=allocator)
        message_center = build_message_center(
            validation.issues,
            self.state.status_message,
            self.state.status_severity,
            expanded=self.state.message_center_expanded,
            index=self.state.message_center_index,
        )
        if not message_center.entries and self.state.message_center_expanded:
            self.state.message_center_expanded = False
            message_center = build_message_center((), expanded=False)
        if message_center.index != self.state.message_center_index:
            self.state.message_center_index = message_center.index
        layout = compute_editor_layout(
            viewport_width,
            viewport_height,
            self.scene.adaptive_atlas.atlas_size,
            visible_regions,
            view_x=0 if view_region is None else view_region.x,
            view_y=0 if view_region is None else view_region.y,
            view_size=(
                self.scene.adaptive_atlas.atlas_size
                if view_region is None
                else view_region.size
            ),
            geometry=geometry,
            message_panel_expanded=bool(
                message_center.expanded and message_center.entries
            ),
            message_panel_side=message_panel_side,
        )
        return CanvasSnapshot(
            layout=layout,
            breadcrumbs=self.bridge.get_breadcrumb_path(
                self.state.view_region_id
            ),
            view_region_id=self.state.view_region_id,
            visible_regions=visible_regions,
            selected_region=selected_region,
            assign_enabled=self._can_assign(selected_region, active_object),
            split_enabled=self._can_split(selected_region),
            merge_enabled=self._can_merge(merge_target),
            merge_target_region_id=(
                "" if merge_target is None else merge_target.region_id
            ),
            lock_enabled=bool(
                selected_region is not None
                and selected_region.structural_state is NodeState.OCCUPIED
                and not selected_region.locked
            ),
            unlock_enabled=bool(
                selected_region is not None
                and selected_region.structural_state is NodeState.OCCUPIED
                and selected_region.locked
            ),
            free_enabled=bool(
                selected_region is not None
                and selected_region.structural_state is NodeState.OCCUPIED
                and not selected_region.locked
            ),
            pack_enabled=True,
            pack_all_enabled=True,
            include_manual=bool(self.state.include_manual),
            statistics=statistics,
            validation_issue_count=len(validation.issues),
            validation_issue_details=validation_issue_detail_lines(
                validation.issues,
            ),
            message_center=message_center,
            active_object_region_id=(
                "" if active_region is None else active_region.region_id
            ),
            active_object_region_is_ancestor=active_is_ancestor,
            object_highlights=object_highlights,
            selected_free_region_ids=tuple(
                region.region_id for region in selected_free
            ),
            merge_selected_summary=self._merge_selection_summary(
                selected_free,
                free_merge_target,
            ),
            status_message=self.state.status_message,
        )

    def _can_assign(self, region: RegionRecord | None, active_object) -> bool:
        if (
            region is None
            or region.structural_state is not NodeState.FREE
            or not region.is_leaf
            or region.propagated_status is not RegionStatus.FREE
            or region.error_message
        ):
            return False
        return self.bridge.validate_object_placement(
            active_object,
            region.region_id,
        ).success

    def _can_split(self, region: RegionRecord | None) -> bool:
        return bool(
            region is not None
            and region.structural_state is NodeState.FREE
            and region.is_leaf
            and region.size > self.scene.adaptive_atlas.minimum_region_size
            and region.propagated_status is RegionStatus.FREE
            and not region.error_message
        )

    @staticmethod
    def _can_merge(region: RegionRecord | None) -> bool:
        return bool(
            region is not None
            and region.structural_state is NodeState.SPLIT
            and not region.is_leaf
            and region.propagated_status is RegionStatus.FREE
            and not region.error_message
        )

    def _merge_target(
        self,
        selected_region: RegionRecord | None,
        view_region: RegionRecord | None,
        selected_free: tuple[RegionRecord, ...] = (),
        free_merge_target: RegionRecord | None = None,
    ) -> RegionRecord | None:
        if selected_free:
            return free_merge_target
        if (
            selected_region is not None
            and selected_region.structural_state is NodeState.SPLIT
        ):
            return selected_region
        return view_region

    def select_from_layout(
        self,
        layout: EditorLayout,
        x: float,
        y: float,
        view_layer=None,
        extend: bool = False,
    ) -> BridgeActionResult:
        """Select the region hit in the supplied rendered layout record."""
        region_id = layout.region_at(x, y)
        if not region_id:
            return BridgeActionResult(False, "No atlas region at this position.")
        visible = self._current_visible_regions()
        selected = next(
            (region for region in visible if region.region_id == region_id),
            None,
        )
        if selected is None:
            return BridgeActionResult(
                False,
                "Region is not visible in the current Atlas canvas view.",
                region_id,
            )
        cell = next(
            (
                item
                for item in layout.visible_cell_rects
                if item.region_id == region_id
            ),
            None,
        )
        if cell is not None:
            relative_x = min(
                0.999999,
                max(0.0, (x - cell.screen_rect.x) / cell.screen_rect.width),
            )
            relative_y = min(
                0.999999,
                max(0.0, (y - cell.screen_rect.y) / cell.screen_rect.height),
            )
            self.state.placement_hint_region_id = region_id
            self.state.placement_hint_x = selected.x + int(
                relative_x * selected.size
            )
            self.state.placement_hint_y = selected.y + int(
                relative_y * selected.size
            )
        previous_selected_id = self.state.canvas_selected_region_id
        label = region_display_label(selected)
        if extend and self._is_free_merge_cell(selected):
            selected_ids = list(self.state.selected_free_region_ids)
            if not selected_ids and previous_selected_id != region_id:
                previous = next(
                    (
                        region
                        for region in visible
                        if region.region_id == previous_selected_id
                    ),
                    None,
                )
                if previous is not None and self._is_free_merge_cell(previous):
                    selected_ids.append(previous.region_id)
            if region_id in selected_ids:
                selected_ids.remove(region_id)
                if self.state.canvas_selected_region_id == region_id:
                    self.state.canvas_selected_region_id = (
                        selected_ids[-1] if selected_ids else ""
                    )
            else:
                selected_ids.append(region_id)
                self.state.canvas_selected_region_id = region_id
            self.state.canvas_selection_initialized = True
            self.state.selected_free_region_ids = tuple(selected_ids)
            selected_free = self._normalize_free_selection(visible)
            target = self._selected_free_merge_target(selected_free)
            self.state.status_message = self._merge_selection_summary(
                selected_free,
                target,
            ) or f"Selected: {label} {selected.size}\N{SUPERSCRIPT TWO}"
            self.state.status_severity = "INFO"
            self.state.request_refresh()
            return BridgeActionResult(True, self.state.status_message, region_id)

        self.state.canvas_selected_region_id = region_id
        self.state.canvas_selection_initialized = True
        self.state.selected_free_region_ids = ()
        self.state.status_message = (
            f"Selected: {label} {selected.size}\N{SUPERSCRIPT TWO}"
        )
        self.state.status_severity = "INFO"
        if selected.structural_state is NodeState.SPLIT:
            self.state.status_message += " — Enter to open"
        elif (
            selected.structural_state is NodeState.OCCUPIED
            and selected.owner_uuid
            and view_layer is not None
        ):
            activation = self.bridge.activate_owner(
                selected.owner_uuid,
                view_layer,
                extend=extend,
            )
            if activation.success:
                if not extend:
                    self.state.contextual_owner_uuid = ""
                self.state.status_message = activation.message
            else:
                self.state.status_message = activation.message
                self.state.status_severity = "ERROR"
                self.state.request_refresh()
                return BridgeActionResult(
                    False,
                    activation.message,
                    region_id,
                )
        self.state.request_refresh()
        return BridgeActionResult(True, self.state.status_message, region_id)

    def _navigation_result(
        self,
        success: bool,
        message: str,
        region_id: str = "",
        affected_region_ids: tuple[str, ...] = (),
    ) -> BridgeActionResult:
        self.state.status_message = message
        self.state.status_severity = "INFO" if success else "ERROR"
        self.state.request_refresh()
        return BridgeActionResult(
            success,
            message,
            region_id,
            affected_region_ids,
        )

    @staticmethod
    def _nearest_visible_region_id(
        region_id: str,
        visible_ids: set[str],
    ) -> str:
        candidate = region_id
        while candidate and candidate != "region:r":
            if candidate in visible_ids:
                return candidate
            candidate = candidate.rsplit(".", 1)[0]
        return ""

    def _normalize_after_mutation(self, preferred_region_id: str = "") -> None:
        """Repair transient navigation/selection after hierarchy replacement."""
        self._current_view_region()
        visible = self.bridge.get_visible_regions(self.state.view_region_id)
        visible_ids = {region.region_id for region in visible}
        preferred = self._nearest_visible_region_id(
            preferred_region_id,
            visible_ids,
        )
        if not preferred:
            preferred = self._nearest_visible_region_id(
                self.state.canvas_selected_region_id,
                visible_ids,
            )
        self.state.canvas_selected_region_id = preferred
        self.state.canvas_selection_initialized = bool(preferred)
        self.state.selected_free_region_ids = ()
        self.state.placement_hint_region_id = ""
        self.state.placement_hint_x = -1
        self.state.placement_hint_y = -1
        self.state.request_refresh()

    def assign_selected(self, active_object) -> BridgeActionResult:
        """Assign or atomically move the active object to the selected FREE leaf."""
        visible = self._current_visible_regions()
        selected = self._selected_visible_region(visible)
        if selected is None:
            return self._navigation_result(False, "Select a region first.")
        previous = self.bridge.resolve_object_to_region(active_object)
        has_hint = self.state.placement_hint_region_id == selected.region_id
        result = self.bridge.assign_object(
            active_object,
            selected.region_id,
            hint_x=self.state.placement_hint_x if has_hint else None,
            hint_y=self.state.placement_hint_y if has_hint else None,
        )
        if not result.success:
            return self._navigation_result(
                False,
                result.message,
                result.region_id,
                result.affected_region_ids,
            )
        action = "Moved" if previous is not None else "Assigned"
        owner_name = getattr(active_object, "name", "Object")
        self.state.contextual_owner_uuid = ""
        self.state.active_owner_uuid = active_object.adaptive_atlas.allocation_id
        self._normalize_after_mutation(result.region_id)
        allocated = self.bridge.find_region(result.region_id)
        allocated_size = selected.size if allocated is None else allocated.size
        return self._navigation_result(
            True,
            f"{action} {owner_name} to {allocated_size}\N{SUPERSCRIPT TWO}.",
            result.region_id,
            result.affected_region_ids,
        )

    def validate_selected_assignment(self, active_object) -> BridgeActionResult:
        """Preflight placement before an Undo operator is invoked from modal UI."""
        visible = self._current_visible_regions()
        selected = self._selected_visible_region(visible)
        if selected is None:
            return self._navigation_result(False, "Select a region first.")
        has_hint = self.state.placement_hint_region_id == selected.region_id
        result = self.bridge.validate_object_placement(
            active_object,
            selected.region_id,
            hint_x=self.state.placement_hint_x if has_hint else None,
            hint_y=self.state.placement_hint_y if has_hint else None,
        )
        return self._navigation_result(
            result.success,
            result.message,
            result.region_id,
            result.affected_region_ids,
        )

    def perform_selected_allocation_action(
        self,
        action: str,
        active_object=None,
    ) -> BridgeActionResult:
        """Run an editor allocation action through the canonical bridge."""
        if action == "ASSIGN":
            return self.assign_selected(active_object)

        visible = self._current_visible_regions()
        selected = self._selected_visible_region(visible)
        if selected is None:
            return self._navigation_result(False, "Select a region first.")
        operations = {
            "LOCK": self.bridge.lock_region,
            "UNLOCK": self.bridge.unlock_region,
            "FREE": self.bridge.free_region,
        }
        operation = operations.get(action)
        if operation is None:
            return self._navigation_result(False, "Unknown allocation action.")

        owner_name = selected.owner_label or "allocation"
        result = operation(selected.region_id)
        if not result.success:
            return self._navigation_result(
                False,
                result.message,
                result.region_id,
                result.affected_region_ids,
            )
        message = {
            "LOCK": f"Locked {owner_name}.",
            "UNLOCK": f"Unlocked {owner_name}.",
            "FREE": f"Freed {owner_name}.",
        }[action]
        self._normalize_after_mutation(result.region_id)
        return self._navigation_result(
            True,
            message,
            result.region_id,
            result.affected_region_ids,
        )

    def activate_from_layout(
        self,
        layout: EditorLayout,
        x: float,
        y: float,
        *,
        active_object=None,
        view_layer=None,
    ) -> BridgeActionResult:
        """Apply the deliberate double-click action for one canonical cell."""
        selected = self.select_from_layout(
            layout,
            x,
            y,
            view_layer=view_layer,
        )
        if not selected.success:
            return selected
        region = self.bridge.find_region(selected.region_id)
        if region is None:
            return self._navigation_result(False, "Target region does not exist.")
        if region.structural_state is NodeState.SPLIT:
            return self.enter_selected()
        if region.structural_state is NodeState.FREE:
            return self.assign_selected(active_object)
        return self._navigation_result(
            False,
            "Region is already occupied.",
            region.region_id,
        )

    def apply_project_action_result(
        self,
        success: bool,
        message: str,
    ) -> BridgeActionResult:
        """Refresh transient state after canonical Pack/Repack backend work."""
        if success:
            self._normalize_after_mutation(self.state.canvas_selected_region_id)
        return self._navigation_result(success, message)

    def toggle_include_manual(self) -> BridgeActionResult:
        self.state.include_manual = not self.state.include_manual
        return self._navigation_result(
            True,
            f"Include Manual: {'On' if self.state.include_manual else 'Off'}",
        )

    def message_center_action(self, action: str) -> BridgeActionResult:
        messages = build_message_center(
            validate_atlas_project(self.scene).issues,
            self.state.status_message,
            self.state.status_severity,
            expanded=self.state.message_center_expanded,
            index=self.state.message_center_index,
        )
        if action == "MESSAGE_TOGGLE":
            self.state.message_center_expanded = not self.state.message_center_expanded
        elif action == "MESSAGE_CLOSE":
            self.state.message_center_expanded = False
        elif action == "MESSAGE_PREV" and messages.entries:
            self.state.message_center_index = max(
                0,
                messages.index - MESSAGE_PAGE_SIZE,
            )
        elif action == "MESSAGE_NEXT" and messages.entries:
            last_page = ((len(messages.entries) - 1) // MESSAGE_PAGE_SIZE) * MESSAGE_PAGE_SIZE
            self.state.message_center_index = min(
                last_page,
                messages.index + MESSAGE_PAGE_SIZE,
            )
        else:
            return self._navigation_result(False, "No Message Center action available.")
        self.state.request_refresh()
        return BridgeActionResult(True, "Message Center updated.")

    def validate_atlas(self) -> BridgeActionResult:
        report = validate_atlas_project(self.scene)
        if report.valid:
            return self._navigation_result(True, "Validate Atlas: no issues found.")
        return self._navigation_result(
            False,
            f"Validate Atlas: {len(report.issues)} issue(s) · {report.issues[0].message}",
        )

    def enter_selected(self) -> BridgeActionResult:
        """Enter the selected split region without changing the hierarchy."""
        visible = self._current_visible_regions()
        selected = self._selected_visible_region(visible)
        if selected is None:
            return self._navigation_result(False, "Select a region first.")
        if selected.structural_state is not NodeState.SPLIT:
            return self._navigation_result(
                False,
                "Only a split region can be entered.",
                selected.region_id,
            )

        self.state.view_region_id = selected.region_id
        self.state.canvas_selected_region_id = ""
        self.state.canvas_selection_initialized = False
        self.state.selected_free_region_ids = ()
        children = self.bridge.get_visible_regions(selected.region_id)
        return self._navigation_result(
            True,
            f"Entered {selected.size}\N{SUPERSCRIPT TWO} region.",
            selected.region_id,
            tuple(child.region_id for child in children),
        )

    def split_selected(self) -> BridgeActionResult:
        """Split the selected region through the canonical allocator bridge."""
        visible = self._current_visible_regions()
        selected = self._selected_visible_region(visible)
        if selected is None:
            return self._navigation_result(False, "Select a region first.")

        result = self.bridge.split_region(selected.region_id)
        if not result.success:
            return self._navigation_result(
                False,
                result.message,
                result.region_id,
                result.affected_region_ids,
            )

        child_size = selected.size // 2
        self.state.selected_free_region_ids = ()
        return self._navigation_result(
            True,
            (
                f"Split {selected.size}\N{SUPERSCRIPT TWO} region into four "
                f"{child_size}\N{SUPERSCRIPT TWO} regions."
            ),
            selected.region_id,
            result.affected_region_ids,
        )

    def merge_selected_or_current(self) -> BridgeActionResult:
        """Merge a selected split region, or the currently viewed parent."""
        view_region = self._current_view_region()
        visible = self.bridge.get_visible_regions(self.state.view_region_id)
        selected = self._selected_visible_region(visible)
        selected_free = self._normalize_free_selection(visible)
        free_merge_target = self._selected_free_merge_target(selected_free)
        target = self._merge_target(
            selected,
            view_region,
            selected_free,
            free_merge_target,
        )
        if target is None:
            if selected_free:
                return self._navigation_result(
                    False,
                    "Merge Selected requires exactly four canonical FREE siblings.",
                )
            return self._navigation_result(
                False,
                "Select a split region or enter one before merging.",
            )

        result = self.bridge.merge_region(target.region_id)
        if not result.success:
            return self._navigation_result(
                False,
                result.message,
                result.region_id,
                result.affected_region_ids,
            )

        if target.region_id == self.state.view_region_id:
            self.state.view_region_id = self._parent_view_id(target)
        self.state.canvas_selected_region_id = target.region_id
        self.state.canvas_selection_initialized = True
        self.state.selected_free_region_ids = ()
        return self._navigation_result(
            True,
            f"Merged {target.size}\N{SUPERSCRIPT TWO} region.",
            target.region_id,
            result.affected_region_ids,
        )

    def _parent_view_id(self, region: RegionRecord) -> str:
        default_size = self.scene.adaptive_atlas.default_cell_size
        if region.size >= default_size:
            return ""
        parent = self.bridge.get_parent(region.region_id)
        if parent is None or parent.size > default_size:
            return ""
        return parent.region_id

    def back(self) -> BridgeActionResult:
        """Move exactly one artist-visible hierarchy level upward."""
        current_id = self.state.view_region_id
        if not current_id:
            return self._navigation_result(False, "Already at Atlas overview.")
        current = self.bridge.find_region(current_id)
        if current is None:
            self.state.view_region_id = ""
            self.state.canvas_selected_region_id = ""
            self.state.canvas_selection_initialized = False
            self.state.selected_free_region_ids = ()
            return self._navigation_result(
                False,
                "Canvas view region no longer exists; returned to overview.",
            )

        parent_view_id = self._parent_view_id(current)
        self.state.view_region_id = parent_view_id
        self.state.canvas_selected_region_id = current.region_id
        self.state.canvas_selection_initialized = True
        self.state.selected_free_region_ids = ()
        parent_view = (
            None
            if not parent_view_id
            else self.bridge.find_region(parent_view_id)
        )
        destination = (
            "Atlas overview"
            if parent_view is None
            else f"{parent_view.size}² region"
        )
        return self._navigation_result(
            True,
            f"Back to {destination}.",
            current.region_id,
        )
