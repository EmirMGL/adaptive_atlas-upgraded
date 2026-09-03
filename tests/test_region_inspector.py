"""Pure tests for milestone 0.2.3 inspector navigation and actions."""

from __future__ import annotations

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.allocation_models import NodeState
from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator
from adaptive_atlas.editor import EditorState, RegionInspectorController


def _scene(allocator: HierarchicalAtlasAllocator):
    project = SimpleNamespace(
        atlas_size=allocator.atlas_size,
        default_cell_size=allocator.default_cell_size,
        minimum_region_size=allocator.minimum_size,
        initialized=True,
        last_pack_success=False,
        last_pack_message="",
        region_state_json=allocator.to_json(),
        region_state_version=1,
    )
    return SimpleNamespace(objects=[], adaptive_atlas=project)


class RegionInspectorControllerTests(unittest.TestCase):
    def test_inspector_drill_down_back_and_merge_workflow(self):
        scene = _scene(HierarchicalAtlasAllocator(512, 32, 256))
        state = EditorState()
        controller = RegionInspectorController(scene, state)

        overview = controller.snapshot()
        self.assertEqual(4, len(overview.visible_regions))
        self.assertEqual(256, overview.selected_region.size)
        selected_256 = overview.selected_region.region_id

        self.assertTrue(controller.perform_region_action("SPLIT").success)
        split_overview = controller.snapshot()
        self.assertEqual(4, len(split_overview.visible_regions))
        self.assertEqual(selected_256, split_overview.selected_region.region_id)
        self.assertIs(
            NodeState.SPLIT,
            split_overview.selected_region.structural_state,
        )

        before_navigation = scene.adaptive_atlas.region_state_json
        self.assertTrue(controller.enter_selected().success)
        children_128 = controller.snapshot()
        self.assertEqual(4, len(children_128.visible_regions))
        self.assertTrue(all(
            region.size == 128 for region in children_128.visible_regions
        ))
        selected_128 = children_128.selected_region.region_id
        self.assertEqual(before_navigation, scene.adaptive_atlas.region_state_json)

        self.assertTrue(controller.perform_region_action("SPLIT").success)
        self.assertTrue(controller.enter_selected().success)
        children_64 = controller.snapshot()
        self.assertEqual(4, len(children_64.visible_regions))
        self.assertTrue(all(
            region.size == 64 for region in children_64.visible_regions
        ))
        self.assertEqual(
            [512, 256, 128],
            [item.size for item in children_64.breadcrumbs],
        )

        before_back = scene.adaptive_atlas.region_state_json
        self.assertTrue(controller.back().success)
        parent_view = controller.snapshot()
        self.assertEqual(selected_128, parent_view.selected_region.region_id)
        self.assertEqual(selected_256, state.view_region_id)
        self.assertEqual(before_back, scene.adaptive_atlas.region_state_json)

        self.assertTrue(controller.perform_region_action("MERGE").success)
        merged = controller.snapshot().selected_region
        self.assertEqual(selected_128, merged.region_id)
        self.assertIs(NodeState.FREE, merged.structural_state)

        self.assertTrue(controller.back().success)
        self.assertEqual("", state.view_region_id)
        self.assertEqual(selected_256, controller.snapshot().selected_region.region_id)

    def test_selection_controls_are_transient_and_cycle_visible_regions(self):
        scene = _scene(HierarchicalAtlasAllocator(512, 32, 256))
        state = EditorState()
        controller = RegionInspectorController(scene, state)
        first = controller.snapshot().selected_region.region_id
        hierarchy_before = scene.adaptive_atlas.region_state_json

        self.assertTrue(controller.select_offset(1).success)
        second = controller.snapshot().selected_region.region_id
        self.assertNotEqual(first, second)
        for _index in range(3):
            self.assertTrue(controller.select_offset(1).success)
        self.assertEqual(first, controller.snapshot().selected_region.region_id)
        self.assertEqual(hierarchy_before, scene.adaptive_atlas.region_state_json)

        invisible = controller.select_region("region:not-visible")
        self.assertFalse(invisible.success)
        self.assertEqual(hierarchy_before, scene.adaptive_atlas.region_state_json)

    def test_invalid_actions_do_not_change_hierarchy(self):
        scene = _scene(HierarchicalAtlasAllocator(512, 32, 256))
        controller = RegionInspectorController(scene, EditorState())
        before = scene.adaptive_atlas.region_state_json

        self.assertFalse(controller.enter_selected().success)
        self.assertFalse(controller.perform_region_action("MERGE").success)
        self.assertFalse(controller.perform_region_action("UNKNOWN").success)
        self.assertEqual(before, scene.adaptive_atlas.region_state_json)


if __name__ == "__main__":
    unittest.main()
