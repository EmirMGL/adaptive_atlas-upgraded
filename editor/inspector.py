"""Pure controller for the ordinary-widget hierarchy inspector."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.allocation_models import NodeState
from .bridge import (
    BlenderRegionBridge,
    BreadcrumbItem,
    BridgeActionResult,
    RegionRecord,
)
from .state import EditorState, get_editor_state


@dataclass(frozen=True, slots=True)
class InspectorSnapshot:
    """One immutable view of the inspector's current hierarchy context."""

    breadcrumbs: tuple[BreadcrumbItem, ...]
    visible_regions: tuple[RegionRecord, ...]
    selected_region: RegionRecord | None
    selected_index: int


class RegionInspectorController:
    """Coordinate transient inspector navigation and bridge-backed actions."""

    def __init__(self, scene, state: EditorState | None = None) -> None:
        self.scene = scene
        self.state = get_editor_state(scene) if state is None else state
        self.bridge = BlenderRegionBridge(scene)

    def snapshot(self) -> InspectorSnapshot:
        """Normalize transient identifiers and return the visible region view."""
        changed = False
        if self.state.view_region_id:
            view_region = self.bridge.find_region(self.state.view_region_id)
            if (
                view_region is None
                or view_region.structural_state is not NodeState.SPLIT
            ):
                self.state.view_region_id = ""
                changed = True

        visible = self.bridge.get_visible_regions(self.state.view_region_id)
        visible_ids = tuple(region.region_id for region in visible)
        if self.state.selected_region_id not in visible_ids:
            self.state.selected_region_id = visible_ids[0] if visible_ids else ""
            changed = True
        if changed:
            self.state.request_refresh()

        selected_index = (
            visible_ids.index(self.state.selected_region_id)
            if self.state.selected_region_id
            else -1
        )
        selected = visible[selected_index] if selected_index >= 0 else None
        return InspectorSnapshot(
            breadcrumbs=self.bridge.get_breadcrumb_path(
                self.state.view_region_id
            ),
            visible_regions=visible,
            selected_region=selected,
            selected_index=selected_index,
        )

    def select_region(self, region_id: str) -> BridgeActionResult:
        snapshot = self.snapshot()
        visible_ids = {
            region.region_id for region in snapshot.visible_regions
        }
        if region_id not in visible_ids:
            return BridgeActionResult(
                False,
                "Region is not visible in the current inspector context.",
                region_id,
            )
        self.state.selected_region_id = region_id
        self.state.status_message = "Region selected."
        self.state.status_severity = "INFO"
        self.state.request_refresh()
        return BridgeActionResult(True, "Region selected.", region_id)

    def select_offset(self, offset: int) -> BridgeActionResult:
        snapshot = self.snapshot()
        if not snapshot.visible_regions:
            return BridgeActionResult(False, "No visible regions to select.")
        index = (snapshot.selected_index + offset) % len(snapshot.visible_regions)
        return self.select_region(snapshot.visible_regions[index].region_id)

    def enter_selected(self) -> BridgeActionResult:
        selected = self.snapshot().selected_region
        if selected is None:
            return BridgeActionResult(False, "Select a region first.")
        if selected.structural_state is not NodeState.SPLIT:
            return BridgeActionResult(
                False,
                "Only a split region can be entered.",
                selected.region_id,
            )

        self.state.view_region_id = selected.region_id
        self.state.selected_region_id = ""
        child_snapshot = self.snapshot()
        self.state.status_message = "Entered split region."
        self.state.status_severity = "INFO"
        self.state.request_refresh()
        return BridgeActionResult(
            True,
            "Entered split region.",
            selected.region_id,
            tuple(region.region_id for region in child_snapshot.visible_regions),
        )

    def _parent_view_id(self, region: RegionRecord) -> str:
        if region.size >= self.scene.adaptive_atlas.default_cell_size:
            return ""
        parent = self.bridge.get_parent(region.region_id)
        if parent is None or parent.size > self.scene.adaptive_atlas.default_cell_size:
            return ""
        return parent.region_id

    def back(self) -> BridgeActionResult:
        if not self.state.view_region_id:
            return BridgeActionResult(False, "Already at Atlas overview.")
        current_id = self.state.view_region_id
        current = self.bridge.find_region(current_id)
        if current is None:
            self.state.view_region_id = ""
            self.state.selected_region_id = ""
            self.state.request_refresh()
            return BridgeActionResult(False, "Inspector view region no longer exists.")

        self.state.view_region_id = self._parent_view_id(current)
        self.state.selected_region_id = current_id
        self.snapshot()
        self.state.status_message = "Moved back one hierarchy level."
        self.state.status_severity = "INFO"
        self.state.request_refresh()
        return BridgeActionResult(
            True,
            "Moved back one hierarchy level.",
            current_id,
        )

    def _nearest_existing_region(self, region_id: str) -> RegionRecord | None:
        candidate_id = region_id
        while candidate_id and candidate_id != "region:r":
            region = self.bridge.find_region(candidate_id)
            if region is not None:
                return region
            candidate_id = candidate_id.rsplit(".", 1)[0]
        return None

    def _normalize_after_mutation(self) -> None:
        if self.state.view_region_id:
            view = self.bridge.find_region(self.state.view_region_id)
            if view is None or view.structural_state is not NodeState.SPLIT:
                survivor = self._nearest_existing_region(
                    self.state.view_region_id
                )
                if survivor is None:
                    self.state.view_region_id = ""
                    self.state.selected_region_id = ""
                else:
                    self.state.view_region_id = self._parent_view_id(survivor)
                    self.state.selected_region_id = survivor.region_id
        self.snapshot()

    def perform_region_action(self, action: str) -> BridgeActionResult:
        selected = self.snapshot().selected_region
        if selected is None:
            return BridgeActionResult(False, "Select a region first.")

        actions = {
            "SPLIT": self.bridge.split_region,
            "MERGE": self.bridge.merge_region,
            "LOCK": self.bridge.lock_region,
            "UNLOCK": self.bridge.unlock_region,
            "FREE": self.bridge.free_region,
        }
        operation = actions.get(action)
        if operation is None:
            return BridgeActionResult(False, "Unknown inspector action.")

        result = operation(selected.region_id)
        self.state.status_message = result.message
        self.state.status_severity = "INFO" if result.success else "ERROR"
        if result.success:
            self._normalize_after_mutation()
            self.state.request_refresh()
        return result
