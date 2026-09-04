"""Setup 1/2 registration and persistent data-model tests using a BPY stub."""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest

from adaptive_atlas.core.constants import available_requested_resolutions


class _FakeProperty:
    def __init__(self, **kwargs):
        self.default = kwargs.get("default")
        self.update = kwargs.get("update")
        self.pointer_type = kwargs.get("type")
        self.storage_key = f"_fake_property_{id(self)}"

    def __get__(self, instance, _owner):
        if instance is None:
            return self
        if self.storage_key not in instance.__dict__:
            if self.pointer_type is not None:
                value = self.pointer_type()
                value.id_data = instance
            else:
                value = self.default
            instance.__dict__[self.storage_key] = value
        return instance.__dict__[self.storage_key]

    def __set__(self, instance, value):
        instance.__dict__[self.storage_key] = value
        if self.update is not None:
            self.update(instance, None)


def _property_factory(**kwargs):
    return _FakeProperty(**kwargs)


class _PropertyGroup:
    pass


class _Operator:
    def __init__(self):
        self.reports = []

    def report(self, levels, message):
        self.reports.append((levels, message))


class _Menu:
    pass


class _Panel:
    pass


class _Scene:
    pass


class _Object:
    def __init__(self, name="Object", object_type="MESH"):
        self.name = name
        self.type = object_type


class PropertyModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._original_modules = {
            name: sys.modules.get(name)
            for name in ("bpy", "bpy.props")
        }

        bpy = ModuleType("bpy")
        bpy_props = ModuleType("bpy.props")
        for property_name in (
            "BoolProperty",
            "EnumProperty",
            "IntProperty",
            "PointerProperty",
            "StringProperty",
        ):
            setattr(bpy_props, property_name, _property_factory)

        cls.registered = []

        def register_class(class_type):
            if class_type in cls.registered:
                raise AssertionError(f"Duplicate registration: {class_type.__name__}")
            for name, value in getattr(class_type, "__annotations__", {}).items():
                if isinstance(value, _FakeProperty):
                    setattr(class_type, name, value)
            cls.registered.append(class_type)

        def unregister_class(class_type):
            if class_type not in cls.registered:
                raise AssertionError(f"Class not registered: {class_type.__name__}")
            cls.registered.remove(class_type)

        class _OperatorCallable:
            def __init__(self, identifier):
                self.identifier = identifier

            def get_rna_type(self):
                return SimpleNamespace(identifier=self.identifier)

        class _OperatorNamespace:
            def __init__(self, namespace):
                self.namespace = namespace

            def __getattr__(self, operator_name):
                bl_idname = f"{self.namespace}.{operator_name}"
                if not any(
                    getattr(registered, "bl_idname", None) == bl_idname
                    for registered in cls.registered
                ):
                    raise AttributeError(bl_idname)
                identifier = f"{self.namespace.upper()}_OT_{operator_name}"
                return _OperatorCallable(identifier)

        class _OperatorRegistry:
            def __getattr__(self, namespace):
                return _OperatorNamespace(namespace)

        bpy.types = SimpleNamespace(
            PropertyGroup=_PropertyGroup,
            Operator=_Operator,
            Menu=_Menu,
            Panel=_Panel,
            Scene=_Scene,
            Object=_Object,
        )
        bpy.utils = SimpleNamespace(
            register_class=register_class,
            unregister_class=unregister_class,
        )
        bpy.ops = _OperatorRegistry()
        sys.modules["bpy"] = bpy
        sys.modules["bpy.props"] = bpy_props

        cls.extension = importlib.import_module("adaptive_atlas")
        for module_name in (
            "adaptive_atlas.properties",
            "adaptive_atlas.operators.allocation",
            "adaptive_atlas.operators.inspector",
            "adaptive_atlas.operators.canvas",
            "adaptive_atlas.operators",
            "adaptive_atlas.ui",
        ):
            sys.modules.pop(module_name, None)
        for attribute in ("properties", "operators", "ui"):
            if hasattr(cls.extension, attribute):
                delattr(cls.extension, attribute)

    @classmethod
    def tearDownClass(cls):
        for module_name in (
            "adaptive_atlas.properties",
            "adaptive_atlas.operators.allocation",
            "adaptive_atlas.operators.inspector",
            "adaptive_atlas.operators.canvas",
            "adaptive_atlas.operators",
            "adaptive_atlas.ui",
        ):
            sys.modules.pop(module_name, None)
        for attribute in ("properties", "operators", "ui"):
            if hasattr(cls.extension, attribute):
                delattr(cls.extension, attribute)
        for module_name, original in cls._original_modules.items():
            if original is None:
                sys.modules.pop(module_name, None)
            else:
                sys.modules[module_name] = original

    def tearDown(self):
        if hasattr(_Object, "adaptive_atlas") or hasattr(_Scene, "adaptive_atlas"):
            self.extension.unregister()

    def test_registration_can_cycle_cleanly(self):
        for _cycle in range(2):
            self.extension.register()
            registered_names = {class_type.__name__ for class_type in self.registered}
            self.assertIn("ADAPTIVEATLAS_PT_main", registered_names)
            for operator_name in (
                "ADAPTIVEATLAS_OT_inspector_select_region",
                "ADAPTIVEATLAS_OT_inspector_navigate",
                "ADAPTIVEATLAS_OT_inspector_region_action",
                "ADAPTIVEATLAS_OT_canvas_modal",
                "ADAPTIVEATLAS_OT_open_canvas",
            ):
                self.assertIn(operator_name, registered_names)
            self.assertTrue(hasattr(_Scene, "adaptive_atlas"))
            self.assertTrue(hasattr(_Object, "adaptive_atlas"))
            self.extension.unregister()
            self.assertEqual([], self.registered)

    def test_canvas_visual_style_uses_propagated_status_priority(self):
        self.extension.register()
        canvas_module = importlib.import_module(
            "adaptive_atlas.operators.canvas"
        )
        models = importlib.import_module(
            "adaptive_atlas.core.allocation_models"
        )

        cases = (
            (models.RegionStatus.ERROR, "!"),
            (models.RegionStatus.ERROR_DESCENDANT, "!"),
            (models.RegionStatus.LOCKED, "L"),
            (models.RegionStatus.LOCKED_DESCENDANT, "L"),
            (models.RegionStatus.OCCUPIED, "O"),
            (models.RegionStatus.OCCUPIED_DESCENDANT, "O"),
            (models.RegionStatus.FREE, "S"),
        )
        colors = {}
        for status, expected_marker in cases:
            region = SimpleNamespace(
                structural_state=models.NodeState.SPLIT,
                propagated_status=status,
            )
            color, marker = canvas_module._region_style(region)
            self.assertEqual(expected_marker, marker)
            colors[expected_marker] = color

        self.assertEqual(4, len(colors))

    def test_checkbox_and_lock_operators_share_authoritative_state_and_redraw(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Lock Owner")
        scene.objects = [obj]
        obj.adaptive_atlas.enabled = True
        obj.adaptive_atlas.requested_resolution = 256

        operator_module = importlib.import_module("adaptive_atlas.operators")
        allocation_module = importlib.import_module(
            "adaptive_atlas.operators.allocation"
        )
        canvas_module = importlib.import_module(
            "adaptive_atlas.operators.canvas"
        )
        properties_module = importlib.import_module("adaptive_atlas.properties")
        allocator_module = importlib.import_module(
            "adaptive_atlas.core.allocator"
        )
        editor_module = importlib.import_module("adaptive_atlas.editor")
        context = SimpleNamespace(scene=scene, selected_objects=[obj])

        pack = allocation_module.ADAPTIVEATLAS_OT_pack_allocations()
        self.assertEqual({"FINISHED"}, pack.execute(context))

        class RedrawArea:
            def __init__(self):
                self.redraws = 0

            def tag_redraw(self):
                self.redraws += 1

        area = RedrawArea()
        running_canvas = SimpleNamespace(
            _running=True,
            _scene_pointer=canvas_module._pointer(scene),
            _snapshot=object(),
            _area=area,
        )
        canvas_key = (101, 202, 303)
        canvas_module._ACTIVE_CANVASES[canvas_key] = running_canvas
        state = editor_module.get_editor_state(scene)
        revision_before = state.refresh_revision

        try:
            # The fake property descriptor has no Blender context, so invoke the
            # same update callback Blender supplies after changing the checkbox.
            obj.adaptive_atlas.locked = True
            properties_module._synchronize_lock_when_changed(
                obj.adaptive_atlas,
                SimpleNamespace(scene=scene),
            )
            allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
                scene.adaptive_atlas.region_state_json
            )
            node = allocator.find_node(obj.adaptive_atlas.allocation_id)
            self.assertTrue(obj.adaptive_atlas.locked)
            self.assertTrue(node.locked)
            self.assertIsNone(running_canvas._snapshot)
            self.assertEqual(1, area.redraws)
            self.assertEqual(revision_before + 1, state.refresh_revision)

            running_canvas._snapshot = object()
            unlock = allocation_module.ADAPTIVEATLAS_OT_unlock_selected()
            self.assertEqual({"FINISHED"}, unlock.execute(context))
            allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
                scene.adaptive_atlas.region_state_json
            )
            node = allocator.find_node(obj.adaptive_atlas.allocation_id)
            self.assertFalse(obj.adaptive_atlas.locked)
            self.assertFalse(node.locked)
            self.assertIsNone(running_canvas._snapshot)
            self.assertEqual(2, area.redraws)
            self.assertEqual(revision_before + 2, state.refresh_revision)

            lock = allocation_module.ADAPTIVEATLAS_OT_lock_selected()
            self.assertEqual({"FINISHED"}, lock.execute(context))
            allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
                scene.adaptive_atlas.region_state_json
            )
            self.assertTrue(
                allocator.find_node(obj.adaptive_atlas.allocation_id).locked
            )
            self.assertEqual(3, area.redraws)
        finally:
            canvas_module._ACTIVE_CANVASES.pop(canvas_key, None)

    def test_blender_helper_queries_the_callable_operator_registry(self):
        self.extension.register()
        scene = _Scene()
        scene.objects = []
        operator_module = importlib.import_module("adaptive_atlas.operators")
        initialize = operator_module.ADAPTIVEATLAS_OT_initialize()
        self.assertEqual(
            {"FINISHED"},
            initialize.execute(SimpleNamespace(scene=scene)),
        )
        sys.modules["bpy"].context = SimpleNamespace(scene=scene)

        helper_path = (
            Path(__file__).parents[1]
            / "scripts"
            / "blender_acceptance_0_2_5.py"
        )
        spec = importlib.util.spec_from_file_location(
            "adaptive_atlas_acceptance_0_2_5",
            helper_path,
        )
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)

        self.assertEqual((), helper.unavailable_operator_paths())
        helper.main()
        self.assertEqual(0, helper.FAILED)
        self.assertGreater(helper.PASSED, 0)

    def test_objects_hold_independent_allocation_data(self):
        self.extension.register()
        object_a = _Object("Object A")
        object_b = _Object("Object B")

        object_a.adaptive_atlas.enabled = True
        object_a.adaptive_atlas.requested_resolution = 512
        object_a.adaptive_atlas.locked = True
        object_a.adaptive_atlas.assigned_x = 256
        object_a.adaptive_atlas.assigned_y = 128
        object_a.adaptive_atlas.assigned_width = 512
        object_a.adaptive_atlas.assigned_height = 512

        self.assertNotEqual("", object_a.adaptive_atlas.allocation_id)
        self.assertEqual(512, object_a.adaptive_atlas.requested_resolution)
        self.assertTrue(object_a.adaptive_atlas.locked)
        self.assertEqual((256, 128, 512, 512), (
            object_a.adaptive_atlas.assigned_x,
            object_a.adaptive_atlas.assigned_y,
            object_a.adaptive_atlas.assigned_width,
            object_a.adaptive_atlas.assigned_height,
        ))

        self.assertFalse(object_b.adaptive_atlas.enabled)
        self.assertEqual(0, object_b.adaptive_atlas.requested_resolution)
        self.assertFalse(object_b.adaptive_atlas.locked)
        self.assertEqual((-1, -1, 0, 0), (
            object_b.adaptive_atlas.assigned_x,
            object_b.adaptive_atlas.assigned_y,
            object_b.adaptive_atlas.assigned_width,
            object_b.adaptive_atlas.assigned_height,
        ))

        object_b.adaptive_atlas.enabled = True
        self.assertNotEqual(
            object_a.adaptive_atlas.allocation_id,
            object_b.adaptive_atlas.allocation_id,
        )

    def test_requested_resolution_options_follow_project_limits(self):
        self.assertEqual(
            (64, 128, 256, 512),
            available_requested_resolutions(512, 64),
        )
        self.assertEqual(
            (32, 64, 128, 256, 512, 1024, 2048),
            available_requested_resolutions(2048, 32),
        )

    def test_retrofit_properties_are_independent_and_persistent_structures(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Region Owner")

        self.assertEqual(2048, scene.adaptive_atlas.atlas_size)
        self.assertEqual(256, scene.adaptive_atlas.default_cell_size)
        self.assertEqual(32, scene.adaptive_atlas.minimum_region_size)

        scene.adaptive_atlas.default_cell_size = 512
        self.assertEqual(32, scene.adaptive_atlas.minimum_region_size)
        scene.adaptive_atlas.minimum_region_size = 64
        self.assertEqual(512, scene.adaptive_atlas.default_cell_size)

        scene.adaptive_atlas.region_state_json = '{"version":1}'
        obj.adaptive_atlas.assigned_region_id = "region:r.0.3"
        self.assertEqual('{"version":1}', scene.adaptive_atlas.region_state_json)
        self.assertEqual(
            "region:r.0.3",
            obj.adaptive_atlas.assigned_region_id,
        )

    def test_invalid_setting_combination_is_reported_without_mutation(self):
        self.extension.register()
        scene = _Scene()
        scene.adaptive_atlas.default_cell_size = 1024
        operator_module = importlib.import_module("adaptive_atlas.operators")
        operator = operator_module.ADAPTIVEATLAS_OT_set_project_value()
        reports = []
        operator.report = lambda levels, message: reports.append((levels, message))
        operator.setting = "ATLAS_SIZE"
        operator.value = 512

        result = operator.execute(SimpleNamespace(scene=scene))

        self.assertEqual({"CANCELLED"}, result)
        self.assertEqual(2048, scene.adaptive_atlas.atlas_size)
        self.assertTrue(reports)
        self.assertIn("Default cell size cannot exceed", reports[0][1])

    def test_inspector_operators_drive_bridge_and_persistent_hierarchy(self):
        self.extension.register()
        scene = _Scene()
        scene.objects = []
        context = SimpleNamespace(scene=scene, object=None)
        operator_module = importlib.import_module("adaptive_atlas.operators")
        inspector_module = importlib.import_module(
            "adaptive_atlas.operators.inspector"
        )
        editor_module = importlib.import_module("adaptive_atlas.editor")

        initialize = operator_module.ADAPTIVEATLAS_OT_initialize()
        self.assertEqual({"FINISHED"}, initialize.execute(context))
        controller = editor_module.RegionInspectorController(scene)
        selected_256 = controller.snapshot().selected_region.region_id

        split = inspector_module.ADAPTIVEATLAS_OT_inspector_region_action()
        split.action = "SPLIT"
        self.assertEqual({"FINISHED"}, split.execute(context))
        self.assertEqual(
            "SPLIT",
            controller.snapshot().selected_region.structural_state.value,
        )

        enter = inspector_module.ADAPTIVEATLAS_OT_inspector_navigate()
        enter.action = "ENTER"
        self.assertEqual({"FINISHED"}, enter.execute(context))
        self.assertEqual(selected_256, controller.state.view_region_id)
        self.assertEqual(4, len(controller.snapshot().visible_regions))

        back = inspector_module.ADAPTIVEATLAS_OT_inspector_navigate()
        back.action = "BACK"
        self.assertEqual({"FINISHED"}, back.execute(context))
        self.assertEqual("", controller.state.view_region_id)

        merge = inspector_module.ADAPTIVEATLAS_OT_inspector_region_action()
        merge.action = "MERGE"
        self.assertEqual({"FINISHED"}, merge.execute(context))
        self.assertEqual(
            "FREE",
            controller.snapshot().selected_region.structural_state.value,
        )


if __name__ == "__main__":
    unittest.main()
