"""Self-contained Blender acceptance helper for Adaptive Atlas 0.5.0.

Run from Blender's Text Editor with Adaptive Atlas enabled. The automated
section creates isolated data, checks three mixed Base Color allocations,
partial-source cancellation/continuation, deterministic regeneration, source
preservation, and a real PNG save. It never saves or replaces the open .blend.
The remaining live UI and save/reopen checks are printed separately.
"""

from __future__ import annotations

from array import array
import importlib
from pathlib import Path
import shutil
import tempfile
import tomllib
import uuid

import bpy


PASSED = 0
FAILED = 0
PREFIX = "AA_050_CheckpointC"


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))


def image_values(width, height, tint):
    values = array("f")
    for y in range(height):
        v = 0.0 if height == 1 else y / (height - 1)
        for x in range(width):
            u = 0.0 if width == 1 else x / (width - 1)
            values.extend((tint[0] * u, tint[1] * v, tint[2] * (1.0 - u), 0.3))
    return values


def read_pixels(image):
    values = array("f", [0.0]) * (int(image.size[0]) * int(image.size[1]) * 4)
    image.pixels.foreach_get(values)
    return values


def uv_coordinates(layer):
    values = getattr(layer, "uv", None)
    if values is not None:
        return tuple(tuple(item.vector) for item in values)
    return tuple(tuple(item.uv) for item in layer.data)


def set_uv_coordinates(layer, coordinates):
    values = getattr(layer, "uv", None)
    if values is not None:
        for item, coordinate in zip(values, coordinates):
            item.vector = coordinate
    else:
        for item, coordinate in zip(layer.data, coordinates):
            item.uv = coordinate


