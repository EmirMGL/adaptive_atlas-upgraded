"""3D View sidebar UI for the Adaptive Atlas extension."""

import bpy

from ..core.constants import (
    ATLAS_SIZE_OPTIONS,
    available_default_cell_sizes,
    available_minimum_cell_sizes,
    available_requested_resolutions,
)
from ..core.materials import cached_analyze_object_materials
from ..core.images import (
    CHANNEL_DEFINITIONS,
    build_atlas_image_plan,
    current_destination_unsaved_issue,
    current_generated_destination_issue,
)
from ..core.uv import cached_analyze_source_uv
from ..editor import clear_editor_states, get_editor_state
from ..operators.canvas import canvas_is_open


QUICK_PIE_MENU_ID = "ADAPTIVEATLAS_MT_quick_pie"
_ADDON_KEYMAPS = []


def _draw_setting_operator(layout, *, label: str, setting: str, value: int) -> None:
    operator = layout.operator(
        "adaptive_atlas.set_project_value",
        text=label,
    )
    operator.setting = setting
    operator.value = value


def _uniform_pair_state(values, enabled_value=True):
    """Return secondary text and depressed sides without changing object data."""
    values = set(values)
    if len(values) != 1:
        return "Mixed", False, False
    current = next(iter(values))
    active = current == enabled_value
    return ("ON" if active else "OFF"), active, not active


def _selected_mesh_summary(selected_meshes) -> str:
    meshes = tuple(selected_meshes)
    if len(meshes) == 1:
        return f"Selected Mesh: {meshes[0].name}"
    return f"Selected Meshes: {len(meshes)}"


def _format_uv_number(value) -> str:
    return "--" if value is None else f"{value:.6g}"


