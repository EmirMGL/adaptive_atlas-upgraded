"""3D View sidebar UI for the Adaptive Atlas extension."""

import bpy

from ..core.allocation_models import NodeState, RegionStatus
from ..core.constants import (
    ATLAS_SIZE_OPTIONS,
    AUTO_RESOLUTION,
    available_default_cell_sizes,
    available_minimum_cell_sizes,
    available_requested_resolutions,
)
from ..editor import (
    BlenderRegionBridge,
    RegionBridgeError,
    RegionInspectorController,
    clear_editor_states,
    get_editor_state,
)
from ..operators.canvas import canvas_is_open


def _draw_setting_operator(layout, *, label: str, setting: str, value: int) -> None:
    operator = layout.operator(
        "adaptive_atlas.set_project_value",
        text=label,
    )
    operator.setting = setting
    operator.value = value


def _draw_region_inspector(layout, context) -> None:
    box = layout.box()
    box.label(text="Region Inspector")
    project = context.scene.adaptive_atlas
    if not project.region_state_json:
        box.label(text="Initialize the atlas to inspect regions.", icon="INFO")
        return

    state = get_editor_state(context.scene)
    try:
        controller = RegionInspectorController(context.scene, state)
        snapshot = controller.snapshot()
        bridge = BlenderRegionBridge(context.scene)
    except RegionBridgeError as error:
        box.label(text=str(error), icon="ERROR")
        return

    breadcrumb = " > ".join(item.label for item in snapshot.breadcrumbs)
    box.label(text=breadcrumb)

    navigation = box.row(align=True)
    previous = navigation.operator(
        "adaptive_atlas.inspector_navigate",
        text="Previous",
        icon="TRIA_LEFT",
    )
    previous.action = "PREVIOUS"
    navigation.label(
        text=(
            f"{snapshot.selected_index + 1} / {len(snapshot.visible_regions)}"
            if snapshot.selected_region is not None
            else "0 / 0"
        )
    )
    following = navigation.operator(
        "adaptive_atlas.inspector_navigate",
        text="Next",
        icon="TRIA_RIGHT",
    )
    following.action = "NEXT"
    navigation.enabled = bool(snapshot.visible_regions)

    region_grid = box.grid_flow(
        row_major=True,
        columns=2,
        even_columns=True,
        even_rows=False,
        align=True,
    )
    for region in snapshot.visible_regions:
        select = region_grid.operator(
            "adaptive_atlas.inspector_select_region",
            text=(
                f"Cell {region.cell_number}. "
                f"{region.size} {region.structural_state.value}"
            ),
            depress=(
                snapshot.selected_region is not None
                and region.region_id == snapshot.selected_region.region_id
            ),
        )
        select.region_id = region.region_id

    selected = snapshot.selected_region
    if selected is None:
        box.label(text="No visible region selected.", icon="INFO")
        return

    details = box.box()
    details.label(text="Selected Region")
    details.label(text=f"Resolution tier: {selected.size}")
    details.label(
        text=(
            f"Cell {selected.cell_number}  "
            f"R{selected.row} C{selected.column}"
        )
    )
    details.label(text=f"Size: {selected.size} x {selected.size} px")
    details.label(text=f"Pixel: x={selected.x}, y={selected.y}")
    details.label(text=f"State: {selected.structural_state.value}")
    owner = bridge.resolve_uuid_to_object(selected.owner_uuid)
    owner_name = (
        owner.name
        if owner is not None
        else selected.owner_label or ("Unresolved" if selected.owner_uuid else "None")
    )
    details.label(text=f"Owner: {owner_name}")
    details.label(text=f"Locked: {'Yes' if selected.locked else 'No'}")
    details.label(
        text=(
            "Split: Yes"
            if selected.structural_state is NodeState.SPLIT
            else "Split: No"
        )
    )
    details.label(text=f"Region ID: {selected.region_id}")

    navigation_actions = box.row(align=True)
    back_row = navigation_actions.row(align=True)
    back_row.enabled = bool(state.view_region_id)
    back = back_row.operator(
        "adaptive_atlas.inspector_navigate",
        text="Back",
    )
    back.action = "BACK"
    enter_row = navigation_actions.row(align=True)
    enter_row.enabled = selected.structural_state is NodeState.SPLIT
    enter = enter_row.operator(
        "adaptive_atlas.inspector_navigate",
        text="Enter",
    )
    enter.action = "ENTER"

    can_split = (
        selected.structural_state is NodeState.FREE
        and selected.is_leaf
        and selected.size > project.minimum_region_size
        and not selected.error_message
    )
    can_merge = (
        selected.structural_state is NodeState.SPLIT
        and selected.propagated_status is RegionStatus.FREE
    )
    action_row = box.row(align=True)
    split_row = action_row.row(align=True)
    split_row.enabled = can_split
    split = split_row.operator(
        "adaptive_atlas.inspector_region_action",
        text="Split",
    )
    split.action = "SPLIT"
    merge_row = action_row.row(align=True)
    merge_row.enabled = can_merge
    merge = merge_row.operator(
        "adaptive_atlas.inspector_region_action",
        text="Merge",
    )
    merge.action = "MERGE"

    is_occupied = selected.structural_state is NodeState.OCCUPIED
    allocation_row = box.row(align=True)
    lock_row = allocation_row.row(align=True)
    lock_row.enabled = is_occupied and not selected.locked
    lock = lock_row.operator(
        "adaptive_atlas.inspector_region_action",
        text="Lock",
    )
    lock.action = "LOCK"
    unlock_row = allocation_row.row(align=True)
    unlock_row.enabled = is_occupied and selected.locked
    unlock = unlock_row.operator(
        "adaptive_atlas.inspector_region_action",
        text="Unlock",
    )
    unlock.action = "UNLOCK"
    free_row = allocation_row.row(align=True)
    free_row.enabled = is_occupied and not selected.locked
    free = free_row.operator(
        "adaptive_atlas.inspector_region_action",
        text="Free",
    )
    free.action = "FREE"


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
        automatic = self.layout.operator(
            "adaptive_atlas.set_object_resolution",
            text="Auto",
        )
        automatic.value = AUTO_RESOLUTION

        project = context.scene.adaptive_atlas
        for size in available_requested_resolutions(
            project.atlas_size,
            project.minimum_region_size,
        ):
            operator = self.layout.operator(
                "adaptive_atlas.set_object_resolution",
                text=str(size),
            )
            operator.value = size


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

        column.prop(project, "padding_pixels")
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

        layout.separator()
        _draw_region_inspector(layout, context)

        obj = context.object
        if obj is None or obj.type != "MESH":
            layout.separator()
            layout.label(text="Select a mesh object", icon="INFO")
            return

        allocation = obj.adaptive_atlas
        box = layout.box()
        box.label(text=f"Object: {obj.name}", icon="MESH_DATA")
        box.prop(allocation, "enabled")

        resolution_text = (
            "Auto"
            if allocation.requested_resolution == AUTO_RESOLUTION
            else str(allocation.requested_resolution)
        )
        row = box.row(align=True)
        row.label(text="Resolution:")
        row.menu(
            ADAPTIVEATLAS_MT_object_resolution.bl_idname,
            text=resolution_text,
        )
        box.prop(allocation, "allocation_mode")
        lock_row = box.row()
        lock_row.enabled = allocation.allocation_state == "ALLOCATED"
        lock_row.prop(allocation, "locked")

        if allocation.allocation_state == "ALLOCATED":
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

        layout.separator()
        allocation_column = layout.column(align=True)
        allocation_column.label(text="Allocation")
        row = allocation_column.row(align=True)
        row.operator("adaptive_atlas.pack_allocations", text="Pack Allocations")
        row.operator("adaptive_atlas.repack_unlocked", text="Repack Unlocked")

        row = allocation_column.row(align=True)
        row.operator("adaptive_atlas.lock_selected", text="Lock Selected")
        row.operator("adaptive_atlas.unlock_selected", text="Unlock Selected")
        allocation_column.operator(
            "adaptive_atlas.free_selected",
            text="Free Selected Allocation",
        )


ADAPTIVEATLAS_OT_IDNAME = "adaptive_atlas.initialize"


_CLASSES = (
    ADAPTIVEATLAS_MT_atlas_size,
    ADAPTIVEATLAS_MT_default_cell_size,
    ADAPTIVEATLAS_MT_minimum_region_size,
    ADAPTIVEATLAS_MT_object_resolution,
    ADAPTIVEATLAS_PT_main,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    clear_editor_states()
