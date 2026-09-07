"""Pure regression coverage for the Adaptive Atlas 0.2.9 contracts."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator
from adaptive_atlas.editor.analysis import (
    compute_atlas_statistics,
    validate_atlas_project,
)
from adaptive_atlas.editor.layout import (
    EditorGeometry,
    VIEWPORT_MARGIN,
    clamp_editor_geometry,
    compute_editor_layout,
    resize_editor_geometry,
)


def _allocation(owner_id, region, *, mode="AUTO", locked=False):
    return SimpleNamespace(
        enabled=True,
        allocation_id=owner_id,
        owner_type="OBJECT",
        requested_resolution=region.size,
        allocation_mode=mode,
        locked=locked,
        assigned_x=region.x,
        assigned_y=region.y,
        assigned_width=region.size,
        assigned_height=region.size,
        assigned_region_id=region.region_id,
        allocation_state="ALLOCATED",
        allocation_message="Packed",
    )


def _scene(allocator, objects=()):
    return SimpleNamespace(
        objects=list(objects),
        adaptive_atlas=SimpleNamespace(
            atlas_size=allocator.atlas_size,
            default_cell_size=allocator.default_cell_size,
            minimum_region_size=allocator.minimum_size,
            initialized=True,
            region_state_json=allocator.to_json(),
            region_state_version=1,
            project_data_schema_version=3,
        ),
    )


class Milestone029PureTests(unittest.TestCase):
    def test_saved_geometry_shifts_before_size_is_reduced(self):
        chosen = EditorGeometry(5000, -1000, 300, 500)
        clamped = clamp_editor_geometry(chosen, 1200, 800)
        self.assertEqual((300, 500), (clamped.width, clamped.height))
        self.assertEqual(VIEWPORT_MARGIN, clamped.y)
        self.assertEqual(1200 - VIEWPORT_MARGIN - 300, clamped.x)

        oversized = clamp_editor_geometry(
            EditorGeometry(0, 0, 2000, 2000),
            640,
            480,
        )
        self.assertEqual(640 - 2 * VIEWPORT_MARGIN, oversized.width)
        self.assertEqual(480 - 2 * VIEWPORT_MARGIN, oversized.height)

    def test_resized_layout_keeps_square_canvas_and_canonical_hitboxes(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        visible = tuple(
            SimpleNamespace(region_id=node.region_id, x=node.x, y=node.y, size=node.size)
            for node in allocator.root.iter_nodes()
            if node.size == allocator.default_cell_size
        )
        layout = compute_editor_layout(
            1600,
            1000,
            512,
            visible,
            geometry=EditorGeometry(220, 90, 430, 720),
        )
        self.assertEqual(layout.canvas_rect.width, layout.canvas_rect.height)
        self.assertEqual((220, 90, 430, 720), (
            layout.editor_rect.x,
            layout.editor_rect.y,
            layout.editor_rect.width,
            layout.editor_rect.height,
        ))
        for cell in layout.visible_cell_rects:
            self.assertEqual(cell.region_id, layout.region_at(*cell.screen_rect.center))
        for button in layout.button_rects:
            self.assertEqual(button.action, layout.button_at(*button.screen_rect.center))
        buttons = {button.action: button.screen_rect for button in layout.button_rects}
        self.assertEqual(buttons["BACK"].y, buttons["ENTER"].y)
        self.assertGreaterEqual(buttons["BACK"].y, layout.resize_handle_rect.top)

    def test_every_editor_edge_and_corner_has_one_canonical_resize_path(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        layout = compute_editor_layout(
            1400,
            900,
            512,
            (),
            geometry=EditorGeometry(300, 100, 400, 600),
        )
        expected = {
            "LEFT", "RIGHT", "TOP", "BOTTOM",
            "TOP_LEFT", "TOP_RIGHT", "BOTTOM_LEFT", "BOTTOM_RIGHT",
        }
        self.assertEqual(expected, {item.direction for item in layout.resize_handles})
        for handle in layout.resize_handles:
            self.assertEqual(handle.direction, layout.resize_at(*handle.screen_rect.center))

        left = resize_editor_geometry(
            layout.editor_rect,
            "LEFT",
            40,
            0,
            1400,
            900,
        )
        self.assertEqual(layout.editor_rect.right, left.x + left.width)
        top_right = resize_editor_geometry(
            layout.editor_rect,
            "TOP_RIGHT",
            50,
            25,
            1400,
            900,
        )
        self.assertEqual(layout.editor_rect.x, top_right.x)
        self.assertEqual(layout.editor_rect.y, top_right.y)
        self.assertGreater(top_right.width, layout.editor_rect.width)
        self.assertGreater(top_right.height, layout.editor_rect.height)

    def test_statistics_separate_raw_free_area_from_allocatable_capacity(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        root = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(root.region_id).success)
        child = allocator.find_region_by_geometry(0, 0, 128)
        self.assertTrue(allocator.reserve_region(child.region_id, "owner-a").success)
        statistics = compute_atlas_statistics(allocator)
        self.assertEqual(128 * 128, statistics.allocated_pixel_area)
        self.assertEqual(256 * 256 - 128 * 128, statistics.raw_free_pixel_area)
        self.assertEqual(128, statistics.largest_available_region)
        self.assertEqual(25.0, statistics.usage_percentage)
        self.assertEqual(1, statistics.allocation_count)

    def test_preflight_reports_policy_and_object_region_mismatches(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        target = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.reserve_region(target.region_id, "owner-a").success)
        obj = SimpleNamespace(
            name="Broken",
            type="MESH",
            adaptive_atlas=_allocation("owner-a", target, mode="BROKEN"),
        )
        obj.adaptive_atlas.assigned_x = 32
        report = validate_atlas_project(_scene(allocator, (obj,)))
        codes = {issue.code for issue in report.issues}
        self.assertIn("ALLOCATION_MODE", codes)
        self.assertIn("OBJECT_REGION_MISMATCH", codes)

    def test_preflight_rejects_legacy_auto_resolution(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        obj = SimpleNamespace(
            name="Legacy Auto",
            type="MESH",
            adaptive_atlas=SimpleNamespace(
                enabled=True,
                allocation_id="legacy",
                owner_type="OBJECT",
                requested_resolution=0,
                allocation_mode="AUTO",
                locked=False,
                assigned_x=-1,
                assigned_y=-1,
                assigned_width=0,
                assigned_height=0,
                assigned_region_id="",
                allocation_state="UNALLOCATED",
                allocation_message="",
            ),
        )
        report = validate_atlas_project(_scene(allocator, (obj,)))
        self.assertIn("REQUESTED_RESOLUTION", {issue.code for issue in report.issues})

    def test_valid_project_preflight_passes(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        target = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.reserve_region(target.region_id, "owner-a").success)
        obj = SimpleNamespace(
            name="Valid",
            type="MESH",
            adaptive_atlas=_allocation("owner-a", target),
        )
        self.assertTrue(validate_atlas_project(_scene(allocator, (obj,))).valid)


if __name__ == "__main__":
    unittest.main()
