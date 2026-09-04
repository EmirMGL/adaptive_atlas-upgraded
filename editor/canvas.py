"""Pure navigation and allocator-action controller for the Atlas canvas."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.allocation_models import NodeState, RegionStatus
from .bridge import (
    BlenderRegionBridge,
    BreadcrumbItem,
    BridgeActionResult,
    RegionRecord,
)
from .layout import EditorLayout, compute_editor_layout
from .state import EditorState, get_editor_state


@dataclass(frozen=True, slots=True)
class CanvasSnapshot:
    """Visible bridge records paired with their one canonical UI layout."""

    layout: EditorLayout
    breadcrumbs: tuple[BreadcrumbItem, ...]
    view_region_id: str
    visible_regions: tuple[RegionRecord, ...]
    selected_region: RegionRecord | None
    split_enabled: bool
    merge_enabled: bool
    merge_target_region_id: str
    status_message: str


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
        if selected_id not in visible_ids:
            selected_id = visible_ids[0] if visible_ids else ""
            self.state.canvas_selected_region_id = selected_id
            self.state.request_refresh()
        return next(
            (
                region
                for region in visible_regions
                if region.region_id == selected_id
            ),
            None,
        )

    def snapshot(
        self,
        viewport_width: float,
        viewport_height: float,
    ) -> CanvasSnapshot:
        view_region = self._current_view_region()
        visible_regions = self.bridge.get_visible_regions(
            self.state.view_region_id
        )
        selected_region = self._selected_visible_region(visible_regions)
        merge_target = self._merge_target(selected_region, view_region)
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
        )
        return CanvasSnapshot(
            layout=layout,
            breadcrumbs=self.bridge.get_breadcrumb_path(
                self.state.view_region_id
            ),
            view_region_id=self.state.view_region_id,
            visible_regions=visible_regions,
            selected_region=selected_region,
            split_enabled=self._can_split(selected_region),
            merge_enabled=self._can_merge(merge_target),
            merge_target_region_id=(
                "" if merge_target is None else merge_target.region_id
            ),
            status_message=self.state.status_message,
        )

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
    ) -> RegionRecord | None:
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
        self.state.canvas_selected_region_id = region_id
        self.state.status_message = (
            f"Selected: {selected.structural_state.value} "
            f"{selected.size}\N{SUPERSCRIPT TWO}"
        )
        if selected.structural_state is NodeState.SPLIT:
            self.state.status_message += " — Enter to open"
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
        self.state.request_refresh()
        return BridgeActionResult(
            success,
            message,
            region_id,
            affected_region_ids,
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
        target = self._merge_target(selected, view_region)
        if target is None:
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
            return self._navigation_result(
                False,
                "Canvas view region no longer exists; returned to overview.",
            )

        parent_view_id = self._parent_view_id(current)
        self.state.view_region_id = parent_view_id
        self.state.canvas_selected_region_id = current.region_id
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
