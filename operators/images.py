"""Blender operators for output choices and supported texture transfer."""

from __future__ import annotations

import json

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

from ..core.baking import (
    TextureTransferError,
    format_missing_texture_sources,
    generate_atlas_textures,
    inspect_selected_texture_transfers,
    save_generated_map,
    save_generated_maps,
)
from ..core.images import (
    CHANNEL_DEFINITIONS,
    CHANNEL_PROPERTY_BY_ID,
    PACKED_MAP_PROPERTY_BY_ID,
    create_destination_images,
)
from ..core.final_material import create_final_atlas_material
from ..editor.analysis import validate_atlas_project
from ..editor.history import begin_atlas_transaction, commit_atlas_transaction
from ..properties import migrate_project_schema


_OUTPUT_ITEMS = tuple(
    (definition.channel, definition.label, f"Toggle {definition.label} output")
    for definition in CHANNEL_DEFINITIONS
) + (("ORM", "ORM", "Toggle the packed ORM output destination"),)


def _enabled_transfer_channels(project) -> tuple[str, ...]:
    return tuple(
        channel
        for channel, property_name in (
            ("BASE_COLOR", "output_base_color"),
            ("ROUGHNESS", "output_roughness"),
            ("METALLIC", "output_metallic"),
            ("NORMAL", "output_normal"),
        )
        if bool(getattr(project, property_name, False))
    )


def _combined_missing_sources(preflights) -> tuple:
    return tuple(sorted(
        (
            issue
            for preflight in preflights
            for issue in preflight.missing_sources
        ),
        key=lambda issue: (issue.channel, issue.object_name, issue.reason),
    ))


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
    """Transfer compatible images into the master Atlas layout."""

    bl_idname = "adaptive_atlas.generate_atlas_textures"
    bl_label = "Generate Atlas Textures"
    bl_description = (
        "Transfer compatible Base Color, Roughness, Metallic, and tangent-space Normal Image Textures into "
        "their exact owned Atlas regions"
    )
    bl_options = {"REGISTER"}

    confirmed_missing_signature: StringProperty(
        name="Confirmed Missing Texture Sources",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    missing_source_details: StringProperty(
        name="Missing Texture Source Details",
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
        channels = _enabled_transfer_channels(project)
        if not channels:
            self.report(
                {"ERROR"},
                "Enable the Base Color, Roughness, Metallic, and/or Normal Output Map before generating Atlas textures.",
            )
            return {"CANCELLED"}
        try:
            preflights = inspect_selected_texture_transfers(
                project,
                objects,
                channels,
            )
            missing_sources = _combined_missing_sources(preflights)
        except TextureTransferError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not missing_sources:
            return self.execute(context)

        self.confirmed_missing_signature = json.dumps(tuple(
            (issue.channel, issue.object_name, issue.reason)
            for issue in missing_sources
        ))
        self.missing_source_details = "\n".join(
            issue.display_message for issue in missing_sources
        )
        return context.window_manager.invoke_props_dialog(
            self,
            width=560,
            title="Missing Texture Sources",
            confirm_text="Continue",
            cancel_default=True,
        )

    def draw(self, context):
        del context
        layout = self.layout
        box = layout.box()
        box.label(text="Missing supported texture sources", icon="ERROR")
        box.label(text="The following allocated object/channel sources are unsupported:")
        for line in self.missing_source_details.splitlines():
            box.label(text=line)
        box.separator()
        box.label(text="Continue with available sources?")
        box.label(text="Missing regions will use their defined channel backgrounds.")

    def execute(self, context):
        scope = self._validated_scope(context)
        if scope is None:
            return {"CANCELLED"}
        project, objects = scope
        channels = _enabled_transfer_channels(project)
        if not channels:
            self.report(
                {"ERROR"},
                "Enable the Base Color, Roughness, Metallic, and/or Normal Output Map before generating Atlas textures.",
            )
            return {"CANCELLED"}
        try:
            preflights = inspect_selected_texture_transfers(
                project,
                objects,
                channels,
            )
            missing_sources = _combined_missing_sources(preflights)
            confirmed_signature = tuple(
                tuple(item)
                for item in json.loads(self.confirmed_missing_signature or "[]")
            )
            missing_signature = tuple(
                (issue.channel, issue.object_name, issue.reason)
                for issue in missing_sources
            )
            if missing_sources:
                if not confirmed_signature:
                    self.report(
                        {"WARNING"},
                        format_missing_texture_sources(missing_sources),
                    )
                    return {"CANCELLED"}
                if tuple(confirmed_signature) != missing_signature:
                    self.report(
                        {"WARNING"},
                        "Texture source readiness changed; review the updated warning and run generation again.",
                    )
                    return {"CANCELLED"}
            result = generate_atlas_textures(
                project,
                objects,
                bpy.data.images,
                channels=channels,
                allow_missing_sources=bool(confirmed_signature),
            )
        except Exception as error:
            self.report(
                {"ERROR"},
                f"Atlas texture generation failed safely: {error}",
            )
            return {"CANCELLED"}
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_create_final_material(bpy.types.Operator):
    """Create or update the shared Principled Atlas material."""

    bl_idname = "adaptive_atlas.create_final_material"
    bl_label = "Create Final Atlas Material"
    bl_description = (
        "Create or update MAT_AdaptiveAtlas from current generated core PBR maps"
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
        result = create_final_atlas_material(
            project,
            bpy.data.images,
            bpy.data.materials,
        )
        report_level = (
            {"WARNING"}
            if result.success and result.unavailable_channels
            else ({"INFO"} if result.success else {"ERROR"})
        )
        self.report(report_level, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_save_generated_map(bpy.types.Operator):
    """Save one exact latest generated map for the current Atlas."""

    bl_idname = "adaptive_atlas.save_generated_map"
    bl_label = "Save Generated Map"
    bl_description = (
        "Save only this channel's latest generated current-Atlas map"
    )
    bl_options = {"REGISTER"}

    output_id: EnumProperty(name="Output Map", items=_OUTPUT_ITEMS[:-1])

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}
        project = context.scene.adaptive_atlas
        if not project.initialized or not project.region_state_json:
            self.report({"ERROR"}, "Initialize the Atlas layout first.")
            return {"CANCELLED"}
        result = save_generated_map(
            project,
            bpy.data.images,
            self.output_id,
            resolve_path=bpy.path.abspath,
        )
        self.report({"INFO"} if result.success else {"WARNING"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_save_generated_maps(bpy.types.Operator):
    """Save only latest generated maps belonging to the current Atlas."""

    bl_idname = "adaptive_atlas.save_generated_maps"
    bl_label = "Save Generated Maps"
    bl_description = (
        "Save existing latest generated maps for the current Atlas; missing maps are skipped"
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
        result = save_generated_maps(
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
    ADAPTIVEATLAS_OT_create_final_material,
    ADAPTIVEATLAS_OT_save_generated_map,
    ADAPTIVEATLAS_OT_save_generated_maps,
)
