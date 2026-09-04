"""Pure selection controller for the first graphical Atlas canvas."""

from __future__ import annotations

from dataclasses import dataclass

from .bridge import BlenderRegionBridge, BridgeActionResult, RegionRecord
from .layout import EditorLayout, compute_editor_layout
from .state import EditorState, get_editor_state


@dataclass(frozen=True, slots=True)
class CanvasSnapshot:
    """Visible bridge records paired with their one canonical UI layout."""

    layout: EditorLayout
    visible_regions: tuple[RegionRecord, ...]
    selected_region: RegionRecord | None
    status_message: str


class AtlasCanvasController:
    """Build canvas snapshots and perform transient region selection only."""

    def __init__(self, scene, state: EditorState | None = None) -> None:
        self.scene = scene
        self.state = get_editor_state(scene) if state is None else state
        self.bridge = BlenderRegionBridge(scene)

    def snapshot(
        self,
        viewport_width: float,
        viewport_height: float,
    ) -> CanvasSnapshot:
        # Milestone 0.2.4 is an overview-only, selection-only canvas. It must
        # not inherit the 0.2.3 inspector's drill-down context before canvas
        # navigation and its visible context controls exist in 0.2.5.
        visible_regions = self.bridge.get_atlas_overview_regions()
        visible_ids = tuple(region.region_id for region in visible_regions)
        selected_id = self.state.canvas_selected_region_id
        if selected_id not in visible_ids:
            selected_id = visible_ids[0] if visible_ids else ""
            self.state.canvas_selected_region_id = selected_id
            self.state.request_refresh()
        selected_region = (
            visible_regions[visible_ids.index(selected_id)]
            if selected_id
            else None
        )
        layout = compute_editor_layout(
            viewport_width,
            viewport_height,
            self.scene.adaptive_atlas.atlas_size,
            visible_regions,
        )
        return CanvasSnapshot(
            layout=layout,
            visible_regions=visible_regions,
            selected_region=selected_region,
            status_message=self.state.status_message,
        )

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
        visible = self.bridge.get_atlas_overview_regions()
        selected = next(
            (region for region in visible if region.region_id == region_id),
            None,
        )
        if selected is None:
            return BridgeActionResult(
                False,
                "Region is not visible in the Atlas canvas overview.",
                region_id,
            )
        self.state.canvas_selected_region_id = region_id
        self.state.status_message = (
            f"Selected: {selected.structural_state.value} "
            f"{selected.size}\N{SUPERSCRIPT TWO}"
        )
        self.state.request_refresh()
        return BridgeActionResult(True, self.state.status_message, region_id)
