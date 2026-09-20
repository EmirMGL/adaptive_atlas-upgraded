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
        allocation_mode="AUTO",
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
        bpy_props.BoolProperty = _fake_property
        bpy_props.CollectionProperty = _fake_property
        bpy_props.IntProperty = _fake_property
        bpy_props.StringProperty = _fake_property
        bpy_props.FloatProperty = _fake_property
        bpy_props.FloatVectorProperty = _fake_property
        bpy_props.PointerProperty = _fake_property
        bpy.types = SimpleNamespace(
            Operator=_FakeOperator,
            AddonPreferences=object,
            PropertyGroup=object,
            UIList=object,
            Scene=SimpleNamespace,
            Object=SimpleNamespace,
        )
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

        pack = self.module.ADAPTIVEATLAS_OT_pack_all()
        pack.include_manual = False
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

    def test_incremental_production_operators_preserve_existing_rectangles(self):
        existing = [
            _mesh("Existing A", _allocation_data(256)),
            _mesh("Existing B", _allocation_data(128)),
        ]
        scene = SimpleNamespace(objects=list(existing), adaptive_atlas=_project(512))
        context = SimpleNamespace(scene=scene, selected_objects=[])
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        rectangles_before = {
            obj.name: (
                obj.adaptive_atlas.assigned_region_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
                obj.adaptive_atlas.assigned_height,
            )
            for obj in existing
        }

        lock_all = self.module.ADAPTIVEATLAS_OT_lock_all_existing()
        self.assertEqual({"FINISHED"}, lock_all.execute(context))
        self.assertTrue(all(obj.adaptive_atlas.locked for obj in existing))
        self.assertEqual(
            rectangles_before,
            {
                obj.name: (
                    obj.adaptive_atlas.assigned_region_id,
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                    obj.adaptive_atlas.assigned_height,
                )
                for obj in existing
            },
        )

        new_manual = _mesh("New", _allocation_data(64))
        new_manual.adaptive_atlas.allocation_mode = "MANUAL"
        scene.objects.append(new_manual)
        pack_new = self.module.ADAPTIVEATLAS_OT_pack_new_only()
        self.assertEqual({"FINISHED"}, pack_new.execute(context))
        self.assertEqual("ALLOCATED", new_manual.adaptive_atlas.allocation_state)
        self.assertEqual("MANUAL", new_manual.adaptive_atlas.allocation_mode)
        self.assertEqual(
            rectangles_before,
            {
                obj.name: (
                    obj.adaptive_atlas.assigned_region_id,
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                    obj.adaptive_atlas.assigned_height,
                )
                for obj in existing
            },
        )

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
        allocation.allocation_mode = "AUTO"
        before = (
            allocation.requested_resolution,
            allocation.allocation_mode,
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
            allocation.allocation_mode,
            allocation.assigned_region_id,
            allocation.assigned_x,
            allocation.assigned_y,
            allocation.assigned_width,
            allocation.assigned_height,
            project.region_state_json,
        ))

    def test_selected_pack_preserves_unselected_manual_and_locked_obstacles(self):
        objects = [
            _mesh("Selected", _allocation_data(128)),
            _mesh("Unselected", _allocation_data(128)),
            _mesh("Manual", _allocation_data(64)),
            _mesh("Locked", _allocation_data(64)),
        ]
        scene = SimpleNamespace(objects=objects, adaptive_atlas=_project(atlas_size=512))
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        objects[2].adaptive_atlas.allocation_mode = "MANUAL"
        self.assertTrue(self.module.set_objects_locked(scene, (objects[3],), True)[0])
        fixed_before = {
            obj.name: (
                obj.adaptive_atlas.assigned_region_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
            )
            for obj in objects[1:]
        }

        success, _message = self.module.run_scene_pack(
            scene,
            scope_objects=(objects[0], objects[2], objects[3]),
            include_manual=False,
        )
        self.assertTrue(success)
        self.assertEqual(
            fixed_before,
            {
                obj.name: (
                    obj.adaptive_atlas.assigned_region_id,
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                )
                for obj in objects[1:]
            },
        )
        self.assertEqual("MANUAL", objects[2].adaptive_atlas.allocation_mode)

        locked_before = fixed_before["Locked"]
        success, _message = self.module.run_scene_pack(
            scene,
            scope_objects=objects,
            include_manual=True,
        )
        self.assertTrue(success)
        self.assertEqual("MANUAL", objects[2].adaptive_atlas.allocation_mode)
        self.assertEqual(
            locked_before,
            (
                objects[3].adaptive_atlas.assigned_region_id,
                objects[3].adaptive_atlas.assigned_x,
                objects[3].adaptive_atlas.assigned_y,
                objects[3].adaptive_atlas.assigned_width,
            ),
        )

    def test_impossible_batch_resolution_change_rolls_back_everything(self):
        objects = [
            _mesh("A", _allocation_data(128)),
            _mesh("B", _allocation_data(128)),
        ]
        scene = SimpleNamespace(objects=objects, adaptive_atlas=_project(atlas_size=256))
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        before_json = scene.adaptive_atlas.region_state_json
        before = tuple(
            (
                obj.adaptive_atlas.requested_resolution,
                obj.adaptive_atlas.assigned_region_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
            )
            for obj in objects
        )

        success, _message = self.module.set_objects_resolution(scene, objects, 256)
        self.assertFalse(success)
        self.assertEqual(before_json, scene.adaptive_atlas.region_state_json)
        self.assertEqual(
            before,
            tuple(
                (
                    obj.adaptive_atlas.requested_resolution,
                    obj.adaptive_atlas.assigned_region_id,
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                )
                for obj in objects
            ),
        )

    def test_batch_mode_is_policy_only_and_participation_removal_is_atomic(self):
        objects = [
            _mesh("A", _allocation_data(128)),
            _mesh("B", _allocation_data(64)),
        ]
        scene = SimpleNamespace(objects=objects, adaptive_atlas=_project(atlas_size=256))
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        geometry_before = scene.adaptive_atlas.region_state_json
        rectangles_before = tuple(
            (obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y)
            for obj in objects
        )
        self.assertTrue(
            self.module.set_objects_allocation_mode(scene, objects, "MANUAL")[0]
        )
        self.assertEqual(geometry_before, scene.adaptive_atlas.region_state_json)
        self.assertEqual(
            rectangles_before,
            tuple(
                (obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y)
                for obj in objects
            ),
        )

        self.assertTrue(
            self.module.set_objects_participating(scene, (objects[0],), False)[0]
        )
        self.assertFalse(objects[0].adaptive_atlas.enabled)
        self.assertEqual("UNALLOCATED", objects[0].adaptive_atlas.allocation_state)
        allocator = HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        self.assertIsNone(allocator.find_node(objects[0].adaptive_atlas.allocation_id))
        self.assertIsNotNone(allocator.find_node(objects[1].adaptive_atlas.allocation_id))

    def test_operator_mutations_record_one_atlas_local_transaction_each(self):
        from adaptive_atlas.editor.history import clear_atlas_history, get_atlas_history

        objects = [
            _mesh("A", _allocation_data(256)),
            _mesh("B", _allocation_data(256)),
        ]
        scene = SimpleNamespace(
            objects=objects,
            adaptive_atlas=_project(1024, 32, 256),
        )
        context = SimpleNamespace(scene=scene, selected_objects=objects)
        clear_atlas_history(scene)

        pack = self.module.ADAPTIVEATLAS_OT_pack_all()
        pack.include_manual = False
        self.assertEqual({"FINISHED"}, pack.execute(context))
        self.assertEqual(1, len(get_atlas_history(scene).undo_entries))

        for operator_type, expected in (
            (self.module.ADAPTIVEATLAS_OT_lock_selected, 2),
            (self.module.ADAPTIVEATLAS_OT_unlock_selected, 3),
        ):
            self.assertEqual({"FINISHED"}, operator_type().execute(context))
            self.assertEqual(expected, len(get_atlas_history(scene).undo_entries))

        mode = self.module.ADAPTIVEATLAS_OT_set_allocation_mode()
        mode.mode = "MANUAL"
        self.assertEqual({"FINISHED"}, mode.execute(context))
        self.assertEqual(4, len(get_atlas_history(scene).undo_entries))

        resolution = self.module.ADAPTIVEATLAS_OT_set_batch_resolution()
        resolution.value = 128
        resolution.dont_ask_again = False
        self.assertEqual({"FINISHED"}, resolution.execute(context))
        self.assertEqual(5, len(get_atlas_history(scene).undo_entries))

        free = self.module.ADAPTIVEATLAS_OT_free_selected()
        self.assertEqual({"FINISHED"}, free.execute(context))
        self.assertEqual(6, len(get_atlas_history(scene).undo_entries))

        participation = self.module.ADAPTIVEATLAS_OT_set_participation()
        participation.enabled = False
        participation.dont_ask_again = False
        self.assertEqual({"FINISHED"}, participation.execute(context))
        self.assertEqual(7, len(get_atlas_history(scene).undo_entries))

        no_op_pack = self.module.ADAPTIVEATLAS_OT_pack_allocations()
        no_op_pack.include_manual = False
        self.assertEqual({"CANCELLED"}, no_op_pack.execute(context))
        self.assertEqual(7, len(get_atlas_history(scene).undo_entries))

    def test_pack_filters_mixed_invalid_selection_at_backend_boundary(self):
        valid_a = _mesh("Valid A", _allocation_data(128))
        valid_b = _mesh("Valid B", _allocation_data(64))
        disabled = _mesh("Disabled", _allocation_data(128))
        disabled.adaptive_atlas.enabled = False
        camera = SimpleNamespace(name="Camera", type="CAMERA")
        stale = _mesh("Deleted", _allocation_data(128))
        scene = SimpleNamespace(
            objects=[valid_a, valid_b, disabled, camera],
            adaptive_atlas=_project(atlas_size=512),
        )

        success, message = self.module.run_scene_pack(
            scene,
            scope_objects=(valid_a, valid_b, disabled, camera, stale),
        )

        self.assertTrue(success, message)
        self.assertEqual("ALLOCATED", valid_a.adaptive_atlas.allocation_state)
        self.assertEqual("ALLOCATED", valid_b.adaptive_atlas.allocation_state)
        self.assertEqual("UNALLOCATED", disabled.adaptive_atlas.allocation_state)
        self.assertEqual("UNALLOCATED", stale.adaptive_atlas.allocation_state)

    def test_pack_all_excludes_disabled_and_empty_scope_is_clean_noop(self):
        disabled = _mesh("Disabled", _allocation_data(128))
        disabled.adaptive_atlas.enabled = False
        camera = SimpleNamespace(name="Camera", type="CAMERA")
        project = _project(atlas_size=512)
        scene = SimpleNamespace(objects=[disabled, camera], adaptive_atlas=project)
        before = tuple(vars(project).items())

        success, message = self.module.run_scene_pack(scene)

        self.assertFalse(success)
        self.assertEqual("No eligible Atlas objects to pack.", message)
        self.assertEqual(before, tuple(vars(project).items()))
        self.assertEqual("UNALLOCATED", disabled.adaptive_atlas.allocation_state)

    def test_locked_only_pack_scope_is_a_clean_fixed_obstacle_noop(self):
        locked = _mesh("Locked", _allocation_data(128))
        scene = SimpleNamespace(
            objects=[locked],
            adaptive_atlas=_project(atlas_size=512),
        )
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        self.assertTrue(self.module.set_objects_locked(scene, (locked,), True)[0])
        before_project = tuple(vars(scene.adaptive_atlas).items())
        before_object = tuple(vars(locked.adaptive_atlas).items())

        success, message = self.module.run_scene_pack(
            scene,
            scope_objects=(locked,),
            include_manual=True,
        )

        self.assertFalse(success)
        self.assertEqual(self.module.NO_MOVABLE_PACK_MESSAGE, message)
        self.assertEqual(before_project, tuple(vars(scene.adaptive_atlas).items()))
        self.assertEqual(before_object, tuple(vars(locked.adaptive_atlas).items()))

        structured = self.module.run_scene_pack_result(
            scene,
            scope_objects=(locked,),
            include_manual=True,
        )
        self.assertTrue(structured.no_op)
        self.assertFalse(structured.mutated)

    def test_locked_selected_pack_operator_reports_normal_noop_without_error(self):
        locked = _mesh("Locked", _allocation_data(128))
        scene = SimpleNamespace(
            objects=[locked],
            adaptive_atlas=_project(atlas_size=512),
        )
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        self.assertTrue(self.module.set_objects_locked(scene, (locked,), True)[0])
        before = (
            tuple(vars(scene.adaptive_atlas).items()),
            tuple(vars(locked.adaptive_atlas).items()),
        )
        operator = self.module.ADAPTIVEATLAS_OT_pack_allocations()
        operator.include_manual = True

        result = operator.execute(
            SimpleNamespace(scene=scene, selected_objects=[locked])
        )

        self.assertEqual({"CANCELLED"}, result)
        self.assertEqual(({"INFO"}, self.module.NO_MOVABLE_PACK_MESSAGE), operator.reports[-1])
        self.assertEqual(
            before,
            (
                tuple(vars(scene.adaptive_atlas).items()),
                tuple(vars(locked.adaptive_atlas).items()),
            ),
        )

    def test_batch_free_is_atomic_and_locked_member_rejects_all(self):
        objects = [
            _mesh("A", _allocation_data(128)),
            _mesh("B", _allocation_data(128)),
        ]
        scene = SimpleNamespace(objects=objects, adaptive_atlas=_project(atlas_size=512))
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        before = scene.adaptive_atlas.region_state_json
        self.assertTrue(self.module.set_objects_locked(scene, (objects[1],), True)[0])
        locked_state = scene.adaptive_atlas.region_state_json

        success, _message = self.module.set_objects_free(scene, objects)
        self.assertFalse(success)
        self.assertEqual(locked_state, scene.adaptive_atlas.region_state_json)
        self.assertTrue(all(obj.adaptive_atlas.allocation_state == "ALLOCATED" for obj in objects))

        self.assertTrue(self.module.set_objects_locked(scene, (objects[1],), False)[0])
        success, message = self.module.set_objects_free(scene, objects)
        self.assertTrue(success, message)
        self.assertTrue(all(obj.adaptive_atlas.allocation_state == "UNALLOCATED" for obj in objects))
        self.assertNotEqual(before, scene.adaptive_atlas.region_state_json)

    def test_deleted_owner_reconciliation_preserves_unrelated_allocation_and_lock(self):
        deleted = _mesh("Deleted", _allocation_data(128))
        kept = _mesh("Kept", _allocation_data(128))
        scene = SimpleNamespace(
            objects=[deleted, kept],
            adaptive_atlas=_project(atlas_size=512),
        )
        self.assertTrue(self.module.run_scene_pack(scene)[0])
        self.assertTrue(self.module.set_objects_locked(scene, (kept,), True)[0])
        deleted_id = deleted.adaptive_atlas.allocation_id
        kept_before = (
            kept.adaptive_atlas.assigned_region_id,
            kept.adaptive_atlas.assigned_x,
            kept.adaptive_atlas.assigned_y,
            kept.adaptive_atlas.locked,
        )
        scene.objects.remove(deleted)

        success, message = self.module.reconcile_scene_allocations(scene)

        self.assertTrue(success, message)
        restored = HierarchicalAtlasAllocator.from_json(scene.adaptive_atlas.region_state_json)
        self.assertIsNone(restored.find_node(deleted_id))
        self.assertIsNotNone(restored.find_node(kept.adaptive_atlas.allocation_id))
        self.assertEqual(
            kept_before,
            (
                kept.adaptive_atlas.assigned_region_id,
                kept.adaptive_atlas.assigned_x,
                kept.adaptive_atlas.assigned_y,
                kept.adaptive_atlas.locked,
            ),
        )

    def test_confirmation_helpers_route_only_meaningful_batch_changes(self):
        objects = [
            _mesh("A", _allocation_data(128, state="ALLOCATED", rectangle=(0, 0, 128, 128))),
            _mesh("B", _allocation_data(128, state="ALLOCATED", rectangle=(128, 0, 128, 128))),
        ]
        self.assertEqual(
            (2, 2, 2),
            self.module.batch_resolution_confirmation_counts(objects, 256),
        )
        self.assertEqual(
            (2, 2, 0),
            self.module.batch_resolution_confirmation_counts(objects, 128),
        )
        self.assertEqual(2, self.module.participation_removal_count(objects, False))
        self.assertEqual(0, self.module.participation_removal_count(objects, True))


if __name__ == "__main__":
    unittest.main()
