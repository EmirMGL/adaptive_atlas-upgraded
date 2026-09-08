"""Self-contained Blender acceptance helper for Adaptive Atlas 0.4.3.

Run from Blender's Text Editor with Adaptive Atlas enabled. Automated checks
create an isolated atlas with three allocated meshes and Base Color sources
that are smaller than, equal to, and larger than their owned regions. The
script verifies actual Blender image-buffer transfer, exact region isolation,
deterministic regeneration, source preservation, and failure cleanup. The
short visual/UI checks remain explicitly manual.
"""

from __future__ import annotations

from array import array
import importlib
from pathlib import Path
import tomllib
import uuid

import bpy


PASSED = 0
FAILED = 0
PREFIX = "AA_043_BaseColor"


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))


def rgba_image_values(width, height, tint):
    """Create an asymmetric bottom-left-origin gradient for orientation checks."""
    values = array("f")
    for y in range(height):
        v = 0.0 if height == 1 else y / (height - 1)
        for x in range(width):
            u = 0.0 if width == 1 else x / (width - 1)
            values.extend((tint[0] * u, tint[1] * v, tint[2] * (1.0 - u), 0.25))
    return values


def read_pixels(image):
    values = array("f", [0.0]) * (int(image.size[0]) * int(image.size[1]) * 4)
    image.pixels.foreach_get(values)
    return values


def stored_reference_pixels(name, width, height, values, template, tracked_images):
    """Round expected floats through Blender's destination storage format."""
    reference = bpy.data.images.new(
        name,
        width=width,
        height=height,
        alpha=True,
        float_buffer=bool(getattr(template, "is_float", False)),
        is_data=bool(template.colorspace_settings.is_data),
        tiled=False,
    )
    tracked_images.append(reference)
    reference.pixels.foreach_set(values)
    reference.update()
    return read_pixels(reference)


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


def create_object(scene, name, resolution, image, *, source_coordinates=None):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (),
        ((0, 1, 2, 3),),
    )
    source = mesh.uv_layers.new(name="SourceUV", do_init=False)
    if source_coordinates is None:
        source_coordinates = (
            (0.0, 0.0),
            (1.0, 0.0),
            (1.0, 1.0),
            (0.0, 1.0),
        )
    set_uv_coordinates(source, source_coordinates)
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
    tree.links.new(texture.outputs["Color"], principled.inputs["Base Color"])
    mesh.materials.append(material)

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.adaptive_atlas.enabled = True
    obj.adaptive_atlas.allocation_id = f"aa-043-{uuid.uuid4().hex}"
    obj.adaptive_atlas.requested_resolution = resolution
    obj.adaptive_atlas.source_uv_layer = "SourceUV"
    return obj, mesh, material


def context_signature():
    view_layer = getattr(bpy.context, "view_layer", None)
    active = None if view_layer is None else view_layer.objects.active
    return (
        bpy.context.scene,
        active,
        tuple(sorted(int(obj.as_pointer()) for obj in getattr(bpy.context, "selected_objects", ()))),
        None if active is None else active.mode,
        bpy.context.scene.render.engine,
    )


