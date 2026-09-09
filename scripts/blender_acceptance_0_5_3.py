"""Self-contained Blender acceptance helper for Adaptive Atlas 0.5.3.

Run this in Blender's Scripting workspace after installing/enabling the
extension. It creates isolated temporary data, verifies all four supported
Normal discovery paths plus incompatible Bump Height and missing-source
safety, prints clear [PASS]/[FAIL] results and a final summary, then prints
only the small manual UI/visual checklist that Python cannot establish.
"""

from array import array
import importlib
from math import sqrt
from pathlib import Path
import shutil
import tempfile
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_053"
PASSED = 0
FAILED = 0
NEUTRAL = (0.5, 0.5, 1.0, 1.0)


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


def normal_values(size):
    values = array("f")
    denominator = max(1, size - 1)
    for y in range(size):
        for x in range(size):
            tangent_x = ((x / denominator) * 2.0 - 1.0) * 0.45
            tangent_y = ((y / denominator) * 2.0 - 1.0) * 0.35
            tangent_z = sqrt(max(0.0, 1.0 - tangent_x ** 2 - tangent_y ** 2))
            values.extend((
                tangent_x * 0.5 + 0.5,
                tangent_y * 0.5 + 0.5,
                tangent_z * 0.5 + 0.5,
                1.0,
            ))
    return values


def create_source_image(name, size, values, *, is_data, tracked_images):
    image = bpy.data.images.new(
        name,
        width=size,
        height=size,
        alpha=True,
        float_buffer=False,
        is_data=is_data,
        tiled=False,
    )
    image.pixels.foreach_set(values)
    image.update()
    tracked_images.append(image)
    return image


def create_object(scene, name, resolution, source_uv, sources):
    base_image, roughness_image, metallic_image, normal_image = sources
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
         (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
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
        image_node = tree.nodes.new("ShaderNodeTexImage")
        image_node.name = f"{channel} Source"
        image_node.image = image
        tree.links.new(image_node.outputs["Color"], principled.inputs[socket_name])
        source_nodes[channel] = image_node

    normal_image_node = tree.nodes.new("ShaderNodeTexImage")
    normal_image_node.name = "Normal Source"
    normal_image_node.image = normal_image
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.name = "Tangent Normal Map"
    normal_map.space = "TANGENT"
    normal_map.uv_map = "SourceUV"
    if hasattr(normal_map, "convention"):
        normal_map.convention = "OPENGL"
    normal_map.inputs["Strength"].default_value = 1.0
    tree.links.new(normal_image_node.outputs["Color"], normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], principled.inputs["Normal"])
    source_nodes["Normal"] = normal_image_node
    mesh.materials.append(material)

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.adaptive_atlas.enabled = True
    obj.adaptive_atlas.allocation_id = f"aa-053-{uuid.uuid4().hex}"
    obj.adaptive_atlas.requested_resolution = resolution
    obj.adaptive_atlas.source_uv_layer = "SourceUV"
    return obj, mesh, material, principled, normal_map, source_nodes


def uv_coordinates(layer):
    return tuple((float(loop.uv.x), float(loop.uv.y)) for loop in layer.data)


def signed_area(points):
    first, second, third = points[:3]
    return (
        (second[0] - first[0]) * (third[1] - first[1])
        - (second[1] - first[1]) * (third[0] - first[0])
    )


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


def representation_matched_pixels(name, values, width, height, is_data, tracked_images):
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


def transform_signature(obj):
    return tuple(tuple(float(value) for value in row) for row in obj.matrix_world)


def pixel_at(image, x, y):
    values = read_pixels(image)
    start = (y * int(image.size[0]) + x) * 4
    return tuple(values[start:start + 4])


def unused_coordinate(atlas_size, objects):
    for y in range(atlas_size):
        for x in range(atlas_size):
            if not any(
                item.adaptive_atlas.assigned_x <= x
                < item.adaptive_atlas.assigned_x + item.adaptive_atlas.assigned_width
                and item.adaptive_atlas.assigned_y <= y
                < item.adaptive_atlas.assigned_y + item.adaptive_atlas.assigned_height
                for item in objects
            ):
                return x, y
    return None


