"""Ordinary Blender operators for the pre-canvas region inspector."""

from __future__ import annotations

import bpy
from bpy.props import EnumProperty, StringProperty

from ..editor import (
    BridgeActionResult,
    RegionBridgeError,
    RegionInspectorController,
    get_editor_state,
)


def _report_result(operator, state, result: BridgeActionResult):
    state.status_message = result.message
    if result.success:
        operator.report({"INFO"}, result.message)
        return {"FINISHED"}
    operator.report({"ERROR"}, result.message)
    return {"CANCELLED"}


def _execute_safely(operator, context, callback):
    state = get_editor_state(context.scene)
    try:
        result = callback(RegionInspectorController(context.scene, state))
    except RegionBridgeError as error:
        result = BridgeActionResult(False, str(error))
    outcome = _report_result(operator, state, result)
    if result.success:
        from .canvas import notify_canvas_data_changed

        notify_canvas_data_changed(context.scene)
    return outcome


class ADAPTIVEATLAS_OT_inspector_select_region(bpy.types.Operator):
    """Select one currently visible region by stable ID."""

    bl_idname = "adaptive_atlas.inspector_select_region"
    bl_label = "Select Atlas Region"
    bl_options = {"INTERNAL"}

    region_id: StringProperty(options={"HIDDEN"})

    def execute(self, context):
        return _execute_safely(
            self,
            context,
            lambda controller: controller.select_region(self.region_id),
        )


class ADAPTIVEATLAS_OT_inspector_navigate(bpy.types.Operator):
    """Change only transient inspector selection or hierarchy view."""

    bl_idname = "adaptive_atlas.inspector_navigate"
    bl_label = "Navigate Atlas Regions"
    bl_options = {"INTERNAL"}

    action: EnumProperty(
        items=(
            ("PREVIOUS", "Previous", "Select the previous visible region"),
            ("NEXT", "Next", "Select the next visible region"),
            ("ENTER", "Enter", "Show the selected split region's children"),
            ("BACK", "Back", "Move back exactly one visible hierarchy level"),
        ),
        options={"HIDDEN"},
    )

    def execute(self, context):
        def navigate(controller: RegionInspectorController):
            if self.action == "PREVIOUS":
                return controller.select_offset(-1)
            if self.action == "NEXT":
                return controller.select_offset(1)
            if self.action == "ENTER":
                return controller.enter_selected()
            if self.action == "BACK":
                return controller.back()
            return BridgeActionResult(False, "Unknown navigation action.")

        return _execute_safely(self, context, navigate)


class ADAPTIVEATLAS_OT_inspector_region_action(bpy.types.Operator):
    """Run one explicit allocator action on the selected inspector region."""

    bl_idname = "adaptive_atlas.inspector_region_action"
    bl_label = "Change Atlas Region"
    bl_options = {"REGISTER", "UNDO"}

    action: EnumProperty(
        items=(
            ("SPLIT", "Split", "Split the selected free region"),
            ("MERGE", "Merge", "Merge the selected free subtree"),
            ("LOCK", "Lock", "Lock the selected occupied region"),
            ("UNLOCK", "Unlock", "Unlock the selected occupied region"),
            ("FREE", "Free", "Free the selected unlocked allocation"),
        ),
        options={"HIDDEN"},
    )

    def execute(self, context):
        return _execute_safely(
            self,
            context,
            lambda controller: controller.perform_region_action(self.action),
        )


INSPECTOR_OPERATOR_CLASSES = (
    ADAPTIVEATLAS_OT_inspector_select_region,
    ADAPTIVEATLAS_OT_inspector_navigate,
    ADAPTIVEATLAS_OT_inspector_region_action,
)