def region_pixels(image, allocation):
    atlas_width = int(image.size[0])
    all_pixels = read_pixels(image)
    region = array("f")
    for local_y in range(allocation.assigned_height):
        start = (
            (allocation.assigned_y + local_y) * atlas_width
            + allocation.assigned_x
        ) * 4
        end = start + allocation.assigned_width * 4
        region.extend(all_pixels[start:end])
    return region


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    baking = importlib.import_module(f"{package_name}.core.baking")
    constants = importlib.import_module(f"{package_name}.core.constants")
    image_system = importlib.import_module(f"{package_name}.core.images")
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
    source_images = []
    destination_images = []
    cleanup_errors = []
    try:
        scene = bpy.data.scenes.new(f"{PREFIX}_Scene_{token}")
        project = scene.adaptive_atlas
        project.atlas_name = f"{PREFIX}_{token}"
        project.atlas_size = constants.ATLAS_SIZE_OPTIONS[0]
        atlas_size = int(project.atlas_size)
        project.default_cell_size = 128
        project.minimum_region_size = 32
        project.output_base_color = True
        project.output_roughness = True
        project.output_normal = True
        project.output_metallic = False
        project.output_ao = False
        project.output_emission = False
        project.output_alpha = False
        project.packed_orm = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Isolated master layout initializes", initialized, message)

        specifications = (
            ("SmallSource", 128, 8, (1.0, 0.5, 0.25)),
            ("EqualSource", 64, 64, (0.25, 1.0, 0.5)),
            ("LargeSource", 32, 128, (0.5, 0.25, 1.0)),
        )
        source_snapshots = {}
        graph_snapshots = {}
        source_uv_snapshots = {}
        for label, resolution, image_size, tint in specifications:
            image = bpy.data.images.new(
                f"{PREFIX}_{label}_Image_{token}",
                width=image_size,
                height=image_size,
                alpha=True,
                float_buffer=False,
                is_data=False,
                tiled=False,
            )
            pixels = rgba_image_values(image_size, image_size, tint)
            image.pixels.foreach_set(pixels)
            image.update()
            source_images.append(image)
            source_snapshots[image.name] = tuple(read_pixels(image))

            source_coordinates = (
                ((0.1, 0.2), (0.3, 0.2), (0.3, 0.4), (0.1, 0.4))
                if label == "SmallSource"
                else None
            )
            obj, mesh, material = create_object(
                scene,
                f"{PREFIX}_{label}_{token}",
                resolution,
                image,
                source_coordinates=source_coordinates,
            )
            objects.append(obj)
            meshes.append(mesh)
            materials.append(material)
            source_uv_snapshots[obj.name] = uv_coordinates(mesh.uv_layers["SourceUV"])
            graph_snapshots[material.name] = (
                tuple(int(node.as_pointer()) for node in material.node_tree.nodes),
                tuple(int(link.as_pointer()) for link in material.node_tree.links),
            )

        packed, pack_message = allocation_ops.run_scene_pack(scene)
        check("Three explicit mixed-resolution objects pack", packed, pack_message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check("AdaptiveAtlasUV exists for all participants", uv_result.generated_count == 3)

        layout_before = project.region_state_json
        allocations_before = tuple(
            (
                obj.adaptive_atlas.allocation_id,
                obj.adaptive_atlas.assigned_region_id,
                obj.adaptive_atlas.assigned_x,
                obj.adaptive_atlas.assigned_y,
                obj.adaptive_atlas.assigned_width,
                obj.adaptive_atlas.assigned_height,
                obj.adaptive_atlas.locked,
            )
            for obj in objects
        )
        context_before = context_signature()
        result = baking.generate_base_color_atlas(project, objects, bpy.data.images)
        destination = bpy.data.images.get(f"{project.atlas_name}_BaseColor")
        if destination is not None:
            destination_images.append(destination)
        check("Base Color transfer completes", result.success, result.message)
        check(
            "Only the Base Color destination is generated",
            destination is not None
            and bpy.data.images.get(f"{project.atlas_name}_Roughness") is None
            and bpy.data.images.get(f"{project.atlas_name}_Normal") is None,
        )
        check(
            "Base Color destination uses exact master size/layout metadata",
            destination is not None
            and tuple(destination.size[:2]) == (atlas_size, atlas_size)
            and destination.get(image_system.OUTPUT_IMAGE_KEY) == "BASE_COLOR"
            and destination.get(image_system.LAYOUT_IMAGE_KEY)
            == image_system.build_atlas_image_plan(project).layout_identity,
        )

        expected_relations = {"SmallSource": "smaller", "EqualSource": "equal", "LargeSource": "larger"}
        relation_checks = []
        relation_failures = []
        for obj in objects:
            label = next(label for label in expected_relations if label in obj.name)
            image = next(image for image in source_images if label in image.name)
            allocation = obj.adaptive_atlas
            expected_float = baking.resample_rgba_bilinear(
                source_snapshots[image.name],
                image.size[0],
                image.size[1],
                allocation.assigned_width,
                allocation.assigned_height,
                force_opaque=True,
            )
            expected = stored_reference_pixels(
                f"{PREFIX}_{label}_StoredReference_{token}",
                allocation.assigned_width,
                allocation.assigned_height,
                expected_float,
                destination,
                destination_images,
            )
            actual = region_pixels(destination, allocation)
            differences = tuple(
                abs(left - right) for left, right in zip(actual, expected)
            )
            matches = (
                len(actual) == len(expected)
                and all(difference <= 1.0e-6 for difference in differences)
            )
            relation_checks.append(matches)
            if not matches:
                relation_failures.append(
                    f"{label} ({expected_relations[label]}): actual={len(actual)}, "
                    f"expected={len(expected)}, max delta="
                    f"{max(differences, default=float('inf')):.9g}"
                )
        check(
            "Smaller/equal/larger complete source images fill exact owned regions",
            all(relation_checks),
            "; ".join(relation_failures),
        )

        occupied = set()
        for obj in objects:
            data = obj.adaptive_atlas
            occupied.update(
                (x, y)
                for y in range(data.assigned_y, data.assigned_y + data.assigned_height)
                for x in range(data.assigned_x, data.assigned_x + data.assigned_width)
            )
        atlas_pixels = read_pixels(destination)
        outside_ok = True
        for y in range(atlas_size):
            for x in range(atlas_size):
                if (x, y) in occupied:
                    continue
                index = (y * atlas_size + x) * 4
                if tuple(atlas_pixels[index:index + 4]) != (0.0, 0.0, 0.0, 1.0):
                    outside_ok = False
                    break
            if not outside_ok:
                break
        check("No neighboring or unowned pixel is written with object texture data", outside_ok)

        first_pixels = tuple(atlas_pixels)
        first_pointer = int(destination.as_pointer())
        repeat = baking.generate_base_color_atlas(project, objects, bpy.data.images)
        check(
            "Regeneration is deterministic and reuses one destination",
            repeat.success
            and int(bpy.data.images.get(destination.name).as_pointer()) == first_pointer
            and tuple(read_pixels(destination)) == first_pixels
            and bpy.data.images.get(f"{destination.name}.001") is None,
            repeat.message,
        )
        check(
            "Transfer never repacks or changes allocation metadata",
            project.region_state_json == layout_before
            and allocations_before == tuple(
                (
                    obj.adaptive_atlas.allocation_id,
                    obj.adaptive_atlas.assigned_region_id,
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                    obj.adaptive_atlas.assigned_height,
                    obj.adaptive_atlas.locked,
                )
                for obj in objects
            ),
        )
        check(
            "Source images, Source UVs, and material graphs remain unchanged",
            all(tuple(read_pixels(image)) == source_snapshots[image.name] for image in source_images)
            and all(
                uv_coordinates(obj.data.uv_layers["SourceUV"]) == source_uv_snapshots[obj.name]
                for obj in objects
            )
            and all(
                graph_snapshots[material.name]
                == (
                    tuple(int(node.as_pointer()) for node in material.node_tree.nodes),
                    tuple(int(link.as_pointer()) for link in material.node_tree.links),
                )
                for material in materials
            ),
        )

        broken_layer = objects[0].data.uv_layers["AdaptiveAtlasUV"]
        valid_uv = uv_coordinates(broken_layer)
        invalid_uv = list(valid_uv)
        invalid_uv[0] = (invalid_uv[0][0] + 0.01, invalid_uv[0][1])
        set_uv_coordinates(broken_layer, invalid_uv)
        pixels_before_failure = tuple(read_pixels(destination))
        failed = baking.generate_base_color_atlas(project, objects, bpy.data.images)
        check(
            "Stale AdaptiveAtlasUV rejects before destination mutation",
            not failed.success
            and "does not match" in failed.message
            and tuple(read_pixels(destination)) == pixels_before_failure,
            failed.message,
        )
        check(
            "Rejected transfer preserves Blender context",
            context_signature() == context_before,
        )
        set_uv_coordinates(broken_layer, valid_uv)
    except Exception as error:
        check("Isolated Blender 0.4.3 fixture completes", False, str(error))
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
        for image in reversed(destination_images + source_images):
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

    check("Temporary Base Color fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] Open an accepted 0.4.2 project and confirm hierarchy, ownership, "
        "locks, requested resolutions, Source UVs, AdaptiveAtlasUV, materials, and output selections are unchanged."
    )
    print(
        "[MANUAL] With Base Color enabled, click Generate Atlas Textures and inspect "
        "<Atlas>_BaseColor in the Image Editor; confirm all three differently sized regions show the expected full-image gradients."
    )
    print(
        "[MANUAL] Confirm Roughness, Metallic, Normal, ORM, final atlas material, "
        "and saved texture files were not generated."
    )
    print(
        "[MANUAL] Deliberately remove or stale one AdaptiveAtlasUV/material image, "
        "run generation, and confirm the clear error leaves the prior atlas image and Blender context usable."
    )


if __name__ == "__main__":
    main()
