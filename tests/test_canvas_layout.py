"""Pure tests for the milestone 0.2.6 split/merge Atlas canvas."""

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
        buttons = {
            button.action: button for button in snapshot.layout.button_rects
        }
        self.assertEqual(
            {"CLOSE", "BACK", "ENTER", "SPLIT", "MERGE"},
            set(buttons),
        )
        for action, button in buttons.items():
            self.assertEqual(
                action,
                snapshot.layout.button_at(*button.screen_rect.center),
            )
            self.assertEqual(
                "",
                snapshot.layout.region_at(*button.screen_rect.center),
            )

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

    def test_canvas_enters_direct_children_and_backs_one_level(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        split_child = allocator.find_region_by_geometry(256, 256, 128)
        self.assertTrue(allocator.split_region(split_child.region_id).success)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        persistent_before = scene.adaptive_atlas.region_state_json

        overview = controller.snapshot(1200, 800)
        parent_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == parent.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                overview.layout,
                *parent_cell.screen_rect.center,
            ).success
        )
        self.assertIn("Enter to open", state.status_message)
        entered_parent = controller.enter_selected()
        children_128 = controller.snapshot(1200, 800)

        self.assertTrue(entered_parent.success)
        self.assertEqual(parent.region_id, state.view_region_id)
        self.assertEqual(4, len(children_128.visible_regions))
        self.assertEqual(
            {node.region_id for node in allocator.get_children(parent.region_id)},
            {record.region_id for record in children_128.visible_regions},
        )
        self.assertEqual(
            ["Atlas 512", "256 Region"],
            [item.label for item in children_128.breadcrumbs],
        )
        self.assertEqual(
            children_128.layout.canvas_rect.x,
            min(
                cell.screen_rect.x
                for cell in children_128.layout.visible_cell_rects
            ),
        )
        self.assertEqual(
            children_128.layout.canvas_rect.y,
            min(
                cell.screen_rect.y
                for cell in children_128.layout.visible_cell_rects
            ),
        )
        self.assertEqual(
            children_128.layout.canvas_rect.right,
            max(
                cell.screen_rect.right
                for cell in children_128.layout.visible_cell_rects
            ),
        )
        self.assertEqual(
            children_128.layout.canvas_rect.top,
            max(
                cell.screen_rect.top
                for cell in children_128.layout.visible_cell_rects
            ),
        )

        split_cell = next(
            cell
            for cell in children_128.layout.visible_cell_rects
            if cell.region_id == split_child.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                children_128.layout,
                *split_cell.screen_rect.center,
            ).success
        )
        self.assertTrue(controller.enter_selected().success)
        children_64 = controller.snapshot(1200, 800)

        self.assertEqual(split_child.region_id, state.view_region_id)
        self.assertEqual(4, len(children_64.visible_regions))
        self.assertTrue(
            all(item.size == 64 for item in children_64.visible_regions)
        )
        self.assertEqual(
            ["Atlas 512", "256 Region", "128 Region"],
            [item.label for item in children_64.breadcrumbs],
        )

        self.assertTrue(controller.back().success)
        back_to_128 = controller.snapshot(1200, 800)
        self.assertEqual(parent.region_id, state.view_region_id)
        self.assertEqual(split_child.region_id, back_to_128.selected_region.region_id)

        self.assertTrue(controller.back().success)
        back_to_overview = controller.snapshot(1200, 800)
        self.assertEqual("", state.view_region_id)
        self.assertEqual(parent.region_id, back_to_overview.selected_region.region_id)
        self.assertEqual(
            ["Atlas 512"],
            [item.label for item in back_to_overview.breadcrumbs],
        )
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

    def test_enter_rejects_leaf_and_back_at_overview_without_mutation(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        persistent_before = scene.adaptive_atlas.region_state_json

        controller.snapshot(1200, 800)
        enter_result = controller.enter_selected()
        back_result = controller.back()

        self.assertFalse(enter_result.success)
        self.assertFalse(back_result.success)
        self.assertEqual("", state.view_region_id)
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

    def test_canvas_split_merge_nested_flow_and_navigation_repair(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)

        overview = controller.snapshot(1200, 800)
        parent_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == parent.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                overview.layout,
                *parent_cell.screen_rect.center,
            ).success
        )
        self.assertTrue(controller.snapshot(1200, 800).split_enabled)
        split_revision = state.refresh_revision
        self.assertTrue(controller.split_selected().success)
        self.assertGreater(state.refresh_revision, split_revision)

        split_parent = controller.snapshot(1200, 800)
        self.assertIs(NodeState.SPLIT, split_parent.selected_region.structural_state)
        self.assertFalse(split_parent.split_enabled)
        self.assertTrue(split_parent.merge_enabled)
        self.assertEqual(parent.region_id, split_parent.merge_target_region_id)
        self.assertTrue(controller.enter_selected().success)

        children = controller.snapshot(1200, 800)
        child = next(
            region
            for region in children.visible_regions
            if (region.x, region.y) == (256, 256)
        )
        child_cell = next(
            cell
            for cell in children.layout.visible_cell_rects
            if cell.region_id == child.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                children.layout,
                *child_cell.screen_rect.center,
            ).success
        )
        self.assertTrue(controller.split_selected().success)
        self.assertTrue(controller.enter_selected().success)

        grandchildren = controller.snapshot(1200, 800)
        self.assertEqual(4, len(grandchildren.visible_regions))
        self.assertTrue(
            all(region.size == 64 for region in grandchildren.visible_regions)
        )
        self.assertEqual(child.region_id, grandchildren.merge_target_region_id)
        self.assertTrue(grandchildren.merge_enabled)

        self.assertTrue(controller.merge_selected_or_current().success)
        after_child_merge = controller.snapshot(1200, 800)
        self.assertEqual(parent.region_id, state.view_region_id)
        self.assertEqual(child.region_id, after_child_merge.selected_region.region_id)
        self.assertIs(NodeState.FREE, after_child_merge.selected_region.structural_state)
        self.assertEqual(parent.region_id, after_child_merge.merge_target_region_id)

        self.assertTrue(controller.merge_selected_or_current().success)
        after_parent_merge = controller.snapshot(1200, 800)
        self.assertEqual("", state.view_region_id)
        self.assertEqual(parent.region_id, after_parent_merge.selected_region.region_id)
        self.assertIs(NodeState.FREE, after_parent_merge.selected_region.structural_state)
        restored = HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        self.assertEqual((), restored.validate_invariants())

    def test_canvas_split_and_merge_rejections_preserve_persistent_state(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        occupied = allocator.find_region_by_geometry(0, 0, 128)
        self.assertTrue(
            allocator.reserve_region(occupied.region_id, "occupied-owner").success
        )
        scene = _scene(allocator)
        controller = AtlasCanvasController(scene, EditorState())
        before_merge = scene.adaptive_atlas.region_state_json

        merge_snapshot = controller.snapshot(1200, 800)
        self.assertFalse(merge_snapshot.merge_enabled)
        merge_result = controller.merge_selected_or_current()
        self.assertFalse(merge_result.success)
        self.assertIn("occupied", merge_result.message.lower())
        self.assertEqual(before_merge, scene.adaptive_atlas.region_state_json)

        minimum = allocator.find_region_by_geometry(128, 0, 128)
        self.assertTrue(allocator.split_region(minimum.region_id).success)
        minimum_leaf = allocator.find_region_by_geometry(128, 0, 64)
        self.assertTrue(allocator.split_region(minimum_leaf.region_id).success)
        floor = allocator.find_region_by_geometry(128, 0, 32)
        scene.adaptive_atlas.region_state_json = allocator.to_json()
        floor_state = EditorState(view_region_id=minimum_leaf.region_id)
        floor_controller = AtlasCanvasController(scene, floor_state)
        floor_snapshot = floor_controller.snapshot(1200, 800)
        floor_cell = next(
            cell
            for cell in floor_snapshot.layout.visible_cell_rects
            if cell.region_id == floor.region_id
        )
        self.assertTrue(
            floor_controller.select_from_layout(
                floor_snapshot.layout,
                *floor_cell.screen_rect.center,
            ).success
        )
        before_split = scene.adaptive_atlas.region_state_json
        self.assertFalse(floor_controller.snapshot(1200, 800).split_enabled)
        split_result = floor_controller.split_selected()
        self.assertFalse(split_result.success)
        self.assertIn("minimum cell size", split_result.message.lower())
        self.assertEqual(before_split, scene.adaptive_atlas.region_state_json)

    def test_canvas_merge_rejects_locked_and_conflicted_descendants(self):
        for condition in ("locked", "conflicted"):
            with self.subTest(condition=condition):
                allocator = HierarchicalAtlasAllocator(256, 32, 256)
                parent = allocator.find_region_by_geometry(0, 0, 256)
                self.assertTrue(allocator.split_region(parent.region_id).success)
                child = allocator.find_region_by_geometry(0, 0, 128)
                if condition == "locked":
                    self.assertTrue(
                        allocator.reserve_region(
                            child.region_id,
                            "locked-owner",
                        ).success
                    )
                    self.assertTrue(
                        allocator.set_region_locked(child.region_id, True).success
                    )
                else:
                    child.error_message = "Fixture conflict"

                scene = _scene(allocator)
                controller = AtlasCanvasController(scene, EditorState())
                before = scene.adaptive_atlas.region_state_json
                snapshot = controller.snapshot(1200, 800)
                result = controller.merge_selected_or_current()

                self.assertFalse(snapshot.merge_enabled)
                self.assertFalse(result.success)
                self.assertIn(condition[:-2], result.message.lower())
                self.assertEqual(before, scene.adaptive_atlas.region_state_json)

    def test_entered_view_refreshes_authoritative_propagated_statuses(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)

        locked_parent = allocator.find_region_by_geometry(256, 256, 128)
        self.assertTrue(allocator.split_region(locked_parent.region_id).success)
        locked_leaf = allocator.find_region_by_geometry(256, 256, 64)
        self.assertTrue(
            allocator.reserve_region(locked_leaf.region_id, "locked").success
        )
        self.assertTrue(
            allocator.set_region_locked(locked_leaf.region_id, True).success
        )

        occupied_leaf = allocator.find_region_by_geometry(384, 256, 128)
        self.assertTrue(
            allocator.reserve_region(occupied_leaf.region_id, "occupied").success
        )

        occupied_parent = allocator.find_region_by_geometry(256, 384, 128)
        self.assertTrue(allocator.split_region(occupied_parent.region_id).success)
        occupied_child = allocator.find_region_by_geometry(256, 384, 64)
        self.assertTrue(
            allocator.reserve_region(
                occupied_child.region_id,
                "occupied-descendant",
            ).success
        )

        state = EditorState(view_region_id=parent.region_id)
        snapshot = AtlasCanvasController(
            _scene(allocator),
            state,
        ).snapshot(1200, 800)
        by_id = {region.region_id: region for region in snapshot.visible_regions}

        self.assertIs(
            RegionStatus.LOCKED_DESCENDANT,
            by_id[locked_parent.region_id].propagated_status,
        )
        self.assertIs(
            RegionStatus.OCCUPIED,
            by_id[occupied_leaf.region_id].propagated_status,
        )
        self.assertIs(
            RegionStatus.OCCUPIED_DESCENDANT,
            by_id[occupied_parent.region_id].propagated_status,
        )

    def test_invalid_saved_view_returns_to_overview(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        state = EditorState(view_region_id="region:missing")
        snapshot = AtlasCanvasController(_scene(allocator), state).snapshot(1200, 800)

        self.assertEqual("", state.view_region_id)
        self.assertEqual(4, len(snapshot.visible_regions))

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
