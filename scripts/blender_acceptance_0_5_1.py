"""Self-contained Blender acceptance helper for Adaptive Atlas 0.5.1.

Run from Blender's Text Editor with Adaptive Atlas enabled. Automated checks
create isolated Base Color and non-color Roughness sources, pack three mixed
allocations, generate both atlases through the production transfer backend,
verify exact aligned regions, exercise partial-source confirmation semantics,
and remove all fixtures. Live image-editor and save/reopen checks are printed
separately and remain for the artist.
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
PREFIX = "AA_051_Roughness"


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
            values.extend((tint[0] * u, tint[1] * v, tint[2] * (1.0 - u), 0.35))
    return values


def roughness_values(width, height, low, high):
    values = array("f")
    for y in range(height):
        v = 0.0 if height == 1 else y / (height - 1)
        for x in range(width):
            u = 0.0 if width == 1 else x / (width - 1)
            value = low + (high - low) * ((u + v) * 0.5)
            values.extend((value, value, value, 0.6))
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


def create_object(scene, name, resolution, base_image, roughness_image, source_uvs):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (),
        ((0, 1, 2, 3),),
    )
    source = mesh.uv_layers.new(name="SourceUV", do_init=False)
    set_uv_coordinates(source, source_uvs)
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
    base_node = tree.nodes.new("ShaderNodeTexImage")
    base_node.name = "Base Color Source"
    base_node.image = base_image
    tree.links.new(base_node.outputs["Color"], principled.inputs["Base Color"])
    roughness_node = tree.nodes.new("ShaderNodeTexImage")
    roughness_node.name = "Roughness Source"
    roughness_node.image = roughness_image
    roughness_link = tree.links.new(
        roughness_node.outputs["Color"],
        principled.inputs["Roughness"],
    )
    mesh.materials.append(material)

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.adaptive_atlas.enabled = True
    obj.adaptive_atlas.allocation_id = f"aa-051-{uuid.uuid4().hex}"
    obj.adaptive_atlas.requested_resolution = resolution
    obj.adaptive_atlas.source_uv_layer = "SourceUV"
    return obj, mesh, material, principled, roughness_node, roughness_link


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


def region_matches(actual, expected, tolerance=1.0e-6):
    return len(actual) == len(expected) and all(
        abs(left - right) <= tolerance for left, right in zip(actual, expected)
    )


def opaque(values):
    result = array("f", values)
    for index in range(3, len(result), 4):
        result[index] = 1.0
    return result


def representation_matched_pixels(name, values, width, height, is_data, images):
    """Round-trip expected floats through the same Blender byte-image storage."""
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
    images.append(reference)
    return read_pixels(reference)


def maximum_delta(actual, expected):
    if len(actual) != len(expected):
        return float("inf")
    return max((abs(left - right) for left, right in zip(actual, expected)), default=0.0)


def region_is_default(image, allocation, default):
    values = region_pixels(image, allocation)
    return all(
        all(abs(values[index + channel] - default[channel]) <= 1.0e-6 for channel in range(4))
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
    check("Extension version is 0.5.1", manifest.get("version") == "0.5.1")
    check("Persistent project schema remains version 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    token = uuid.uuid4().hex[:8]
    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    records = []
    cleanup_errors = []
    output_directory = tempfile.mkdtemp(prefix="adaptive_atlas_051_")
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
        project.output_metallic = False
        project.output_normal = False
        project.output_ao = False
        project.output_emission = False
        project.output_alpha = False
        project.packed_orm = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Isolated master layout initializes", initialized, message)

        specifications = (
            ("Large", 128, 8, (1.0, 0.4, 0.2), 0.10, 0.35),
            ("Medium", 64, 64, (0.2, 1.0, 0.4), 0.40, 0.65),
            ("Small", 32, 128, (0.4, 0.2, 1.0), 0.70, 0.95),
        )
        source_pixels = {}
        source_uvs = {}
        for index, (label, resolution, source_size, tint, low, high) in enumerate(specifications):
            base_image = bpy.data.images.new(
                f"{PREFIX}_{label}_Base_{token}",
                width=source_size,
                height=source_size,
                alpha=True,
                float_buffer=False,
                is_data=False,
                tiled=False,
            )
            base_image.pixels.foreach_set(image_values(source_size, source_size, tint))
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
                roughness_values(source_size, source_size, low, high)
            )
            roughness_image.update()
            images.extend((base_image, roughness_image))
            source_pixels[base_image.name] = tuple(read_pixels(base_image))
            source_pixels[roughness_image.name] = tuple(read_pixels(roughness_image))
            source_uv = (
                ((0.1, 0.2), (0.35, 0.2), (0.35, 0.45), (0.1, 0.45))
                if index == 0
                else ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
            )
            record = create_object(
                scene,
                f"{PREFIX}_{label}_{token}",
                resolution,
                base_image,
                roughness_image,
                source_uv,
            )
            obj, mesh, material, _principled, _roughness_node, _roughness_link = record
            objects.append(obj)
            meshes.append(mesh)
            materials.append(material)
            source_uvs[obj.name] = uv_coordinates(mesh.uv_layers["SourceUV"])
            records.append((record, base_image, roughness_image))

        packed, message = allocation_ops.run_scene_pack(scene)
        check("Three differently sized objects pack", packed, message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check("AdaptiveAtlasUV is generated for all three objects", uv_result.generated_count == 3)

        layout_before = project.region_state_json
        allocations_before = allocation_signature(objects)
        context_before = context_signature()
        first = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS"),
        )
        base_atlas = bpy.data.images.get(f"{project.atlas_name}_BaseColor")
        roughness_atlas = bpy.data.images.get(f"{project.atlas_name}_Roughness")
        for image in (base_atlas, roughness_atlas):
            if image is not None:
                images.append(image)
        check("Base Color and Roughness generation succeeds", first.success, first.message)
        check(
            "Exactly Base Color and Roughness are generated",
            first.generated_channels == ("BASE_COLOR", "ROUGHNESS")
            and base_atlas is not None
            and roughness_atlas is not None
            and bpy.data.images.get(f"{project.atlas_name}_Metallic") is None
            and bpy.data.images.get(f"{project.atlas_name}_Normal") is None
            and bpy.data.images.get(f"{project.atlas_name}_ORM") is None,
        )
        check(
            "Roughness destination uses Non-Color data",
            roughness_atlas is not None and roughness_atlas.colorspace_settings.is_data,
        )

        exact_regions = True
        off_center_complete = False
        off_center_delta = float("inf")
        maximum_base_delta = 0.0
        maximum_roughness_delta = 0.0
        for record_index, (record, base_source, roughness_source) in enumerate(records):
            obj = record[0]
            size = obj.adaptive_atlas.assigned_width
            expected_base_floats = baking.resample_rgba_bilinear(
                read_pixels(base_source),
                int(base_source.size[0]),
                int(base_source.size[1]),
                size,
                size,
                force_opaque=True,
            )
            expected_roughness_floats = opaque(baking.resample_rgba_bilinear(
                read_pixels(roughness_source),
                int(roughness_source.size[0]),
                int(roughness_source.size[1]),
                size,
                size,
            ))
            expected_base = representation_matched_pixels(
                f"{PREFIX}_ExpectedBase_{record_index}_{token}",
                expected_base_floats,
                size,
                size,
                False,
                images,
            )
            expected_roughness = representation_matched_pixels(
                f"{PREFIX}_ExpectedRoughness_{record_index}_{token}",
                expected_roughness_floats,
                size,
                size,
                True,
                images,
            )
            actual_base = region_pixels(base_atlas, obj.adaptive_atlas)
            actual_roughness = region_pixels(roughness_atlas, obj.adaptive_atlas)
            base_matches = region_matches(actual_base, expected_base)
            roughness_matches = region_matches(actual_roughness, expected_roughness)
            exact_regions = exact_regions and base_matches and roughness_matches
            maximum_base_delta = max(
                maximum_base_delta,
                maximum_delta(actual_base, expected_base),
            )
            maximum_roughness_delta = max(
                maximum_roughness_delta,
                maximum_delta(actual_roughness, expected_roughness),
            )
            if record_index == 0:
                off_center_complete = roughness_matches
                off_center_delta = maximum_delta(actual_roughness, expected_roughness)
        check(
            "Complete sources fill exact aligned Base Color/Roughness regions",
            exact_regions,
            (
                f"representation-matched max deltas: Base Color={maximum_base_delta:.9g}, "
                f"Roughness={maximum_roughness_delta:.9g}"
            ),
        )
        check(
            "Off-center Source UV does not crop or reframe Roughness source",
            off_center_complete
            and abs(source_uvs[objects[0].name][0][0] - 0.1) <= 1.0e-6
            and abs(source_uvs[objects[0].name][0][1] - 0.2) <= 1.0e-6,
            f"off-center region max delta={off_center_delta:.9g}",
        )
        check(
            "Generation preserves layout, allocations, source images, and Source UVs",
            project.region_state_json == layout_before
            and allocation_signature(objects) == allocations_before
            and all(tuple(read_pixels(image)) == source_pixels[image.name] for image in images if image.name in source_pixels)
            and all(
                uv_coordinates(obj.data.uv_layers["SourceUV"]) == source_uvs[obj.name]
                for obj in objects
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
            "Save Generated Maps saves current Base Color/Roughness and skips missing Normal",
            saved_all.success
            and len(saved_all.filepaths) == 2
            and "Normal" in saved_all.skipped_channels
            and all(Path(path).is_file() for path in saved_all.filepaths),
            saved_all.message,
        )
        roughness_path = next(
            Path(path) for path in saved_all.filepaths if path.endswith("_Roughness.png")
        )
        roughness_path.unlink()
        individual = baking.save_generated_map(
            project,
            bpy.data.images,
            "ROUGHNESS",
            resolve_path=bpy.path.abspath,
        )
        check(
            "Individual Save writes only the requested current Roughness map",
            individual.success
            and Path(individual.filepath).name.endswith("_Roughness.png")
            and Path(individual.filepath).is_file(),
            individual.message,
        )
        project.region_state_json = project.region_state_json + " "
        stale = baking.save_generated_map(
            project,
            bpy.data.images,
            "ROUGHNESS",
            resolve_path=bpy.path.abspath,
        )
        project.region_state_json = layout_before
        check(
            "Individual Save rejects a stale previous-layout image without fallback",
            not stale.success and "stale" in stale.message,
            stale.message,
        )
        project.output_normal = False

        missing_record, _base_source, _roughness_source = records[1]
        missing_obj, _mesh, missing_material, _principled, _node, roughness_link = missing_record
        missing_material.node_tree.links.remove(roughness_link)
        base_before_cancel = tuple(read_pixels(base_atlas))
        roughness_before_cancel = tuple(read_pixels(roughness_atlas))
        cancelled = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS"),
        )
        check(
            "Missing Roughness requires confirmation and identifies object/channel",
            not cancelled.success
            and cancelled.confirmation_required
            and missing_obj.name in cancelled.message
            and "Roughness" in cancelled.message,
            cancelled.message,
        )
        check(
            "Unconfirmed partial generation changes neither destination",
            tuple(read_pixels(base_atlas)) == base_before_cancel
            and tuple(read_pixels(roughness_atlas)) == roughness_before_cancel,
        )
        continued = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS"),
            allow_missing_sources=True,
        )
        check("Confirmed partial generation succeeds", continued.success, continued.message)
        check(
            "Missing Roughness region resets to defined white data background",
            region_is_default(
                roughness_atlas,
                missing_obj.adaptive_atlas,
                (1.0, 1.0, 1.0, 1.0),
            ),
        )
        check(
            "Base Color for the same object remains transferred and aligned",
            not region_is_default(
                base_atlas,
                missing_obj.adaptive_atlas,
                (0.0, 0.0, 0.0, 1.0),
            ),
        )
        check("Blender context remains unchanged", context_signature() == context_before)
    except Exception as error:
        check("Isolated Blender 0.5.1 fixture completes", False, str(error))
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

    check("Temporary 0.5.1 fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] In OUTPUT MAPS enable Base Color and Roughness, run Generate Atlas "
        "Textures, and inspect both images side by side in Blender's Image Editor. Confirm "
        "every object boundary and mixed-resolution allocation aligns pixel-for-pixel."
    )
    print(
        "[MANUAL] Confirm the generated Roughness image is Non-Color data and visually "
        "matches the complete source images without UV-bounds cropping, centering, or lighting."
    )
    print(
        "[MANUAL] Remove one image-backed Roughness connection, run Generate Atlas Textures, "
        "verify the dialog names that object and Roughness, then test Cancel and Continue."
    )
    print(
        "[MANUAL] Use each channel-row Save button and Save Generated Maps. Confirm only "
        "current generated maps are written, missing channels report unavailable, and the "
        "active Image Editor image is never used as a fallback."
    )
    print(
        "[MANUAL] Save/reopen the .blend and regenerate. Confirm hierarchy, allocations, "
        "locks, Source UVs, AdaptiveAtlasUV, Base Color, Roughness, and source materials/images "
        "remain unchanged and usable."
    )


if __name__ == "__main__":
    main()
