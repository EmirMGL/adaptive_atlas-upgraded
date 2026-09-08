"""Blender operators for output choices and Base Color texture transfer."""

from __future__ import annotations

import json

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

from ..core.baking import (
    BaseColorTransferError,
    format_missing_base_color_sources,
    generate_base_color_atlas,
    inspect_base_color_transfer,
    save_base_color_atlas,
)
from ..core.images import (
    CHANNEL_DEFINITIONS,
    CHANNEL_PROPERTY_BY_ID,
    PACKED_MAP_PROPERTY_BY_ID,
    create_destination_images,
)
from ..editor.analysis import validate_atlas_project
from ..editor.history import begin_atlas_transaction, commit_atlas_transaction
from ..properties import migrate_project_schema


_OUTPUT_ITEMS = tuple(
    (definition.channel, definition.label, f"Toggle {definition.label} output")
    for definition in CHANNEL_DEFINITIONS
) + (("ORM", "ORM", "Toggle the packed ORM output destination"),)


class ADAPTIVEATLAS_OT_set_output_enabled(bpy.types.Operator):
    """Set one saved Output Map or Packed Map selection."""

    bl_idname = "adaptive_atlas.set_output_enabled"
    bl_label = "Set Atlas Output"
    bl_options = {"INTERNAL"}

    output_id: EnumProperty(name="Output", items=_OUTPUT_ITEMS)
    enabled: BoolProperty(name="Enabled", default=True)

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}

        property_name = CHANNEL_PROPERTY_BY_ID.get(self.output_id)
        if property_name is None:
            property_name = PACKED_MAP_PROPERTY_BY_ID.get(self.output_id)
        if property_name is None:
            self.report({"ERROR"}, "Unknown Adaptive Atlas output.")
            return {"CANCELLED"}

        project = context.scene.adaptive_atlas
        value = bool(self.enabled)
        if bool(getattr(project, property_name)) == value:
            return {"FINISHED"}
        before = begin_atlas_transaction(context.scene)
        setattr(project, property_name, value)
        commit_atlas_transaction(
            context.scene,
            f"{'Enable' if value else 'Disable'} {self.output_id}",
            before,
        )
        return {"FINISHED"}


class ADAPTIVEATLAS_OT_create_destination_images(bpy.types.Operator):
    """Create selected empty destination images without texture transfer."""

    bl_idname = "adaptive_atlas.create_destination_images"
    bl_label = "Create Atlas Destination Images"
    bl_description = (
        "Create empty selected Atlas images; no texture data is transferred"
    )
    bl_options = {"REGISTER"}

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}

        project = context.scene.adaptive_atlas
        if not project.initialized or not project.region_state_json:
            self.report({"ERROR"}, "Initialize the Atlas layout first.")
            return {"CANCELLED"}
        validation = validate_atlas_project(context.scene)
        if not validation.valid:
            self.report({"ERROR"}, validation.issues[0].message)
            return {"CANCELLED"}

        result = create_destination_images(project, bpy.data.images)
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_generate_atlas_textures(bpy.types.Operator):
    """Transfer compatible Base Color images into the master Atlas layout."""

    bl_idname = "adaptive_atlas.generate_atlas_textures"
    bl_label = "Generate Atlas Textures"
    bl_description = (
        "Transfer compatible Base Color Image Textures into their exact owned "
        "Atlas regions; other texture channels are not generated yet"
    )
    bl_options = {"REGISTER"}

    confirmed_missing_signature: StringProperty(
        name="Confirmed Missing Base Color Sources",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    missing_source_details: StringProperty(
        name="Missing Base Color Source Details",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def _validated_scope(self, context):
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

        objects = tuple(
            obj
            for obj in getattr(context.scene, "objects", ())
            if getattr(obj, "type", None) == "MESH"
            and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
            and str(getattr(obj.adaptive_atlas, "allocation_state", "")) == "ALLOCATED"
        )
        return project, objects

    def invoke(self, context, _event):
        self.confirmed_missing_signature = ""
        self.missing_source_details = ""
        scope = self._validated_scope(context)
        if scope is None:
            return {"CANCELLED"}
        project, objects = scope
        if not bool(project.output_base_color):
            self.report(
                {"ERROR"},
                "Enable the Base Color Output Map before generating Atlas textures.",
            )
            return {"CANCELLED"}
        try:
            preflight = inspect_base_color_transfer(project, objects)
        except BaseColorTransferError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not preflight.missing_sources:
            return self.execute(context)

        self.confirmed_missing_signature = json.dumps(preflight.missing_signature)
        self.missing_source_details = "\n".join(
            issue.display_message for issue in preflight.missing_sources
        )
        return context.window_manager.invoke_props_dialog(
            self,
            width=560,
            title="Missing Base Color Sources",
            confirm_text="Continue",
            cancel_default=True,
        )

    def draw(self, context):
        del context
        layout = self.layout
        box = layout.box()
        box.label(text="Missing supported texture sources", icon="ERROR")
        box.label(text="The following allocated objects have no supported Base Color:")
        for line in self.missing_source_details.splitlines():
            box.label(text=line)
        box.separator()
        box.label(text="Continue with available sources?")
        box.label(text="Missing regions will use the defined Base Color background.")

    def execute(self, context):
        scope = self._validated_scope(context)
        if scope is None:
            return {"CANCELLED"}
        project, objects = scope
        try:
            preflight = inspect_base_color_transfer(project, objects)
            confirmed_signature = tuple(
                tuple(item)
                for item in json.loads(self.confirmed_missing_signature or "[]")
            )
            if preflight.missing_sources:
                if not confirmed_signature:
                    self.report(
                        {"WARNING"},
                        format_missing_base_color_sources(preflight.missing_sources),
                    )
                    return {"CANCELLED"}
                if tuple(confirmed_signature) != preflight.missing_signature:
                    self.report(
                        {"WARNING"},
                        "Base Color source readiness changed; review the updated warning and run generation again.",
                    )
                    return {"CANCELLED"}
            result = generate_base_color_atlas(
                project,
                objects,
                bpy.data.images,
                allow_missing_sources=bool(confirmed_signature),
            )
        except Exception as error:
            self.report(
                {"ERROR"},
                f"Base Color texture generation failed safely: {error}",
            )
            return {"CANCELLED"}
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_save_base_color_atlas(bpy.types.Operator):
    """Save the current managed Base Color Atlas image without source overwrite."""

    bl_idname = "adaptive_atlas.save_base_color_atlas"
    bl_label = "Save Base Color Atlas"
    bl_description = (
        "Save the generated Base Color Atlas as PNG; existing files are not overwritten"
    )
    bl_options = {"REGISTER"}

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}
        project = context.scene.adaptive_atlas
        if not project.initialized or not project.region_state_json:
            self.report({"ERROR"}, "Initialize the Atlas layout first.")
            return {"CANCELLED"}
        result = save_base_color_atlas(
            project,
            bpy.data.images,
            resolve_path=bpy.path.abspath,
        )
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


IMAGE_OPERATOR_CLASSES = (
    ADAPTIVEATLAS_OT_set_output_enabled,
    ADAPTIVEATLAS_OT_create_destination_images,
    ADAPTIVEATLAS_OT_generate_atlas_textures,
    ADAPTIVEATLAS_OT_save_base_color_atlas,
)
