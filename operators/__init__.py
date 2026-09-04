"""Project-shell operators and registration orchestration."""

import bpy
from bpy.props import EnumProperty, IntProperty

from ..core.constants import (
    ATLAS_SIZE_OPTIONS,
    AUTO_RESOLUTION,
    CELL_SIZE_OPTIONS,
    available_requested_resolutions,
)
from ..core.allocator import HierarchicalAtlasAllocator
from ..editor import reset_editor_state
from ..utils.validation import validate_project_settings
from .allocation import ALLOCATION_OPERATOR_CLASSES
from .canvas import CANVAS_OPERATOR_CLASSES, shutdown_all_canvases
from .inspector import INSPECTOR_OPERATOR_CLASSES


class ADAPTIVEATLAS_OT_set_project_value(bpy.types.Operator):
    """Set one controlled integer setting from a compact menu."""

    bl_idname = "adaptive_atlas.set_project_value"
    bl_label = "Set Adaptive Atlas Project Value"
    bl_options = {"INTERNAL"}

    setting: EnumProperty(
        name="Setting",
        items=(
            ("ATLAS_SIZE", "Atlas Size", "Set the atlas pixel dimension"),
            (
                "DEFAULT_CELL_SIZE",
                "Default Cell Size",
                "Set the initial visible region size",
            ),
            (
                "MINIMUM_REGION_SIZE",
                "Minimum Cell Size",
                "Set the hard subdivision floor",
            ),
            (
                "MINIMUM_CELL_SIZE",
                "Minimum Cell Size",
                "Set the hard subdivision floor",
            ),
        ),
    )
    value: IntProperty(name="Value", min=1)

    def execute(self, context):
        project = context.scene.adaptive_atlas

        candidate_atlas_size = project.atlas_size
        candidate_default_size = project.default_cell_size
        candidate_minimum_size = project.minimum_region_size

        if self.setting == "ATLAS_SIZE":
            if self.value not in ATLAS_SIZE_OPTIONS:
                self.report({"ERROR"}, "Unsupported atlas size")
                return {"CANCELLED"}
            candidate_atlas_size = self.value
        elif self.setting == "DEFAULT_CELL_SIZE":
            if self.value not in CELL_SIZE_OPTIONS:
                self.report({"ERROR"}, "Unsupported default cell size")
                return {"CANCELLED"}
            candidate_default_size = self.value
        elif self.setting in {"MINIMUM_REGION_SIZE", "MINIMUM_CELL_SIZE"}:
            if self.value not in CELL_SIZE_OPTIONS:
                self.report({"ERROR"}, "Unsupported minimum allocation")
                return {"CANCELLED"}
            candidate_minimum_size = self.value
        else:
            self.report({"ERROR"}, "Unknown Adaptive Atlas setting")
            return {"CANCELLED"}

        errors = validate_project_settings(
            candidate_atlas_size,
            candidate_default_size,
            candidate_minimum_size,
        )
        if errors:
            self.report({"ERROR"}, errors[0])
            return {"CANCELLED"}

        project.atlas_size = candidate_atlas_size
        project.default_cell_size = candidate_default_size
        project.minimum_region_size = candidate_minimum_size

        project.initialized = False
        project.last_pack_success = False
        project.last_pack_message = "Project settings changed; pack again"
        return {"FINISHED"}


class ADAPTIVEATLAS_OT_set_object_resolution(bpy.types.Operator):
    """Set the active mesh object's integer resolution request."""

    bl_idname = "adaptive_atlas.set_object_resolution"
    bl_label = "Set Object Atlas Resolution"
    bl_options = {"INTERNAL", "UNDO"}

    value: IntProperty(name="Resolution", min=AUTO_RESOLUTION)

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == "MESH"

    def execute(self, context):
        project = context.scene.adaptive_atlas
        allowed = available_requested_resolutions(
            project.atlas_size,
            project.minimum_region_size,
        )
        if self.value != AUTO_RESOLUTION and self.value not in allowed:
            self.report(
                {"ERROR"},
                "Resolution is not valid for the current atlas settings",
            )
            return {"CANCELLED"}

        allocation = context.object.adaptive_atlas
        allocation.requested_resolution = self.value
        allocation.allocation_state = "UNALLOCATED"
        allocation.allocation_message = "Resolution changed; pack again"
        project.last_pack_success = False
        return {"FINISHED"}


class ADAPTIVEATLAS_OT_initialize(bpy.types.Operator):
    """Validate and initialize persistent project settings."""

    bl_idname = "adaptive_atlas.initialize"
    bl_label = "Initialize Atlas"
    bl_description = "Validate and initialize the Adaptive Atlas project"

    def execute(self, context):
        project = context.scene.adaptive_atlas
        errors = validate_project_settings(
            project.atlas_size,
            project.default_cell_size,
            project.minimum_region_size,
        )

        if errors:
            project.initialized = False
            self.report({"ERROR"}, errors[0])
            return {"CANCELLED"}

        project.initialized = True
        project.last_pack_success = False
        project.last_pack_message = "Project initialized; allocations not packed"
        allocator = HierarchicalAtlasAllocator(
            project.atlas_size,
            project.minimum_region_size,
            project.default_cell_size,
        )
        project.region_state_json = allocator.to_json()
        project.region_state_version = 1
        reset_editor_state(context.scene)
        self.report(
            {"INFO"},
            (
                "Adaptive Atlas initialized: "
                f"{project.atlas_size}px atlas, "
                f"{project.default_cell_size}px default, "
                f"{project.minimum_region_size}px minimum"
            ),
        )
        return {"FINISHED"}


_CLASSES = (
    ADAPTIVEATLAS_OT_set_project_value,
    ADAPTIVEATLAS_OT_set_object_resolution,
    ADAPTIVEATLAS_OT_initialize,
    *ALLOCATION_OPERATOR_CLASSES,
    *INSPECTOR_OPERATOR_CLASSES,
    *CANVAS_OPERATOR_CLASSES,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    shutdown_all_canvases()
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
