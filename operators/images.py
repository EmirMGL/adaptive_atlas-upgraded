"""Blender operators for output choices and Base Color texture transfer."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, EnumProperty

from ..core.baking import generate_base_color_atlas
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

        objects = tuple(
            obj
            for obj in getattr(context.scene, "objects", ())
            if getattr(obj, "type", None) == "MESH"
            and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
        )
        try:
            result = generate_base_color_atlas(project, objects, bpy.data.images)
        except Exception as error:
            self.report(
                {"ERROR"},
                f"Base Color texture generation failed safely: {error}",
            )
            return {"CANCELLED"}
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


IMAGE_OPERATOR_CLASSES = (
    ADAPTIVEATLAS_OT_set_output_enabled,
    ADAPTIVEATLAS_OT_create_destination_images,
    ADAPTIVEATLAS_OT_generate_atlas_textures,
)
