"""Blender operator and project-level backend for AdaptiveAtlasUV generation."""

from __future__ import annotations

import bpy

from ..core.uv_generation import (
    ADAPTIVE_ATLAS_UV_NAME,
    UVGenerationError,
    apply_uv_generation_plans,
    build_object_uv_generation_plan,
)
from ..editor.analysis import validate_atlas_project
from ..utils.failure_recovery import preserve_blender_state


def participating_mesh_objects(scene) -> tuple:
    return tuple(
        obj
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
    )


def generate_scene_adaptive_atlas_uvs(scene):
    """Validate the master layout, then generate for every participant."""
    report = validate_atlas_project(scene)
    if not report.valid:
        raise UVGenerationError("Atlas validation failed: " + report.issues[0].message)
    objects = participating_mesh_objects(scene)
    if not objects:
        raise UVGenerationError("No participating mesh objects to generate.")
    atlas_size = int(scene.adaptive_atlas.atlas_size)
    plans = tuple(
        build_object_uv_generation_plan(obj, atlas_size)
        for obj in objects
    )
    return apply_uv_generation_plans(plans)


class ADAPTIVEATLAS_OT_generate_uvs(bpy.types.Operator):
    """Generate each participant's dedicated Atlas UV from its Source UV."""

    bl_idname = "adaptive_atlas.generate_uvs"
    bl_label = "Generate AdaptiveAtlasUV"
    bl_description = (
        "Create or rebuild AdaptiveAtlasUV for every participating object "
        "from its explicit Source UV and assigned Atlas region"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return (
            getattr(context, "scene", None) is not None
            and hasattr(context.scene, "adaptive_atlas")
        )

    def execute(self, context):
        try:
            with preserve_blender_state(context):
                result = generate_scene_adaptive_atlas_uvs(context.scene)
        except UVGenerationError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        except Exception as error:
            self.report({"ERROR"}, f"AdaptiveAtlasUV generation failed safely: {error}")
            return {"CANCELLED"}
        noun = "object" if result.generated_count == 1 else "objects"
        self.report(
            {"INFO"},
            f"Generated {ADAPTIVE_ATLAS_UV_NAME} for "
            f"{result.generated_count} {noun}.",
        )
        return {"FINISHED"}


UV_OPERATOR_CLASSES = (ADAPTIVEATLAS_OT_generate_uvs,)
