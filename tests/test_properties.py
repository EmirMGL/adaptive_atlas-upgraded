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
        self.selected = False

    def select_get(self, *, view_layer=None):
        del view_layer
        return self.selected

    def select_set(self, state, *, view_layer=None):
        del view_layer
        self.selected = bool(state)


class _LayerObjects(list):
    active = None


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
            (models.RegionStatus.ERROR, "S-!"),
            (models.RegionStatus.ERROR_DESCENDANT, "S-!"),
            (models.RegionStatus.LOCKED, "S-L"),
            (models.RegionStatus.LOCKED_DESCENDANT, "S-L"),
            (models.RegionStatus.OCCUPIED, "S-O"),
            (models.RegionStatus.OCCUPIED_DESCENDANT, "S-O"),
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

    def test_canvas_editor_action_buttons_dispatch_and_redraw(self):
        self.extension.register()
        scene = _Scene()
        scene.objects = []
        operator_module = importlib.import_module("adaptive_atlas.operators")
        canvas_module = importlib.import_module(
            "adaptive_atlas.operators.canvas"
        )
        editor_module = importlib.import_module("adaptive_atlas.editor")
        initialize = operator_module.ADAPTIVEATLAS_OT_initialize()
        self.assertEqual(
            {"FINISHED"},
            initialize.execute(SimpleNamespace(scene=scene)),
        )
        snapshot = editor_module.AtlasCanvasController(
            scene,
            editor_module.EditorState(),
        ).snapshot(1200, 800)
        buttons = {
            item.action: item.screen_rect for item in snapshot.layout.button_rects
        }

        calls = []
        controller = SimpleNamespace(
            back=lambda: calls.append("BACK"),
            enter_selected=lambda: calls.append("ENTER"),
            split_selected=lambda: calls.append("SPLIT"),
            merge_selected_or_current=lambda: calls.append("MERGE"),
            perform_selected_allocation_action=(
                lambda action, active_object=None: calls.append(action)
            ),
            activate_from_layout=(
                lambda *_args, **_kwargs: calls.append("ACTIVATE")
            ),
            select_from_layout=lambda *_args, **_kwargs: calls.append("SELECT"),
        )

        class RedrawArea:
            def __init__(self):
                self.redraws = 0

            def tag_redraw(self):
                self.redraws += 1

        area = RedrawArea()
        view_layer = SimpleNamespace(objects=SimpleNamespace(active=None))
        screen = SimpleNamespace()
        window = SimpleNamespace(
            scene=scene,
            view_layer=view_layer,
            screen=screen,
        )
        context = SimpleNamespace(area=area, window=window)
        modal = canvas_module.ADAPTIVEATLAS_OT_canvas_modal()
        modal._running = True
        modal._key = (0, 0, 0)
        modal._window = window
        modal._screen_pointer = 0
        modal._scene = scene
        modal._view_layer = view_layer
        modal._scene_pointer = 0
        modal._suspended = False
        modal._last_selection_signature = (0, ())
        modal._matches_owner = lambda _context: True
        modal._owner_still_exists = lambda: True
        modal._refresh_snapshot = lambda _context: (controller, snapshot)
        modal._run_project_action = lambda _controller, action: calls.append(action)

        for action in (
            "BACK",
            "ENTER",
            "SPLIT",
            "MERGE",
            "ASSIGN",
            "LOCK",
            "UNLOCK",
            "FREE",
            "PACK",
            "REPACK",
        ):
            mouse_x, mouse_y = buttons[action].center
            result = modal.modal(
                context,
                SimpleNamespace(
                    type="LEFTMOUSE",
                    value="PRESS",
                    mouse_region_x=mouse_x,
                    mouse_region_y=mouse_y,
                ),
            )
            self.assertEqual({"RUNNING_MODAL"}, result)

        self.assertEqual(
            [
                "BACK",
                "ENTER",
                "SPLIT",
                "MERGE",
                "ASSIGN",
                "LOCK",
                "UNLOCK",
                "FREE",
                "PACK",
                "REPACK",
            ],
            calls,
        )
        self.assertEqual(10, area.redraws)

        cell_center = snapshot.layout.visible_cell_rects[0].screen_rect.center
        first_press = modal.modal(
            context,
            SimpleNamespace(
                type="LEFTMOUSE",
                value="PRESS",
                mouse_region_x=cell_center[0],
                mouse_region_y=cell_center[1],
                shift=False,
            ),
        )
        second_press = modal.modal(
            context,
            SimpleNamespace(
                type="LEFTMOUSE",
                value="PRESS",
                mouse_region_x=cell_center[0],
                mouse_region_y=cell_center[1],
                shift=False,
            ),
        )
        self.assertEqual({"RUNNING_MODAL"}, first_press)
        self.assertEqual({"RUNNING_MODAL"}, second_press)
        self.assertEqual(["SELECT", "ACTIVATE"], calls[-2:])

        action_count = calls.count("ACTIVATE")
        modal.modal(
            context,
            SimpleNamespace(
                type="LEFTMOUSE",
                value="DOUBLE_CLICK",
                mouse_region_x=cell_center[0],
                mouse_region_y=cell_center[1],
            ),
        )
        self.assertEqual(action_count, calls.count("ACTIVATE"))

        modal._last_double_action_time = 0.0
        double_click = modal.modal(
            context,
            SimpleNamespace(
                type="LEFTMOUSE",
                value="DOUBLE_CLICK",
                mouse_region_x=cell_center[0],
                mouse_region_y=cell_center[1],
            ),
        )
        self.assertEqual({"RUNNING_MODAL"}, double_click)
        self.assertEqual("ACTIVATE", calls[-1])
        self.assertEqual(14, area.redraws)

        modal._last_left_press_time = 0.0
        modal._last_left_press_region_id = ""
        for _index in range(2):
            modal.modal(
                context,
                SimpleNamespace(
                    type="LEFTMOUSE",
                    value="PRESS",
                    mouse_region_x=cell_center[0],
                    mouse_region_y=cell_center[1],
                    shift=True,
                ),
            )
        self.assertEqual(["SELECT", "SELECT"], calls[-2:])

        modal._matches_owner = lambda _context: False
        outside_result = modal.modal(
            context,
            SimpleNamespace(type="LEFTMOUSE", value="PRESS"),
        )
        self.assertEqual({"PASS_THROUGH"}, outside_result)
        self.assertTrue(modal._running)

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

    def test_canvas_recreates_one_interactive_session_after_repeated_workspace_switches(self):
        self.extension.register()
        canvas_module = importlib.import_module(
            "adaptive_atlas.operators.canvas"
        )
        editor_module = importlib.import_module("adaptive_atlas.editor")
        operator_module = importlib.import_module("adaptive_atlas.operators")
        scene = _Scene()
        scene.objects = []
        self.assertEqual(
            {"FINISHED"},
            operator_module.ADAPTIVEATLAS_OT_initialize().execute(
                SimpleNamespace(scene=scene)
            ),
        )

        class PointerValue:
            def __init__(self, pointer, **values):
                self.pointer = pointer
                self.__dict__.update(values)

            def as_pointer(self):
                return self.pointer

        class RedrawArea(PointerValue):
            def __init__(self, pointer, **values):
                super().__init__(pointer, **values)
                self.redraws = 0

            def tag_redraw(self):
                self.redraws += 1

        owner_region = PointerValue(303, type="WINDOW", width=1200, height=800)
        owner_area = RedrawArea(
            202,
            type="VIEW_3D",
            regions=[owner_region],
        )
        owner_screen = PointerValue(404, areas=[owner_area])
        away_screen = PointerValue(405, areas=[])
        layer_objects = _LayerObjects()
        view_layer = SimpleNamespace(objects=layer_objects)
        window = PointerValue(
            101,
            screen=away_screen,
            scene=scene,
            view_layer=view_layer,
        )
        window_manager = SimpleNamespace(windows=[window])
        key = (101, 202, 303)
        runtime_state = editor_module.get_editor_state(scene)
        runtime_state.view_region_id = "region:r.0"
        runtime_state.canvas_selected_region_id = "region:r.0.1"
        runtime_state.selected_free_region_ids = (
            "region:r.0.1",
            "region:r.0.2",
        )
        expected_state = (
            runtime_state.view_region_id,
            runtime_state.canvas_selected_region_id,
            runtime_state.selected_free_region_ids,
        )
        snapshot = editor_module.AtlasCanvasController(
            scene,
            editor_module.EditorState(),
        ).snapshot(1200, 800)
        event_calls = []
        controller = SimpleNamespace(
            select_from_layout=(
                lambda *_args, **_kwargs: event_calls.append("SELECT")
            ),
            activate_from_layout=(
                lambda *_args, **_kwargs: event_calls.append("ACTIVATE")
            ),
            perform_selected_allocation_action=(
                lambda action, active_object=None: event_calls.append(action)
            ),
        )

        def new_modal():
            modal = canvas_module.ADAPTIVEATLAS_OT_canvas_modal()
            modal._running = True
            modal._key = key
            modal._window = window
            modal._window_manager = window_manager
            modal._screen = owner_screen
            modal._screen_pointer = 404
            modal._area = owner_area
            modal._region = owner_region
            modal._scene = scene
            modal._view_layer = view_layer
            modal._scene_pointer = 0
            modal._last_selection_signature = (0, ())
            modal._timer = None
            modal._draw_handle = None
            modal._refresh_snapshot = lambda _context: (controller, snapshot)
            return modal

        restore_calls = []
        original_restore = canvas_module._invoke_canvas_restore

        def fake_restore(_state, area, region):
            self.assertIs(owner_area, area)
            self.assertIs(owner_region, region)
            restored = new_modal()
            canvas_module._ACTIVE_CANVASES[key] = restored
            restore_calls.append(restored)
            return {"RUNNING_MODAL"}

        canvas_module._ACTIVE_CANVASES.clear()
        canvas_module._SUSPENDED_CANVASES.clear()
        canvas_module._invoke_canvas_restore = fake_restore
        canvas_module._ACTIVE_CANVASES[key] = new_modal()
        try:
            for cycle in range(3):
                window.screen = away_screen
                self.assertEqual(0.1, canvas_module._workspace_restore_timer())
                self.assertEqual(0, len(canvas_module._ACTIVE_CANVASES))
                self.assertEqual(1, len(canvas_module._SUSPENDED_CANVASES))
                suspended = canvas_module._SUSPENDED_CANVASES[key]
                self.assertFalse(hasattr(suspended, "area"))
                self.assertFalse(hasattr(suspended, "region"))

                window.screen = owner_screen
                self.assertEqual(0.1, canvas_module._workspace_restore_timer())
                self.assertEqual(1, len(canvas_module._ACTIVE_CANVASES))
                self.assertEqual(0, len(canvas_module._SUSPENDED_CANVASES))
                self.assertEqual(cycle + 1, len(restore_calls))
                canvas_module._workspace_restore_timer()
                self.assertEqual(cycle + 1, len(restore_calls))
                restored_modal = canvas_module._ACTIVE_CANVASES[key]
                owner_context = SimpleNamespace(
                    window=window,
                    area=owner_area,
                    region=owner_region,
                    scene=scene,
                )
                if cycle == 0:
                    rect = snapshot.layout.visible_cell_rects[0].screen_rect
                    event = SimpleNamespace(
                        type="LEFTMOUSE",
                        value="PRESS",
                        mouse_region_x=rect.center[0],
                        mouse_region_y=rect.center[1],
                        shift=False,
                    )
                    expected_event = "SELECT"
                elif cycle == 1:
                    rect = snapshot.layout.visible_cell_rects[0].screen_rect
                    event = SimpleNamespace(
                        type="LEFTMOUSE",
                        value="DOUBLE_CLICK",
                        mouse_region_x=rect.center[0],
                        mouse_region_y=rect.center[1],
                    )
                    expected_event = "ACTIVATE"
                else:
                    rect = next(
                        item.screen_rect
                        for item in snapshot.layout.button_rects
                        if item.action == "ASSIGN"
                    )
                    event = SimpleNamespace(
                        type="LEFTMOUSE",
                        value="PRESS",
                        mouse_region_x=rect.center[0],
                        mouse_region_y=rect.center[1],
                    )
                    expected_event = "ASSIGN"
                self.assertEqual(
                    {"RUNNING_MODAL"},
                    restored_modal.modal(owner_context, event),
                )
                self.assertEqual(expected_event, event_calls[-1])
                self.assertEqual(cycle + 1, len(event_calls))
                self.assertEqual(
                    expected_state,
                    (
                        runtime_state.view_region_id,
                        runtime_state.canvas_selected_region_id,
                        runtime_state.selected_free_region_ids,
                    ),
                )

            owner_screen.areas.clear()
            canvas_module._workspace_restore_timer()
            self.assertEqual(0, len(canvas_module._ACTIVE_CANVASES))
            self.assertEqual(0, len(canvas_module._SUSPENDED_CANVASES))
        finally:
            canvas_module._invoke_canvas_restore = original_restore
            canvas_module._ACTIVE_CANVASES.clear()
            canvas_module._SUSPENDED_CANVASES.clear()

    def test_blender_acceptance_0_2_8_helper_passes_automated_checks(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Acceptance Owner")
        scene.objects = [obj]
        obj.adaptive_atlas.enabled = True
        obj.adaptive_atlas.requested_resolution = 256
        operator_module = importlib.import_module("adaptive_atlas.operators")
        initialize = operator_module.ADAPTIVEATLAS_OT_initialize()
        self.assertEqual(
            {"FINISHED"},
            initialize.execute(SimpleNamespace(scene=scene)),
        )
        allocation_module = importlib.import_module(
            "adaptive_atlas.operators.allocation"
        )
        pack_context = SimpleNamespace(scene=scene)
        pack_operator = allocation_module.ADAPTIVEATLAS_OT_pack_allocations()
        self.assertEqual({"FINISHED"}, pack_operator.execute(pack_context))
        layer_objects = _LayerObjects((obj,))
        layer_objects.active = obj
        obj.selected = True
        sys.modules["bpy"].context = SimpleNamespace(
            scene=scene,
            view_layer=SimpleNamespace(objects=layer_objects),
        )

        helper_path = (
            Path(__file__).parents[1]
            / "scripts"
            / "blender_acceptance_0_2_8.py"
        )
        spec = importlib.util.spec_from_file_location(
            "adaptive_atlas_acceptance_0_2_8",
            helper_path,
        )
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)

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

    def test_atlas_size_change_clamps_an_invalid_default_to_smallest_valid(self):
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

        self.assertEqual({"FINISHED"}, result)
        self.assertEqual(512, scene.adaptive_atlas.atlas_size)
        self.assertEqual(32, scene.adaptive_atlas.default_cell_size)
        self.assertEqual(32, scene.adaptive_atlas.minimum_region_size)
        self.assertIn("adjusted to 32", scene.adaptive_atlas.last_pack_message)
        self.assertFalse(reports)

    def test_direct_invalid_default_and_initialize_bypass_are_rejected(self):
        self.extension.register()
        scene = _Scene()
        scene.objects = []
        operator_module = importlib.import_module("adaptive_atlas.operators")

        setting = operator_module.ADAPTIVEATLAS_OT_set_project_value()
        setting.setting = "DEFAULT_CELL_SIZE"
        setting.value = 64
        self.assertEqual(
            {"CANCELLED"},
            setting.execute(SimpleNamespace(scene=scene)),
        )
        self.assertEqual(256, scene.adaptive_atlas.default_cell_size)
        self.assertTrue(setting.reports)
        self.assertIn("at least 128", setting.reports[-1][1])

        scene.adaptive_atlas.default_cell_size = 64
        saved_state = scene.adaptive_atlas.region_state_json
        initialize = operator_module.ADAPTIVEATLAS_OT_initialize()
        self.assertEqual(
            {"CANCELLED"},
            initialize.execute(SimpleNamespace(scene=scene)),
        )
        self.assertEqual(saved_state, scene.adaptive_atlas.region_state_json)
        self.assertEqual(32, scene.adaptive_atlas.minimum_region_size)
        self.assertIn("at least 128", initialize.reports[-1][1])

    def test_reinitialize_clears_destroyed_allocation_and_pack_recovers(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Reinitialize Owner")
        scene.objects = [obj]
        obj.adaptive_atlas.enabled = True
        obj.adaptive_atlas.requested_resolution = 256
        context = SimpleNamespace(
            scene=scene,
            object=obj,
            selected_objects=[obj],
        )
        operator_module = importlib.import_module("adaptive_atlas.operators")
        allocation_module = importlib.import_module(
            "adaptive_atlas.operators.allocation"
        )

        initialize = operator_module.ADAPTIVEATLAS_OT_initialize()
        self.assertEqual({"FINISHED"}, initialize.execute(context))
        pack = allocation_module.ADAPTIVEATLAS_OT_pack_allocations()
        self.assertEqual({"FINISHED"}, pack.execute(context))
        lock = allocation_module.ADAPTIVEATLAS_OT_lock_selected()
        self.assertEqual({"FINISHED"}, lock.execute(context))

        data = obj.adaptive_atlas
        owner_uuid = data.allocation_id
        old_region_id = data.assigned_region_id
        old_region_state = scene.adaptive_atlas.region_state_json
        self.assertTrue(data.locked)
        self.assertTrue(old_region_id)

        atlas_size = operator_module.ADAPTIVEATLAS_OT_set_project_value()
        atlas_size.setting = "ATLAS_SIZE"
        atlas_size.value = 8192
        self.assertEqual({"FINISHED"}, atlas_size.execute(context))
        self.assertEqual(512, scene.adaptive_atlas.default_cell_size)
        self.assertEqual({"FINISHED"}, initialize.execute(context))

        self.assertEqual(owner_uuid, data.allocation_id)
        self.assertTrue(data.enabled)
        self.assertEqual(256, data.requested_resolution)
        self.assertEqual("AUTOMATIC", data.allocation_mode)
        self.assertFalse(data.locked)
        self.assertEqual("", data.assigned_region_id)
        self.assertEqual(
            (-1, -1, 0, 0),
            (
                data.assigned_x,
                data.assigned_y,
                data.assigned_width,
                data.assigned_height,
            ),
        )
        self.assertEqual("UNALLOCATED", data.allocation_state)
        self.assertIn("reinitialized", data.allocation_message.lower())
        self.assertNotEqual(old_region_state, scene.adaptive_atlas.region_state_json)

        fresh = importlib.import_module(
            "adaptive_atlas.core.allocator"
        ).HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        self.assertIsNone(fresh.find_node(owner_uuid))
        self.assertEqual((), fresh.allocations())
        self.assertEqual({"FINISHED"}, pack.execute(context))
        self.assertFalse(data.locked)
        self.assertEqual("ALLOCATED", data.allocation_state)
        self.assertTrue(data.assigned_region_id)

    def test_reinitialize_rolls_back_when_object_cleanup_cannot_commit(self):
        self.extension.register()
        operator_module = importlib.import_module("adaptive_atlas.operators")
        allocator_module = importlib.import_module(
            "adaptive_atlas.core.allocator"
        )

        class FailingAllocation:
            def __init__(self):
                self.enabled = True
                self.allocation_id = "rollback-owner"
                self.owner_type = "OBJECT"
                self.requested_resolution = 256
                self.allocation_mode = "AUTOMATIC"
                self.locked = True
                self._assigned_x = 0
                self.assigned_y = 0
                self.assigned_width = 256
                self.assigned_height = 256
                self.assigned_region_id = "region:r.0.0.0"
                self.allocation_state = "ALLOCATED"
                self.allocation_message = "Locked"
                self.fail_next_clear = True

            @property
            def assigned_x(self):
                return self._assigned_x

            @assigned_x.setter
            def assigned_x(self, value):
                if value == -1 and self.fail_next_clear:
                    self.fail_next_clear = False
                    raise RuntimeError("Injected assignment failure")
                self._assigned_x = value

        old_allocator = allocator_module.HierarchicalAtlasAllocator(
            2048,
            32,
            256,
        )
        project = SimpleNamespace(
            atlas_size=2048,
            default_cell_size=256,
            minimum_region_size=32,
            initialized=True,
            last_pack_success=True,
            last_pack_message="Old project",
            region_state_json=old_allocator.to_json(),
            region_state_version=1,
        )
        data = FailingAllocation()
        scene = SimpleNamespace(
            objects=[SimpleNamespace(adaptive_atlas=data)],
            adaptive_atlas=project,
        )
        before_project = (
            project.initialized,
            project.last_pack_success,
            project.last_pack_message,
            project.region_state_json,
            project.region_state_version,
        )
        before_object = tuple(
            getattr(data, field)
            for field in operator_module._ASSIGNMENT_DERIVED_FIELDS
        )

        success, message = operator_module.initialize_atlas_project(scene)

        self.assertFalse(success)
        self.assertIn("Injected assignment failure", message)
        self.assertEqual(
            before_project,
            (
                project.initialized,
                project.last_pack_success,
                project.last_pack_message,
                project.region_state_json,
                project.region_state_version,
            ),
        )
        self.assertEqual(
            before_object,
            tuple(
                getattr(data, field)
                for field in operator_module._ASSIGNMENT_DERIVED_FIELDS
            ),
        )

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
