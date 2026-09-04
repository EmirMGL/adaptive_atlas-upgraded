"""Pure tests for the milestone 0.2.4 selection-only Atlas canvas."""

from __future__ import annotations

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.allocation_models import NodeState, RegionStatus
from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator
from adaptive_atlas.editor import (
    AtlasCanvasController,
    EditorState,
    compute_editor_layout,
)


def _scene(allocator: HierarchicalAtlasAllocator):
    return SimpleNamespace(
        objects=[],
        adaptive_atlas=SimpleNamespace(
            atlas_size=allocator.atlas_size,
            default_cell_size=allocator.default_cell_size,
            minimum_region_size=allocator.minimum_size,
            region_state_json=allocator.to_json(),
            region_state_version=1,
        ),
    )


class CanvasLayoutTests(unittest.TestCase):
    def test_default_layout_is_compact_bottom_right_and_square(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        controller = AtlasCanvasController(_scene(allocator), EditorState())
        layout = controller.snapshot(1600, 900).layout

        self.assertAlmostEqual(0.18, layout.editor_rect.width / 1600.0)
        self.assertAlmostEqual(16.0, 1600.0 - layout.editor_rect.right)
        self.assertAlmostEqual(16.0, layout.editor_rect.y)
        self.assertEqual(layout.canvas_rect.width, layout.canvas_rect.height)
        self.assertLessEqual(layout.editor_rect.right, 1600.0)
        self.assertLessEqual(layout.editor_rect.top, 900.0)

    def test_pixel_origin_and_y_axis_map_bottom_left_to_screen(self):
        regions = (
            SimpleNamespace(region_id="bottom-left", x=0, y=0, size=256),
            SimpleNamespace(region_id="bottom-right", x=256, y=0, size=256),
            SimpleNamespace(region_id="top-left", x=0, y=256, size=256),
            SimpleNamespace(region_id="top-right", x=256, y=256, size=256),
        )
        layout = compute_editor_layout(1200, 800, 512, regions)
        cells = {cell.region_id: cell.screen_rect for cell in layout.visible_cell_rects}

        self.assertEqual(layout.canvas_rect.x, cells["bottom-left"].x)
        self.assertEqual(layout.canvas_rect.y, cells["bottom-left"].y)
        self.assertGreater(cells["top-left"].y, cells["bottom-left"].y)
        self.assertGreater(cells["bottom-right"].x, cells["bottom-left"].x)
        self.assertEqual(layout.canvas_rect.right, cells["top-right"].right)
        self.assertEqual(layout.canvas_rect.top, cells["top-right"].top)

    def test_every_cell_center_hits_the_same_canonical_record(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        controller = AtlasCanvasController(_scene(allocator), EditorState())
        snapshot = controller.snapshot(1920, 1080)

        self.assertEqual(64, len(snapshot.layout.visible_cell_rects))
        for cell in snapshot.layout.visible_cell_rects:
            self.assertEqual(
                cell.region_id,
                snapshot.layout.region_at(*cell.screen_rect.center),
            )
        close = snapshot.layout.button_rects[0]
        self.assertEqual("CLOSE", snapshot.layout.button_at(*close.screen_rect.center))
        self.assertEqual("", snapshot.layout.region_at(*close.screen_rect.center))

    def test_selection_changes_only_transient_state(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        snapshot = controller.snapshot(1200, 800)
        target = snapshot.layout.visible_cell_rects[-1]
        persistent_before = scene.adaptive_atlas.region_state_json

        result = controller.select_from_layout(
            snapshot.layout,
            *target.screen_rect.center,
        )

        self.assertTrue(result.success)
        self.assertEqual(target.region_id, state.canvas_selected_region_id)
        self.assertIn("Selected:", state.status_message)
        self.assertEqual(
            state.status_message,
            controller.snapshot(1200, 800).status_message,
        )
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

    def test_saved_allocations_are_visible_immediately_without_repacking(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        target = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(
            allocator.reserve_region(
                target.region_id,
                "saved-owner",
                owner_label="Saved Object",
            ).success
        )
        saved_json = allocator.to_json()
        restored = HierarchicalAtlasAllocator.from_json(saved_json)
        scene = _scene(restored)

        snapshot = AtlasCanvasController(scene, EditorState()).snapshot(1200, 800)
        occupied = next(
            region
            for region in snapshot.visible_regions
            if region.region_id == target.region_id
        )

        self.assertIs(NodeState.OCCUPIED, occupied.structural_state)
        self.assertEqual("saved-owner", occupied.owner_uuid)
        self.assertEqual("Saved Object", occupied.owner_label)
        self.assertEqual(saved_json, scene.adaptive_atlas.region_state_json)

    def test_stale_inspector_view_cannot_hide_occupied_overview_regions(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        occupied = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(
            allocator.reserve_region(occupied.region_id, "visible-owner").success
        )
        scene = _scene(allocator)
        state = EditorState(view_region_id=parent.region_id)

        snapshot = AtlasCanvasController(scene, state).snapshot(1200, 800)

        self.assertEqual(4, len(snapshot.visible_regions))
        occupied_record = next(
            region
            for region in snapshot.visible_regions
            if region.region_id == occupied.region_id
        )
        split_record = next(
            region
            for region in snapshot.visible_regions
            if region.region_id == parent.region_id
        )
        self.assertIs(NodeState.OCCUPIED, occupied_record.structural_state)
        self.assertIs(RegionStatus.OCCUPIED, occupied_record.propagated_status)
        self.assertIs(NodeState.SPLIT, split_record.structural_state)
        self.assertEqual(parent.region_id, state.view_region_id)

    def test_small_viewport_clamps_without_leaving_the_region(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        layout = AtlasCanvasController(
            _scene(allocator),
            EditorState(),
        ).snapshot(260, 340).layout

        self.assertGreaterEqual(layout.editor_rect.x, 0.0)
        self.assertGreaterEqual(layout.editor_rect.y, 0.0)
        self.assertLessEqual(layout.editor_rect.right, 260.0)
        self.assertLessEqual(layout.editor_rect.top, 340.0)
        self.assertEqual(layout.canvas_rect.width, layout.canvas_rect.height)


if __name__ == "__main__":
    unittest.main()
