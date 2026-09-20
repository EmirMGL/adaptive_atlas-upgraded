"""Blender operators for output choices and supported texture transfer."""

from __future__ import annotations

import json

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    StringProperty,
)

from ..core.baking import (
    TextureTransferError,
    format_missing_texture_sources,
    generate_atlas_textures,
    save_generated_map,
    save_generated_maps,
    unsaved_generated_channels,
    validate_texture_output,
)
from ..core.images import (
    CHANNEL_DEFINITIONS,
    CHANNEL_PROPERTY_BY_ID,
    ORM_SOURCE_CHANNELS,
    PACKED_MAP_PROPERTY_BY_ID,
    create_destination_images,
)
from ..core.final_material import create_final_atlas_material
from ..core.runtime_cache import runtime_cache_epoch
from ..editor.analysis import validate_atlas_project
from ..editor.history import begin_atlas_transaction, commit_atlas_transaction
from ..editor.preflight import PREFLIGHT_CATEGORIES, run_complete_preflight
from ..properties import migrate_project_schema
from ..utils.failure_recovery import preserve_blender_state


_OUTPUT_ITEMS = tuple(
    (definition.channel, definition.label, f"Toggle {definition.label} output")
    for definition in CHANNEL_DEFINITIONS
) + (("ORM", "ORM", "Toggle the packed ORM output destination"),)


class ADAPTIVEATLAS_PG_preflight_display_item(bpy.types.PropertyGroup):
    """One runtime-only row in a bounded, scrollable result list."""

    text: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    severity: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    kind: StringProperty(options={"HIDDEN", "SKIP_SAVE"})


class ADAPTIVEATLAS_UL_preflight_results(bpy.types.UIList):
    """Scrollable preflight/result content with the dialog footer left fixed."""

    def draw_item(
        self,
        _context,
        layout,
        _data,
        item,
        _icon,
        _active_data,
        _active_property,
        _index=0,
        _flt_flag=0,
    ):
        row = layout.row()
        row.alert = item.severity == "ERROR"
        icon = (
            "ERROR"
            if item.severity == "ERROR"
            else ("CHECKMARK" if item.severity == "PASS" else "INFO")
        )
        row.label(text=item.text, icon=icon)


def _replace_display_items(collection, rows) -> None:
    collection.clear()
    for text, severity, kind in rows:
        item = collection.add()
        item.text = str(text)
        item.severity = str(severity)
        item.kind = str(kind)


def _draw_scrollable_results(layout, owner, collection_name: str, index_name: str):
    collection = getattr(owner, collection_name)
    layout.template_list(
        "ADAPTIVEATLAS_UL_preflight_results",
        "",
        owner,
        collection_name,
        owner,
        index_name,
        rows=max(4, min(12, len(collection))),
        maxrows=12,
        type="DEFAULT",
    )