def _draw_output_configuration(layout, project) -> None:
    """Draw saved output intent as immediately legible toggle buttons."""
    box = layout.box()
    box.label(text="OUTPUT MAPS", icon="IMAGE_DATA")
    box.prop(project, "output_overwrite_policy")
    try:
        output_plan = build_atlas_image_plan(project)
        destinations = {
            destination.output_id: destination
            for destination in output_plan.destinations
        }
        output_plan_error = ""
    except Exception as error:
        output_plan = None
        destinations = {}
        output_plan_error = str(error)
    column = box.column(align=True)
    for index, definition in enumerate(CHANNEL_DEFINITIONS):
        active = bool(getattr(project, definition.property_name))
        row = column.row(align=True)
        channel_and_actions = row.split(factor=0.85, align=True)
        channel = channel_and_actions.row(align=True)
        operator = channel.operator(
            "adaptive_atlas.set_output_enabled",
            text=definition.label,
            icon="CHECKBOX_HLT" if active else "CHECKBOX_DEHLT",
            depress=active,
        )
        operator.output_id = definition.channel
        operator.enabled = not active
        actions = channel_and_actions.split(factor=1.0 / 3.0, align=True)
        spacer = actions.row(align=True)
        spacer.label(text="")
        save_button = actions.row(align=True)
        save = save_button.operator(
            "adaptive_atlas.save_generated_map",
            text="",
            icon="FILE_TICK",
        )
        save.output_id = definition.channel
        settings = column.row(align=True)
        settings.enabled = active
        settings.prop(
            project,
            definition.file_format_property,
            text="Format",
        )
        settings.prop(
            project,
            definition.filename_property,
            text="Filename",
        )
        destination = destinations.get(definition.channel)
        if active and destination is not None and output_plan is not None:
            image = bpy.data.images.get(destination.image_name)
            current_issue = current_generated_destination_issue(
                image,
                output_plan,
                destination,
            )
            if current_issue is None:
                try:
                    filepath = bpy.path.abspath(destination.save_path)
                except Exception:
                    filepath = ""
                unsaved_issue = current_destination_unsaved_issue(
                    image,
                    output_plan,
                    destination,
                    filepath=filepath,
                )
                settings.label(
                    text="Unsaved" if unsaved_issue else "Saved",
                    icon="ERROR" if unsaved_issue else "CHECKMARK",
                )
            else:
                settings.label(text="Not Generated", icon="IMAGE_DATA")
        if index + 1 < len(CHANNEL_DEFINITIONS):
            column.separator(factor=0.12)

    box.separator()
    box.label(text="PACKED MAPS", icon="NODETREE")
    orm_active = bool(getattr(project, "packed_orm", False))
    orm_row = box.row(align=True)
    orm_control = orm_row.operator(
        "adaptive_atlas.set_output_enabled",
        text="ORM (AO / Roughness / Metallic)",
        icon="CHECKBOX_HLT" if orm_active else "CHECKBOX_DEHLT",
        depress=orm_active,
    )
    orm_control.output_id = "ORM"
    orm_control.enabled = not orm_active
    orm_save = orm_row.operator(
        "adaptive_atlas.save_generated_map",
        text="",
        icon="FILE_TICK",
    )
    orm_save.output_id = "ORM"
    orm_destination = destinations.get("ORM")
    if orm_active and orm_destination is not None and output_plan is not None:
        orm_image = bpy.data.images.get(orm_destination.image_name)
        orm_issue = current_generated_destination_issue(
            orm_image, output_plan, orm_destination,
        )
        if orm_issue is None:
            try:
                orm_path = bpy.path.abspath(orm_destination.save_path)
            except Exception:
                orm_path = ""
            orm_unsaved = current_destination_unsaved_issue(
                orm_image,
                output_plan,
                orm_destination,
                filepath=orm_path,
            )
            box.label(
                text="ORM: Unsaved" if orm_unsaved else "ORM: Saved",
                icon="ERROR" if orm_unsaved else "CHECKMARK",
            )
        else:
            box.label(text="ORM: Not Generated", icon="IMAGE_DATA")

    if output_plan_error:
        error_row = box.row()
        error_row.alert = True
        error_row.label(text=output_plan_error, icon="ERROR")

    generate_row = box.row()
    generate_row.enabled = bool(
        project.initialized
        and project.region_state_json
        and (
            any(
                bool(getattr(project, definition.property_name, False))
                for definition in CHANNEL_DEFINITIONS
            )
            or getattr(project, "packed_orm", False)
        )
    )
    generate_row.operator(
        "adaptive_atlas.generate_atlas_textures",
        text="Generate Atlas Textures",
        icon="FILE_IMAGE",
    )
    material_row = box.row()
    material_row.enabled = bool(
        project.initialized
        and project.region_state_json
    )
    material_row.operator(
        "adaptive_atlas.create_final_material",
        text="Create Final Atlas Material",
        icon="MATERIAL",
    )
    output_row = box.row()
    output_row.enabled = bool(
        project.initialized
        and project.region_state_json
    )
    output_row.operator(
        "adaptive_atlas.create_output_objects",
        text="Create Output Objects",
        icon="DUPLICATE",
    )
    save_row = box.row()
    save_row.enabled = bool(
        project.initialized
        and project.region_state_json
    )
    save_row.operator(
        "adaptive_atlas.save_generated_maps",
        text="Save Generated Maps",
        icon="FILE_TICK",
    )
    validate_row = box.row()
    validate_row.operator(
        "adaptive_atlas.complete_preflight",
        text="Run Complete Preflight",
        icon="CHECKMARK",
    )


