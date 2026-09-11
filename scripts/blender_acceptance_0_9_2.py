"""Self-contained Blender acceptance helper for Adaptive Atlas 0.9.2.

Run from Blender's Scripting workspace after installing/enabling the extension.
The helper uses an isolated temporary Scene, prints [PASS]/[FAIL] results, and
does not claim the separate manual UI checks have passed.
"""

from array import array
import importlib
from pathlib import Path
import tempfile
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_092"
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


def categories(report):
    return {issue.category for issue in report.issues}


def create_source_image(name, tracked):
    image = bpy.data.images.new(
        name, width=4, height=4, alpha=True,
        float_buffer=False, is_data=False, tiled=False,
    )
    image.pixels.foreach_set(array("f", (0.2, 0.4, 0.7, 1.0)) * 16)
    image.update()
    tracked.append(image)
    return image


def create_material(name, image, tracked):
    material = bpy.data.materials.new(name)
    tracked.append(material)
    material.use_nodes = True
    tree = material.node_tree
    principled = next(
        node for node in tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.name = "Base Color Source"
    texture.image = image
    tree.links.new(texture.outputs["Color"], principled.inputs["Base Color"])
    return material


def create_object(scene, name, material, tracked_objects, tracked_meshes):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    tracked_meshes.append(mesh)
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
         (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (), ((0, 1, 2, 3),),
    )
    mesh.update()
    source = mesh.uv_layers.new(name="SourceUV", do_init=False)
    for item, coordinate in zip(
        source.data,
        ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
    ):
        item.uv = coordinate
    source.active_render = True
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    tracked_objects.append(obj)
    scene.collection.objects.link(obj)
    data = obj.adaptive_atlas
    data.enabled = True
    data.allocation_id = f"aa-092-{uuid.uuid4().hex}"
    data.requested_resolution = 128
    data.source_uv_layer = "SourceUV"
    return obj


def operator_is_registered():
    resolver = getattr(bpy.types.Operator, "bl_rna_get_subclass_py", None)
    if not callable(resolver):
        return False
    operator_type = resolver("ADAPTIVE_ATLAS_OT_complete_preflight", None)
    return (
        operator_type is not None
        and getattr(operator_type, "bl_idname", "")
        == "adaptive_atlas.complete_preflight"
    )


def main():
    live_scene = bpy.context.scene
    live_window = getattr(bpy.context, "window", None)
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    baking = importlib.import_module(f"{package_name}.core.baking")
    constants = importlib.import_module(f"{package_name}.core.constants")
    images_api = importlib.import_module(f"{package_name}.core.images")
    preflight_api = importlib.import_module(f"{package_name}.editor.preflight")
    project_ops = importlib.import_module(f"{package_name}.operators")
    properties = importlib.import_module(f"{package_name}.properties")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )

    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    cleanup_errors = []
    token = uuid.uuid4().hex[:8]
    with tempfile.TemporaryDirectory(prefix="adaptive_atlas_092_") as output_directory:
        try:
            print("\n=== 0.9.2 — COMPLETE PREFLIGHT ===")
            check("Extension version is 0.9.2", manifest.get("version") == "0.9.2")
            check("Project schema remains 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)
            check("Complete Preflight operator is registered", operator_is_registered())

            scene = bpy.data.scenes.new(f"{PREFIX}_Scene_{token}")
            if live_window is not None:
                live_window.scene = scene
            project = scene.adaptive_atlas
            project.atlas_name = f"{PREFIX}_{token}"
            project.atlas_size = constants.ATLAS_SIZE_OPTIONS[0]
            project.default_cell_size = 128
            project.minimum_region_size = 32
            project.output_directory = output_directory
            for definition in images_api.CHANNEL_DEFINITIONS:
                setattr(project, definition.property_name, definition.channel == "BASE_COLOR")
            project.packed_orm = False
            initialized, message = project_ops.initialize_atlas_project(scene)
            check("Atlas initializes", initialized, message)

            source_image = create_source_image(f"{PREFIX}_Source_{token}", images)
            material = create_material(f"{PREFIX}_Material_{token}", source_image, materials)
            obj = create_object(
                scene, f"{PREFIX}_Object_{token}", material, objects, meshes,
            )
            packed, message = allocation_ops.run_scene_pack(scene)
            check("Fixture allocation packs", packed, message)
            uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
            check("Fixture AdaptiveAtlasUV generates", uv_result.generated_count == 1)

            hierarchy_before = project.region_state_json
            source_before = tuple(tuple(item.uv) for item in obj.data.uv_layers["SourceUV"].data)
            report = preflight_api.run_complete_preflight(
                scene, bpy.data.images, resolve_path=bpy.path.abspath,
            )
            check("Valid generation preflight passes", report.valid, report.summary)
            check(
                "All six categories are part of the report contract",
                preflight_api.PREFLIGHT_CATEGORIES
                == ("PROJECT", "ALLOCATION", "OBJECT", "MATERIAL", "IMAGE", "UV"),
            )
            check("Preflight does not mutate the hierarchy", project.region_state_json == hierarchy_before)
            check(
                "Preflight does not mutate Source UV",
                source_before == tuple(tuple(item.uv) for item in obj.data.uv_layers["SourceUV"].data),
            )

            generated = baking.generate_atlas_textures(
                project, (obj,), bpy.data.images, channels=("BASE_COLOR",),
            )
            check("Texture fixture generates", generated.success, generated.message)
            export_report = preflight_api.run_complete_preflight(
                scene, bpy.data.images, phase="EXPORT", resolve_path=bpy.path.abspath,
            )
            check("Export preflight accepts current generated output", export_report.valid, export_report.summary)

            target = obj.data.uv_layers["AdaptiveAtlasUV"]
            original_uv = tuple(target.data[0].uv)
            target.data[0].uv = (original_uv[0] + 0.01, original_uv[1])
            stale = preflight_api.run_complete_preflight(
                scene, bpy.data.images, resolve_path=bpy.path.abspath,
            )
            check(
                "Stale AdaptiveAtlasUV is a blocking UV failure",
                not stale.valid and "UV" in categories(stale),
                stale.summary,
            )
            target.data[0].uv = original_uv

            saved_directory = project.output_directory
            project.output_directory = ""
            bad_path = preflight_api.run_complete_preflight(scene, bpy.data.images)
            check(
                "Invalid output path is reported as a Project failure",
                not bad_path.valid and "PROJECT" in categories(bad_path),
                bad_path.summary,
            )
            project.output_directory = saved_directory

            saved_uuid = obj.adaptive_atlas.allocation_id
            obj.adaptive_atlas.allocation_id = ""
            bad_owner = preflight_api.run_complete_preflight(
                scene, bpy.data.images, resolve_path=bpy.path.abspath,
            )
            check(
                "Broken ownership reports Object and Allocation failures together",
                not bad_owner.valid
                and {"OBJECT", "ALLOCATION"}.issubset(categories(bad_owner)),
                bad_owner.summary,
            )
            obj.adaptive_atlas.allocation_id = saved_uuid

            source_image.colorspace_settings.name = "Non-Color"
            source_image.colorspace_settings.is_data = True
            image_warning = preflight_api.run_complete_preflight(
                scene, bpy.data.images, resolve_path=bpy.path.abspath,
            )
            check(
                "Channel-type mismatch is surfaced as confirmable Image readiness",
                "IMAGE" in categories(image_warning) and image_warning.confirmation_required,
                image_warning.summary,
            )
            source_image.colorspace_settings.name = "sRGB"
            source_image.colorspace_settings.is_data = False

            saved_hierarchy = project.region_state_json
            project.region_state_json = "not valid json"
            bad_hierarchy = preflight_api.run_complete_preflight(
                scene, bpy.data.images, resolve_path=bpy.path.abspath,
            )
            check(
                "Broken hierarchy is reported before generation",
                not bad_hierarchy.valid and "ALLOCATION" in categories(bad_hierarchy),
                bad_hierarchy.summary,
            )
            project.region_state_json = saved_hierarchy
        except Exception as error:
            check("0.9.2 acceptance fixture completes", False, str(error))
        finally:
            if live_window is not None and scene is not None and live_window.scene is scene:
                live_window.scene = live_scene
            for obj in tuple(bpy.data.objects):
                if PREFIX in obj.name:
                    try:
                        bpy.data.objects.remove(obj, do_unlink=True)
                    except Exception as error:
                        cleanup_errors.append(f"object {obj.name}: {error}")
            for material in tuple(bpy.data.materials):
                if PREFIX in material.name:
                    try:
                        bpy.data.materials.remove(material, do_unlink=True)
                    except Exception as error:
                        cleanup_errors.append(f"material {material.name}: {error}")
            for mesh in tuple(bpy.data.meshes):
                if PREFIX in mesh.name:
                    try:
                        bpy.data.meshes.remove(mesh)
                    except Exception as error:
                        cleanup_errors.append(f"mesh {mesh.name}: {error}")
            for image in tuple(bpy.data.images):
                if PREFIX in image.name:
                    try:
                        bpy.data.images.remove(image)
                    except Exception as error:
                        cleanup_errors.append(f"image {image.name}: {error}")
            if scene is not None:
                try:
                    bpy.data.scenes.remove(scene)
                except Exception as error:
                    cleanup_errors.append(f"scene {scene.name}: {error}")

    check("Temporary acceptance fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"\n[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print("[MANUAL] In the Adaptive Atlas N-panel, click Run Complete Preflight and confirm the dialog groups all current issues under Project, Allocation, Object, Material, Image, and UV headings.")
    print("[MANUAL] With two deliberate failures present, click Generate Atlas Textures and confirm generation is blocked before any destination pixels change and the operator report names every blocking failure.")
    print("[MANUAL] Repair the failures, generate, then make AdaptiveAtlasUV stale and confirm Save Generated Maps is blocked until the UV is regenerated.")


if __name__ == "__main__":
    main()
