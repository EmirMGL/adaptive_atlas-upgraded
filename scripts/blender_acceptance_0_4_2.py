"""Self-contained Blender acceptance helper for Adaptive Atlas 0.4.2.

Run from Blender's Text Editor with Adaptive Atlas enabled. Automated checks
use an isolated Scene and temporary empty images. They verify saved output
configuration, schema-4 upgrade preservation, destination planning/creation,
one-layout metadata, defaults, color/data interpretation, ORM dependencies,
collision safety, and cleanup. Live N-panel interaction remains manual.
"""

from __future__ import annotations

import importlib
from pathlib import Path
import tomllib
import uuid

import bpy


PASSED = 0
FAILED = 0
FIXTURE_PREFIX = "AA_042_Image_System"


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))


def datablock_identity(collection):
    return tuple(sorted(int(item.as_pointer()) for item in collection))


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    properties = importlib.import_module(f"{package_name}.properties")
    operators = importlib.import_module(f"{package_name}.operators")
    images_module = importlib.import_module(f"{package_name}.core.images")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )
    check("Extension version is 0.5.0", manifest.get("version") == "0.5.0")
    check("Persistent project schema is version 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    token = uuid.uuid4().hex[:8]
    scene = None
    created_images = []
    cleanup_errors = []
    materials_before = datablock_identity(bpy.data.materials)
    objects_before = datablock_identity(bpy.data.objects)
    try:
        scene = bpy.data.scenes.new(f"{FIXTURE_PREFIX}_Scene_{token}")
        project = scene.adaptive_atlas
        project.atlas_name = f"{FIXTURE_PREFIX}_{token}"
        project.atlas_size = 512
        project.default_cell_size = 256
        project.minimum_region_size = 32
        project.output_directory = "//atlas_outputs"
        success, message = operators.initialize_atlas_project(scene)
        check("Isolated master layout initializes", success, message)

        project.output_base_color = True
        project.output_roughness = True
        project.output_metallic = False
        project.output_normal = False
        project.output_ao = False
        project.output_emission = False
        project.output_alpha = False
        project.packed_orm = False
        hierarchy_before = project.region_state_json
        settings_before = (
            project.atlas_size,
            project.default_cell_size,
            project.minimum_region_size,
        )
        project.project_data_schema_version = 4
        migrated, migration_message = properties.migrate_project_schema(scene)
        check(
            "Schema 4 upgrades to 5 without changing master layout/settings",
            migrated
            and project.project_data_schema_version == 5
            and project.region_state_json == hierarchy_before
            and settings_before
            == (project.atlas_size, project.default_cell_size, project.minimum_region_size),
            migration_message,
        )

        plan = images_module.build_atlas_image_plan(project)
        check(
            "Only selected standalone outputs are planned",
            tuple(item.output_id for item in plan.destinations)
            == ("BASE_COLOR", "ROUGHNESS"),
        )
        result = images_module.create_destination_images(project, bpy.data.images)
        created_images.extend(
            bpy.data.images.get(name) for name in result.created_names
            if bpy.data.images.get(name) is not None
        )
        destinations = tuple(bpy.data.images.get(item.image_name) for item in plan.destinations)
        check("Selected destination images are created", result.success, result.message)
        check(
            "Every destination uses the exact 512 square master size",
            all(image is not None and tuple(image.size[:2]) == (512, 512) for image in destinations),
        )
        check(
            "Color/data interpretation and channel defaults are applied",
            destinations[0] is not None
            and not destinations[0].colorspace_settings.is_data
            and tuple(destinations[0].generated_color) == (0.0, 0.0, 0.0, 1.0)
            and destinations[1] is not None
            and destinations[1].colorspace_settings.is_data
            and tuple(destinations[1].generated_color) == (1.0, 1.0, 1.0, 1.0),
        )
        check(
            "Destination metadata references the same authoritative layout",
            all(
                image.get(images_module.LAYOUT_IMAGE_KEY) == plan.layout_identity
                for image in destinations
            ),
        )
        repeat = images_module.create_destination_images(project, bpy.data.images)
        check(
            "Repeated creation reuses managed destinations without numeric duplicates",
            repeat.success
            and not repeat.created_names
            and len(repeat.reused_names) == 2
            and bpy.data.images.get(f"{project.atlas_name}_BaseColor.001") is None,
            repeat.message,
        )

        project.output_base_color = False
        project.output_roughness = False
        project.packed_orm = True
        orm_plan = images_module.build_atlas_image_plan(project)
        channel_metadata = {item.channel: item for item in orm_plan.channels}
        check(
            "ORM marks AO/Roughness/Metallic as internal dependencies only",
            tuple(item.output_id for item in orm_plan.destinations) == ("ORM",)
            and all(channel_metadata[channel].generated for channel in images_module.ORM_SOURCE_CHANNELS)
            and all(
                not channel_metadata[channel].standalone_export
                for channel in images_module.ORM_SOURCE_CHANNELS
            ),
        )
        orm_result = images_module.create_destination_images(project, bpy.data.images)
        created_images.extend(
            bpy.data.images.get(name) for name in orm_result.created_names
            if bpy.data.images.get(name) is not None
        )
        orm_image = bpy.data.images.get(f"{project.atlas_name}_ORM")
        check(
            "ORM creates one non-color packed destination without standalone dependencies",
            orm_result.success
            and orm_image is not None
            and orm_image.colorspace_settings.is_data
            and bpy.data.images.get(f"{project.atlas_name}_AO") is None
            and bpy.data.images.get(f"{project.atlas_name}_Metallic") is None,
            orm_result.message,
        )

        project.packed_orm = False
        project.output_normal = True
        foreign_name = f"{project.atlas_name}_Normal"
        foreign = bpy.data.images.new(foreign_name, width=512, height=512)
        created_images.append(foreign)
        foreign_pointer = int(foreign.as_pointer())
        collision = images_module.create_destination_images(project, bpy.data.images)
        check(
            "Foreign same-name images are rejected without overwrite or numeric duplicate",
            not collision.success
            and int(bpy.data.images.get(foreign_name).as_pointer()) == foreign_pointer
            and not foreign.get(images_module.MANAGED_IMAGE_KEY, False)
            and bpy.data.images.get(f"{foreign_name}.001") is None,
            collision.message,
        )
        check(
            "Image setup creates no objects/materials and does not mutate layout",
            datablock_identity(bpy.data.materials) == materials_before
            and datablock_identity(bpy.data.objects) == objects_before
            and project.region_state_json == hierarchy_before,
        )
    except Exception as error:
        check("Isolated Blender 0.4.2 image fixture completes", False, str(error))
    finally:
        seen = set()
        for image in reversed(created_images):
            if image is None or int(image.as_pointer()) in seen:
                continue
            seen.add(int(image.as_pointer()))
            try:
                bpy.data.images.remove(image)
            except Exception as error:
                cleanup_errors.append(str(error))
        if scene is not None:
            try:
                bpy.data.scenes.remove(scene)
            except Exception as error:
                cleanup_errors.append(str(error))

    check("Temporary image-system fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] Open an accepted 0.4.1 project. Confirm hierarchy, ownership, "
        "locks, requested resolutions, Source UV, AdaptiveAtlasUV, and materials are unchanged."
    )
    print(
        "[MANUAL] In the N-panel, toggle every OUTPUT MAP and ORM button. Confirm "
        "each enabled selection is visibly lit/depressed and disabled selections are not."
    )
    print(
        "[MANUAL] Select only Base Color and Roughness, click Create Destination "
        "Images, and confirm only <Atlas>_BaseColor and <Atlas>_Roughness appear at Atlas Size."
    )
    print(
        "[MANUAL] Enable ORM alone and confirm only <Atlas>_ORM is added; save/reopen "
        "and confirm output selections persist. No texture transfer or saving should occur."
    )


if __name__ == "__main__":
    main()
