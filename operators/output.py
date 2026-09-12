"""Explicit confirmed creation of non-destructive Atlas output objects."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, StringProperty

from ..core.output_objects import (
    OutputObjectError,
    build_output_object_plan,
    create_output_objects,
)
from ..editor.analysis import validate_atlas_project
from ..properties import migrate_project_schema
from ..utils.failure_recovery import preserve_blender_state


class ADAPTIVEATLAS_OT_create_output_objects(bpy.types.Operator):
    """Create separate material-swapped copies only after confirmation."""

    bl_idname = "adaptive_atlas.create_output_objects"
    bl_label = "Create Output Objects"
    bl_description = (
        "Duplicate allocated participating meshes into an eye-hidden output collection "
        "and assign this Atlas's generated material without changing the source objects"
    )
    bl_options = {"REGISTER"}

    replace_existing: BoolProperty(
        name="Replace Existing Output Set",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )
    confirmed_layout_identity: StringProperty(
        name="Confirmed Atlas Layout",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    confirmed_collection_name: StringProperty(
        name="Confirmed Output Collection",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def _preflight(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return None
        project = context.scene.adaptive_atlas
        if not project.initialized or not project.region_state_json:
            self.report({"ERROR"}, "Initialize the Atlas layout first.")
            return None
        validation = validate_atlas_project(context.scene)
        if not validation.valid:
            self.report({"ERROR"}, validation.issues[0].message)
            return None
        try:
            return build_output_object_plan(
                context.scene,
                bpy.data.materials,
                bpy.data.collections,
                bpy.data.objects,
            )
        except Exception as error:
            prefix = (
                ""
                if isinstance(error, OutputObjectError)
                else "Could not plan Atlas output objects: "
            )
            self.report({"ERROR"}, f"{prefix}{error}")
            return None

    def invoke(self, context, _event):
        plan = self._preflight(context)
        if plan is None:
            return {"CANCELLED"}
        self.replace_existing = plan.has_existing_output
        self.confirmed_layout_identity = plan.layout_identity
        self.confirmed_collection_name = plan.collection_name
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, _context):
        layout = self.layout
        if self.replace_existing:
            layout.label(
                text="Output objects already exist for this Atlas.", icon="ERROR"
            )
            layout.label(text="Replace and regenerate the existing output set?")
            layout.label(text="Cancel leaves every existing output untouched.")
        else:
            layout.label(text="Create non-destructive Atlas output copies?", icon="QUESTION")
        layout.separator()
        layout.label(
            text="Participating objects will be duplicated as Atlas output copies."
        )
        layout.label(
            text="Original objects, meshes, materials, and UV maps stay unchanged."
        )
        layout.label(
            text=(
                "Copies will be placed in an eye-hidden collection: "
                f"{self.confirmed_collection_name}"
            )
        )
        layout.label(text="Viewport eye and render camera both start hidden and remain toggleable.")

    def execute(self, context):
        if not self.confirmed_layout_identity:
            self.report({"ERROR"}, "Confirm output-object creation before continuing.")
            return {"CANCELLED"}
        plan = self._preflight(context)
        if plan is None:
            return {"CANCELLED"}
        if plan.layout_identity != self.confirmed_layout_identity:
            self.report(
                {"ERROR"},
                "The Atlas layout changed while confirmation was open; review and confirm again.",
            )
            return {"CANCELLED"}
        if plan.collection_name != self.confirmed_collection_name:
            self.report(
                {"ERROR"},
                "The Atlas identity changed while confirmation was open; review and confirm again.",
            )
            return {"CANCELLED"}
        if plan.has_existing_output and not self.replace_existing:
            self.report(
                {"WARNING"},
                "Existing output objects were found; review and confirm replacement.",
            )
            return {"CANCELLED"}

        try:
            with preserve_blender_state(context):
                result = create_output_objects(
                    context.scene,
                    bpy.data.materials,
                    bpy.data.collections,
                    bpy.data.objects,
                    bpy.data.meshes,
                    replace_existing=bool(self.replace_existing),
                )
        except Exception as error:
            self.report({"ERROR"}, f"Could not create Atlas output objects safely: {error}")
            return {"CANCELLED"}
        level = {"INFO"} if result.success else {"ERROR"}
        self.report(level, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


OUTPUT_OPERATOR_CLASSES = (ADAPTIVEATLAS_OT_create_output_objects,)