def clear_input_links(tree, input_socket):
    for link in tuple(input_socket.links):
        tree.links.remove(link)


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    baking = importlib.import_module(f"{package_name}.core.baking")
    constants = importlib.import_module(f"{package_name}.core.constants")
    materials_api = importlib.import_module(f"{package_name}.core.materials")
    properties = importlib.import_module(f"{package_name}.properties")
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    project_ops = importlib.import_module(f"{package_name}.operators")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )
    check("Extension version is 0.5.3", manifest.get("version") == "0.5.3")
    check("Persistent project schema remains version 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    token = uuid.uuid4().hex[:8]
    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    records = []
    cleanup_errors = []
    output_directory = tempfile.mkdtemp(prefix="adaptive_atlas_053_")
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
        project.output_normal = True
        project.output_ao = False
        project.output_emission = False
        project.output_alpha = False
        project.packed_orm = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Isolated master layout initializes", initialized, message)

        specifications = (
            ("Large", 128, 8, (1.0, 0.4, 0.2), False),
            ("Medium", 64, 64, (0.2, 1.0, 0.4), True),
            ("Small", 32, 128, (0.4, 0.2, 1.0), False),
        )
        source_uvs = {}
        transform_before = {}
        for index, (label, resolution, source_size, tint, mirrored) in enumerate(specifications):
            base = create_source_image(
                f"{PREFIX}_{label}_Base_{token}", source_size,
                color_values(source_size, tint), is_data=False, tracked_images=images,
            )
            roughness = create_source_image(
                f"{PREFIX}_{label}_Roughness_{token}", source_size,
                scalar_values(source_size, 0.2, 0.8), is_data=True, tracked_images=images,
            )
            metallic = create_source_image(
                f"{PREFIX}_{label}_Metallic_{token}", source_size,
                scalar_values(source_size, 0.1, 0.9), is_data=True, tracked_images=images,
            )
            normal = create_source_image(
                f"{PREFIX}_{label}_Normal_{token}", source_size,
                normal_values(source_size), is_data=True, tracked_images=images,
            )
            source_uv = (
                ((0.85, 0.15), (0.15, 0.15), (0.15, 0.85), (0.85, 0.85))
                if mirrored
                else (
                    ((0.1, 0.2), (0.35, 0.2), (0.35, 0.45), (0.1, 0.45))
                    if index == 0
                    else ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
                )
            )
            record = create_object(
                scene,
                f"{PREFIX}_{label}_{token}",
                resolution,
                source_uv,
                (base, roughness, metallic, normal),
            )
            obj, mesh, material, _principled, _normal_map, _nodes = record
            obj.location = (index * 1.5, -index * 0.75, index * 0.25)
            obj.rotation_euler = (0.2 * index, -0.15 * index, 0.35 * index)
            obj.scale = (1.0 + index * 0.4, 0.8 + index * 0.2, 1.2 - index * 0.1)
            objects.append(obj)
            meshes.append(mesh)
            materials.append(material)
            records.append((record, base, roughness, metallic, normal, mirrored))
            source_uvs[obj.name] = uv_coordinates(mesh.uv_layers["SourceUV"])
            transform_before[obj.name] = transform_signature(obj)

        packed, message = allocation_ops.run_scene_pack(scene)
        check("Three differently sized transformed objects pack", packed, message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check("AdaptiveAtlasUV is generated for all three objects", uv_result.generated_count == 3)

        common_paths = []
        for obj in objects:
            normal_record = materials_api.analyze_object_materials(obj).records_for_channel("NORMAL")[0]
            common_paths.append(
                normal_record.supported
                and normal_record.normal_path == "NORMAL_MAP"
                and normal_record.normal_space == "TANGENT"
                and normal_record.is_data is True
                and any("Normal Map" in item for item in normal_record.connection_path)
            )
        check(
            "Image Texture -> Normal Map -> Principled Normal sources are discovered",
            all(common_paths),
        )

        probe_obj, _mesh, probe_material, probe_principled, probe_map, probe_nodes = records[0][0]
        probe_tree = probe_material.node_tree
        probe_image = probe_nodes["Normal"]
        clear_input_links(probe_tree, probe_principled.inputs["Normal"])
        probe_tree.links.new(probe_image.outputs["Color"], probe_principled.inputs["Normal"])
        direct_record = materials_api.analyze_object_materials(
            probe_obj
        ).records_for_channel("NORMAL")[0]
        check(
            "Direct Image Texture -> Principled Normal is discovered at priority 2",
            direct_record.supported
            and direct_record.normal_path == "DIRECT_IMAGE"
            and direct_record.image == probe_image.image,
        )

        bump = probe_tree.nodes.new("ShaderNodeBump")
        bump.name = "Pass-through Bump"
        clear_input_links(probe_tree, probe_principled.inputs["Normal"])
        probe_tree.links.new(probe_image.outputs["Color"], bump.inputs["Normal"])
        probe_tree.links.new(bump.outputs["Normal"], probe_principled.inputs["Normal"])
        bump_direct_record = materials_api.analyze_object_materials(
            probe_obj
        ).records_for_channel("NORMAL")[0]
        check(
            "Image Texture -> Bump Normal -> Principled Normal is discovered at priority 3",
            bump_direct_record.supported
            and bump_direct_record.normal_path == "DIRECT_IMAGE_VIA_BUMP"
            and bump_direct_record.image == probe_image.image,
        )

        clear_input_links(probe_tree, bump.inputs["Normal"])
        probe_tree.links.new(probe_map.outputs["Normal"], bump.inputs["Normal"])
        bump_map_record = materials_api.analyze_object_materials(
            probe_obj
        ).records_for_channel("NORMAL")[0]
        check(
            "Image Texture -> Normal Map -> Bump Normal is discovered at priority 4",
            bump_map_record.supported
            and bump_map_record.normal_path == "NORMAL_MAP_VIA_BUMP"
            and bump_map_record.image == probe_image.image,
        )

        probe_tree.links.new(probe_image.outputs["Color"], bump.inputs["Height"])
        height_record = materials_api.analyze_object_materials(
            probe_obj
        ).records_for_channel("NORMAL")[0]
        check(
            "Linked Bump Height processing is rejected without choosing the wrong image",
            not height_record.supported
            and height_record.status == "BUMP_HEIGHT_PROCESSING_UNSUPPORTED"
            and height_record.image is None,
        )

        clear_input_links(probe_tree, bump.inputs["Height"])
        clear_input_links(probe_tree, probe_principled.inputs["Normal"])
        probe_tree.links.new(probe_map.outputs["Normal"], probe_principled.inputs["Normal"])

        layout_before = project.region_state_json
        allocations_before = allocation_signature(objects)
        generated = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL"),
        )
        atlases = {
            channel: bpy.data.images.get(f"{project.atlas_name}_{suffix}")
            for channel, suffix in (
                ("BASE_COLOR", "BaseColor"),
                ("ROUGHNESS", "Roughness"),
                ("METALLIC", "Metallic"),
                ("NORMAL", "Normal"),
            )
        }
        images.extend(image for image in atlases.values() if image is not None)
        check("All four accepted channels generate together", generated.success, generated.message)
        check(
            "Exactly Base Color, Roughness, Metallic, and Normal are generated",
            generated.generated_channels == ("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL")
            and all(atlases.values())
            and bpy.data.images.get(f"{project.atlas_name}_ORM") is None,
        )
        check(
            "Normal destination is Non-Color data",
            atlases["NORMAL"] is not None
            and atlases["NORMAL"].colorspace_settings.is_data,
        )

        exact_normal_regions = True
        max_normal_delta = 0.0
        for index, (record, _base, _rough, _metal, normal, _mirrored) in enumerate(records):
            obj = record[0]
            size = obj.adaptive_atlas.assigned_width
            expected = baking.resample_tangent_normal_rgba(
                read_pixels(normal),
                int(normal.size[0]),
                int(normal.size[1]),
                size,
                size,
                source_convention="OPENGL",
            )
            expected = representation_matched_pixels(
                f"{PREFIX}_ExpectedNormal_{index}_{token}",
                expected,
                size,
                size,
                True,
                images,
            )
            actual = region_pixels(atlases["NORMAL"], obj.adaptive_atlas)
            delta = maximum_delta(actual, expected)
            max_normal_delta = max(max_normal_delta, delta)
            exact_normal_regions = exact_normal_regions and delta <= 1.0e-6
        check(
            "Complete Normal sources resample into exact mixed-resolution regions",
            exact_normal_regions,
            f"max delta={max_normal_delta:.9g}",
        )

        unused = unused_coordinate(int(project.atlas_size), objects)
        neutral_reference = representation_matched_pixels(
            f"{PREFIX}_Neutral_{token}", NEUTRAL, 1, 1, True, images
        )
        check(
            "Unused Normal atlas pixels are neutral tangent normals",
            unused is not None
            and maximum_delta(pixel_at(atlases["NORMAL"], *unused), neutral_reference) <= 1.0e-6,
        )
        check(
            "Generation preserves the one master layout and exact allocations",
            project.region_state_json == layout_before
            and allocation_signature(objects) == allocations_before,
        )
        check(
            "Object transforms are unchanged by Normal transfer",
            all(transform_signature(obj) == transform_before[obj.name] for obj in objects),
        )
        mirrored_obj = objects[1]
        mirrored_source = source_uvs[mirrored_obj.name]
        mirrored_atlas = uv_coordinates(mirrored_obj.data.uv_layers["AdaptiveAtlasUV"])
        check(
            "Mirrored UV handedness is preserved by the full-tile affine mapping",
            signed_area(mirrored_source) < 0.0 and signed_area(mirrored_atlas) < 0.0,
        )

        normal_before_missing = tuple(read_pixels(atlases["NORMAL"]))
        other_before_missing = {
            channel: tuple(read_pixels(atlases[channel]))
            for channel in ("BASE_COLOR", "ROUGHNESS", "METALLIC")
        }
        missing_obj = objects[-1]
        missing_record = records[-1][0]
        missing_principled = missing_record[3]
        missing_link = missing_principled.inputs["Normal"].links[0]
        missing_record[2].node_tree.links.remove(missing_link)
        preflight = baking.inspect_normal_transfer(project, objects)
        cancelled = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("NORMAL",),
        )
        check(
            "No compatible Normal source is identified safely and requires confirmation",
            len(preflight.missing_sources) == 1
            and preflight.missing_sources[0].object_name == missing_obj.name
            and preflight.missing_sources[0].channel == "NORMAL"
            and not cancelled.success
            and cancelled.confirmation_required
            and "Normal" in cancelled.message,
            cancelled.message,
        )
        check(
            "Cancel leaves the existing Normal atlas unchanged",
            tuple(read_pixels(atlases["NORMAL"])) == normal_before_missing,
        )

        continued = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("NORMAL",),
            allow_missing_sources=True,
        )
        expected_missing = representation_matched_pixels(
            f"{PREFIX}_MissingNeutral_{token}",
            array("f", NEUTRAL) * (
                missing_obj.adaptive_atlas.assigned_width
                * missing_obj.adaptive_atlas.assigned_height
            ),
            missing_obj.adaptive_atlas.assigned_width,
            missing_obj.adaptive_atlas.assigned_height,
            True,
            images,
        )
        check("Continue succeeds with available Normal sources", continued.success, continued.message)
        check(
            "Missing Normal region resets to neutral without invented data",
            maximum_delta(
                region_pixels(atlases["NORMAL"], missing_obj.adaptive_atlas),
                expected_missing,
            ) <= 1.0e-6,
        )
        check(
            "Normal-only regeneration does not change accepted color/scalar atlases",
            all(
                tuple(read_pixels(atlases[channel])) == other_before_missing[channel]
                for channel in other_before_missing
            ),
        )
        check(
            "Missing-source handling preserves layout, allocations, UVs, and transforms",
            project.region_state_json == layout_before
            and allocation_signature(objects) == allocations_before
            and all(transform_signature(obj) == transform_before[obj.name] for obj in objects)
            and all(
                uv_coordinates(obj.data.uv_layers["SourceUV"]) == source_uvs[obj.name]
                for obj in objects
            ),
        )

        saved = baking.save_generated_map(
            project,
            bpy.data.images,
            "NORMAL",
            resolve_path=bpy.path.abspath,
        )
        check(
            "Current generated Normal map saves through the accepted save backend",
            saved.success and Path(saved.filepath).is_file(),
            saved.message,
        )
    except Exception as error:
        check("Isolated Blender 0.5.3 fixture completes", False, str(error))
    finally:
        for obj in reversed(objects):
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"object {getattr(obj, 'name', '?')}: {error}")
        for material in reversed(materials):
            try:
                bpy.data.materials.remove(material)
            except Exception as error:
                cleanup_errors.append(f"material {getattr(material, 'name', '?')}: {error}")
        for mesh in reversed(meshes):
            try:
                bpy.data.meshes.remove(mesh)
            except Exception as error:
                cleanup_errors.append(f"mesh {getattr(mesh, 'name', '?')}: {error}")
        seen_images = set()
        for image in reversed(images):
            try:
                pointer = int(image.as_pointer())
                if pointer and pointer not in seen_images and image.name in bpy.data.images:
                    seen_images.add(pointer)
                    bpy.data.images.remove(image)
            except Exception as error:
                cleanup_errors.append(f"image {getattr(image, 'name', '?')}: {error}")
        if scene is not None:
            try:
                bpy.data.scenes.remove(scene)
            except Exception as error:
                cleanup_errors.append(f"scene {getattr(scene, 'name', '?')}: {error}")
        try:
            shutil.rmtree(output_directory)
        except Exception as error:
            cleanup_errors.append(f"output directory: {error}")
    check("Temporary 0.5.3 fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] In OUTPUT MAPS enable Base Color, Roughness, Metallic, and Normal. "
        "Confirm the compact button/save-icon rows have subtle vertical separation. "
        "Use transformed meshes with at least one mirrored UV island and the common "
        "Image Texture (Non-Color) -> Normal Map (Tangent/OpenGL, Strength 1) -> "
        "Principled Normal setup; Generate Atlas Textures and visually compare exact "
        "cross-channel region alignment and normal shading."
    )
    print(
        "[MANUAL] Inspect the generated Normal image: confirm it is Non-Color, unused "
        "space is neutral blue, allocation edges do not alter neighboring regions, and "
        "source materials/images/UVs/object transforms remain unchanged."
    )
    print(
        "[MANUAL] Remove one compatible Normal Map chain and run Generate Atlas Textures. "
        "Verify the dialog names that object and Normal; Cancel preserves the existing "
        "atlas, while Continue regenerates available objects and leaves that region neutral."
    )


if __name__ == "__main__":
    main()
