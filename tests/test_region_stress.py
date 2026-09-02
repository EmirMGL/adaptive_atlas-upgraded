"""Deterministic randomized hierarchy stress tests for the retrofit."""

from __future__ import annotations

from collections import Counter
import random
import unittest

from adaptive_atlas.core.allocation_models import AllocationRequest, NodeState
from adaptive_atlas.core.allocator import (
    HierarchicalAtlasAllocator,
    repack_with_locked,
    validate_non_overlapping,
)


STRESS_SEED = 20260902
STRESS_OPERATION_COUNT = 600


def _ordered_nodes(allocator, predicate):
    return sorted(
        (node for node in allocator.root.iter_nodes() if predicate(node)),
        key=lambda node: node.region_id,
    )


def _assert_valid(test_case, allocator):
    test_case.assertEqual((), allocator.validate_invariants())
    allocations = allocator.allocations()
    test_case.assertEqual((), validate_non_overlapping(allocations))
    test_case.assertEqual(
        len(allocations),
        len({rect.allocation_id for rect in allocations}),
    )
    nodes = tuple(allocator.root.iter_nodes())
    test_case.assertEqual(len(nodes), len({node.region_id for node in nodes}))
    for node in nodes:
        test_case.assertGreaterEqual(node.x, 0)
        test_case.assertGreaterEqual(node.y, 0)
        test_case.assertLessEqual(node.x + node.size, allocator.atlas_size)
        test_case.assertLessEqual(node.y + node.size, allocator.atlas_size)
        if node.locked:
            test_case.assertIs(node.state, NodeState.OCCUPIED)
            test_case.assertTrue(node.allocation_id)


def run_stress(test_case, seed=STRESS_SEED, operation_count=STRESS_OPERATION_COUNT):
    rng = random.Random(seed)
    allocator = HierarchicalAtlasAllocator(1024, 32, 256)
    next_owner = 0
    stats = Counter()
    operation_names = (
        "split",
        "merge",
        "reserve",
        "free",
        "lock",
        "move",
        "allocate",
        "repack",
    )

    for _index in range(operation_count):
        operation = rng.choice(operation_names)
        stats[f"{operation}_attempts"] += 1
        success = False

        if operation == "split":
            choices = _ordered_nodes(
                allocator,
                lambda node: (
                    node.state is NodeState.FREE
                    and node.is_leaf
                    and node.size > allocator.minimum_size
                    and not node.error_message
                ),
            )
            if choices:
                success = allocator.split_region(rng.choice(choices).region_id).success

        elif operation == "merge":
            choices = _ordered_nodes(
                allocator,
                lambda node: node.state is NodeState.SPLIT,
            )
            if choices:
                before = allocator.to_json()
                result = allocator.merge_region(rng.choice(choices).region_id)
                success = result.success
                if not success:
                    test_case.assertEqual(before, allocator.to_json())

        elif operation == "reserve":
            choices = _ordered_nodes(
                allocator,
                lambda node: (
                    node.state is NodeState.FREE
                    and node.is_leaf
                    and not node.error_message
                ),
            )
            if choices:
                owner_id = f"manual-{next_owner:04d}"
                next_owner += 1
                success = allocator.reserve_region(
                    rng.choice(choices).region_id,
                    owner_id,
                ).success

        elif operation == "free":
            choices = _ordered_nodes(
                allocator,
                lambda node: node.state is NodeState.OCCUPIED and not node.locked,
            )
            if choices:
                success = allocator.free_region(rng.choice(choices).region_id).success

        elif operation == "lock":
            choices = _ordered_nodes(
                allocator,
                lambda node: node.state is NodeState.OCCUPIED,
            )
            if choices:
                target = rng.choice(choices)
                success = allocator.set_region_locked(
                    target.region_id,
                    not target.locked,
                ).success

        elif operation == "move":
            owners = _ordered_nodes(
                allocator,
                lambda node: node.state is NodeState.OCCUPIED and not node.locked,
            )
            targets = _ordered_nodes(
                allocator,
                lambda node: (
                    node.state is NodeState.FREE
                    and node.is_leaf
                    and not node.error_message
                ),
            )
            if owners and targets:
                source = rng.choice(owners)
                target = rng.choice(targets)
                before_count = len(allocator.find_owner_regions(source.allocation_id))
                result = allocator.move_owner(source.allocation_id, target.region_id)
                success = result.success
                test_case.assertEqual(before_count, 1)
                test_case.assertEqual(
                    1,
                    len(allocator.find_owner_regions(source.allocation_id)),
                )

        elif operation == "allocate":
            owner_id = f"automatic-{next_owner:04d}"
            next_owner += 1
            size = rng.choice((32, 64, 128, 256, 512))
            before = allocator.to_json()
            result = allocator.allocate(AllocationRequest(owner_id, size))
            success = result.success
            if not success:
                test_case.assertEqual(before, allocator.to_json())

        elif operation == "repack":
            current = allocator.allocations()
            locked = tuple(rect for rect in current if rect.locked)
            unlocked = tuple(
                AllocationRequest(
                    allocation_id=rect.allocation_id,
                    size=rect.width,
                    owner_type=rect.owner_type,
                    owner_label=rect.owner_label,
                )
                for rect in current
                if not rect.locked
            )
            before = allocator.to_json()
            result = repack_with_locked(
                allocator.atlas_size,
                allocator.minimum_size,
                unlocked,
                locked,
                default_cell_size=allocator.default_cell_size,
            )
            success = result.success
            if success:
                allocator = HierarchicalAtlasAllocator.from_json(
                    result.region_state_json
                )
            else:
                test_case.assertEqual(before, allocator.to_json())

        stats["successful_operations" if success else "no_op_or_failure"] += 1
        _assert_valid(test_case, allocator)

    return allocator.to_json(), dict(sorted(stats.items()))


class RegionHierarchyStressTests(unittest.TestCase):
    def test_seeded_mixed_operations_are_valid_and_reproducible(self):
        first_state, first_stats = run_stress(self)
        second_state, second_stats = run_stress(self)

        self.assertEqual(first_stats, second_stats)
        self.assertEqual(first_state, second_state)
        self.assertEqual(
            STRESS_OPERATION_COUNT,
            first_stats["successful_operations"]
            + first_stats["no_op_or_failure"],
        )


if __name__ == "__main__":
    unittest.main()