def _draw_source_uv_analysis(layout, obj) -> None:
    """Draw live read-only analysis for the active participating mesh."""
    allocation = obj.adaptive_atlas
    analysis = cached_analyze_source_uv(obj)
    box = layout.box()
    box.label(text="Source UV Analysis")
    box.prop_search(
        allocation,
        "source_uv_layer",
        obj.data,
        "uv_layers",
        text="Source UV",
    )

    box.label(text=f"Available Layers: {len(analysis.available_layers)}")
    for layer_name in analysis.available_layers:
        markers = []
        if layer_name == analysis.source_layer:
            markers.append("Source")
        if layer_name == analysis.active_layer:
            markers.append("Active")
        if layer_name == analysis.render_layer:
            markers.append("Render")
        suffix = f" ({', '.join(markers)})" if markers else ""
        box.label(text=f"{layer_name}{suffix}")

    box.label(text=f"Active UV: {analysis.active_layer or '--'}")
    if analysis.bounds is not None:
        box.label(
            text=(
                "Bounds: "
                f"({_format_uv_number(analysis.bounds.min_u)}, "
                f"{_format_uv_number(analysis.bounds.min_v)}) to "
                f"({_format_uv_number(analysis.bounds.max_u)}, "
                f"{_format_uv_number(analysis.bounds.max_v)})"
            )
        )
        box.label(
            text=(
                f"Size: {_format_uv_number(analysis.width)} x "
                f"{_format_uv_number(analysis.height)}"
            )
        )
        box.label(text=f"Aspect: {_format_uv_number(analysis.aspect_ratio)}")
    else:
        box.label(text="Bounds: --")
    box.label(
        text=(
            f"Outside 0-1: {analysis.outside_01_count}  |  "
            f"Islands: {analysis.island_count if analysis.island_count is not None else '--'}"
        )
    )
    box.label(
        text=(
            f"Degenerate UV Polygons: {analysis.degenerate_polygon_count}"
        )
    )
    if not analysis.issues:
        box.label(text="Source UV is usable for analysis", icon="CHECKMARK")
    else:
        for issue in analysis.issues:
            icon = "ERROR" if issue.severity == "ERROR" else "INFO"
            box.label(text=issue.message, icon=icon)


def _draw_material_analysis(layout, obj) -> None:
    """Draw live, read-only Image Texture discovery for the active object."""
    analysis = cached_analyze_object_materials(obj)
    box = layout.box()
    box.label(text="Material Analysis", icon="MATERIAL")

    current_slot = None
    for record in analysis.channels:
        if record.material_slot != current_slot:
            current_slot = record.material_slot
            box.label(
                text=(
                    f"Slot {current_slot + 1}: "
                    f"{record.material_name or '<No Material>'}"
                )
            )
        if record.supported:
            box.label(
                text=(
                    f"{record.channel_label}: {record.image_name}  |  "
                    f"UV {record.source_uv_layer}  |  "
                    f"{record.color_space or record.data_interpretation}"
                ),
                icon="CHECKMARK",
            )
        else:
            detail = record.issues[0].message if record.issues else "Unsupported source"
            box.label(text=f"{record.channel_label}: {detail}", icon="ERROR")


class ADAPTIVEATLAS_MT_atlas_size(bpy.types.Menu):
    bl_idname = "ADAPTIVEATLAS_MT_atlas_size"
    bl_label = "Atlas Size"

    def draw(self, _context):
        for size in ATLAS_SIZE_OPTIONS:
            _draw_setting_operator(
                self.layout,
                label=str(size),
                setting="ATLAS_SIZE",
                value=size,
            )


class ADAPTIVEATLAS_MT_minimum_region_size(bpy.types.Menu):
    bl_idname = "ADAPTIVEATLAS_MT_minimum_region_size"
    bl_label = "Minimum Cell Size"

    def draw(self, context):
        project = context.scene.adaptive_atlas
        for size in available_minimum_cell_sizes(project.default_cell_size):
            _draw_setting_operator(
                self.layout,
                label=str(size),
                setting="MINIMUM_CELL_SIZE",
                value=size,
            )


class ADAPTIVEATLAS_MT_default_cell_size(bpy.types.Menu):
    bl_idname = "ADAPTIVEATLAS_MT_default_cell_size"
    bl_label = "Default Cell Size"

    def draw(self, context):
        project = context.scene.adaptive_atlas
        for size in available_default_cell_sizes(
            project.atlas_size,
            project.minimum_region_size,
        ):
            _draw_setting_operator(
                self.layout,
                label=str(size),
                setting="DEFAULT_CELL_SIZE",
                value=size,
            )


