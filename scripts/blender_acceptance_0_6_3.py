"""Adaptive Atlas 0.6.3 Blender-side acceptance helper.

Run this file from Blender's Text Editor after installing/enabling Adaptive
Atlas 0.6.3. It creates and removes isolated generated images and temporary
files. It does not claim the manual UI checks at the end have passed.
"""

import importlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import tomllib
import uuid

import bpy


live_scene = bpy.context.scene
package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
package = importlib.import_module(package_name)
baking_api = importlib.import_module(f"{package_name}.core.baking")
images_api = importlib.import_module(f"{package_name}.core.images")

save_generated_map = baking_api.save_generated_map
save_generated_maps = baking_api.save_generated_maps
unsaved_generated_channels = baking_api.unsaved_generated_channels
validate_texture_output = baking_api.validate_texture_output
build_atlas_image_plan = images_api.build_atlas_image_plan
create_destination_images = images_api.create_destination_images
mark_destination_generated = images_api.mark_destination_generated


PASSED = 0
FAILED = 0


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        suffix = f" — {detail}" if detail else ""
        print(f"[FAIL] {label}{suffix}")


print("[AUTOMATED BLENDER CHECKS] Adaptive Atlas 0.6.3 — Texture Output Management")
manifest_path = Path(package.__file__).resolve().parent / "blender_manifest.toml"
manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
check("Extension version is 0.6.3", manifest.get("version") == "0.6.3")
token = uuid.uuid4().hex[:10]
atlas_name = f"AA063_{token}"
created_images = []

with tempfile.TemporaryDirectory(prefix="adaptive_atlas_063_") as directory:
    project = SimpleNamespace(
        atlas_name=atlas_name,
        atlas_size=32,
        output_directory=directory,
        region_state_version=1,
        region_state_json='{"version":1,"acceptance":"0.6.3"}',
        output_base_color=True,
        output_roughness=True,
        output_metallic=False,
        output_normal=False,
        output_ao=False,
        output_emission=False,
        output_alpha=False,
        packed_orm=False,
        output_overwrite_policy="CONFIRM",
        output_base_color_filename=f"{atlas_name}_Color",
        output_base_color_format="TIFF",
        output_roughness_filename=f"{atlas_name}_Data",
        output_roughness_format="PNG",
    )
    try:
        plan = build_atlas_image_plan(project)
        destinations = {item.output_id: item for item in plan.destinations}
        check(
            "Formats append channel filename extensions automatically",
            destinations["BASE_COLOR"].filename.endswith("_Color.tif")
            and destinations["BASE_COLOR"].file_format == "TIFF"
            and destinations["ROUGHNESS"].filename.endswith("_Data.png")
            and destinations["ROUGHNESS"].file_format == "PNG",
        )

        creation = create_destination_images(project, bpy.data.images)
        created_images.extend(
            image for name in creation.created_names
            if (image := bpy.data.images.get(name)) is not None
        )
        check("Real Blender destination images are created", creation.success, creation.message)
        for destination in plan.destinations:
            image = bpy.data.images.get(destination.image_name)
            if image is not None:
                image.pixels[0:4] = (0.2, 0.4, 0.6, 1.0)
                image.update()
                mark_destination_generated(image)

        check(
            "Generated images are detected as unsaved",
            unsaved_generated_channels(
                project,
                bpy.data.images,
                resolve_path=bpy.path.abspath,
            ) == ("Base Color", "Roughness"),
        )
        ready = validate_texture_output(
            project,
            bpy.data.images,
            require_generated=True,
            resolve_path=bpy.path.abspath,
        )
        check("Output validation passes before writing", ready.valid, ready.message)

        saved = save_generated_maps(
            project,
            bpy.data.images,
            resolve_path=bpy.path.abspath,
        )
        check(
            "TIFF and PNG Atlas files save through Blender",
            saved.success
            and len(saved.filepaths) == 2
            and all(Path(path).is_file() for path in saved.filepaths),
            saved.message,
        )
        check(
            "Saved generated images no longer report unsaved",
            not unsaved_generated_channels(
                project,
                bpy.data.images,
                resolve_path=bpy.path.abspath,
            ),
        )

        refused = save_generated_map(
            project,
            bpy.data.images,
            "BASE_COLOR",
            resolve_path=bpy.path.abspath,
        )
        check(
            "Existing output is refused without overwrite permission",
            not refused.success and "no file was overwritten" in refused.message,
            refused.message,
        )
        replaced = save_generated_map(
            project,
            bpy.data.images,
            "BASE_COLOR",
            resolve_path=bpy.path.abspath,
            overwrite=True,
        )
        check("Explicit overwrite replaces a managed output", replaced.success, replaced.message)

        collision = bpy.data.images.new(
            f"{atlas_name}_SourceCollision",
            width=1,
            height=1,
            alpha=True,
        )
        created_images.append(collision)
        collision.filepath_raw = replaced.filepath
        protected = save_generated_map(
            project,
            bpy.data.images,
            "BASE_COLOR",
            resolve_path=bpy.path.abspath,
            overwrite=True,
        )
        check(
            "Explicit overwrite still protects source or unrelated images",
            not protected.success and "source or unrelated" in protected.message,
            protected.message,
        )

        project.output_base_color_filename = "../source.tif"
        try:
            build_atlas_image_plan(project)
        except ValueError:
            invalid_rejected = True
        else:
            invalid_rejected = False
        check("Filename paths and traversal are rejected", invalid_rejected)
    except Exception as error:
        check("Isolated Blender 0.6.3 fixture completes", False, str(error))
    finally:
        cleanup_errors = []
        for image in reversed(created_images):
            try:
                if image.name in bpy.data.images:
                    bpy.data.images.remove(image)
            except Exception as error:
                cleanup_errors.append(str(error))
        check("Temporary 0.6.3 images were removed", not cleanup_errors, "; ".join(cleanup_errors))

print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
print("[MANUAL] In OUTPUT MAPS, set a writable Output Directory, choose different PNG/TIFF formats and valid filenames for two generated core maps, then run Validate Texture Output and Save Generated Maps; verify the exact files and channel data in an external image viewer.")
print("[MANUAL] With Overwrite = Never, Confirm, and Overwrite, repeat Save: verify Never refuses, Confirm shows a Replace dialog whose Cancel writes nothing, and Overwrite replaces only Adaptive Atlas output files.")
print("[MANUAL] Generate textures without saving, then Generate again: verify the unsaved-image warning appears and Cancel preserves the current in-memory Atlas pixels.")
print("[MANUAL] Point an unrelated/source Blender image at an intended Atlas output path and verify saving refuses it even when Overwrite is selected.")
print("[MANUAL] Save/reopen the .blend and verify Output Directory, overwrite policy, filenames, formats, hierarchy, allocations, locks, UVs, final material, and output objects remain unchanged; updating alone must not generate or save anything.")
