"""Setup 3 tests for deterministic hierarchical allocation."""

import unittest

from adaptive_atlas.core.allocation_models import AllocationRequest, NodeState
from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator


class Setup3AllocatorTests(unittest.TestCase):
    def test_initial_state_and_recursive_subdivision(self):
        allocator = HierarchicalAtlasAllocator(256, 32)
        self.assertEqual(NodeState.FREE, allocator.root.state)
        self.assertEqual((), allocator.root.children)

        result = allocator.allocate(AllocationRequest("small", 32))
        self.assertTrue(result.success)
        self.assertEqual((0, 0, 32, 32), (
            result.allocation.x,
            result.allocation.y,
            result.allocation.width,
            result.allocation.height,
        ))
        self.assertEqual(NodeState.SPLIT, allocator.root.state)
        self.assertEqual(4, len(allocator.root.children))

    def test_exact_free_node_is_preferred(self):
        allocator = HierarchicalAtlasAllocator(256, 64)
        first = allocator.allocate(AllocationRequest("first", 64))
        second = allocator.allocate(AllocationRequest("second", 64))

        self.assertTrue(first.success)
        self.assertTrue(second.success)
        self.assertEqual((0, 0), (first.allocation.x, first.allocation.y))
        self.assertEqual((64, 0), (second.allocation.x, second.allocation.y))

    def test_bulk_pack_sorts_largest_first(self):
        result = HierarchicalAtlasAllocator.pack_requests(
            256,
            64,
            (
                AllocationRequest("small", 64),
                AllocationRequest("large", 128),
            ),
        )
        self.assertTrue(result.success)
        by_id = {rect.allocation_id: rect for rect in result.allocations}
        self.assertEqual((0, 0), (by_id["large"].x, by_id["large"].y))
        self.assertEqual((128, 0), (by_id["small"].x, by_id["small"].y))

    def test_packing_is_deterministic(self):
        requests = (
            AllocationRequest("c", 64),
            AllocationRequest("a", 128),
            AllocationRequest("b", 64),
        )
        first = HierarchicalAtlasAllocator.pack_requests(256, 32, requests)
        second = HierarchicalAtlasAllocator.pack_requests(
            256,
            32,
            reversed(requests),
        )
        self.assertEqual(first, second)

    def test_impossible_request_returns_structured_failure(self):
        allocator = HierarchicalAtlasAllocator(128, 32)
        result = allocator.allocate(AllocationRequest("too_large", 256))
        self.assertFalse(result.success)
        self.assertEqual("SIZE_OUT_OF_RANGE", result.failure.code)
        self.assertIn("Cannot allocate 256x256 region", result.failure.message)
        self.assertEqual((), allocator.allocations())


if __name__ == "__main__":
    unittest.main()