class ADAPTIVEATLAS_MT_object_resolution(bpy.types.Menu):
    bl_idname = "ADAPTIVEATLAS_MT_object_resolution"
    bl_label = "Requested Resolution"

    def draw(self, context):
        self.layout.operator_context = "INVOKE_DEFAULT"
        project = context.scene.adaptive_atlas
        for size in available_requested_resolutions(
            project.atlas_size,
            project.minimum_region_size,
        ):
            operator = self.layout.operator(
                "adaptive_atlas.set_batch_resolution",
                text=str(size),
            )
            operator.value = size


def _draw_canvas_action(layout, action: str, text: str, icon: str):
    operator = layout.operator(
        "adaptive_atlas.canvas_action",
        text=text,
        icon=icon,
    )
    operator.action = action
    return operator


def _draw_sub_pie(layout, menu_id: str, text: str, icon: str) -> None:
    operator = layout.operator(
        "wm.call_menu_pie",
        text=text,
        icon=icon,
    )
    operator.name = menu_id


class ADAPTIVEATLAS_MT_edit_pie(bpy.types.Menu):
    bl_idname = "ADAPTIVEATLAS_MT_edit_pie"
    bl_label = "Atlas Editing"

    def draw(self, _context):
        pie = self.layout.menu_pie()
        _draw_canvas_action(pie, "ASSIGN", "Assign / Move Active", "UV")
        _draw_canvas_action(pie, "SPLIT", "Split Region", "ADD")
        _draw_canvas_action(pie, "MERGE", "Merge Region", "REMOVE")
        _draw_canvas_action(pie, "FREE", "Free Selected", "X")
        pie.operator(
            "adaptive_atlas.lock_selected",
            text="Lock Selected",
            icon="LOCKED",
        )
        pie.operator(
            "adaptive_atlas.unlock_selected",
            text="Unlock Selected",
            icon="UNLOCKED",
        )


class ADAPTIVEATLAS_MT_layout_pie(bpy.types.Menu):
    bl_idname = "ADAPTIVEATLAS_MT_layout_pie"
    bl_label = "Atlas Layout"

    def draw(self, context):
        pie = self.layout.menu_pie()
        include_manual = bool(get_editor_state(context.scene).include_manual)
        pack = _draw_canvas_action(
            pie,
            "PACK",
            "Pack Selected",
            "FILE_REFRESH",
        )
        pack.include_manual = include_manual
        pack_all = _draw_canvas_action(
            pie,
            "PACK_ALL",
            "Pack All",
            "FILE_REFRESH",
        )
        pack_all.include_manual = include_manual
        pie.operator(
            "adaptive_atlas.validate",
            text="Validate Atlas",
            icon="CHECKMARK",
        )


class ADAPTIVEATLAS_MT_production_pie(bpy.types.Menu):
    bl_idname = "ADAPTIVEATLAS_MT_production_pie"
    bl_label = "Production Workflow"

    def draw(self, _context):
        pie = self.layout.menu_pie()
        pie.operator(
            "adaptive_atlas.lock_all_existing",
            text="Lock All Existing",
            icon="LOCKED",
        )
        pie.operator(
            "adaptive_atlas.pack_new_only",
            text="Pack New Only",
            icon="ADD",
        )
        pie.operator(
            "adaptive_atlas.repack_unlocked",
            text="Repack Unlocked",
            icon="FILE_REFRESH",
        )


class ADAPTIVEATLAS_MT_quick_pie(bpy.types.Menu):
    bl_idname = QUICK_PIE_MENU_ID
    bl_label = "Adaptive Atlas Quick Pie"

    def draw(self, _context):
        pie = self.layout.menu_pie()
        _draw_sub_pie(
            pie,
            ADAPTIVEATLAS_MT_edit_pie.bl_idname,
            "Atlas Editing",
            "UV",
        )
        _draw_sub_pie(
            pie,
            ADAPTIVEATLAS_MT_layout_pie.bl_idname,
            "Atlas Layout",
            "FILE_REFRESH",
        )
        _draw_sub_pie(
            pie,
            ADAPTIVEATLAS_MT_production_pie.bl_idname,
            "Production Workflow",
            "LOCKED",
        )
        pie.operator(
            "adaptive_atlas.open_canvas",
            text="Open Atlas Editor",
            icon="VIEW3D",
        )
        undo = pie.operator(
            "adaptive_atlas.atlas_history",
            text="Atlas Undo [Alt+E]",
            icon="LOOP_BACK",
        )
        undo.action = "UNDO"
        redo = pie.operator(
            "adaptive_atlas.atlas_history",
            text="Atlas Redo [Alt+R]",
            icon="LOOP_FORWARDS",
        )
        redo.action = "REDO"


