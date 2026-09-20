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


class _UIList:
    pass


class _AddonPreferences:
    pass


class _RNAOwnerMeta(type):
    def __setattr__(class_type, name, value):
        super().__setattr__(name, value)
        if isinstance(value, _FakeProperty) and value.pointer_type is not None:
            class_type.bl_rna.properties[name] = SimpleNamespace(
                identifier=name,
                fixed_type=value.pointer_type.bl_rna,
            )

    def __delattr__(class_type, name):
        class_type.bl_rna.properties.pop(name, None)
        super().__delattr__(name)


class _Scene(metaclass=_RNAOwnerMeta):
    bl_rna = SimpleNamespace(properties={})

    pass


class _Object(metaclass=_RNAOwnerMeta):
    bl_rna = SimpleNamespace(properties={})

    def __init__(self, name="Object", object_type="MESH"):
        self.name = name
        self.type = object_type
        self.data = SimpleNamespace(uv_layers=[])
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
            "CollectionProperty",
            "EnumProperty",
            "FloatProperty",
            "FloatVectorProperty",
            "IntProperty",
            "PointerProperty",
            "StringProperty",
        ):
            setattr(bpy_props, property_name, _property_factory)

        cls.registered = []

        def register_class(class_type):
            if class_type in cls.registered:
                raise AssertionError(f"Duplicate registration: {class_type.__name__}")
            rna_properties = {}
            for name, value in getattr(class_type, "__annotations__", {}).items():
                if isinstance(value, _FakeProperty):
                    setattr(class_type, name, value)
                    rna_properties[name] = SimpleNamespace(identifier=name)
            class_type.bl_rna = SimpleNamespace(properties=rna_properties)
            cls.registered.append(class_type)
            setattr(bpy.types, class_type.__name__, class_type)

        def unregister_class(class_type):
            if class_type not in cls.registered:
                raise AssertionError(f"Class not registered: {class_type.__name__}")
            cls.registered.remove(class_type)
            if getattr(bpy.types, class_type.__name__, None) is class_type:
                delattr(bpy.types, class_type.__name__)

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
            UIList=_UIList,
            AddonPreferences=_AddonPreferences,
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
            "adaptive_atlas.preferences",
            "adaptive_atlas.operators.allocation",
            "adaptive_atlas.operators.inspector",
            "adaptive_atlas.operators.canvas",
            "adaptive_atlas.operators.uv",
            "adaptive_atlas.operators.images",
            "adaptive_atlas.operators",
            "adaptive_atlas.ui",
        ):
            sys.modules.pop(module_name, None)
        for attribute in ("properties", "preferences", "operators", "ui"):
            if hasattr(cls.extension, attribute):
                delattr(cls.extension, attribute)

    @classmethod
    def tearDownClass(cls):
        for module_name in (
            "adaptive_atlas.properties",
            "adaptive_atlas.preferences",
            "adaptive_atlas.operators.allocation",
            "adaptive_atlas.operators.inspector",
            "adaptive_atlas.operators.canvas",
            "adaptive_atlas.operators.uv",
            "adaptive_atlas.operators.images",
            "adaptive_atlas.operators",
            "adaptive_atlas.ui",
        ):
            sys.modules.pop(module_name, None)
        for attribute in ("properties", "preferences", "operators", "ui"):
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
            self.assertIn("ADAPTIVEATLAS_MT_quick_pie", registered_names)
            self.assertIn("ADAPTIVEATLAS_MT_edit_pie", registered_names)
            self.assertIn("ADAPTIVEATLAS_MT_layout_pie", registered_names)
            self.assertIn("ADAPTIVEATLAS_MT_production_pie", registered_names)
            self.assertIn("ADAPTIVEATLAS_OT_quick_pie", registered_names)
            for operator_name in (
                "ADAPTIVEATLAS_OT_canvas_action",
                "ADAPTIVEATLAS_OT_canvas_modal",
                "ADAPTIVEATLAS_OT_open_canvas",
                "ADAPTIVEATLAS_OT_set_output_enabled",
                "ADAPTIVEATLAS_OT_create_destination_images",
            ):
                self.assertIn(operator_name, registered_names)
            self.assertTrue(hasattr(_Scene, "adaptive_atlas"))
            self.assertTrue(hasattr(_Object, "adaptive_atlas"))
            self.extension.unregister()
            self.assertEqual([], self.registered)

    def test_quick_pie_addon_keymaps_register_and_unregister_cleanly(self):
        self.extension.register()
        ui_module = importlib.import_module("adaptive_atlas.ui")
        created_items = []
        removed_items = []

        class KeymapItems:
            def __init__(self):
                self.items = []

            def new(self, idname, **event):
                item = SimpleNamespace(
                    idname=idname,
                    properties=SimpleNamespace(),
                    **event,
                )
                created_items.append(item)
                if event.get("head"):
                    self.items.insert(0, item)
                else:
                    self.items.append(item)
                return item

            def remove(self, item):
                self.items.remove(item)
                removed_items.append(item)

            def __iter__(self):
                return iter(self.items)

        class Keymaps:
            def __init__(self):
                self.maps = {}
                self.created_with = []

            def new(self, **kwargs):
                self.created_with.append(kwargs)
                return self.maps.setdefault(
                    kwargs["name"],
                    SimpleNamespace(keymap_items=KeymapItems()),
                )

            def get(self, name):
                return self.maps.get(name)

        keymaps = Keymaps()
        ui_module.bpy.context = SimpleNamespace(
            window_manager=SimpleNamespace(
                keyconfigs=SimpleNamespace(
                    addon=SimpleNamespace(keymaps=keymaps),
                ),
            ),
        )
        try:
            ui_module.register_keymaps()
            first_items = tuple(created_items)
            self.assertEqual(
                [
                    ("adaptive_atlas.quick_pie", "D", "PRESS", True, True),
                    ("adaptive_atlas.atlas_history", "E", "PRESS", True, True),
                    ("adaptive_atlas.atlas_history", "R", "PRESS", True, True),
                ],
                [
                    (item.idname, item.type, item.value, item.alt, item.head)
                    for item in created_items
                ],
            )
            self.assertEqual("UNDO", created_items[1].properties.action)
            self.assertEqual("REDO", created_items[2].properties.action)
            self.assertEqual(
                {
                    "name": "Object Mode",
                    "space_type": "EMPTY",
                    "region_type": "WINDOW",
                },
                keymaps.created_with[0],
            )

            ui_module.register_keymaps()
            self.assertEqual(6, len(created_items))
            self.assertEqual(list(first_items[::-1]), removed_items)
            self.assertEqual(3, len(ui_module._ADDON_KEYMAPS))
            ui_module.unregister_keymaps()
            self.assertEqual(
                list(first_items[::-1]) + list(created_items[3:][::-1]),
                removed_items,
            )
            self.assertEqual([], ui_module._ADDON_KEYMAPS)
        finally:
            ui_module.unregister_keymaps()
            delattr(ui_module.bpy, "context")

    def test_atlas_mutations_use_local_history_not_blender_undo_flags(self):
        self.extension.register()
        registered = {class_type.__name__: class_type for class_type in self.registered}
        for name in (
            "ADAPTIVEATLAS_OT_canvas_action",
            "ADAPTIVEATLAS_OT_pack_allocations",
            "ADAPTIVEATLAS_OT_pack_all",
            "ADAPTIVEATLAS_OT_set_allocation_mode",
            "ADAPTIVEATLAS_OT_set_participation",
            "ADAPTIVEATLAS_OT_set_batch_resolution",
            "ADAPTIVEATLAS_OT_lock_selected",
            "ADAPTIVEATLAS_OT_unlock_selected",
            "ADAPTIVEATLAS_OT_free_selected",
            "ADAPTIVEATLAS_OT_set_output_enabled",
        ):
            self.assertNotIn("UNDO", registered[name].bl_options)
        self.assertIn("ADAPTIVEATLAS_OT_atlas_history", registered)
        self.assertNotIn(
            "UNDO",
            registered["ADAPTIVEATLAS_OT_atlas_history"].bl_options,
        )
        self.assertNotIn(
            "UNDO",
            registered["ADAPTIVEATLAS_OT_canvas_modal"].bl_options,
        )
        self.assertNotIn(
            "UNDO",
            registered["ADAPTIVEATLAS_OT_reset_editor_colors"].bl_options,
        )
        self.assertNotIn("ADAPTIVEATLAS_OT_inspector_navigate", registered)

    def test_in_place_registration_retires_stale_region_inspector_rna(self):
        bpy = sys.modules["bpy"]
        legacy_names = (
            "ADAPTIVEATLAS_OT_inspector_select_region",
            "ADAPTIVEATLAS_OT_inspector_navigate",
            "ADAPTIVEATLAS_OT_inspector_region_action",
        )
        for name in legacy_names:
            legacy = type(name, (_Operator,), {"bl_idname": "adaptive_atlas.legacy"})
            self.registered.append(legacy)
            setattr(bpy.types, name, legacy)

        self.extension.register()

        registered_names = {class_type.__name__ for class_type in self.registered}
        for name in legacy_names:
            self.assertNotIn(name, registered_names)
            self.assertFalse(hasattr(bpy.types, name))

    def test_uniform_pair_state_illumination_is_read_only(self):
        self.extension.register()
        ui = importlib.import_module("adaptive_atlas.ui")
        self.assertEqual(("ON", True, False), ui._uniform_pair_state((True, True)))
        self.assertEqual(("OFF", False, True), ui._uniform_pair_state((False, False)))
        self.assertEqual(("Mixed", False, False), ui._uniform_pair_state((True, False)))
        self.assertEqual(
            ("ON", True, False),
            ui._uniform_pair_state(("AUTO", "AUTO"), "AUTO"),
        )
        self.assertEqual(
            ("OFF", False, True),
            ui._uniform_pair_state(("MANUAL", "MANUAL"), "AUTO"),
        )
        self.assertEqual("Selected Mesh: Crate", ui._selected_mesh_summary((_Object("Crate"),)))
        self.assertEqual(
            "Selected Meshes: 2",
            ui._selected_mesh_summary((_Object("A"), _Object("B"))),
        )

    def test_output_selection_operator_persists_and_undoes_without_layout_mutation(self):
        self.extension.register()
        scene = _Scene()
        scene.objects = []
        project = scene.adaptive_atlas
        layout_before = project.region_state_json
        image_operators = importlib.import_module("adaptive_atlas.operators.images")
        history = importlib.import_module("adaptive_atlas.editor.history")
        context = SimpleNamespace(scene=scene)
        operator = image_operators.ADAPTIVEATLAS_OT_set_output_enabled()
        operator.output_id = "BASE_COLOR"
        operator.enabled = False

        self.assertEqual({"FINISHED"}, operator.execute(context))
        self.assertFalse(project.output_base_color)
        self.assertEqual(layout_before, project.region_state_json)
        undone, message = history.undo_atlas(scene)
        self.assertTrue(undone, message)
        self.assertTrue(project.output_base_color)
        self.assertEqual(layout_before, project.region_state_json)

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

    def test_editor_preferences_are_separate_and_colors_reset(self):
        self.extension.register()
        preferences_module = importlib.import_module("adaptive_atlas.preferences")
        preferences = preferences_module.ADAPTIVEATLAS_AP_preferences()
        self.assertFalse(preferences.editor_geometry_initialized)
        self.assertEqual("RIGHT", preferences.message_panel_side)
        self.assertTrue(preferences.confirm_batch_resolution_changes)
        self.assertTrue(preferences.confirm_removing_objects)
        preferences.free_color = (1.0, 0.0, 0.0, 1.0)
        context = SimpleNamespace(
            preferences=SimpleNamespace(
                addons={
                    preferences_module.base_package: SimpleNamespace(
                        preferences=preferences
                    )
                }
            )
        )
        operator = preferences_module.ADAPTIVEATLAS_OT_reset_editor_colors()
        self.assertEqual({"FINISHED"}, operator.execute(context))
        self.assertEqual(
            preferences_module.DEFAULT_EDITOR_COLORS["free_color"],
            preferences.free_color,
        )

        preferences.free_color = (1.0, 0.0, 0.0, 1.0)
        preferences.locked_color = (0.0, 1.0, 0.0, 1.0)
        reset_one = preferences_module.ADAPTIVEATLAS_OT_reset_editor_color()
        reset_one.field = "free_color"
        self.assertEqual({"FINISHED"}, reset_one.execute(context))
        self.assertEqual(
            preferences_module.DEFAULT_EDITOR_COLORS["free_color"],
            preferences.free_color,
        )
        self.assertEqual((0.0, 1.0, 0.0, 1.0), preferences.locked_color)

    def test_dead_modal_reference_is_evicted_from_open_state(self):
        self.extension.register()
        canvas = importlib.import_module("adaptive_atlas.operators.canvas")

        class Pointer:
            def __init__(self, value, **fields):
                self.value = value
                self.__dict__.update(fields)

            def as_pointer(self):
                return self.value

        class DeadModal:
            def __getattribute__(self, name):
                if name in {"_running", "as_pointer"}:
                    raise ReferenceError("StructRNA has been removed")
                return object.__getattribute__(self, name)

        region = Pointer(3, type="WINDOW")
        area = Pointer(2, type="VIEW_3D", regions=[region])
        window = Pointer(1)
        key = (1, 2, 3)
        removed_timers = []
        timer = object()
        canvas._ACTIVE_CANVASES[key] = DeadModal()
        canvas._CANVAS_RESOURCES[key] = SimpleNamespace(
            draw_handle=None,
            timer=timer,
            window_manager=SimpleNamespace(
                event_timer_remove=lambda value: removed_timers.append(value)
            ),
            area=area,
        )

        self.assertFalse(canvas.canvas_is_open(window, area))
        self.assertNotIn(key, canvas._ACTIVE_CANVASES)
        self.assertNotIn(key, canvas._CANVAS_RESOURCES)
        self.assertEqual([timer], removed_timers)
        canvas._SUSPENDED_CANVASES[key] = object()
        self.assertFalse(canvas.canvas_is_open(window, area))
        canvas._SUSPENDED_CANVASES.pop(key, None)

    def test_include_manual_label_and_warning_detail_helpers_are_explicit(self):
        self.extension.register()
        canvas = importlib.import_module("adaptive_atlas.operators.canvas")
        editor_canvas = importlib.import_module("adaptive_atlas.editor.canvas")
        analysis = importlib.import_module("adaptive_atlas.editor.analysis")

        self.assertEqual(
            ("Include Manual", False),
            canvas._include_manual_button_state(False),
        )
        self.assertEqual(
            ("Include Manual", True),
            canvas._include_manual_button_state(True),
        )
        lines = editor_canvas.validation_issue_detail_lines(
            (
                analysis.ValidationIssue(
                    "OBJECT_REGION_MISMATCH",
                    "Object 'Crate' references a missing region.",
                ),
            ),
            width=32,
            max_lines=3,
        )
        self.assertIn("missing region", " ".join(lines))

    def test_history_sync_quiesces_before_stale_view_layer_access(self):
        self.extension.register()
        canvas = importlib.import_module("adaptive_atlas.operators.canvas")
        key = (11, 22, 33)
        session = canvas._CanvasHistorySession(
            key=key,
            screen_pointer=44,
            scene_name="Scene",
        )
        self.assertEqual(
            ((11, 22, 33), 44, "Scene"),
            (session.key, session.screen_pointer, session.scene_name),
        )
        self.assertTrue(
            all(
                isinstance(value, (int, str, tuple))
                for value in (
                    session.key,
                    session.screen_pointer,
                    session.scene_name,
                )
            )
        )

        modal = canvas.ADAPTIVEATLAS_OT_canvas_modal()
        modal._key = key
        modal._running = True
        canvas._ACTIVE_CANVASES[key] = modal
        canvas._CANVAS_HISTORY_SESSIONS[key] = session
        try:
            canvas._history_pre()
            self.assertTrue(canvas._HISTORY_TRANSITION_ACTIVE)
            self.assertNotIn(key, canvas._ACTIVE_CANVASES)
            self.assertIs(session, canvas._HISTORY_RESTORE_PENDING[key])

            # The retired pre-undo modal exits before consulting context or a
            # retained ViewLayer, even if such access would already be stale.
            self.assertEqual(
                {"CANCELLED"},
                modal._modal_impl(None, None),
            )
            canvas._history_post()
            self.assertFalse(canvas._HISTORY_TRANSITION_ACTIVE)
        finally:
            canvas._ACTIVE_CANVASES.pop(key, None)
            canvas._CANVAS_HISTORY_SESSIONS.pop(key, None)
            canvas._HISTORY_RESTORE_PENDING.pop(key, None)

    def test_blender_history_handlers_restore_atlas_authoritative_state(self):
        self.extension.register()
        canvas = importlib.import_module("adaptive_atlas.operators.canvas")
        allocation = importlib.import_module("adaptive_atlas.operators.allocation")
        operators = importlib.import_module("adaptive_atlas.operators")
        allocator_module = importlib.import_module("adaptive_atlas.core.allocator")

        scene = _Scene()
        owner = _Object("Owner")
        scene.objects = [owner]
        owner.adaptive_atlas.enabled = True
        owner.adaptive_atlas.requested_resolution = 128
        self.assertTrue(operators.initialize_atlas_project(scene)[0])
        self.assertTrue(allocation.run_scene_pack(scene)[0])
        self.assertTrue(allocation.set_objects_allocation_mode(scene, (owner,), "MANUAL")[0])
        self.assertTrue(allocation.set_objects_locked(scene, (owner,), True)[0])

        authoritative = (
            scene.adaptive_atlas.region_state_json,
            owner.adaptive_atlas.allocation_id,
            owner.adaptive_atlas.enabled,
            owner.adaptive_atlas.requested_resolution,
            owner.adaptive_atlas.allocation_mode,
            owner.adaptive_atlas.locked,
            owner.adaptive_atlas.assigned_region_id,
            owner.adaptive_atlas.allocation_state,
        )
        canvas._history_pre(scene)

        # Simulate the Atlas fields supplied by a Blender-global undo restore.
        reverted = allocator_module.HierarchicalAtlasAllocator(2048, 32, 256)
        scene.adaptive_atlas.region_state_json = reverted.to_json()
        owner.adaptive_atlas.enabled = False
        owner.adaptive_atlas.requested_resolution = 64
        owner.adaptive_atlas.allocation_mode = "AUTO"
        owner.adaptive_atlas.locked = False
        owner.adaptive_atlas.assigned_x = -1
        owner.adaptive_atlas.assigned_y = -1
        owner.adaptive_atlas.assigned_width = 0
        owner.adaptive_atlas.assigned_height = 0
        owner.adaptive_atlas.assigned_region_id = ""
        owner.adaptive_atlas.allocation_state = "UNALLOCATED"

        canvas._history_post(scene)
        self.assertEqual(
            authoritative,
            (
                scene.adaptive_atlas.region_state_json,
                owner.adaptive_atlas.allocation_id,
                owner.adaptive_atlas.enabled,
                owner.adaptive_atlas.requested_resolution,
                owner.adaptive_atlas.allocation_mode,
                owner.adaptive_atlas.locked,
                owner.adaptive_atlas.assigned_region_id,
                owner.adaptive_atlas.allocation_state,
            ),
        )

    def test_locked_pack_modal_preflight_is_noop_and_keeps_editor_alive(self):
        self.extension.register()
        canvas = importlib.import_module("adaptive_atlas.operators.canvas")
        allocation = importlib.import_module("adaptive_atlas.operators.allocation")
        operators = importlib.import_module("adaptive_atlas.operators")
        scene = _Scene()
        locked = _Object("Locked")
        locked.selected = True
        scene.objects = [locked]
        locked.adaptive_atlas.enabled = True
        locked.adaptive_atlas.requested_resolution = 128
        self.assertTrue(operators.initialize_atlas_project(scene)[0])
        self.assertTrue(allocation.run_scene_pack(scene)[0])
        self.assertTrue(allocation.set_objects_locked(scene, (locked,), True)[0])
        before = (
            scene.adaptive_atlas.region_state_json,
            locked.adaptive_atlas.assigned_region_id,
            locked.adaptive_atlas.locked,
        )
        layer_objects = _LayerObjects([locked])
        layer_objects.active = locked
        area = SimpleNamespace(tag_redraw=lambda: None)
        context = SimpleNamespace(
            scene=scene,
            view_layer=SimpleNamespace(objects=layer_objects),
            area=area,
        )
        messages = []
        controller = SimpleNamespace(
            apply_project_action_result=(
                lambda success, message: messages.append((success, message))
            )
        )
        modal = canvas.ADAPTIVEATLAS_OT_canvas_modal()
        modal._running = True

        self.assertFalse(
            modal._preflight_modal_mutation("PACK", controller, context)
        )
        self.assertTrue(modal._running)
        self.assertEqual(
            [(False, allocation.NO_MOVABLE_PACK_MESSAGE)],
            messages,
        )
        self.assertEqual(
            before,
            (
                scene.adaptive_atlas.region_state_json,
                locked.adaptive_atlas.assigned_region_id,
                locked.adaptive_atlas.locked,
            ),
        )

    def test_confirmation_invoke_routes_before_any_batch_mutation(self):
        self.extension.register()
        allocation = importlib.import_module("adaptive_atlas.operators.allocation")
        preferences_module = importlib.import_module("adaptive_atlas.preferences")
        objects = [_Object("A"), _Object("B")]
        for index, obj in enumerate(objects):
            data = obj.adaptive_atlas
            data.enabled = True
            data.requested_resolution = 128
            data.allocation_state = "ALLOCATED"
            data.assigned_x = index * 128
            data.assigned_y = 0
            data.assigned_width = 128
            data.assigned_height = 128
        preferences = preferences_module.ADAPTIVEATLAS_AP_preferences()
        calls = []
        context = SimpleNamespace(
            scene=SimpleNamespace(),
            selected_objects=objects,
            preferences=SimpleNamespace(
                addons={
                    preferences_module.base_package: SimpleNamespace(
                        preferences=preferences,
                    )
                }
            ),
            window_manager=SimpleNamespace(
                invoke_props_dialog=lambda operator: calls.append(operator) or {"RUNNING_MODAL"}
            ),
        )
        before = tuple(obj.adaptive_atlas.requested_resolution for obj in objects)

        resolution = allocation.ADAPTIVEATLAS_OT_set_batch_resolution()
        resolution.value = 256
        self.assertEqual({"RUNNING_MODAL"}, resolution.invoke(context, None))
        self.assertEqual(before, tuple(obj.adaptive_atlas.requested_resolution for obj in objects))

        participation = allocation.ADAPTIVEATLAS_OT_set_participation()
        participation.enabled = False
        self.assertEqual({"RUNNING_MODAL"}, participation.invoke(context, None))
        self.assertEqual(2, len(calls))

        original_resolution = allocation.set_objects_resolution
        original_participation = allocation.set_objects_participating
        try:
            allocation.set_objects_resolution = lambda *_args, **_kwargs: (True, "changed")
            allocation.set_objects_participating = lambda *_args, **_kwargs: (True, "changed")
            resolution.dont_ask_again = True
            self.assertEqual({"FINISHED"}, resolution.execute(context))
            self.assertFalse(preferences.confirm_batch_resolution_changes)
            participation.dont_ask_again = True
            self.assertEqual({"FINISHED"}, participation.execute(context))
            self.assertFalse(preferences.confirm_removing_objects)
        finally:
            allocation.set_objects_resolution = original_resolution
            allocation.set_objects_participating = original_participation

        preferences.confirm_batch_resolution_changes = True
        preferences.confirm_removing_objects = True
        self.assertTrue(preferences.confirm_batch_resolution_changes)
        self.assertTrue(preferences.confirm_removing_objects)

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
            select_from_layout=(
                lambda *_args, **_kwargs: (
                    calls.append("SELECT")
                    or SimpleNamespace(region_id=snapshot.visible_regions[0].region_id)
                )
            ),
            bridge=SimpleNamespace(
                find_region=lambda _region_id: snapshot.visible_regions[0]
            ),
            toggle_include_manual=lambda: None,
            validate_atlas=lambda: None,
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
        context = SimpleNamespace(
            area=area,
            window=window,
            view_layer=view_layer,
        )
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
        modal._preflight_modal_mutation = lambda _action, _controller, _context: True
        modal._run_mutation = lambda _context, action: calls.append(action)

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
            "PACK_ALL",
            "INCLUDE_MANUAL",
            "VALIDATE",
            "EXPAND",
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
                "PACK_ALL",
            ],
            calls,
        )
        self.assertEqual(13, area.redraws)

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
        self.assertEqual(["SELECT", "ASSIGN"], calls[-2:])

        action_count = calls.count("ASSIGN")
        modal.modal(
            context,
            SimpleNamespace(
                type="LEFTMOUSE",
                value="DOUBLE_CLICK",
                mouse_region_x=cell_center[0],
                mouse_region_y=cell_center[1],
            ),
        )
        self.assertEqual(action_count, calls.count("ASSIGN"))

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
        self.assertEqual("ASSIGN", calls[-1])
        self.assertEqual(17, area.redraws)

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

    def test_atlas_editor_and_quick_pie_lock_full_selected_object_set(self):
        self.extension.register()
        objects = [_Object("Lock A"), _Object("Lock B")]
        scene = _Scene()
        scene.objects = objects
        for obj in objects:
            obj.adaptive_atlas.enabled = True
            obj.adaptive_atlas.requested_resolution = 128

        allocation_module = importlib.import_module(
            "adaptive_atlas.operators.allocation"
        )
        canvas_module = importlib.import_module("adaptive_atlas.operators.canvas")
        self.assertTrue(allocation_module.run_scene_pack(scene)[0])
        layer_objects = _LayerObjects(objects)
        layer_objects.active = objects[0]
        context = SimpleNamespace(
            scene=scene,
            selected_objects=objects,
            view_layer=SimpleNamespace(objects=layer_objects),
        )

        # Quick Pie routes Lock Selected through the batch lock operator.
        quick_pie_lock = allocation_module.ADAPTIVEATLAS_OT_lock_selected()
        self.assertEqual({"FINISHED"}, quick_pie_lock.execute(context))
        self.assertTrue(all(obj.adaptive_atlas.locked for obj in objects))
        self.assertTrue(
            allocation_module.set_objects_locked(scene, objects, False)[0]
        )

        # Atlas Editor routes Lock through canvas_action with the same set.
        editor_lock = canvas_module.ADAPTIVEATLAS_OT_canvas_action()
        editor_lock.action = "LOCK"
        editor_lock.include_manual = False
        self.assertEqual({"FINISHED"}, editor_lock.execute(context))
        self.assertTrue(all(obj.adaptive_atlas.locked for obj in objects))
        allocator = importlib.import_module(
            "adaptive_atlas.core.allocator"
        ).HierarchicalAtlasAllocator.from_json(scene.adaptive_atlas.region_state_json)
        self.assertTrue(all(
            allocator.find_node(obj.adaptive_atlas.allocation_id).locked
            for obj in objects
        ))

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
                lambda *_args, **_kwargs: (
                    event_calls.append("SELECT")
                    or SimpleNamespace(region_id=snapshot.visible_regions[0].region_id)
                )
            ),
            bridge=SimpleNamespace(
                find_region=lambda _region_id: snapshot.visible_regions[0]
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
            modal._run_mutation = lambda _context, action: event_calls.append(action)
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
        bpy = sys.modules["bpy"]
        previous_context = getattr(bpy, "context", None)
        bpy.context = SimpleNamespace(window_manager=window_manager)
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
                    screen=owner_screen,
                    area=owner_area,
                    region=owner_region,
                    scene=scene,
                    view_layer=view_layer,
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
                    expected_event = "ASSIGN"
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
                self.assertEqual((1, 3, 4)[cycle], len(event_calls))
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
            if previous_context is None:
                delattr(bpy, "context")
            else:
                bpy.context = previous_context

    def test_blender_acceptance_0_3_4_helper_passes_automated_checks(self):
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
        pack_context = SimpleNamespace(scene=scene, selected_objects=[obj])
        pack_operator = allocation_module.ADAPTIVEATLAS_OT_pack_all()
        pack_operator.include_manual = False
        self.assertEqual({"FINISHED"}, pack_operator.execute(pack_context))
        layer_objects = _LayerObjects((obj,))
        layer_objects.active = obj
        obj.selected = True
        acceptance_preferences_module = importlib.import_module(
            "adaptive_atlas.preferences"
        )
        acceptance_preferences = (
            acceptance_preferences_module.ADAPTIVEATLAS_AP_preferences()
        )
        sys.modules["bpy"].context = SimpleNamespace(
            scene=scene,
            view_layer=SimpleNamespace(objects=layer_objects),
            preferences=SimpleNamespace(
                addons={
                    acceptance_preferences_module.base_package: SimpleNamespace(
                        preferences=acceptance_preferences
                    )
                }
            ),
        )

        class UVLayers(list):
            def __init__(self, mesh):
                super().__init__()
                self.mesh = mesh
                self.active_index = 0
                self.active_render_index = 0

            @property
            def active(self):
                return self[self.active_index] if self else None

            @property
            def active_render(self):
                return self[self.active_render_index] if self else None

            def new(self, *, name, do_init=False):
                del do_init
                layer = SimpleNamespace(
                    name=name,
                    active_render=False,
                    uv=[
                        SimpleNamespace(vector=(0.0, 0.0))
                        for _loop in self.mesh.loops
                    ],
                )
                self.append(layer)
                return layer

            def get(self, name):
                return next((layer for layer in self if layer.name == name), None)

        class FakeMesh:
            def __init__(self, name):
                self.name = name
                self.loops = []
                self.polygons = []
                self.uv_layers = UVLayers(self)

            def from_pydata(self, _vertices, _edges, faces):
                self.loops = []
                self.polygons = []
                for face in faces:
                    loop_indices = []
                    for vertex_index in face:
                        loop_indices.append(len(self.loops))
                        self.loops.append(SimpleNamespace(vertex_index=vertex_index))
                    self.polygons.append(SimpleNamespace(loop_indices=tuple(loop_indices)))

        class DataCollection(list):
            def __init__(self, factory):
                super().__init__()
                self.factory = factory

            def new(self, name, data=None):
                value = self.factory(name, data)
                self.append(value)
                return value

            def remove(self, value, **_kwargs):
                super().remove(value)

            def __contains__(self, value):
                if isinstance(value, str):
                    return any(item.name == value for item in self)
                return super().__contains__(value)

        bpy = sys.modules["bpy"]
        bpy.data = SimpleNamespace(
            meshes=DataCollection(lambda name, _data=None: FakeMesh(name)),
            objects=DataCollection(
                lambda name, data=None: self._acceptance_object(name, data)
            ),
        )

        helper_path = (
            Path(__file__).parents[1]
            / "scripts"
            / "blender_acceptance_0_3_4.py"
        )
        spec = importlib.util.spec_from_file_location(
            "adaptive_atlas_acceptance_0_3_4",
            helper_path,
        )
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)

        helper.main()
        self.assertEqual(0, helper.FAILED)
        self.assertGreater(helper.PASSED, 0)

    @staticmethod
    def _acceptance_object(name, data):
        obj = _Object(name)
        obj.data = data
        return obj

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
        self.assertEqual(256, object_b.adaptive_atlas.requested_resolution)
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

    def test_enabling_participation_chooses_active_source_uv_deterministically(self):
        self.extension.register()
        obj = _Object("Source Owner")

        class Layers(list):
            active = None
            active_render = None

        first = SimpleNamespace(name="First", active_render=True)
        active = SimpleNamespace(name="Active", active_render=False)
        layers = Layers((first, active))
        layers.active = active
        layers.active_render = first
        obj.data = SimpleNamespace(uv_layers=layers)

        obj.adaptive_atlas.enabled = True

        self.assertEqual("Active", obj.adaptive_atlas.source_uv_layer)
        self.assertIs(active, layers.active)
        self.assertIs(first, layers.active_render)

    def test_requested_resolution_options_follow_project_limits(self):
        self.assertEqual(
            (64, 128, 256, 512),
            available_requested_resolutions(512, 64),
        )
        self.assertEqual(
            (32, 64, 128, 256, 512, 1024, 2048),
            available_requested_resolutions(2048, 32),
        )

    def test_requested_resolution_menu_is_numeric_only(self):
        self.extension.register()
        ui = importlib.import_module("adaptive_atlas.ui")
        labels = []

        class Layout:
            operator_context = ""

            def operator(self, _identifier, *, text, **_kwargs):
                labels.append(text)
                return SimpleNamespace(value=None)

        menu = ui.ADAPTIVEATLAS_MT_object_resolution()
        menu.layout = Layout()
        scene = _Scene()
        menu.draw(SimpleNamespace(scene=scene))
        self.assertTrue(labels)
        self.assertTrue(all(label.isdigit() for label in labels))
        self.assertNotIn("Auto", labels)

    def test_retrofit_properties_are_independent_and_persistent_structures(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Region Owner")

        self.assertEqual(2048, scene.adaptive_atlas.atlas_size)
        self.assertEqual(256, scene.adaptive_atlas.default_cell_size)
        self.assertEqual(32, scene.adaptive_atlas.minimum_region_size)
        self.assertEqual(5, scene.adaptive_atlas.project_data_schema_version)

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

    def test_schema_1_migration_preserves_layout_and_prior_pack_mobility(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Legacy Owner")
        scene.objects = [obj]
        obj.selected = True
        obj.adaptive_atlas.enabled = True
        obj.adaptive_atlas.requested_resolution = 256
        context = SimpleNamespace(
            scene=scene,
            object=obj,
            selected_objects=[obj],
        )
        operators = importlib.import_module("adaptive_atlas.operators")
        allocation = importlib.import_module("adaptive_atlas.operators.allocation")
        properties = importlib.import_module("adaptive_atlas.properties")
        self.assertEqual({"FINISHED"}, operators.ADAPTIVEATLAS_OT_initialize().execute(context))
        pack_all = allocation.ADAPTIVEATLAS_OT_pack_all()
        pack_all.include_manual = False
        self.assertEqual({"FINISHED"}, pack_all.execute(context))
        before = (
            scene.adaptive_atlas.region_state_json,
            obj.adaptive_atlas.assigned_region_id,
            obj.adaptive_atlas.assigned_x,
            obj.adaptive_atlas.assigned_y,
            obj.adaptive_atlas.assigned_width,
            obj.adaptive_atlas.locked,
        )

        scene.adaptive_atlas.project_data_schema_version = 1
        obj.adaptive_atlas.allocation_mode = "MANUAL"
        success, _message = properties.migrate_project_schema(scene)

        self.assertTrue(success)
        self.assertEqual(5, scene.adaptive_atlas.project_data_schema_version)
        self.assertEqual("AUTO", obj.adaptive_atlas.allocation_mode)
        self.assertEqual(
            before,
            (
                scene.adaptive_atlas.region_state_json,
                obj.adaptive_atlas.assigned_region_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
                obj.adaptive_atlas.locked,
            ),
        )

    def test_schema_2_legacy_auto_resolution_migrates_without_moving(self):
        self.extension.register()
        scene = _Scene()
        allocated = _Object("Allocated Legacy Auto")
        unallocated = _Object("Unallocated Legacy Auto")
        scene.objects = [allocated, unallocated]
        for obj in scene.objects:
            obj.adaptive_atlas.enabled = True
            obj.adaptive_atlas.requested_resolution = 256
        context = SimpleNamespace(
            scene=scene,
            object=allocated,
            selected_objects=[allocated],
        )
        operators = importlib.import_module("adaptive_atlas.operators")
        allocation = importlib.import_module("adaptive_atlas.operators.allocation")
        properties = importlib.import_module("adaptive_atlas.properties")
        self.assertEqual({"FINISHED"}, operators.ADAPTIVEATLAS_OT_initialize().execute(context))
        pack = allocation.ADAPTIVEATLAS_OT_pack_allocations()
        pack.include_manual = False
        self.assertEqual({"FINISHED"}, pack.execute(context))
        allocated.adaptive_atlas.allocation_mode = "MANUAL"
        allocated.adaptive_atlas.requested_resolution = 0
        unallocated.adaptive_atlas.requested_resolution = 0
        scene.adaptive_atlas.project_data_schema_version = 2
        before = (
            scene.adaptive_atlas.region_state_json,
            allocated.adaptive_atlas.assigned_region_id,
            allocated.adaptive_atlas.assigned_x,
            allocated.adaptive_atlas.assigned_y,
            allocated.adaptive_atlas.locked,
        )

        success, message = properties.migrate_project_schema(scene)

        self.assertTrue(success, message)
        self.assertEqual(5, scene.adaptive_atlas.project_data_schema_version)
        self.assertEqual(allocated.adaptive_atlas.assigned_width, allocated.adaptive_atlas.requested_resolution)
        self.assertEqual(scene.adaptive_atlas.default_cell_size, unallocated.adaptive_atlas.requested_resolution)
        self.assertEqual("MANUAL", allocated.adaptive_atlas.allocation_mode)
        self.assertEqual(
            before,
            (
                scene.adaptive_atlas.region_state_json,
                allocated.adaptive_atlas.assigned_region_id,
                allocated.adaptive_atlas.assigned_x,
                allocated.adaptive_atlas.assigned_y,
                allocated.adaptive_atlas.locked,
            ),
        )

    def test_schema_3_migration_designates_active_uv_without_changing_uv_data(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Schema 3 Owner")

        class Layers(list):
            active = None
            active_render = None

        edit_uv = SimpleNamespace(
            name="EditUV",
            active_render=False,
            uv=[SimpleNamespace(vector=(0.0, 0.0))],
        )
        render_uv = SimpleNamespace(
            name="RenderUV",
            active_render=True,
            uv=[SimpleNamespace(vector=(0.25, 0.75))],
        )
        layers = Layers((edit_uv, render_uv))
        layers.active = edit_uv
        layers.active_render = render_uv
        obj.data = SimpleNamespace(uv_layers=layers)
        scene.objects = [obj]
        obj.adaptive_atlas.enabled = True
        obj.adaptive_atlas.source_uv_layer = ""
        scene.adaptive_atlas.project_data_schema_version = 3
        before_uvs = tuple(
            tuple(tuple(item.vector) for item in layer.uv) for layer in layers
        )
        properties = importlib.import_module("adaptive_atlas.properties")

        success, message = properties.migrate_project_schema(scene)

        self.assertTrue(success, message)
        self.assertEqual(5, scene.adaptive_atlas.project_data_schema_version)
        self.assertEqual("EditUV", obj.adaptive_atlas.source_uv_layer)
        self.assertEqual(
            before_uvs,
            tuple(tuple(tuple(item.vector) for item in layer.uv) for layer in layers),
        )
        self.assertIs(edit_uv, layers.active)
        self.assertIs(render_uv, layers.active_render)

    def test_schema_4_output_upgrade_preserves_all_existing_project_state(self):
        self.extension.register()
        scene = _Scene()
        scene.objects = []
        operators = importlib.import_module("adaptive_atlas.operators")
        properties = importlib.import_module("adaptive_atlas.properties")
        success, message = operators.initialize_atlas_project(scene)
        self.assertTrue(success, message)
        project = scene.adaptive_atlas
        project.output_base_color = False
        project.output_roughness = True
        project.output_metallic = True
        project.output_normal = False
        project.output_ao = True
        project.output_emission = False
        project.output_alpha = True
        project.packed_orm = True
        project.project_data_schema_version = 4
        before = (
            project.region_state_json,
            project.atlas_size,
            project.default_cell_size,
            project.minimum_region_size,
            tuple(
                getattr(project, field)
                for field in properties.OUTPUT_CONFIGURATION_FIELDS
            ),
        )

        migrated, migration_message = properties.migrate_project_schema(scene)

        self.assertTrue(migrated, migration_message)
        self.assertEqual(5, project.project_data_schema_version)
        self.assertEqual(
            before,
            (
                project.region_state_json,
                project.atlas_size,
                project.default_cell_size,
                project.minimum_region_size,
                tuple(
                    getattr(project, field)
                    for field in properties.OUTPUT_CONFIGURATION_FIELDS
                ),
            ),
        )

    def test_failed_schema_migration_leaves_original_project_data_intact(self):
        self.extension.register()
        scene = _Scene()
        obj = _Object("Invalid Legacy Owner")
        scene.objects = [obj]
        obj.adaptive_atlas.allocation_mode = "BROKEN"
        scene.adaptive_atlas.project_data_schema_version = 1
        before_json = scene.adaptive_atlas.region_state_json
        properties = importlib.import_module("adaptive_atlas.properties")

        success, _message = properties.migrate_project_schema(scene)

        self.assertFalse(success)
        self.assertEqual(1, scene.adaptive_atlas.project_data_schema_version)
        self.assertEqual("BROKEN", obj.adaptive_atlas.allocation_mode)
        self.assertEqual(before_json, scene.adaptive_atlas.region_state_json)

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
        self.assertEqual("AUTO", data.allocation_mode)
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

    def test_retired_inspector_operators_leave_backend_controller_available(self):
        self.extension.register()
        scene = _Scene()
        scene.objects = []
        inspector_module = importlib.import_module(
            "adaptive_atlas.operators.inspector"
        )
        editor_module = importlib.import_module("adaptive_atlas.editor")
        operator_module = importlib.import_module("adaptive_atlas.operators")
        self.assertEqual((), inspector_module.INSPECTOR_OPERATOR_CLASSES)
        self.assertFalse(
            hasattr(inspector_module, "ADAPTIVEATLAS_OT_inspector_region_action")
        )
        success, _message = operator_module.initialize_atlas_project(scene)
        self.assertTrue(success)
        controller = editor_module.RegionInspectorController(scene)
        selected_256 = controller.snapshot().selected_region.region_id

        self.assertTrue(controller.perform_region_action("SPLIT").success)
        self.assertEqual(
            "SPLIT",
            controller.snapshot().selected_region.structural_state.value,
        )

        self.assertTrue(controller.enter_selected().success)
        self.assertEqual(selected_256, controller.state.view_region_id)
        self.assertEqual(4, len(controller.snapshot().visible_regions))

        self.assertTrue(controller.back().success)
        self.assertEqual("", controller.state.view_region_id)

        self.assertTrue(controller.perform_region_action("MERGE").success)
        self.assertEqual(
            "FREE",
            controller.snapshot().selected_region.structural_state.value,
        )


if __name__ == "__main__":
    unittest.main()