def create_object(scene, name, resolution, image):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (),
        ((0, 1, 2, 3),),
    )
    source = mesh.uv_layers.new(name="SourceUV", do_init=False)
    set_uv_coordinates(
        source,
        ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
    )
    if hasattr(mesh.uv_layers, "active_render_index"):
        mesh.uv_layers.active_render_index = 0
    else:
        source.active_render = True

    material = bpy.data.materials.new(f"{name}_Material")
    material.use_nodes = True
    tree = material.node_tree
    principled = next(
        node for node in tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.name = "Base Color Source"
    texture.image = image
    link = tree.links.new(texture.outputs["Color"], principled.inputs["Base Color"])
    mesh.materials.append(material)

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.adaptive_atlas.enabled = True
    obj.adaptive_atlas.allocation_id = f"aa-050-{uuid.uuid4().hex}"
    obj.adaptive_atlas.requested_resolution = resolution
    obj.adaptive_atlas.source_uv_layer = "SourceUV"
    return obj, mesh, material, texture, principled, link


def region_pixels(image, allocation):
    atlas_width = int(image.size[0])
    pixels = read_pixels(image)
    region = array("f")
    for local_y in range(allocation.assigned_height):
        start = (
            (allocation.assigned_y + local_y) * atlas_width
            + allocation.assigned_x
        ) * 4
        region.extend(pixels[start:start + allocation.assigned_width * 4])
    return region


def region_is_default(image, allocation, default=(0.0, 0.0, 0.0, 1.0)):
    pixels = region_pixels(image, allocation)
    return all(
        all(abs(pixels[index + channel] - default[channel]) <= 1.0e-6 for channel in range(4))
        for index in range(0, len(pixels), 4)
    )


def context_signature():
    view_layer = getattr(bpy.context, "view_layer", None)
    active = None if view_layer is None else view_layer.objects.active
    return (
        bpy.context.scene,
        active,
        tuple(sorted(int(obj.as_pointer()) for obj in getattr(bpy.context, "selected_objects", ()))),
        bpy.context.scene.render.engine,
    )


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    baking = importlib.import_module(f"{package_name}.core.baking")
    constants = importlib.import_module(f"{package_name}.core.constants")
    properties = importlib.import_module(f"{package_name}.properties")
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    project_ops = importlib.import_module(f"{package_name}.operators")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )
    check("Extension version is 0.5.0", manifest.get("version") == "0.5.0")
    check("Persistent project schema remains version 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    token = uuid.uuid4().hex[:8]
    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    output_directory = tempfile.mkdtemp(prefix="adaptive_atlas_050_")
    cleanup_errors = []
    try:
        scene = bpy.data.scenes.new(f"{PREFIX}_Scene_{token}")
        project = scene.adaptive_atlas
        project.atlas_name = f"{PREFIX}_{token}"
        project.atlas_size = constants.ATLAS_SIZE_OPTIONS[0]
        project.default_cell_size = 128
        project.minimum_region_size = 32
        project.output_directory = output_directory
        project.output_base_color = True
        project.output_roughness = True
        project.output_normal = True
        project.packed_orm = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Isolated master layout initializes", initialized, message)

        specifications = (
            ("LargeAllocation", 128, 8, (1.0, 0.4, 0.2)),
            ("MediumAllocation", 64, 64, (0.2, 1.0, 0.4)),
            ("SmallAllocation", 32, 128, (0.4, 0.2, 1.0)),
        )
        records = []
        source_pixels = {}
        source_uvs = {}
        for label, resolution, source_size, tint in specifications:
            image = bpy.data.images.new(
                f"{PREFIX}_{label}_Image_{token}",
                width=source_size,
                height=source_size,
                alpha=True,
                float_buffer=False,
                is_data=False,
                tiled=False,
            )
            values = image_values(source_size, source_size, tint)
            image.pixels.foreach_set(values)
            image.update()
            images.append(image)
            source_pixels[image.name] = tuple(read_pixels(image))
            record = create_object(
                scene,
                f"{PREFIX}_{label}_{token}",
                resolution,
                image,
            )
            obj, mesh, material, texture, principled, link = record
            objects.append(obj)
            meshes.append(mesh)
            materials.append(material)
            source_uvs[obj.name] = uv_coordinates(mesh.uv_layers["SourceUV"])
            records.append(record)

        packed, message = allocation_ops.run_scene_pack(scene)
        check("Three differently sized objects pack", packed, message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check("AdaptiveAtlasUV is generated for all three objects", uv_result.generated_count == 3)

        layout_before = project.region_state_json
        allocations_before = tuple(
            (
                obj.adaptive_atlas.assigned_region_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
                obj.adaptive_atlas.locked,
            )
            for obj in objects
        )
        context_before = context_signature()
        first = baking.generate_base_color_atlas(project, objects, bpy.data.images)
        destination = bpy.data.images.get(f"{project.atlas_name}_BaseColor")
        if destination is not None:
            images.append(destination)
        check("Complete Base Color generation succeeds", first.success, first.message)
        check(
            "Generated image is retained for .blend save/reopen",
            destination is not None and destination.use_fake_user,
        )
        check(
            "Only Base Color is generated",
            destination is not None
            and bpy.data.images.get(f"{project.atlas_name}_Roughness") is None
            and bpy.data.images.get(f"{project.atlas_name}_Normal") is None
            and bpy.data.images.get(f"{project.atlas_name}_ORM") is None,
        )
        first_pixels = tuple(read_pixels(destination))
        check(
            "All three differently sized owned regions receive texture data",
            all(not region_is_default(destination, obj.adaptive_atlas) for obj in objects),
        )
        check(
            "Generation preserves layout and allocations",
            project.region_state_json == layout_before
            and allocations_before == tuple(
                (
                    obj.adaptive_atlas.assigned_region_id,
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                    obj.adaptive_atlas.locked,
                )
                for obj in objects
            ),
        )
        check(
            "Generation preserves source images and Source UVs",
            all(tuple(read_pixels(image)) == source_pixels[image.name] for image in images if image.name in source_pixels)
            and all(
                uv_coordinates(obj.data.uv_layers["SourceUV"]) == source_uvs[obj.name]
                for obj in objects
            ),
        )

        missing_obj, _mesh, missing_material, texture, principled, link = records[1]
        missing_material.node_tree.links.remove(link)
        before_cancel = tuple(read_pixels(destination))
        cancelled = baking.generate_base_color_atlas(project, objects, bpy.data.images)
        check(
            "Missing Base Color source requires confirmation and names the object/channel",
            not cancelled.success
            and cancelled.confirmation_required
            and missing_obj.name in cancelled.message
            and "Base Color" in cancelled.message,
            cancelled.message,
        )
        check(
            "Unconfirmed/cancelled partial generation changes no destination pixels",
            tuple(read_pixels(destination)) == before_cancel,
        )

        continued = baking.generate_base_color_atlas(
            project,
            objects,
            bpy.data.images,
            allow_missing_sources=True,
        )
        check(
            "Confirmed generation transfers available sources only",
            continued.success
            and continued.transferred_count == 2
            and len(continued.missing_sources) == 1,
            continued.message,
        )
        check(
            "Missing region uses the defined background instead of invented material data",
            region_is_default(destination, missing_obj.adaptive_atlas),
        )
        check(
            "Valid regions remain generated during partial transfer",
            all(
                not region_is_default(destination, obj.adaptive_atlas)
                for obj in objects if obj is not missing_obj
            ),
        )

        missing_material.node_tree.links.new(
            texture.outputs["Color"],
            principled.inputs["Base Color"],
        )
        regenerated = baking.generate_base_color_atlas(project, objects, bpy.data.images)
        check(
            "Restored sources regenerate deterministically",
            regenerated.success and tuple(read_pixels(destination)) == first_pixels,
            regenerated.message,
        )

        saved = baking.save_base_color_atlas(
            project,
            bpy.data.images,
            resolve_path=bpy.path.abspath,
        )
        check(
            "Base Color Atlas saves to a real PNG file",
            saved.success
            and Path(saved.filepath).is_file()
            and Path(saved.filepath).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n",
            saved.message,
        )
        second_save = baking.save_base_color_atlas(
            project,
            bpy.data.images,
            resolve_path=bpy.path.abspath,
        )
        check(
            "Checkpoint save refuses implicit overwrite",
            not second_save.success and "no file was overwritten" in second_save.message,
            second_save.message,
        )
        check("Blender context remains unchanged", context_signature() == context_before)
    except Exception as error:
        check("Isolated Blender 0.5.0 fixture completes", False, str(error))
    finally:
        for obj in reversed(objects):
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(str(error))
        for material in reversed(materials):
            try:
                bpy.data.materials.remove(material)
            except Exception as error:
                cleanup_errors.append(str(error))
        for image in reversed(images):
            try:
                if bpy.data.images.get(image.name) is not None:
                    bpy.data.images.remove(image)
            except Exception as error:
                cleanup_errors.append(str(error))
        for mesh in reversed(meshes):
            try:
                bpy.data.meshes.remove(mesh)
            except Exception as error:
                cleanup_errors.append(str(error))
        if scene is not None:
            try:
                bpy.data.scenes.remove(scene)
            except Exception as error:
                cleanup_errors.append(str(error))
        try:
            shutil.rmtree(output_directory)
        except Exception as error:
            cleanup_errors.append(str(error))

    check("Temporary Checkpoint C fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] Open an accepted 0.4.3 .blend and confirm hierarchy, ownership, locks, "
        "requested resolutions, Source UVs, AdaptiveAtlasUV, materials, and Output Map selections are unchanged."
    )
    print(
        "[MANUAL] In the N-panel confirm the inactive ORM button is absent; Roughness, "
        "Metallic, and Normal controls remain configuration-only and generate no texture data."
    )
    print(
        "[MANUAL] Allocate objects where one lacks image-backed Base Color, click Generate "
        "Atlas Textures, and verify the dialog identifies Base Color plus the missing object; "
        "test Cancel once and Continue once."
    )
    print(
        "[MANUAL] Inspect the generated Base Color image, save it with Save Base Color Atlas, "
        "then save/reopen the .blend and regenerate; confirm the layout, source assets, and image remain usable."
    )


if __name__ == "__main__":
    main()