class ADAPTIVEATLAS_OT_quick_pie(bpy.types.Operator):
    bl_idname = "adaptive_atlas.quick_pie"
    bl_label = "Adaptive Atlas Quick Pie"
    bl_description = "Open the Adaptive Atlas editing and production pie menu"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return (
            context.area is not None
            and context.area.type == "VIEW_3D"
            and hasattr(context.scene, "adaptive_atlas")
        )

    def invoke(self, _context, _event):
        return bpy.ops.wm.call_menu_pie(
            "INVOKE_DEFAULT",
            name=QUICK_PIE_MENU_ID,
        )


class ADAPTIVEATLAS_PT_main(bpy.types.Panel):
    bl_idname = "ADAPTIVEATLAS_PT_main"
    bl_label = "Adaptive Atlas"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Adaptive Atlas"

    def draw(self, context):
        layout = self.layout
        project = context.scene.adaptive_atlas

        column = layout.column(align=True)

        column.prop(project, "atlas_name")

        row = column.row(align=True)
        row.label(text="Atlas Size:")
        row.menu(
            ADAPTIVEATLAS_MT_atlas_size.bl_idname,
            text=str(project.atlas_size),
        )

        row = column.row(align=True)
        row.label(text="Default Cell Size:")
        row.menu(
            ADAPTIVEATLAS_MT_default_cell_size.bl_idname,
            text=str(project.default_cell_size),
        )

        row = column.row(align=True)
        row.label(text="Minimum Cell Size:")
        row.menu(
            ADAPTIVEATLAS_MT_minimum_region_size.bl_idname,
            text=str(project.minimum_region_size),
        )

        column.prop(project, "output_directory")

        layout.separator()
        layout.operator(
            ADAPTIVEATLAS_OT_IDNAME,
            text="Initialize Atlas",
            icon="CHECKMARK",
        )

        layout.separator()
        canvas_row = layout.row()
        canvas_row.enabled = bool(project.region_state_json)
        canvas_row.operator(
            "adaptive_atlas.open_canvas",
            text="Open Atlas Editor",
            icon="VIEW3D",
            depress=canvas_is_open(context.window, context.area),
        )

        uv_row = layout.row()
        uv_row.enabled = bool(project.region_state_json) and any(
            getattr(item, "type", None) == "MESH"
            and hasattr(item, "adaptive_atlas")
            and item.adaptive_atlas.enabled
            for item in context.scene.objects
        )
        uv_row.operator(
            "adaptive_atlas.generate_uvs",
            text="Generate AdaptiveAtlasUV",
        )

        layout.separator()
        _draw_output_configuration(layout, project)

        selected_meshes = tuple(
            obj
            for obj in getattr(context, "selected_objects", ())
            if obj.type == "MESH"
        )
        obj = context.object
        if not selected_meshes and obj is not None and obj.type == "MESH":
            selected_meshes = (obj,)
        if not selected_meshes:
            layout.separator()
            layout.label(text="Select one or more mesh objects", icon="INFO")
            return

        participating = tuple(
            item for item in selected_meshes if item.adaptive_atlas.enabled
        )
        allocation = obj.adaptive_atlas if obj is not None and obj.type == "MESH" else selected_meshes[0].adaptive_atlas
        box = layout.box()
        box.label(text=_selected_mesh_summary(selected_meshes), icon="MESH_DATA")

        enabled_values = {item.adaptive_atlas.enabled for item in selected_meshes}
        enabled_text, enable_depressed, disable_depressed = _uniform_pair_state(
            enabled_values,
            True,
        )
        row = box.row(align=True)
        row.label(text=f"Use in Atlas: {enabled_text}")
        row.operator_context = "INVOKE_DEFAULT"
        enable = row.operator(
            "adaptive_atlas.set_participation",
            text="Enable",
            depress=enable_depressed,
        )
        enable.enabled = True
        disable = row.operator(
            "adaptive_atlas.set_participation",
            text="Disable",
            depress=disable_depressed,
        )
        disable.enabled = False

        resolution_values = {item.adaptive_atlas.requested_resolution for item in participating}
        if not resolution_values:
            resolution_text = "No participating objects"
        elif len(resolution_values) > 1:
            resolution_text = "Mixed"
        else:
            resolution = next(iter(resolution_values))
            resolution_text = str(resolution)
        row = box.row(align=True)
        row.label(text="Resolution:")
        resolution_menu = row.row(align=True)
        resolution_menu.enabled = bool(participating)
        resolution_menu.menu(
            ADAPTIVEATLAS_MT_object_resolution.bl_idname,
            text=resolution_text,
        )

        mode_values = {
            ("AUTO" if item.adaptive_atlas.allocation_mode == "AUTOMATIC" else item.adaptive_atlas.allocation_mode)
            for item in participating
        }
        if mode_values:
            mode_state, auto_depressed, manual_depressed = _uniform_pair_state(
                mode_values,
                "AUTO",
            )
            mode_text = "Mixed" if mode_state == "Mixed" else next(iter(mode_values))
        else:
            mode_text, auto_depressed, manual_depressed = (
                "No participating objects",
                False,
                False,
            )
        row = box.row(align=True)
        row.label(text=f"Allocation Mode: {mode_text}")
        mode_controls = row.row(align=True)
        mode_controls.enabled = bool(participating)
        automatic = mode_controls.operator(
            "adaptive_atlas.set_allocation_mode",
            text="AUTO",
            depress=auto_depressed,
        )
        automatic.mode = "AUTO"
        manual = mode_controls.operator(
            "adaptive_atlas.set_allocation_mode",
            text="MANUAL",
            depress=manual_depressed,
        )
        manual.mode = "MANUAL"

        allocated = tuple(item for item in participating if item.adaptive_atlas.allocation_state == "ALLOCATED")
        lock_values = {item.adaptive_atlas.locked for item in allocated}
        if lock_values:
            lock_state, lock_depressed, unlock_depressed = _uniform_pair_state(
                lock_values,
                True,
            )
            lock_text = (
                "Mixed"
                if lock_state == "Mixed"
                else ("Locked" if lock_depressed else "Unlocked")
            )
        else:
            lock_text, lock_depressed, unlock_depressed = (
                "No allocations",
                False,
                False,
            )
        row = box.row(align=True)
        row.label(text=f"Lock: {lock_text}")
        lock_controls = row.row(align=True)
        lock_controls.enabled = bool(allocated)
        lock_controls.operator(
            "adaptive_atlas.lock_selected",
            text="Lock",
            depress=lock_depressed,
        )
        lock_controls.operator(
            "adaptive_atlas.unlock_selected",
            text="Unlock",
            depress=unlock_depressed,
        )
        free_controls = box.row(align=True)
        free_controls.enabled = bool(allocated)
        free_controls.operator("adaptive_atlas.free_selected", text="Free Selected")

        if obj is not None and obj.type == "MESH" and allocation.allocation_state == "ALLOCATED":
            box.label(
                text=(
                    f"Assigned: ({allocation.assigned_x}, "
                    f"{allocation.assigned_y})  "
                    f"{allocation.assigned_width} x "
                    f"{allocation.assigned_height} px"
                )
            )
            if allocation.assigned_region_id:
                box.label(text=f"Region: {allocation.assigned_region_id}")
        else:
            box.label(text="Assigned: none")

        if (
            obj is not None
            and obj.type == "MESH"
            and obj.adaptive_atlas.enabled
        ):
            layout.separator()
            _draw_source_uv_analysis(layout, obj)
            layout.separator()
            _draw_material_analysis(layout, obj)

        layout.separator()
        layout.label(text="Spatial actions are in Atlas Editor", icon="INFO")


