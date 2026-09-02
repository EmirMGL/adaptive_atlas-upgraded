"""Setup 4 required allocator correctness tests A through G."""

import unittest

from adaptive_atlas.core.allocation_models import AllocationRequest, NodeState
from adaptive_atlas.core.allocator import (
    HierarchicalAtlasAllocator,
    validate_non_overlapping,
)


def _request(allocation_id: str, size: int) -> AllocationRequest:
    return AllocationRequest(allocation_id=allocation_id, size=size)


class Setup4AllocatorTests(unittest.TestCase):
    def test_a_mixed_sizes_allocate_without_overlap(self):
        sizes = (512, 512, 256, 128, 64, 32)
        requests = tuple(
            _request(f"mixed_{index}", size)
            for index, size in enumerate(sizes)
        )
        result = HierarchicalAtlasAllocator.pack_requests(2048, 32, requests)

        self.assertTrue(result.success)
        self.assertEqual(len(sizes), len(result.allocations))
        self.assertEqual([], list(validate_non_overlapping(result.allocations)))
        self.assertEqual(
            sorted(sizes),
            sorted(rect.width for rect in result.allocations),
        )
        for rect in result.allocations:
            self.assertEqual(rect.width, rect.height)
            self.assertGreaterEqual(rect.x, 0)
            self.assertGreaterEqual(rect.y, 0)
            self.assertLessEqual(rect.x + rect.width, 2048)
            self.assertLessEqual(rect.y + rect.height, 2048)

    def test_b_four_64_regions_fill_128_exactly(self):
        allocator = HierarchicalAtlasAllocator(128, 64)
        results = [allocator.allocate(_request(f"block_{i}", 64)) for i in range(4)]

        self.assertTrue(all(result.success for result in results))
        self.assertEqual(
            {(0, 0), (64, 0), (0, 64), (64, 64)},
            {(result.allocation.x, result.allocation.y) for result in results},
        )
        self.assertEqual(NodeState.SPLIT, allocator.root.state)
        self.assertTrue(all(
            child.state is NodeState.OCCUPIED
            for child in allocator.root.children
        ))

        fifth = allocator.allocate(_request("fifth", 64))
        self.assertFalse(fifth.success)
        self.assertEqual("NO_FITTING_REGION", fifth.failure.code)

    def test_c_sixteen_32_regions_fill_128_exactly(self):
        allocator = HierarchicalAtlasAllocator(128, 32)
        results = [allocator.allocate(_request(f"cell_{i:02d}", 32)) for i in range(16)]

        self.assertTrue(all(result.success for result in results))
        self.assertEqual(16, len(allocator.allocations()))
        self.assertEqual(
            {(x, y) for y in range(0, 128, 32) for x in range(0, 128, 32)},
            {(rect.x, rect.y) for rect in allocator.allocations()},
        )
        self.assertEqual((), validate_non_overlapping(allocator.allocations()))

    def test_d_freeing_all_children_collapses_parent(self):
        allocator = HierarchicalAtlasAllocator(128, 64)
        for index in range(4):
            self.assertTrue(allocator.allocate(_request(f"block_{index}", 64)).success)

        for index in range(4):
            self.assertTrue(allocator.deallocate(f"block_{index}"))

        self.assertEqual(NodeState.FREE, allocator.root.state)
        self.assertTrue(allocator.root.is_leaf)
        self.assertEqual((), allocator.root.children)
        self.assertEqual((), allocator.allocations())

    def test_e_fragmentation_blocks_contiguous_64_region(self):
        allocator = HierarchicalAtlasAllocator(128, 32)
        for index in range(16):
            self.assertTrue(allocator.allocate(_request(f"cell_{index:02d}", 32)).success)

        for index in (0, 4, 8, 12):
            self.assertTrue(allocator.deallocate(f"cell_{index:02d}"))

        free_area = 128 * 128 - sum(rect.area for rect in allocator.allocations())
        self.assertEqual(64 * 64, free_area)
        self.assertEqual((), validate_non_overlapping(allocator.allocations()))

        result = allocator.allocate(_request("fragmented_64", 64))
        self.assertFalse(result.success)
        self.assertEqual("NO_FITTING_REGION", result.failure.code)
        self.assertEqual(12, len(allocator.allocations()))
        self.assertEqual((), validate_non_overlapping(allocator.allocations()))

    def test_f_over_capacity_failure_is_clean_and_deterministic(self):
        def run_once():
            allocator = HierarchicalAtlasAllocator(64, 32)
            results = [
                allocator.allocate(_request(f"cell_{index}", 32))
                for index in range(5)
            ]
            return allocator, results

        first_allocator, first_results = run_once()
        second_allocator, second_results = run_once()

        self.assertTrue(all(result.success for result in first_results[:4]))
        self.assertFalse(first_results[4].success)
        self.assertEqual("NO_FITTING_REGION", first_results[4].failure.code)
        self.assertEqual(first_results[4].failure, second_results[4].failure)
        self.assertEqual(first_allocator.allocations(), second_allocator.allocations())
        self.assertEqual(4, len(first_allocator.allocations()))
        self.assertEqual((), validate_non_overlapping(first_allocator.allocations()))

    def test_g_duplicate_identifier_cannot_create_second_allocation(self):
        allocator = HierarchicalAtlasAllocator(128, 32)
        first = allocator.allocate(_request("same_id", 64))
        original = first.allocation
        duplicate = allocator.allocate(_request("same_id", 32))

        self.assertTrue(first.success)
        self.assertFalse(duplicate.success)
        self.assertEqual("DUPLICATE_ALLOCATION_ID", duplicate.failure.code)
        self.assertEqual((original,), allocator.allocations())
        self.assertEqual((), validate_non_overlapping(allocator.allocations()))


if __name__ == "__main__":
    unittest.main()