def _enabled_transfer_channels(project) -> tuple[str, ...]:
    return tuple(
        definition.channel
        for definition in CHANNEL_DEFINITIONS
        if bool(getattr(project, definition.property_name, False))
        or (
            bool(getattr(project, "packed_orm", False))
            and definition.channel in ORM_SOURCE_CHANNELS
        )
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


def _confirmation_missing_sources(project, missing_sources) -> tuple:
    standalone = {
        definition.channel
        for definition in CHANNEL_DEFINITIONS
        if bool(getattr(project, definition.property_name, False))
    }
    return tuple(issue for issue in missing_sources if issue.channel in standalone)


def _bounded_missing_details(missing_sources, limit: int = 12) -> str:
    visible = tuple(missing_sources[:limit])
    lines = [issue.display_message for issue in visible]
    hidden = len(missing_sources) - len(visible)
    if hidden:
        lines.append(f"… {hidden} additional combination(s) not shown.")
    return "\n".join(lines)


def _complete_preflight(scene, *, phase="GENERATION", output_ids=None):
    return run_complete_preflight(
        scene,
        bpy.data.images,
        phase=phase,
        output_ids=output_ids,
        resolve_path=bpy.path.abspath,
    )


def _generation_preflight_key(scene) -> tuple:
    """Cheap conservative signature for reusing one dialog's preflight."""
    project = scene.adaptive_atlas
    return (
        runtime_cache_epoch(),
        str(getattr(project, "region_state_json", "")),
        tuple(
            (
                definition.channel,
                bool(getattr(project, definition.property_name, False)),
            )
            for definition in CHANNEL_DEFINITIONS
        ),
        bool(getattr(project, "packed_orm", False)),
    )


def _export_preflight_key(scene, output_ids=None) -> tuple:
    """Conservative signature for reusing one save confirmation preflight."""
    project = scene.adaptive_atlas
    return (
        _generation_preflight_key(scene),
        None if output_ids is None else tuple(output_ids),
        str(getattr(project, "atlas_name", "")),
        int(getattr(project, "atlas_size", 0)),
        str(getattr(project, "output_directory", "")),
        str(getattr(project, "output_overwrite_policy", "")),
        tuple(
            (
                str(getattr(project, definition.filename_property, "")),
                str(getattr(project, definition.file_format_property, "")),
            )
            for definition in CHANNEL_DEFINITIONS
        ),
    )


def _report_preflight_failure(operator, report) -> None:
    details = " | ".join(
        issue.display_message for issue in report.errors
    )
    operator.report(
        {"ERROR"},
        report.summary + (f" {details}" if details else ""),
    )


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

        try:
            with preserve_blender_state(context):
                result = create_destination_images(project, bpy.data.images)
        except Exception as error:
            self.report(
                {"ERROR"},
                f"Could not create Atlas destination images safely: {error}",
            )
            return {"CANCELLED"}
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_generate_atlas_textures(bpy.types.Operator):
    """Transfer compatible images into the master Atlas layout."""

    bl_idname = "adaptive_atlas.generate_atlas_textures"
    bl_label = "Generate Atlas Textures"
    bl_description = (
        "Transfer enabled image-backed channels into exact owned regions and optionally pack ORM"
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
    confirmed_unsaved_signature: StringProperty(
        name="Confirmed Unsaved Atlas Images",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    unsaved_image_details: StringProperty(
        name="Unsaved Atlas Image Details",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    complete_preflight_details: StringProperty(
        name="Complete Preflight Details",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    result_items: CollectionProperty(
        type=ADAPTIVEATLAS_PG_preflight_display_item,
        options={"HIDDEN", "SKIP_SAVE"},
    )
    result_index: IntProperty(
        default=0,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def _refresh_dialog_items(self):
        rows = []
        if self.complete_preflight_details:
            rows.append(("Complete preflight found blocking issues.", "ERROR", "HEADER"))
            details = tuple(json.loads(self.complete_preflight_details))
            for category in PREFLIGHT_CATEGORIES:
                category_details = tuple(item for item in details if item[0] == category)
                if not category_details:
                    continue
                rows.append((category.title(), "INFO", "HEADER"))
                rows.extend(
                    (message, severity, "ISSUE")
                    for _category, severity, message in category_details
                )
        else:
            if self.unsaved_image_details:
                rows.extend((
                    ("Unsaved generated Atlas images", "ERROR", "HEADER"),
                    ("Regeneration will replace these in-memory pixels:", "INFO", "INFO"),
                ))
                rows.extend(
                    (line, "ERROR", "ISSUE")
                    for line in self.unsaved_image_details.splitlines()
                )
                rows.append((
                    "Save them first or continue to discard those unsaved pixels.",
                    "INFO",
                    "INFO",
                ))
            if self.missing_source_details:
                rows.extend((
                    ("Missing supported texture sources", "ERROR", "HEADER"),
                    ("The following allocated object/channel sources are unsupported:", "INFO", "INFO"),
                ))
                rows.extend(
                    (line, "ERROR", "ISSUE")
                    for line in self.missing_source_details.splitlines()
                )
                rows.extend((
                    ("Continue with available sources?", "INFO", "INFO"),
                    ("Missing regions will use their defined channel backgrounds.", "INFO", "INFO"),
                ))
        _replace_display_items(self.result_items, rows)
        self.result_index = 0

    def _validated_scope(self, context, *, reuse_cached=False):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return None

        project = context.scene.adaptive_atlas
        if not project.initialized or not project.region_state_json:
            self.report({"ERROR"}, "Initialize the Atlas layout first.")
            return None
        preflight_key = _generation_preflight_key(context.scene)
        preflight = None
        if reuse_cached:
            if getattr(self, "_complete_preflight_key", None) == preflight_key:
                preflight = getattr(self, "_complete_preflight_report", None)
        if preflight is None:
            preflight = _complete_preflight(context.scene)
            self._complete_preflight_key = preflight_key
            self._complete_preflight_report = preflight
        if not preflight.valid:
            self.complete_preflight_details = json.dumps(tuple(
                (issue.category, issue.severity, issue.display_message)
                for issue in preflight.issues
            ))
            _report_preflight_failure(self, preflight)
            return None

        objects = tuple(
            obj
            for obj in getattr(context.scene, "objects", ())
            if getattr(obj, "type", None) == "MESH"
            and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
            and str(getattr(obj.adaptive_atlas, "allocation_state", "")) == "ALLOCATED"
        )
        return project, objects, preflight

    def invoke(self, context, _event):
        self._complete_preflight_key = None
        self._complete_preflight_report = None
        self.confirmed_missing_signature = ""
        self.missing_source_details = ""
        self.confirmed_unsaved_signature = ""
        self.unsaved_image_details = ""
        self.complete_preflight_details = ""
        scope = self._validated_scope(context)
        if scope is None:
            if self.complete_preflight_details:
                self._refresh_dialog_items()
                return context.window_manager.invoke_props_dialog(
                    self,
                    width=700,
                    title="Atlas Texture Generation Blocked",
                    confirm_text="Close",
                )
            return {"CANCELLED"}
        project, objects, complete_preflight = scope
        channels = _enabled_transfer_channels(project)
        if not channels:
            self.report(
                {"ERROR"},
                "Enable at least one Output Map or the ORM Packed Map before generating Atlas textures.",
            )
            return {"CANCELLED"}
        try:
            preflights = complete_preflight.transfer_preflights
            all_missing_sources = _combined_missing_sources(preflights)
            missing_sources = _confirmation_missing_sources(
                project, all_missing_sources
            )
            unsaved = unsaved_generated_channels(
                project,
                bpy.data.images,
                resolve_path=bpy.path.abspath,
            )
        except TextureTransferError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not missing_sources and not unsaved:
            return self.execute(context)

        self.confirmed_missing_signature = json.dumps(tuple(
            (issue.channel, issue.object_name, issue.reason)
            for issue in missing_sources
        ))
        self.missing_source_details = _bounded_missing_details(missing_sources)
        self.confirmed_unsaved_signature = json.dumps(unsaved)
        self.unsaved_image_details = "\n".join(unsaved)
        self._refresh_dialog_items()
        return context.window_manager.invoke_props_dialog(
            self,
            width=560,
            title="Atlas Texture Generation Confirmation",
            confirm_text="Continue",
            cancel_default=True,
        )

    def draw(self, context):
        del context
        _draw_scrollable_results(
            self.layout,
            self,
            "result_items",
            "result_index",
        )

    def execute(self, context):
        if self.complete_preflight_details:
            self.report(
                {"ERROR"},
                "Texture generation remains cancelled; resolve the Complete Preflight issues and run again.",
            )
            return {"CANCELLED"}
        scope = self._validated_scope(context, reuse_cached=True)
        if scope is None:
            return {"CANCELLED"}
        project, objects, complete_preflight = scope
        channels = _enabled_transfer_channels(project)
        if not channels:
            self.report(
                {"ERROR"},
                "Enable at least one Output Map or the ORM Packed Map before generating Atlas textures.",
            )
            return {"CANCELLED"}
        try:
            preflights = complete_preflight.transfer_preflights
            all_missing_sources = _combined_missing_sources(preflights)
            missing_sources = _confirmation_missing_sources(
                project, all_missing_sources
            )
            confirmed_signature = tuple(
                tuple(item)
                for item in json.loads(self.confirmed_missing_signature or "[]")
            )
            missing_signature = tuple(
                (issue.channel, issue.object_name, issue.reason)
                for issue in missing_sources
            )
            unsaved = unsaved_generated_channels(
                project,
                bpy.data.images,
                resolve_path=bpy.path.abspath,
            )
            confirmed_unsaved = tuple(
                json.loads(self.confirmed_unsaved_signature or "[]")
            )
            if unsaved and confirmed_unsaved != unsaved:
                self.report(
                    {"WARNING"},
                    "Unsaved Atlas image state changed; review the warning and run generation again.",
                )
                return {"CANCELLED"}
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
            window_manager = context.window_manager
            window_manager.progress_begin(0, 100)
            try:
                with preserve_blender_state(context):
                    result = generate_atlas_textures(
                        project,
                        objects,
                        bpy.data.images,
                        channels=channels,
                        allow_missing_sources=bool(confirmed_signature),
                        preflights=preflights,
                        progress_callback=lambda done, total, _label: (
                            window_manager.progress_update(100.0 * done / max(1, total))
                        ),
                    )
            finally:
                window_manager.progress_end()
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
        "Create or update the shared Atlas material from current generated maps"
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
        try:
            with preserve_blender_state(context):
                result = create_final_atlas_material(
                    project,
                    bpy.data.images,
                    bpy.data.materials,
                )
        except Exception as error:
            self.report(
                {"ERROR"},
                f"Could not create the final Atlas material safely: {error}",
            )
            return {"CANCELLED"}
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

    output_id: EnumProperty(name="Output Map", items=_OUTPUT_ITEMS)
    confirmed_overwrite: BoolProperty(
        name="Confirm Overwrite",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )
    overwrite_details: StringProperty(
        name="Overwrite Details",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def invoke(self, context, _event):
        self.confirmed_overwrite = False
        self.overwrite_details = ""
        preflight = _complete_preflight(
            context.scene,
            phase="EXPORT",
            output_ids=(self.output_id,),
        )
        if not preflight.valid:
            _report_preflight_failure(self, preflight)
            return {"CANCELLED"}
        project = context.scene.adaptive_atlas
        validation = validate_texture_output(
            project,
            bpy.data.images,
            output_ids=(self.output_id,),
            require_generated=True,
            resolve_path=bpy.path.abspath,
        )
        if not validation.valid:
            self.report({"ERROR"}, validation.message)
            return {"CANCELLED"}
        if (
            validation.existing_filepaths
            and project.output_overwrite_policy == "CONFIRM"
        ):
            self.confirmed_overwrite = True
            self.overwrite_details = "\n".join(validation.existing_filepaths)
            return context.window_manager.invoke_props_dialog(
                self,
                width=520,
                title="Replace Existing Atlas Texture?",
                confirm_text="Replace",
                cancel_default=True,
            )
        return self.execute(context)

    def draw(self, context):
        del context
        box = self.layout.box()
        box.label(text="Existing generated output will be replaced", icon="ERROR")
        for filepath in self.overwrite_details.splitlines():
            box.label(text=filepath)
        box.label(text="Source and unrelated image paths remain protected.")

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}
        project = context.scene.adaptive_atlas
        if not project.initialized or not project.region_state_json:
            self.report({"ERROR"}, "Initialize the Atlas layout first.")
            return {"CANCELLED"}
        preflight = _complete_preflight(
            context.scene,
            phase="EXPORT",
            output_ids=(self.output_id,),
        )
        if not preflight.valid:
            _report_preflight_failure(self, preflight)
            return {"CANCELLED"}
        try:
            with preserve_blender_state(context):
                result = save_generated_map(
                    project,
                    bpy.data.images,
                    self.output_id,
                    resolve_path=bpy.path.abspath,
                    overwrite=(
                        project.output_overwrite_policy == "OVERWRITE"
                        or self.confirmed_overwrite
                    ),
                )
        except Exception as error:
            self.report({"ERROR"}, f"Could not save the Atlas texture safely: {error}")
            return {"CANCELLED"}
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

    confirmed_overwrite: BoolProperty(
        name="Confirm Overwrite",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )
    overwrite_details: StringProperty(
        name="Overwrite Details",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def invoke(self, context, _event):
        self._complete_preflight_key = None
        self._complete_preflight_report = None
        self.confirmed_overwrite = False
        self.overwrite_details = ""
        preflight = _complete_preflight(context.scene, phase="EXPORT")
        self._complete_preflight_key = _export_preflight_key(context.scene)
        self._complete_preflight_report = preflight
        if not preflight.valid:
            _report_preflight_failure(self, preflight)
            return {"CANCELLED"}
        project = context.scene.adaptive_atlas
        validation = preflight.texture_output
        if not validation.valid:
            self.report({"ERROR"}, validation.message)
            return {"CANCELLED"}
        if (
            validation.existing_filepaths
            and project.output_overwrite_policy == "CONFIRM"
        ):
            self.confirmed_overwrite = True
            self.overwrite_details = "\n".join(validation.existing_filepaths)
            return context.window_manager.invoke_props_dialog(
                self,
                width=560,
                title="Replace Existing Atlas Textures?",
                confirm_text="Replace",
                cancel_default=True,
            )
        return self.execute(context)

    def draw(self, context):
        del context
        box = self.layout.box()
        box.label(text="Existing generated outputs will be replaced", icon="ERROR")
        for filepath in self.overwrite_details.splitlines():
            box.label(text=filepath)
        box.label(text="Source and unrelated image paths remain protected.")

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}
        project = context.scene.adaptive_atlas
        if not project.initialized or not project.region_state_json:
            self.report({"ERROR"}, "Initialize the Atlas layout first.")
            return {"CANCELLED"}
        preflight_key = _export_preflight_key(context.scene)
        preflight = None
        if getattr(self, "_complete_preflight_key", None) == preflight_key:
            preflight = getattr(self, "_complete_preflight_report", None)
        if preflight is None:
            preflight = _complete_preflight(context.scene, phase="EXPORT")
        if not preflight.valid:
            _report_preflight_failure(self, preflight)
            return {"CANCELLED"}
        window_manager = context.window_manager
        workspace = getattr(context, "workspace", None)
        progress_begin = getattr(window_manager, "progress_begin", None)
        progress_update = getattr(window_manager, "progress_update", None)
        progress_end = getattr(window_manager, "progress_end", None)
        status_text_set = getattr(workspace, "status_text_set", None)
        try:
            if callable(progress_begin):
                progress_begin(0, 100)
            if callable(status_text_set):
                status_text_set("Adaptive Atlas: saving generated maps…")
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            pass

        def update_progress(done, total, label):
            try:
                if callable(progress_update):
                    progress_update(100.0 * done / max(1, total))
                if callable(status_text_set):
                    status_text_set(
                        f"Adaptive Atlas: {label} ({done}/{max(1, total)})"
                    )
            except (AttributeError, ReferenceError, RuntimeError, TypeError):
                pass

        try:
            with preserve_blender_state(context):
                result = save_generated_maps(
                    project,
                    bpy.data.images,
                    resolve_path=bpy.path.abspath,
                    overwrite=(
                        project.output_overwrite_policy == "OVERWRITE"
                        or self.confirmed_overwrite
                    ),
                    progress_callback=update_progress,
                )
        except Exception as error:
            self.report({"ERROR"}, f"Could not save Atlas textures safely: {error}")
            return {"CANCELLED"}
        finally:
            try:
                if callable(progress_end):
                    progress_end()
                if callable(status_text_set):
                    status_text_set(None)
            except (AttributeError, ReferenceError, RuntimeError, TypeError):
                pass
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        return {"FINISHED"} if result.success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_validate_texture_output(bpy.types.Operator):
    """Validate texture filenames, paths, generated images, and overwrite policy."""

    bl_idname = "adaptive_atlas.validate_texture_output"
    bl_label = "Validate Texture Output"
    bl_description = "Validate selected Atlas texture output without writing files"
    bl_options = {"REGISTER"}

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}
        result = validate_texture_output(
            context.scene.adaptive_atlas,
            bpy.data.images,
            require_generated=True,
            resolve_path=bpy.path.abspath,
        )
        if not result.valid:
            self.report({"ERROR"}, result.message)
            return {"CANCELLED"}
        details = []
        if result.unsaved_channels:
            details.append("unsaved: " + ", ".join(result.unsaved_channels))
        if result.existing_filepaths:
            details.append(f"existing files: {len(result.existing_filepaths)}")
        message = result.message + (" " + "; ".join(details) if details else "")
        self.report({"INFO"}, message)
        return {"FINISHED"}


class ADAPTIVEATLAS_OT_complete_preflight(bpy.types.Operator):
    """Display every significant generation-readiness issue in one report."""

    bl_idname = "adaptive_atlas.complete_preflight"
    bl_label = "Run Complete Preflight"
    bl_description = (
        "Validate project, allocation, objects, materials, images, and UVs without changes"
    )
    bl_options = {"REGISTER"}

    details: StringProperty(
        name="Preflight Details",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    passed: BoolProperty(
        name="Preflight Passed",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )
    summary: StringProperty(
        name="Preflight Summary",
        default="",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    result_items: CollectionProperty(
        type=ADAPTIVEATLAS_PG_preflight_display_item,
        options={"HIDDEN", "SKIP_SAVE"},
    )
    result_index: IntProperty(
        default=0,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def _inspect(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.passed = False
            self.summary = message
            self.details = json.dumps((("PROJECT", "ERROR", message),))
            return
        report = _complete_preflight(context.scene)
        self.passed = report.valid
        self.summary = report.summary
        self.details = json.dumps(tuple(
            (issue.category, issue.severity, issue.display_message)
            for issue in report.issues
        ))

    def invoke(self, context, _event):
        self._inspect(context)
        details = tuple(json.loads(self.details or "[]"))
        rows = []
        if not details:
            rows.append(("All six preflight categories passed.", "PASS", "RESULT"))
        else:
            by_category = {
                category: tuple(item for item in details if item[0] == category)
                for category in PREFLIGHT_CATEGORIES
            }
            for category in PREFLIGHT_CATEGORIES:
                rows.append((category.title(), "INFO", "HEADER"))
                category_details = by_category[category]
                if not category_details:
                    rows.append(("Passed", "PASS", "RESULT"))
                    continue
                rows.extend(
                    (message, severity, "ISSUE")
                    for _category, severity, message in category_details
                )
        _replace_display_items(self.result_items, rows)
        self.result_index = 0
        return context.window_manager.invoke_props_dialog(
            self,
            width=700,
            title="Adaptive Atlas Complete Preflight",
            confirm_text="Close",
        )

    def draw(self, _context):
        layout = self.layout
        header = layout.row()
        header.alert = not self.passed
        header.label(
            text=self.summary,
            icon="CHECKMARK" if self.passed else "ERROR",
        )
        _draw_scrollable_results(
            layout,
            self,
            "result_items",
            "result_index",
        )

    def execute(self, context):
        del context
        level = {"INFO"} if self.passed else {"ERROR"}
        self.report(level, self.summary)
        return {"FINISHED"} if self.passed else {"CANCELLED"}


IMAGE_OPERATOR_CLASSES = (
    ADAPTIVEATLAS_PG_preflight_display_item,
    ADAPTIVEATLAS_UL_preflight_results,
    ADAPTIVEATLAS_OT_set_output_enabled,
    ADAPTIVEATLAS_OT_create_destination_images,
    ADAPTIVEATLAS_OT_generate_atlas_textures,
    ADAPTIVEATLAS_OT_create_final_material,
    ADAPTIVEATLAS_OT_save_generated_map,
    ADAPTIVEATLAS_OT_save_generated_maps,
    ADAPTIVEATLAS_OT_validate_texture_output,
    ADAPTIVEATLAS_OT_complete_preflight,
)
