"""R1-R19 acceptance tests for the interactive-region foundation retrofit."""

from __future__ import annotations

import unittest

from adaptive_atlas.core.allocation_models import (
    AllocationRect,
    AllocationRequest,
    NodeState,
    RegionStatus,
)
from adaptive_atlas.core.allocator import (
    HierarchicalAtlasAllocator,
    validate_non_overlapping,
)
from adaptive_atlas.core.constants import (
    available_default_cell_sizes,
    available_minimum_cell_sizes,
    minimum_default_cell_size,
)
from adaptive_atlas.utils.validation import validate_project_settings


def _leaf_rectangles(allocator: HierarchicalAtlasAllocator):
    return tuple(
        AllocationRect(
            allocation_id=node.region_id,
            x=node.x,
            y=node.y,
            width=node.size,
            height=node.size,
            region_id=node.region_id,
        )
        for node in allocator.get_current_leaf_regions()
    )


def _first_region(allocator: HierarchicalAtlasAllocator, size: int):
    return min(
        (node for node in allocator.get_current_leaf_regions() if node.size == size),
        key=lambda node: (node.y, node.x, node.region_id),
    )


class RegionRetrofitAcceptanceTests(unittest.TestCase):
    def test_r1_settings_distinction(self):
        self.assertEqual([], validate_project_settings(2048, 256, 32))
        settings = {
            "atlas_size": 2048,
            "default_cell_size": 256,
            "minimum_cell_size": 32,
        }
        settings["default_cell_size"] = 512
        self.assertEqual(32, settings["minimum_cell_size"])
        self.assertEqual([], validate_project_settings(2048, 512, 32))
        self.assertTrue(validate_project_settings(2048, 300, 32))
        self.assertTrue(validate_project_settings(2048, 128, 256))

    def test_default_frontier_floor_is_central_and_minimum_stays_independent(self):
        self.assertEqual(128, minimum_default_cell_size(2048))
        self.assertEqual(256, minimum_default_cell_size(4096))
        self.assertEqual(512, minimum_default_cell_size(8192))
        self.assertEqual(
            (128, 256, 512, 1024, 2048),
            available_default_cell_sizes(2048, 32),
        )
        self.assertIn(16, available_minimum_cell_sizes(512))
        self.assertEqual([], validate_project_settings(8192, 512, 16))

        errors = validate_project_settings(8192, 256, 32)
        self.assertTrue(any("at least 512" in error for error in errors))
        with self.assertRaisesRegex(ValueError, "at least 512"):
            HierarchicalAtlasAllocator(8192, 32, 256)

    def test_r2_initial_default_region_layout(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        leaves = allocator.get_current_leaf_regions()

        self.assertEqual(64, len(leaves))
        self.assertTrue(all(node.state is NodeState.FREE for node in leaves))
        self.assertTrue(all(node.size == 256 for node in leaves))
        expected = {
            (x, y)
            for y in range(0, 2048, 256)
            for x in range(0, 2048, 256)
        }
        self.assertEqual(expected, {(node.x, node.y) for node in leaves})
        self.assertEqual((), validate_non_overlapping(_leaf_rectangles(allocator)))
        self.assertEqual((), allocator.validate_invariants())

    def test_r3_manual_split(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        target = _first_region(allocator, 256)
        unchanged = {
            node.region_id: (node.x, node.y, node.size)
            for node in allocator.get_current_leaf_regions()
            if node.region_id != target.region_id
        }

        result = allocator.split_region(target.region_id)

        self.assertTrue(result.success)
        parent = allocator.find_region(target.region_id)
        self.assertIsNotNone(parent)
        self.assertIs(parent.state, NodeState.SPLIT)
        self.assertEqual(
            {(0, 0, 128), (128, 0, 128), (0, 128, 128), (128, 128, 128)},
            {(node.x, node.y, node.size) for node in parent.children},
        )
        self.assertTrue(all(node.state is NodeState.FREE for node in parent.children))
        for region_id, geometry in unchanged.items():
            node = allocator.find_region(region_id)
            self.assertIsNotNone(node)
            self.assertTrue(node.is_leaf)
            self.assertEqual(geometry, (node.x, node.y, node.size))

    def test_r4_local_subdivision(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        parent = allocator.find_region(cell.region_id)
        target = parent.children[0]
        untouched = tuple(child.region_id for child in parent.children[1:])

        result = allocator.split_region(target.region_id)

        self.assertTrue(result.success)
        branch = allocator.find_region(target.region_id)
        self.assertIs(branch.state, NodeState.SPLIT)
        self.assertEqual(4, len(branch.children))
        self.assertTrue(all(child.size == 64 for child in branch.children))
        self.assertTrue(all(allocator.find_region(item).is_leaf for item in untouched))
        self.assertEqual(70, len(allocator.get_current_leaf_regions()))

    def test_r5_minimum_floor(self):
        allocator = HierarchicalAtlasAllocator(512, 64, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        region_128 = allocator.find_region(cell.region_id).children[0]
        self.assertTrue(allocator.split_region(region_128.region_id).success)
        region_64 = allocator.find_region(region_128.region_id).children[0]

        before = allocator.to_json()
        result = allocator.split_region(region_64.region_id)

        self.assertFalse(result.success)
        self.assertEqual("MINIMUM_SIZE_REACHED", result.failure.code)
        self.assertEqual(before, allocator.to_json())

    def test_r6_occupied_split_rejection(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        reserved = allocator.reserve_region(cell.region_id, "object-a")
        self.assertTrue(reserved.success)
        before = allocator.to_json()

        result = allocator.split_region(cell.region_id)

        self.assertFalse(result.success)
        self.assertEqual("OCCUPIED_REGION", result.failure.code)
        self.assertEqual(before, allocator.to_json())
        self.assertEqual(cell.region_id, allocator.find_node("object-a").region_id)

    def test_r7_merge(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)

        result = allocator.merge_region(cell.region_id)

        self.assertTrue(result.success)
        merged = allocator.find_region(cell.region_id)
        self.assertIs(merged.state, NodeState.FREE)
        self.assertTrue(merged.is_leaf)
        self.assertEqual(256, merged.size)

    def test_r8_merge_occupied_rejection(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        child = allocator.find_region(cell.region_id).children[0]
        self.assertTrue(allocator.reserve_region(child.region_id, "object-a").success)
        before = allocator.to_json()

        result = allocator.merge_region(cell.region_id)

        self.assertFalse(result.success)
        self.assertEqual("OCCUPIED_DESCENDANT", result.failure.code)
        self.assertEqual(before, allocator.to_json())
        self.assertEqual(child.region_id, allocator.find_node("object-a").region_id)

    def test_r9_locked_descendant_merge_rejection(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        child = allocator.find_region(cell.region_id).children[0]
        self.assertTrue(
            allocator.reserve_region(child.region_id, "object-a", locked=True).success
        )
        before = allocator.to_json()

        result = allocator.merge_region(cell.region_id)

        self.assertFalse(result.success)
        self.assertEqual("LOCKED_DESCENDANT", result.failure.code)
        self.assertEqual(before, allocator.to_json())

    def test_r10_descendant_occupied_status(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        child = allocator.find_region(cell.region_id).children[0]
        self.assertTrue(allocator.reserve_region(child.region_id, "object-a").success)

        self.assertIs(
            allocator.get_descendant_status(cell.region_id),
            RegionStatus.OCCUPIED_DESCENDANT,
        )

    def test_r11_descendant_locked_status_propagates_to_ancestors(self):
        allocator = HierarchicalAtlasAllocator(1024, 32, 256)
        cell = _first_region(allocator, 256)
        parent_512 = allocator.get_parent(cell.region_id)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        child = allocator.find_region(cell.region_id).children[0]
        self.assertTrue(
            allocator.reserve_region(child.region_id, "object-a", locked=True).success
        )

        self.assertIs(
            allocator.get_descendant_status(cell.region_id),
            RegionStatus.LOCKED_DESCENDANT,
        )
        self.assertIs(
            allocator.get_descendant_status(parent_512.region_id),
            RegionStatus.LOCKED_DESCENDANT,
        )
        self.assertIs(
            allocator.get_descendant_status(allocator.root.region_id),
            RegionStatus.LOCKED_DESCENDANT,
        )

    def test_r12_manual_exact_reservation(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        target = allocator.find_region(cell.region_id).children[3]

        result = allocator.reserve_region(target.region_id, "object-a")

        self.assertTrue(result.success)
        self.assertEqual(target.region_id, result.allocation.region_id)
        self.assertEqual("object-a", result.allocation.allocation_id)
        self.assertEqual(
            (target.x, target.y, target.size, target.size),
            (
                result.allocation.x,
                result.allocation.y,
                result.allocation.width,
                result.allocation.height,
            ),
        )
        owner_region = allocator.find_node("object-a")
        self.assertEqual(target.region_id, owner_region.region_id)

    def test_r13_move(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        children = allocator.find_region(cell.region_id).children
        source_id, target_id = children[0].region_id, children[1].region_id
        self.assertTrue(allocator.reserve_region(source_id, "object-a").success)

        result = allocator.move_owner("object-a", target_id)

        self.assertTrue(result.success)
        self.assertIs(allocator.find_region(source_id).state, NodeState.FREE)
        target = allocator.find_region(target_id)
        self.assertIs(target.state, NodeState.OCCUPIED)
        self.assertEqual("object-a", target.allocation_id)
        self.assertEqual(target_id, result.allocation.region_id)
        self.assertEqual(1, len(allocator.find_owner_regions("object-a")))

    def test_r14_failed_move_transaction(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        children = allocator.find_region(cell.region_id).children
        first_id, second_id = children[0].region_id, children[1].region_id
        self.assertTrue(allocator.reserve_region(first_id, "object-a").success)
        self.assertTrue(allocator.reserve_region(second_id, "object-b").success)
        before = allocator.to_json()

        result = allocator.move_owner("object-a", second_id)

        self.assertFalse(result.success)
        self.assertEqual("REGION_OCCUPIED", result.failure.code)
        self.assertEqual(before, allocator.to_json())
        self.assertEqual(first_id, allocator.find_node("object-a").region_id)
        self.assertEqual(second_id, allocator.find_node("object-b").region_id)

    def test_r15_locked_move(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        leaves = allocator.get_current_leaf_regions()
        source_id, target_id = leaves[0].region_id, leaves[1].region_id
        self.assertTrue(
            allocator.reserve_region(source_id, "object-a", locked=True).success
        )
        before = allocator.to_json()

        result = allocator.move_owner("object-a", target_id)

        self.assertFalse(result.success)
        self.assertEqual("ALLOCATION_LOCKED", result.failure.code)
        self.assertEqual(before, allocator.to_json())

    def test_r16_manual_assignment_effective_size(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        target = _first_region(allocator, 256)

        result = allocator.reserve_region(target.region_id, "object-a")

        self.assertTrue(result.success)
        self.assertEqual(256, result.effective_size)
        self.assertEqual(256, result.allocation.width)

    def test_r17_larger_than_default_allocation(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)

        result = allocator.allocate(AllocationRequest("object-a", 512))
        second = allocator.allocate(AllocationRequest("object-b", 256))
        third = allocator.allocate(AllocationRequest("object-c", 128))

        self.assertTrue(result.success)
        self.assertTrue(second.success)
        self.assertTrue(third.success)
        self.assertEqual((0, 0, 512, 512), (
            result.allocation.x,
            result.allocation.y,
            result.allocation.width,
            result.allocation.height,
        ))
        self.assertEqual((512, 0, 256, 256), (
            second.allocation.x,
            second.allocation.y,
            second.allocation.width,
            second.allocation.height,
        ))
        self.assertEqual((768, 0, 128, 128), (
            third.allocation.x,
            third.allocation.y,
            third.allocation.width,
            third.allocation.height,
        ))
        self.assertEqual(512, allocator.find_node("object-a").size)
        self.assertEqual((), allocator.validate_invariants())

    def test_r18_larger_allocation_blocked_by_used_child(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        child = allocator.find_region_by_geometry(0, 0, 256)
        self.assertIsNotNone(child)
        self.assertTrue(allocator.reserve_region(child.region_id, "object-a").success)
        before = allocator.to_json()

        result = allocator.reserve(
            AllocationRect("object-b", 0, 0, 512, 512, region_id="region:r.0.0")
        )

        self.assertFalse(result.success)
        self.assertEqual("LOCKED_CONFLICT", result.failure.code)
        self.assertEqual(before, allocator.to_json())
        self.assertEqual(child.region_id, allocator.find_node("object-a").region_id)

    def test_r19_region_state_round_trip(self):
        allocator = HierarchicalAtlasAllocator(1024, 32, 256)
        cell = _first_region(allocator, 256)
        self.assertTrue(allocator.split_region(cell.region_id).success)
        target = allocator.find_region(cell.region_id).children[2]
        self.assertTrue(
            allocator.reserve_region(target.region_id, "object-a", locked=True).success
        )
        serialized = allocator.to_json()

        restored = HierarchicalAtlasAllocator.from_json(serialized)

        self.assertEqual(serialized, restored.to_json())
        self.assertEqual((), restored.validate_invariants())
        restored_owner = restored.find_node("object-a")
        self.assertEqual(target.region_id, restored_owner.region_id)
        self.assertEqual((target.x, target.y, target.size), (
            restored_owner.x,
            restored_owner.y,
            restored_owner.size,
        ))
        self.assertTrue(restored_owner.locked)
        with self.assertRaisesRegex(ValueError, "Malformed region state"):
            HierarchicalAtlasAllocator.from_json('{"version":1}')


if __name__ == "__main__":
    unittest.main()