ADAPTIVEATLAS_OT_IDNAME = "adaptive_atlas.initialize"


_CLASSES = (
    ADAPTIVEATLAS_MT_atlas_size,
    ADAPTIVEATLAS_MT_default_cell_size,
    ADAPTIVEATLAS_MT_minimum_region_size,
    ADAPTIVEATLAS_MT_object_resolution,
    ADAPTIVEATLAS_MT_edit_pie,
    ADAPTIVEATLAS_MT_layout_pie,
    ADAPTIVEATLAS_MT_production_pie,
    ADAPTIVEATLAS_MT_quick_pie,
    ADAPTIVEATLAS_OT_quick_pie,
    ADAPTIVEATLAS_PT_main,
)


def _addon_keyconfig():
    window_manager = getattr(getattr(bpy, "context", None), "window_manager", None)
    keyconfigs = getattr(window_manager, "keyconfigs", None)
    return getattr(keyconfigs, "addon", None)


def _is_adaptive_atlas_shortcut(item) -> bool:
    try:
        if item.idname == "adaptive_atlas.quick_pie":
            return True
        if (
            item.idname == "wm.call_menu_pie"
            and getattr(item.properties, "name", "") == QUICK_PIE_MENU_ID
        ):
            return True
        return (
            item.idname == "adaptive_atlas.atlas_history"
            and getattr(item.properties, "action", "") in {"UNDO", "REDO"}
            and item.type in {"E", "R"}
            and item.alt
        )
    except (AttributeError, ReferenceError, RuntimeError):
        return False


