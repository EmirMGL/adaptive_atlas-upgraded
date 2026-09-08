"""Self-contained Blender acceptance helper for Adaptive Atlas 0.5.2.

Run this in Blender's Scripting workspace after installing/enabling the extension.
It creates isolated temporary data, exercises the Python-verifiable Metallic
transfer contract, prints [PASS]/[FAIL] lines plus a final summary, and then
prints the small manual UI checklist that automation cannot establish.
"""

from array import array
import importlib
from pathlib import Path
import shutil
import tempfile
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_052"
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


def read_pixels(image):
    values = array("f", [0.0]) * (int(image.size[0]) * int(image.size[1]) * 4)
    image.pixels.foreach_get(values)
    return values


def color_values(size, tint):
    values = array("f")
    denominator = max(1, size - 1)
    for y in range(size):
        for x in range(size):
            gradient = (x + y) / (2.0 * denominator)
            values.extend((
                tint[0] * (0.45 + 0.55 * gradient),
                tint[1] * (0.45 + 0.55 * gradient),
                tint[2] * (0.45 + 0.55 * gradient),
                1.0,
            ))
    return values


def scalar_values(size, low, high):
    values = array("f")
    denominator = max(1, size - 1)
    for y in range(size):
        for x in range(size):
            factor = (x + y) / (2.0 * denominator)
            value = low + (high - low) * factor
            values.extend((value, value, value, 1.0))
    return values


