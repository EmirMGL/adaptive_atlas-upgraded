"""Setup 5 required locked-allocation and repacking tests."""

import unittest

from adaptive_atlas.core.allocation_models import AllocationRect, AllocationRequest
from adaptive_atlas.core.allocator import (
    HierarchicalAtlasAllocator,
    repack_with_locked,
    validate_non_overlapping,
)


def _request(allocation_id: str, size: int) -> AllocationRequest:
    return AllocationRequest(allocation_id=allocation_id, size=size)


def _locked(rect: AllocationRect) -> AllocationRect:
    return AllocationRect(
        allocation_id=rect.allocation_id,
        x=rect.x,
        y=rect.y,
        width=rect.width,
        height=rect.height,
        owner_type=rect.owner_type,
        owner_label=rect.owner_label,
        locked=True,
    )


class Setup5LockedRepackingTests(unittest.TestCase):
    def test_locked_a_one_allocation_does_not_move(self):
        initial = HierarchicalAtlasAllocator.pack_requests(
            1024,
            32,
            (_request("A", 512), _request("B", 256), _request("C", 128)),
        )
        self.assertTrue(initial.success)
        initial_by_id = {rect.allocation_id: rect for rect in initial.allocations}
        locked_b = _locked(initial_by_id["B"])

        repacked = repack_with_locked(
            1024,
            32,
            (_request("A", 512), _request("C", 128)),
            (locked_b,),
        )
        self.assertTrue(repacked.success)
        repacked_by_id = {rect.allocation_id: rect for rect in repacked.allocations}
        self.assertEqual(
            (locked_b.x, locked_b.y, locked_b.width, locked_b.height),
            (
                repacked_by_id["B"].x,
                repacked_by_id["B"].y,
                repacked_by_id["B"].width,
                repacked_by_id["B"].height,
            ),
        )
        self.assertTrue(repacked_by_id["B"].locked)
        self.assertEqual((), validate_non_overlapping(repacked.allocations))

    def test_locked_b_new_objects_pack_around_multiple_locks(self):
        initial = HierarchicalAtlasAllocator.pack_requests(
            512,
            32,
            (_request("A", 256), _request("B", 128), _request("C", 128)),
        )
        self.assertTrue(initial.success)
        by_id = {rect.allocation_id: rect for rect in initial.allocations}
        locked = (_locked(by_id["A"]), _locked(by_id["C"]))

        repacked = repack_with_locked(
            512,
            32,
            (
                _request("B", 128),
                _request("new_1", 64),
                _request("new_2", 32),
            ),
            locked,
        )
        self.assertTrue(repacked.success)
        repacked_by_id = {rect.allocation_id: rect for rect in repacked.allocations}
        for original in locked:
            current = repacked_by_id[original.allocation_id]
            self.assertEqual(
                (original.x, original.y, original.width, original.height),
                (current.x, current.y, current.width, current.height),
            )
        self.assertEqual(
            {"A", "B", "C", "new_1", "new_2"},
            set(repacked_by_id),
        )
        self.assertEqual((), validate_non_overlapping(repacked.allocations))

    def test_locked_c_conflicting_metadata_fails_before_packing(self):
        locked = (
            AllocationRect("locked_A", 0, 0, 128, 128, locked=True),
            AllocationRect("locked_B", 64, 0, 64, 64, locked=True),
        )
        unlocked = (_request("unlocked", 32),)

        result = repack_with_locked(256, 32, unlocked, locked)
        self.assertFalse(result.success)
        self.assertIn("LOCKED_OVERLAP", {failure.code for failure in result.failures})
        self.assertEqual(locked, result.allocations)
        self.assertNotIn(
            "unlocked",
            {rect.allocation_id for rect in result.allocations},
        )

    def test_locked_d_insufficient_space_preserves_locked_metadata(self):
        locked = (
            AllocationRect("locked", 0, 0, 64, 64, locked=True),
        )
        result = repack_with_locked(
            128,
            64,
            (_request("too_large", 128),),
            locked,
        )

        self.assertFalse(result.success)
        self.assertEqual("NO_FITTING_REGION", result.failures[0].code)
        by_id = {rect.allocation_id: rect for rect in result.allocations}
        self.assertEqual(
            (0, 0, 64, 64),
            (
                by_id["locked"].x,
                by_id["locked"].y,
                by_id["locked"].width,
                by_id["locked"].height,
            ),
        )
        self.assertTrue(by_id["locked"].locked)
        self.assertNotIn("too_large", by_id)

    def test_exact_reservation_rejects_misaligned_coordinates(self):
        allocator = HierarchicalAtlasAllocator(256, 32)
        result = allocator.reserve(
            AllocationRect("bad_lock", 32, 0, 64, 64, locked=True)
        )
        self.assertFalse(result.success)
        self.assertEqual("LOCKED_MISALIGNED", result.failure.code)
        self.assertEqual((), allocator.allocations())


if __name__ == "__main__":
    unittest.main()
