"""3D View sidebar UI for the Adaptive Atlas extension."""

import bpy

from ..core.constants import (
    ATLAS_SIZE_OPTIONS,
    AUTO_RESOLUTION,
    available_default_cell_sizes,
    available_minimum_cell_sizes,
    available_requested_resolutions,
)


def _draw_setting_operator(layout, *, label: str, setting: str, value: int) -> None:
    operator = layout.operator(
        "adaptive_atlas.set_project_value",
        text=label,
    )
    operator.setting = setting
    operator.value = value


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
        box.prop(allocation, "locked")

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