def create_object(scene, name, resolution, source_uv, images):
    base_image, roughness_image, metallic_image = images
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (),
        ((0, 1, 2, 3),),
    )
    mesh.update()
    uv_layer = mesh.uv_layers.new(name="SourceUV", do_init=False)
    for loop, coordinate in zip(uv_layer.data, source_uv):
        loop.uv = coordinate
    uv_layer.active_render = True

    material = bpy.data.materials.new(f"{name}_Material")
    material.use_nodes = True
    tree = material.node_tree
    principled = next(
        node for node in tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    source_nodes = {}
    for channel, image, socket_name in (
        ("Base Color", base_image, "Base Color"),
        ("Roughness", roughness_image, "Roughness"),
        ("Metallic", metallic_image, "Metallic"),
    ):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.name = f"{channel} Source"
        node.image = image
        tree.links.new(node.outputs["Color"], principled.inputs[socket_name])
        source_nodes[channel] = node
    mesh.materials.append(material)

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.adaptive_atlas.enabled = True
    obj.adaptive_atlas.allocation_id = f"aa-052-{uuid.uuid4().hex}"
    obj.adaptive_atlas.requested_resolution = resolution
    obj.adaptive_atlas.source_uv_layer = "SourceUV"
    return obj, mesh, material, principled, source_nodes


def uv_coordinates(layer):
    return tuple((float(loop.uv.x), float(loop.uv.y)) for loop in layer.data)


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


def opaque(values):
    result = array("f", values)
    for index in range(3, len(result), 4):
        result[index] = 1.0
    return result


def representation_matched_pixels(name, values, width, height, is_data, tracked_images):
    """Round-trip expectations through Blender's byte-image representation."""
    reference = bpy.data.images.new(
        name,
        width=width,
        height=height,
        alpha=True,
        float_buffer=False,
        is_data=is_data,
        tiled=False,
    )
    reference.pixels.foreach_set(values)
    reference.update()
    tracked_images.append(reference)
    return read_pixels(reference)


def maximum_delta(actual, expected):
    if len(actual) != len(expected):
        return float("inf")
    return max((abs(left - right) for left, right in zip(actual, expected)), default=0.0)


def region_is_default(image, allocation, default):
    values = region_pixels(image, allocation)
    return all(
        all(
            abs(values[index + channel] - default[channel]) <= 1.0e-6
            for channel in range(4)
        )
        for index in range(0, len(values), 4)
    )


def allocation_signature(objects):
    return tuple(
        (
            obj.adaptive_atlas.assigned_region_id,
            obj.adaptive_atlas.assigned_x,
            obj.adaptive_atlas.assigned_y,
            obj.adaptive_atlas.assigned_width,
            obj.adaptive_atlas.locked,
        )
        for obj in objects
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
    check("Extension version is 0.5.2", manifest.get("version") == "0.5.2")
    check("Persistent project schema remains version 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    token = uuid.uuid4().hex[:8]
    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    records = []
    cleanup_errors = []
    output_directory = tempfile.mkdtemp(prefix="adaptive_atlas_052_")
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
        project.output_metallic = True
        project.output_normal = False
        project.output_ao = False
        project.output_emission = False
        project.output_alpha = False
        project.packed_orm = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Isolated master layout initializes", initialized, message)

        specifications = (
            ("Large", 128, 8, (1.0, 0.4, 0.2), (0.10, 0.35), (0.75, 1.00)),
            ("Medium", 64, 64, (0.2, 1.0, 0.4), (0.40, 0.65), (0.30, 0.55)),
            ("Small", 32, 128, (0.4, 0.2, 1.0), (0.70, 0.95), (0.00, 0.20)),
        )
        source_pixels = {}
        source_uvs = {}
        for index, (label, resolution, source_size, tint, rough_range, metal_range) in enumerate(specifications):
            base_image = bpy.data.images.new(
                f"{PREFIX}_{label}_Base_{token}",
                width=source_size,
                height=source_size,
                alpha=True,
                float_buffer=False,
                is_data=False,
                tiled=False,
            )
            base_image.pixels.foreach_set(color_values(source_size, tint))
            base_image.update()
            roughness_image = bpy.data.images.new(
                f"{PREFIX}_{label}_Roughness_{token}",
                width=source_size,
                height=source_size,
                alpha=True,
                float_buffer=False,
                is_data=True,
                tiled=False,
            )
            roughness_image.pixels.foreach_set(
                scalar_values(source_size, *rough_range)
            )
            roughness_image.update()
            metallic_image = bpy.data.images.new(
                f"{PREFIX}_{label}_Metallic_{token}",
                width=source_size,
                height=source_size,
                alpha=True,
                float_buffer=False,
                is_data=True,
                tiled=False,
            )
            metallic_image.pixels.foreach_set(
                scalar_values(source_size, *metal_range)
            )
            metallic_image.update()
            images.extend((base_image, roughness_image, metallic_image))
            for image in (base_image, roughness_image, metallic_image):
                source_pixels[image.name] = tuple(read_pixels(image))
            source_uv = (
                ((0.1, 0.2), (0.35, 0.2), (0.35, 0.45), (0.1, 0.45))
                if index == 0
                else ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
            )
            record = create_object(
                scene,
                f"{PREFIX}_{label}_{token}",
                resolution,
                source_uv,
                (base_image, roughness_image, metallic_image),
            )
            obj, mesh, material, _principled, _nodes = record
            objects.append(obj)
            meshes.append(mesh)
            materials.append(material)
            source_uvs[obj.name] = uv_coordinates(mesh.uv_layers["SourceUV"])
            records.append((record, base_image, roughness_image, metallic_image))

        packed, message = allocation_ops.run_scene_pack(scene)
        check("Three differently sized objects pack", packed, message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check("AdaptiveAtlasUV is generated for all three objects", uv_result.generated_count == 3)

        layout_before = project.region_state_json
        allocations_before = allocation_signature(objects)
        context_before = context_signature()
        generated = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS", "METALLIC"),
        )
        base_atlas = bpy.data.images.get(f"{project.atlas_name}_BaseColor")
        roughness_atlas = bpy.data.images.get(f"{project.atlas_name}_Roughness")
        metallic_atlas = bpy.data.images.get(f"{project.atlas_name}_Metallic")
        for image in (base_atlas, roughness_atlas, metallic_atlas):
            if image is not None:
                images.append(image)
        check("Base Color, Roughness, and Metallic generation succeeds", generated.success, generated.message)
        check(
            "Exactly the three supported milestone channels are generated",
            generated.generated_channels == ("BASE_COLOR", "ROUGHNESS", "METALLIC")
            and base_atlas is not None
            and roughness_atlas is not None
            and metallic_atlas is not None
            and bpy.data.images.get(f"{project.atlas_name}_Normal") is None
            and bpy.data.images.get(f"{project.atlas_name}_ORM") is None,
        )
        check(
            "Roughness and Metallic destinations use Non-Color data",
            roughness_atlas is not None
            and metallic_atlas is not None
            and roughness_atlas.colorspace_settings.is_data
            and metallic_atlas.colorspace_settings.is_data,
        )

        exact_regions = True
        off_center_complete = False
        maximum_deltas = {"Base Color": 0.0, "Roughness": 0.0, "Metallic": 0.0}
        for record_index, (record, base_source, roughness_source, metallic_source) in enumerate(records):
            obj = record[0]
            size = obj.adaptive_atlas.assigned_width
            expected_floats = (
                baking.resample_rgba_bilinear(
                    read_pixels(base_source),
                    int(base_source.size[0]),
                    int(base_source.size[1]),
                    size,
                    size,
                    force_opaque=True,
                ),
                opaque(baking.resample_rgba_bilinear(
                    read_pixels(roughness_source),
                    int(roughness_source.size[0]),
                    int(roughness_source.size[1]),
                    size,
                    size,
                )),
                opaque(baking.resample_rgba_bilinear(
                    read_pixels(metallic_source),
                    int(metallic_source.size[0]),
                    int(metallic_source.size[1]),
                    size,
                    size,
                )),
            )
            channel_data = (
                ("Base Color", base_atlas, expected_floats[0], False),
                ("Roughness", roughness_atlas, expected_floats[1], True),
                ("Metallic", metallic_atlas, expected_floats[2], True),
            )
            object_matches = True
            for label, atlas_image, expected_values, is_data in channel_data:
                expected = representation_matched_pixels(
                    f"{PREFIX}_Expected_{label.replace(' ', '')}_{record_index}_{token}",
                    expected_values,
                    size,
                    size,
                    is_data,
                    images,
                )
                actual = region_pixels(atlas_image, obj.adaptive_atlas)
                delta = maximum_delta(actual, expected)
                maximum_deltas[label] = max(maximum_deltas[label], delta)
                object_matches = object_matches and delta <= 1.0e-6
            exact_regions = exact_regions and object_matches
            if record_index == 0:
                off_center_complete = object_matches
        check(
            "Complete sources fill exact aligned Base Color/Roughness/Metallic regions",
            exact_regions,
            ", ".join(
                f"{label} max delta={delta:.9g}"
                for label, delta in maximum_deltas.items()
            ),
        )
        check(
            "Off-center Source UV does not crop or reframe Metallic source",
            off_center_complete
            and abs(source_uvs[objects[0].name][0][0] - 0.1) <= 1.0e-6
            and abs(source_uvs[objects[0].name][0][1] - 0.2) <= 1.0e-6,
        )
        check(
            "Generation preserves layout, allocations, source images, and Source UVs",
            project.region_state_json == layout_before
            and allocation_signature(objects) == allocations_before
            and all(
                tuple(read_pixels(image)) == source_pixels[image.name]
                for image in images
                if image.name in source_pixels
            )
            and all(
                uv_coordinates(obj.data.uv_layers["SourceUV"]) == source_uvs[obj.name]
                for obj in objects
            ),
        )

        missing_record = records[1][0]
        missing_obj, _mesh, missing_material, principled, _nodes = missing_record
        missing_material.node_tree.links.remove(principled.inputs["Metallic"].links[0])
        before_cancel = tuple(tuple(read_pixels(image)) for image in (
            base_atlas,
            roughness_atlas,
            metallic_atlas,
        ))
        cancelled = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS", "METALLIC"),
        )
        check(
            "Missing Metallic requires confirmation and identifies object/channel",
            not cancelled.success
            and cancelled.confirmation_required
            and missing_obj.name in cancelled.message
            and "Metallic" in cancelled.message,
            cancelled.message,
        )
        check(
            "Unconfirmed partial generation changes no destination",
            before_cancel == tuple(tuple(read_pixels(image)) for image in (
                base_atlas,
                roughness_atlas,
                metallic_atlas,
            )),
        )
        continued = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS", "METALLIC"),
            allow_missing_sources=True,
        )
        check("Confirmed partial generation succeeds", continued.success, continued.message)
        check(
            "Missing Metallic region resets to the defined non-metal black background",
            region_is_default(
                metallic_atlas,
                missing_obj.adaptive_atlas,
                (0.0, 0.0, 0.0, 1.0),
            ),
        )
        check(
            "Base Color and Roughness for the same object remain transferred",
            not region_is_default(
                base_atlas,
                missing_obj.adaptive_atlas,
                (0.0, 0.0, 0.0, 1.0),
            )
            and not region_is_default(
                roughness_atlas,
                missing_obj.adaptive_atlas,
                (1.0, 1.0, 1.0, 1.0),
            ),
        )

        project.output_normal = True
        image_count_before_missing_save = len(bpy.data.images)
        missing_save = baking.save_generated_map(
            project,
            bpy.data.images,
            "NORMAL",
            resolve_path=bpy.path.abspath,
        )
        check(
            "Individual Save reports a missing channel without creating an image",
            not missing_save.success
            and len(bpy.data.images) == image_count_before_missing_save
            and bpy.data.images.get(f"{project.atlas_name}_Normal") is None,
            missing_save.message,
        )
        saved_all = baking.save_generated_maps(
            project,
            bpy.data.images,
            resolve_path=bpy.path.abspath,
        )
        check(
            "Save Generated Maps saves current Base Color/Roughness/Metallic and skips missing Normal",
            saved_all.success
            and len(saved_all.filepaths) == 3
            and "Normal" in saved_all.skipped_channels
            and all(Path(path).is_file() for path in saved_all.filepaths),
            saved_all.message,
        )
        metallic_path = next(
            Path(path) for path in saved_all.filepaths if path.endswith("_Metallic.png")
        )
        metallic_path.unlink()
        individual = baking.save_generated_map(
            project,
            bpy.data.images,
            "METALLIC",
            resolve_path=bpy.path.abspath,
        )
        check(
            "Individual Save writes only the requested current Metallic map",
            individual.success
            and Path(individual.filepath).name.endswith("_Metallic.png")
            and Path(individual.filepath).is_file(),
            individual.message,
        )
        project.region_state_json = project.region_state_json + " "
        stale = baking.save_generated_map(
            project,
            bpy.data.images,
            "METALLIC",
            resolve_path=bpy.path.abspath,
        )
        project.region_state_json = layout_before
        check(
            "Individual Save rejects a stale previous-layout image without fallback",
            not stale.success and "stale" in stale.message,
            stale.message,
        )
        project.output_normal = False
        check("Blender context remains unchanged", context_signature() == context_before)
    except Exception as error:
        check("Isolated Blender 0.5.2 fixture completes", False, str(error))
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
                if image is not None and bpy.data.images.get(image.name) is not None:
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

    check("Temporary 0.5.2 fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] In OUTPUT MAPS enable Base Color, Roughness, and Metallic, run Generate "
        "Atlas Textures, and inspect all three images side by side in Blender's Image Editor. "
        "Confirm every object boundary and mixed-resolution allocation aligns pixel-for-pixel."
    )
    print(
        "[MANUAL] Confirm Metallic is Non-Color data, visually matches each complete source "
        "image without UV-bounds cropping or lighting, and unused/missing regions are black."
    )
    print(
        "[MANUAL] Remove one image-backed Metallic connection, run Generate Atlas Textures, "
        "verify the dialog names that object and Metallic, then test Cancel and Continue."
    )
    print(
        "[MANUAL] Confirm every OUTPUT MAPS row is approximately 85% channel button, 5% "
        "space, and 10% icon-only Save button; confirm the channel button remains dominant."
    )
    print(
        "[MANUAL] Use the Metallic row's icon-only Save button and Save Generated Maps. "
        "Confirm only current generated maps are written, missing channels report unavailable, "
        "and the active Image Editor image is never used as a fallback."
    )
    print(
        "[MANUAL] Save/reopen the .blend and regenerate. Confirm hierarchy, allocations, "
        "locks, Source UVs, AdaptiveAtlasUV, all three generated maps, and source materials/"
        "images remain unchanged and usable."
    )


if __name__ == "__main__":
    main()