def _remove_stale_addon_shortcuts(addon) -> None:
    for keymap_name in ("Object Mode", "3D View"):
        try:
            keymap = addon.keymaps.get(keymap_name)
        except (AttributeError, ReferenceError, RuntimeError):
            continue
        if keymap is None:
            continue
        for item in tuple(keymap.keymap_items):
            if not _is_adaptive_atlas_shortcut(item):
                continue
            try:
                keymap.keymap_items.remove(item)
            except (AttributeError, ReferenceError, RuntimeError, ValueError):
                pass


def register_keymaps() -> None:
    unregister_keymaps()
    addon = _addon_keyconfig()
    if addon is None:
        return
    try:
        keymap = addon.keymaps.new(
            name="Object Mode",
            space_type="EMPTY",
            region_type="WINDOW",
        )
        quick_pie = keymap.keymap_items.new(
            "adaptive_atlas.quick_pie",
            type="D",
            value="PRESS",
            alt=True,
            head=True,
        )
        _ADDON_KEYMAPS.append((keymap, quick_pie))

        undo = keymap.keymap_items.new(
            "adaptive_atlas.atlas_history",
            type="E",
            value="PRESS",
            alt=True,
            head=True,
        )
        undo.properties.action = "UNDO"
        _ADDON_KEYMAPS.append((keymap, undo))

        redo = keymap.keymap_items.new(
            "adaptive_atlas.atlas_history",
            type="R",
            value="PRESS",
            alt=True,
            head=True,
        )
        redo.properties.action = "REDO"
        _ADDON_KEYMAPS.append((keymap, redo))
    except (AttributeError, RuntimeError, TypeError):
        unregister_keymaps()


def unregister_keymaps() -> None:
    while _ADDON_KEYMAPS:
        keymap, item = _ADDON_KEYMAPS.pop()
        try:
            keymap.keymap_items.remove(item)
        except (AttributeError, ReferenceError, RuntimeError, ValueError):
            pass
    addon = _addon_keyconfig()
    if addon is not None:
        _remove_stale_addon_shortcuts(addon)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    register_keymaps()


def unregister() -> None:
    unregister_keymaps()
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    clear_editor_states()
