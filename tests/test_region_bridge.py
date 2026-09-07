"""Milestone 0.2.2 tests for the non-visual Blender region bridge."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
import unittest

from adaptive_atlas.core.allocation_models import (
    AllocationRequest,
    NodeState,
    RegionStatus,
)
from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator
from adaptive_atlas.editor import BlenderRegionBridge, EditorState, RegionBridgeError


def _project(allocator: HierarchicalAtlasAllocator):
    return SimpleNamespace(
        atlas_size=allocator.atlas_size,
        default_cell_size=allocator.default_cell_size,
        minimum_region_size=allocator.minimum_size,
        initialized=True,
        last_pack_success=False,
        last_pack_message="",
        region_state_json=allocator.to_json(),
        region_state_version=1,
    )


def _allocation_data(
    *,
    allocation_id: str = "",
    enabled: bool = True,
    locked: bool = False,
    state: str = "UNALLOCATED",
    region_id: str = "",
    rectangle=(-1, -1, 0, 0),
):
    return SimpleNamespace(
        enabled=enabled,
        allocation_id=allocation_id,
        owner_type="OBJECT",
        requested_resolution=128,
        allocation_mode="AUTO",
        locked=locked,
        assigned_x=rectangle[0],
        assigned_y=rectangle[1],
        assigned_width=rectangle[2],
        assigned_height=rectangle[3],
        assigned_region_id=region_id,
        allocation_state=state,
        allocation_message="",
    )


def _mesh(name: str, data=None):
    return SimpleNamespace(
        name=name,
        type="MESH",
        adaptive_atlas=data or _allocation_data(),
    )


class BlenderRegionBridgeTests(unittest.TestCase):
    def test_queries_expose_frontier_children_owner_status_and_breadcrumb(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        child = allocator.get_children(parent.region_id)[2]
        self.assertTrue(
            allocator.reserve_region(
                child.region_id,
                "owner-a",
                owner_label="Object A",
                locked=True,
            ).success
        )
        owner = _mesh(
            "Object A",
            _allocation_data(
                allocation_id="owner-a",
                locked=True,
                state="ALLOCATED",
                region_id=child.region_id,
                rectangle=(child.x, child.y, child.size, child.size),
            ),
        )
        scene = SimpleNamespace(objects=[owner], adaptive_atlas=_project(allocator))
        bridge = BlenderRegionBridge(scene)
        project_before = deepcopy(scene.adaptive_atlas.__dict__)
        owner_before = deepcopy(owner.adaptive_atlas.__dict__)

        overview = bridge.get_atlas_overview_regions()
        self.assertEqual(64, len(overview))
        visible_parent = next(
            region for region in overview if region.region_id == parent.region_id
        )
        self.assertIs(visible_parent.structural_state, NodeState.SPLIT)
        self.assertIs(
            visible_parent.propagated_status,
            RegionStatus.LOCKED_DESCENDANT,
        )

        children = bridge.get_visible_regions(parent.region_id)
        self.assertEqual(4, len(children))
        owned = bridge.find_region(child.region_id)
        self.assertEqual("owner-a", bridge.get_owner_uuid(child.region_id))
        self.assertEqual((225, 15, 1), (owned.cell_number, owned.row, owned.column))
        self.assertTrue(owned.locked)
        self.assertIs(owned.structural_state, NodeState.OCCUPIED)
        self.assertIs(owned.propagated_status, RegionStatus.LOCKED)
        self.assertIs(owner, bridge.resolve_uuid_to_object("owner-a"))
        self.assertEqual(owned, bridge.resolve_object_to_region(owner))
        self.assertEqual(parent.region_id, bridge.get_parent(child.region_id).region_id)
        self.assertEqual(children, bridge.get_children(parent.region_id))

        breadcrumbs = bridge.get_breadcrumb_path(child.region_id)
        self.assertEqual(
            ["Atlas 2048", "Cell 57 (256)", "Cell 225 (128)"],
            [item.label for item in breadcrumbs],
        )
        self.assertEqual(project_before, scene.adaptive_atlas.__dict__)
        self.assertEqual(owner_before, owner.adaptive_atlas.__dict__)

    def test_overview_stops_at_default_frontier_above_occupied_64_descendant(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        child_128 = allocator.get_children(parent.region_id)[0]
        self.assertTrue(allocator.split_region(child_128.region_id).success)
        child_64 = allocator.get_children(child_128.region_id)[0]
        self.assertTrue(
            allocator.reserve_region(child_64.region_id, "owner-64").success
        )
        scene = SimpleNamespace(
            objects=[],
            adaptive_atlas=_project(allocator),
        )

        overview = BlenderRegionBridge(scene).get_atlas_overview_regions()

        self.assertEqual(64, len(overview))
        self.assertTrue(all(region.size == 256 for region in overview))
        self.assertEqual(
            1,
            sum(region.region_id == parent.region_id for region in overview),
        )
        descendant_ids = {
            child_128.region_id,
            child_64.region_id,
        }
        self.assertTrue(
            descendant_ids.isdisjoint(region.region_id for region in overview)
        )

    def test_larger_allocation_is_one_spanning_overview_record(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        self.assertTrue(
            allocator.allocate(AllocationRequest("owner-512", 512)).success
        )
        scene = SimpleNamespace(
            objects=[],
            adaptive_atlas=_project(allocator),
        )

        overview = BlenderRegionBridge(scene).get_atlas_overview_regions()

        self.assertEqual(61, len(overview))
        self.assertEqual(1, sum(region.size == 512 for region in overview))
        self.assertEqual(
            64,
            sum((region.size // 256) ** 2 for region in overview),
        )

    def test_controlled_actions_delegate_and_commit_only_on_success(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        scene = SimpleNamespace(
            objects=[],
            adaptive_atlas=_project(allocator),
        )
        obj = _mesh("Object A")
        other = _mesh("Object B")
        scene.objects.extend((obj, other))
        bridge = BlenderRegionBridge(scene)
        first, second = bridge.get_atlas_overview_regions()[:2]

        split = bridge.split_region(first.region_id)
        self.assertTrue(split.success)
        overview = bridge.get_atlas_overview_regions()
        self.assertEqual(4, len(bridge.get_children(first.region_id)))
        self.assertEqual(
            1,
            sum(region.region_id == first.region_id for region in overview),
        )
        targets = bridge.get_visible_regions(first.region_id)

        assigned = bridge.assign_object(obj, targets[0].region_id)
        self.assertTrue(assigned.success)
        self.assertEqual(targets[0].region_id, obj.adaptive_atlas.assigned_region_id)
        self.assertEqual(128, obj.adaptive_atlas.requested_resolution)

        locked = bridge.lock_region(targets[0].region_id)
        self.assertTrue(locked.success)
        before_failed_move = scene.adaptive_atlas.region_state_json
        failed_move = bridge.move_object(obj, targets[1].region_id)
        self.assertFalse(failed_move.success)
        self.assertEqual(before_failed_move, scene.adaptive_atlas.region_state_json)
        self.assertEqual(targets[0].region_id, obj.adaptive_atlas.assigned_region_id)

        self.assertTrue(bridge.unlock_region(targets[0].region_id).success)
        moved = bridge.move_object(obj, targets[1].region_id)
        self.assertTrue(moved.success)
        self.assertEqual(targets[1].region_id, obj.adaptive_atlas.assigned_region_id)

        self.assertTrue(bridge.assign_object(other, targets[2].region_id).success)
        before_occupied_move = scene.adaptive_atlas.region_state_json
        occupied_move = bridge.move_object(obj, targets[2].region_id)
        self.assertFalse(occupied_move.success)
        self.assertEqual(before_occupied_move, scene.adaptive_atlas.region_state_json)

        self.assertTrue(bridge.free_region(targets[1].region_id).success)
        self.assertEqual("UNALLOCATED", obj.adaptive_atlas.allocation_state)
        self.assertEqual("", obj.adaptive_atlas.assigned_region_id)

        self.assertTrue(bridge.free_region(targets[2].region_id).success)
        self.assertIs(
            NodeState.FREE,
            bridge.get_structural_state(first.region_id),
        )
        self.assertTrue(bridge.split_region(second.region_id).success)
        self.assertTrue(bridge.merge_region(second.region_id).success)
        self.assertIs(NodeState.FREE, bridge.get_structural_state(second.region_id))

    def test_duplicate_owner_resolution_is_ambiguous_and_non_mutating(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        target = allocator.get_current_leaf_regions()[0]
        self.assertTrue(allocator.reserve_region(target.region_id, "duplicate").success)
        first = _mesh("First", _allocation_data(allocation_id="duplicate"))
        second = _mesh("Second", _allocation_data(allocation_id="duplicate"))
        scene = SimpleNamespace(
            objects=[first, second],
            adaptive_atlas=_project(allocator),
        )
        bridge = BlenderRegionBridge(scene)
        before = scene.adaptive_atlas.region_state_json

        self.assertIsNone(bridge.resolve_uuid_to_object("duplicate"))
        self.assertIsNone(bridge.resolve_object_to_region(first))
        self.assertFalse(bridge.assign_object(first, target.region_id).success)
        self.assertEqual(before, scene.adaptive_atlas.region_state_json)

    def test_invalid_or_mismatched_persistent_state_fails_without_reinitializing(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        project = _project(allocator)
        project.atlas_size = 1024
        scene = SimpleNamespace(objects=[], adaptive_atlas=project)
        before = deepcopy(project.__dict__)

        with self.assertRaisesRegex(RegionBridgeError, "do not match"):
            BlenderRegionBridge(scene).get_atlas_overview_regions()
        self.assertEqual(before, project.__dict__)

        project.region_state_json = ""
        before = deepcopy(project.__dict__)
        with self.assertRaisesRegex(RegionBridgeError, "not initialized"):
            BlenderRegionBridge(scene).get_atlas_overview_regions()
        self.assertEqual(before, project.__dict__)

    def test_editor_state_contains_identifiers_and_revision_only(self):
        state = EditorState(
            view_region_id="region:r.0",
            selected_region_id="region:r.0.1",
            canvas_selected_region_id="region:r.0",
            hovered_region_id="region:r.0.2",
            selected_free_region_ids=("region:r.0.1", "region:r.0.2"),
            active_owner_uuid="owner-active",
            contextual_owner_uuid="owner-previous",
            status_message="Ready",
        )

        self.assertEqual(1, state.request_refresh())
        self.assertEqual(1, state.refresh_revision)
        self.assertIsInstance(state.canvas_selection_initialized, bool)
        self.assertTrue(all(
            isinstance(getattr(state, name), str)
            for name in (
                "view_region_id",
                "selected_region_id",
                "canvas_selected_region_id",
                "hovered_region_id",
                "active_owner_uuid",
                "contextual_owner_uuid",
                "status_message",
            )
        ))
        self.assertTrue(all(
            isinstance(region_id, str)
            for region_id in state.selected_free_region_ids
        ))


if __name__ == "__main__":
    unittest.main()
