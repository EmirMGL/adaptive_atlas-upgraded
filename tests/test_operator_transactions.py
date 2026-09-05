"""Setup 5 tests for the Blender-to-allocator transaction boundary."""

from __future__ import annotations

import importlib
import sys
from types import ModuleType, SimpleNamespace
import unittest

from adaptive_atlas.core.allocation_models import AllocationRect
from adaptive_atlas.core.allocator import (
    HierarchicalAtlasAllocator,
    validate_non_overlapping,
)


class _FakeOperator:
    def __init__(self):
        self.reports = []

    def report(self, levels, message):
        self.reports.append((levels, message))


def _fake_property(**_kwargs):
    return None


def _allocation_data(
    resolution: int,
    *,
    allocation_id: str = "",
    assigned_region_id: str = "",
    locked: bool = False,
    state: str = "UNALLOCATED",
    rectangle=(-1, -1, 0, 0),
):
    return SimpleNamespace(
        enabled=True,
        allocation_id=allocation_id,
        owner_type="OBJECT",
        requested_resolution=resolution,
        allocation_mode="AUTOMATIC",
        locked=locked,
        assigned_x=rectangle[0],
        assigned_y=rectangle[1],
        assigned_width=rectangle[2],
        assigned_height=rectangle[3],
        assigned_region_id=assigned_region_id,
        allocation_state=state,
        allocation_message="",
    )


def _mesh(name: str, data):
    return SimpleNamespace(name=name, type="MESH", adaptive_atlas=data)


def _project(atlas_size=1024, minimum_size=32, default_cell_size=None):
    if default_cell_size is None:
        default_cell_size = atlas_size
    return SimpleNamespace(
        atlas_size=atlas_size,
        default_cell_size=default_cell_size,
        minimum_region_size=minimum_size,
        initialized=False,
        last_pack_success=False,
        last_pack_message="",
        region_state_json="",
        region_state_version=1,
    )


class OperatorTransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._original_modules = {
            name: sys.modules.get(name)
            for name in ("bpy", "bpy.props")
        }

        bpy = ModuleType("bpy")
        bpy_props = ModuleType("bpy.props")
        bpy_props.EnumProperty = _fake_property
        bpy_props.IntProperty = _fake_property
        bpy_props.StringProperty = _fake_property
        bpy.types = SimpleNamespace(Operator=_FakeOperator)
        sys.modules["bpy"] = bpy
        sys.modules["bpy.props"] = bpy_props

        extension = importlib.import_module("adaptive_atlas")
        for module_name in (
            "adaptive_atlas.operators.allocation",
            "adaptive_atlas.operators",
        ):
            sys.modules.pop(module_name, None)
        if hasattr(extension, "operators"):
            delattr(extension, "operators")
        cls.module = importlib.import_module("adaptive_atlas.operators.allocation")

    @classmethod
    def tearDownClass(cls):
        for module_name in (
            "adaptive_atlas.operators.allocation",
            "adaptive_atlas.operators",
        ):
            sys.modules.pop(module_name, None)
        extension = sys.modules.get("adaptive_atlas")
        if extension is not None and hasattr(extension, "operators"):
            delattr(extension, "operators")
        for module_name, original in cls._original_modules.items():
            if original is None:
                sys.modules.pop(module_name, None)
            else:
                sys.modules[module_name] = original

    def test_pack_lock_repack_unlock_and_free_operators(self):
        objects = [
            _mesh("A", _allocation_data(512)),
            _mesh("B", _allocation_data(256)),
            _mesh("C", _allocation_data(128)),
        ]
        scene = SimpleNamespace(objects=objects, adaptive_atlas=_project())
        context = SimpleNamespace(
            scene=scene,
            selected_objects=[],
        )

        pack = self.module.ADAPTIVEATLAS_OT_pack_allocations()
        self.assertEqual({"FINISHED"}, pack.execute(context))
        self.assertTrue(scene.adaptive_atlas.last_pack_success)
        self.assertTrue(all(
            obj.adaptive_atlas.allocation_state == "ALLOCATED"
            for obj in objects
        ))
        self.assertEqual(3, len({
            obj.adaptive_atlas.allocation_id
            for obj in objects
        }))
        rectangles = tuple(
            AllocationRect(
                obj.adaptive_atlas.allocation_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
                obj.adaptive_atlas.assigned_height,
            )
            for obj in objects
        )
        self.assertEqual((), validate_non_overlapping(rectangles))

        context.selected_objects = [objects[1]]
        lock = self.module.ADAPTIVEATLAS_OT_lock_selected()
        self.assertEqual({"FINISHED"}, lock.execute(context))
        locked_before = (
            objects[1].adaptive_atlas.assigned_x,
            objects[1].adaptive_atlas.assigned_y,
            objects[1].adaptive_atlas.assigned_width,
            objects[1].adaptive_atlas.assigned_height,
        )

        repack = self.module.ADAPTIVEATLAS_OT_repack_unlocked()
        self.assertEqual({"FINISHED"}, repack.execute(context))
        self.assertEqual(locked_before, (
            objects[1].adaptive_atlas.assigned_x,
            objects[1].adaptive_atlas.assigned_y,
            objects[1].adaptive_atlas.assigned_width,
            objects[1].adaptive_atlas.assigned_height,
        ))

        unlock = self.module.ADAPTIVEATLAS_OT_unlock_selected()
        self.assertEqual({"FINISHED"}, unlock.execute(context))
        self.assertFalse(objects[1].adaptive_atlas.locked)

        free = self.module.ADAPTIVEATLAS_OT_free_selected()
        self.assertEqual({"FINISHED"}, free.execute(context))
        self.assertEqual("UNALLOCATED", objects[1].adaptive_atlas.allocation_state)
        self.assertEqual((-1, -1, 0, 0), (
            objects[1].adaptive_atlas.assigned_x,
            objects[1].adaptive_atlas.assigned_y,
            objects[1].adaptive_atlas.assigned_width,
            objects[1].adaptive_atlas.assigned_height,
        ))

    def test_failed_repack_does_not_commit_partial_rectangles(self):
        locked = _mesh(
            "Locked",
            _allocation_data(
                64,
                allocation_id="locked",
                locked=True,
                state="ALLOCATED",
                rectangle=(0, 0, 64, 64),
            ),
        )
        unlocked = _mesh(
            "Unlocked",
            _allocation_data(
                128,
                allocation_id="unlocked",
                state="ALLOCATED",
                rectangle=(64, 64, 64, 64),
            ),
        )
        scene = SimpleNamespace(
            objects=[locked, unlocked],
            adaptive_atlas=_project(atlas_size=128, minimum_size=64),
        )
        context = SimpleNamespace(scene=scene, selected_objects=[])

        before = {
            obj.name: (
                obj.adaptive_atlas.allocation_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
                obj.adaptive_atlas.assigned_height,
                obj.adaptive_atlas.allocation_state,
                obj.adaptive_atlas.locked,
            )
            for obj in scene.objects
        }

        operator = self.module.ADAPTIVEATLAS_OT_repack_unlocked()
        self.assertEqual({"CANCELLED"}, operator.execute(context))
        self.assertFalse(scene.adaptive_atlas.last_pack_success)
        self.assertIn("Cannot allocate 128x128", scene.adaptive_atlas.last_pack_message)

        after = {
            obj.name: (
                obj.adaptive_atlas.allocation_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
                obj.adaptive_atlas.assigned_height,
                obj.adaptive_atlas.allocation_state,
                obj.adaptive_atlas.locked,
            )
            for obj in scene.objects
        }
        self.assertEqual(before, after)

    def test_manual_assignment_bridge_commits_region_and_size_atomically(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        project = _project(
            atlas_size=512,
            minimum_size=32,
            default_cell_size=256,
        )
        project.region_state_json = allocator.to_json()
        allocation = _allocation_data(
            128,
            allocation_id="object-a",
        )
        obj = _mesh("Object A", allocation)
        scene = SimpleNamespace(objects=[obj], adaptive_atlas=project)
        target = allocator.find_region_by_geometry(256, 0, 256)

        success, _message = self.module.assign_object_to_region(
            scene,
            obj,
            target.region_id,
        )

        self.assertTrue(success)
        self.assertEqual(128, allocation.requested_resolution)
        self.assertEqual("MANUAL", allocation.allocation_mode)
        self.assertTrue(allocation.assigned_region_id.startswith(target.region_id + "."))
        self.assertEqual((384, 128, 128, 128), (
            allocation.assigned_x,
            allocation.assigned_y,
            allocation.assigned_width,
            allocation.assigned_height,
        ))
        restored = HierarchicalAtlasAllocator.from_json(project.region_state_json)
        self.assertEqual(
            allocation.assigned_region_id,
            restored.find_node("object-a").region_id,
        )

        occupied = next(
            node
            for node in restored.get_current_leaf_regions()
            if node.region_id != allocation.assigned_region_id
        )
        self.assertTrue(restored.reserve_region(occupied.region_id, "object-b").success)
        project.region_state_json = restored.to_json()
        before = (
            allocation.requested_resolution,
            allocation.assigned_region_id,
            allocation.assigned_x,
            allocation.assigned_y,
            allocation.assigned_width,
            allocation.assigned_height,
            project.region_state_json,
        )

        failed, _message = self.module.assign_object_to_region(
            scene,
            obj,
            occupied.region_id,
        )

        self.assertFalse(failed)
        self.assertEqual(before, (
            allocation.requested_resolution,
            allocation.assigned_region_id,
            allocation.assigned_x,
            allocation.assigned_y,
            allocation.assigned_width,
            allocation.assigned_height,
            project.region_state_json,
        ))


if __name__ == "__main__":
    unittest.main()
