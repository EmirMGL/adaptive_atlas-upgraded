"""Blender acceptance helper for Adaptive Atlas 0.6.1.

Run in Blender's Scripting workspace after installing/enabling the extension.
Automated output is deliberately separated into the 0.6.0 Core PBR checkpoint
and the 0.6.1 Final Atlas Material milestone. Temporary fixtures are removed
before the short manual visual checklist is printed.
"""

from array import array
import importlib
from math import sqrt
from pathlib import Path
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_061"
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


def maximum_delta(left, right):
    if len(left) != len(right):
        return float("inf")
    return max((abs(a - b) for a, b in zip(left, right)), default=0.0)


def representation_matched_pixels(name, values, width, height, is_data, tracked):
    """Round expected values through Blender's destination image representation."""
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
    tracked.append(reference)
    return read_pixels(reference)


def same_rna(left, right):
    """Compare Blender RNA wrappers by their underlying data pointer."""
    if left is None or right is None:
        return left is right
    left_pointer = getattr(left, "as_pointer", None)
    right_pointer = getattr(right, "as_pointer", None)
    if callable(left_pointer) and callable(right_pointer):
        try:
            return int(left_pointer()) == int(right_pointer())
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    try:
        return bool(left == right)
    except Exception:
        return False


def color_values(size, tint):
    values = array("f")
    denominator = max(1, size - 1)
    for y in range(size):
        for x in range(size):
            factor = (x + y) / (2.0 * denominator)
            values.extend((
                tint[0] * (0.35 + 0.65 * factor),
                tint[1] * (0.35 + 0.65 * factor),
                tint[2] * (0.35 + 0.65 * factor),
                1.0,
            ))
    return values


def scalar_values(size, low, high):
    values = array("f")
    denominator = max(1, size - 1)
    for y in range(size):
        for x in range(size):
            value = low + (high - low) * ((x + y) / (2.0 * denominator))
            values.extend((value, value, value, 1.0))
    return values


def normal_values(size):
    values = array("f")
    denominator = max(1, size - 1)
    for y in range(size):
        for x in range(size):
            tangent_x = ((x / denominator) * 2.0 - 1.0) * 0.4
            tangent_y = ((y / denominator) * 2.0 - 1.0) * 0.3
            tangent_z = sqrt(max(0.0, 1.0 - tangent_x ** 2 - tangent_y ** 2))
            values.extend((
                tangent_x * 0.5 + 0.5,
                tangent_y * 0.5 + 0.5,
                tangent_z * 0.5 + 0.5,
                1.0,
            ))
    return values


def create_image(name, size, values, *, is_data, tracked):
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
    tracked.append(image)
    return image


def create_object(scene, name, resolution, sources, tracked_meshes, tracked_materials):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
         (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (),
        ((0, 1, 2, 3),),
    )
    mesh.update()
    source_uv = mesh.uv_layers.new(name="SourceUV", do_init=False)
    for loop, coordinate in zip(
        source_uv.data,
        ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
    ):
        loop.uv = coordinate
    source_uv.active_render = True

    material = bpy.data.materials.new(f"{name}_SourceMaterial")
    material.use_nodes = True
    tree = material.node_tree
    principled = next(
        node for node in tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    for label, image, socket_name in (
        ("Base Color", sources["BASE_COLOR"], "Base Color"),
        ("Roughness", sources["ROUGHNESS"], "Roughness"),
        ("Metallic", sources["METALLIC"], "Metallic"),
    ):
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.name = f"{label} Source"
        texture.image = image
        tree.links.new(texture.outputs["Color"], principled.inputs[socket_name])
    normal_texture = tree.nodes.new("ShaderNodeTexImage")
    normal_texture.name = "Normal Source"
    normal_texture.image = sources["NORMAL"]
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.space = "TANGENT"
    normal_map.uv_map = "SourceUV"
    if hasattr(normal_map, "convention"):
        normal_map.convention = "OPENGL"
    normal_map.inputs["Strength"].default_value = 1.0
    tree.links.new(normal_texture.outputs["Color"], normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], principled.inputs["Normal"])
    mesh.materials.append(material)

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    allocation = obj.adaptive_atlas
    allocation.enabled = True
    allocation.allocation_id = f"aa-061-{uuid.uuid4().hex}"
    allocation.requested_resolution = resolution
    allocation.source_uv_layer = "SourceUV"
    tracked_meshes.append(mesh)
    tracked_materials.append(material)
    return obj


def allocation_signature(objects):
    return tuple(
        (
            obj.adaptive_atlas.allocation_id,
            obj.adaptive_atlas.assigned_region_id,
            obj.adaptive_atlas.assigned_x,
            obj.adaptive_atlas.assigned_y,
            obj.adaptive_atlas.assigned_width,
            obj.adaptive_atlas.assigned_height,
        )
        for obj in objects
    )


def region_pixels(image, allocation):
    atlas_width = int(image.size[0])
    pixels = read_pixels(image)
    result = array("f")
    for local_y in range(allocation.assigned_height):
        start = (
            (allocation.assigned_y + local_y) * atlas_width
            + allocation.assigned_x
        ) * 4
        end = start + allocation.assigned_width * 4
        result.extend(pixels[start:end])
    return result


def node_by_id(material, identifier):
    return next(
        (node for node in material.node_tree.nodes if node.bl_idname == identifier),
        None,
    )


def texture_by_name(material, name):
    return next(
        (node for node in material.node_tree.nodes if node.name == name),
        None,
    )


def linked_from(socket):
    return socket.links[0].from_node if len(socket.links) == 1 else None


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    baking = importlib.import_module(f"{package_name}.core.baking")
    final_material = importlib.import_module(f"{package_name}.core.final_material")
    images_api = importlib.import_module(f"{package_name}.core.images")
    properties = importlib.import_module(f"{package_name}.properties")
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    project_ops = importlib.import_module(f"{package_name}.operators")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )

    print("\n=== CHECKPOINT D — Core PBR Atlas ===")
    check("Extension version advances directly to 0.6.1", manifest.get("version") == "0.6.1")
    check("Persistent project schema remains version 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    token = uuid.uuid4().hex[:8]
    scene = None
    project = None
    objects = []
    meshes = []
    source_materials = []
    images = []
    atlas_images = {}
    cleanup_errors = []
    preserved_final = bpy.data.materials.get("MAT_AdaptiveAtlas")
    preserved_final_name = (
        str(preserved_final.name) if preserved_final is not None else ""
    )
    try:
        if preserved_final is not None:
            preserved_final.name = f"{PREFIX}_Preserved_{token}"
        scene = bpy.data.scenes.new(f"{PREFIX}_Scene_{token}")
        project = scene.adaptive_atlas
        project.atlas_name = f"{PREFIX}_{token}"
        project.atlas_size = 512
        project.default_cell_size = 128
        project.minimum_region_size = 32
        project.output_base_color = True
        project.output_roughness = True
        project.output_metallic = True
        project.output_normal = True
        project.output_ao = False
        project.output_emission = False
        project.output_alpha = False
        project.packed_orm = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Master Atlas layout initializes", initialized, message)

        specifications = (
            ("Large", 128, 8, (1.0, 0.35, 0.15)),
            ("Medium", 64, 16, (0.2, 1.0, 0.4)),
            ("Small", 32, 32, (0.35, 0.2, 1.0)),
        )
        object_sources = {}
        for index, (label, resolution, source_size, tint) in enumerate(specifications):
            sources = {
                "BASE_COLOR": create_image(
                    f"{PREFIX}_{label}_Base_{token}", source_size,
                    color_values(source_size, tint), is_data=False, tracked=images,
                ),
                "ROUGHNESS": create_image(
                    f"{PREFIX}_{label}_Roughness_{token}", source_size,
                    scalar_values(source_size, 0.15, 0.85), is_data=True, tracked=images,
                ),
                "METALLIC": create_image(
                    f"{PREFIX}_{label}_Metallic_{token}", source_size,
                    scalar_values(source_size, 0.05, 0.95), is_data=True, tracked=images,
                ),
                "NORMAL": create_image(
                    f"{PREFIX}_{label}_Normal_{token}", source_size,
                    normal_values(source_size), is_data=True, tracked=images,
                ),
            }
            obj = create_object(
                scene,
                f"{PREFIX}_{label}_{token}",
                resolution,
                sources,
                meshes,
                source_materials,
            )
            obj.location = (index * 1.25, index * -0.5, index * 0.25)
            obj.rotation_euler = (index * 0.1, index * -0.2, index * 0.3)
            obj.scale = (1.0 + index * 0.2, 1.0 - index * 0.1, 1.0 + index * 0.15)
            objects.append(obj)
            object_sources[obj.name] = sources

        packed, message = allocation_ops.run_scene_pack(scene)
        check("Mixed 128/64/32 objects pack into one layout", packed, message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check(
            "One AdaptiveAtlasUV is generated for every object",
            uv_result.generated_count == 3
            and all("AdaptiveAtlasUV" in obj.data.uv_layers for obj in objects),
        )
        layout_before = project.region_state_json
        allocations_before = allocation_signature(objects)

        generated = baking.generate_atlas_textures(
            project,
            objects,
            bpy.data.images,
            channels=("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL"),
        )
        suffixes = {
            "BASE_COLOR": "BaseColor",
            "ROUGHNESS": "Roughness",
            "METALLIC": "Metallic",
            "NORMAL": "Normal",
        }
        atlas_images = {
            channel: bpy.data.images.get(f"{project.atlas_name}_{suffix}")
            for channel, suffix in suffixes.items()
        }
        images.extend(image for image in atlas_images.values() if image is not None)
        check("All four Core PBR maps generate together", generated.success, generated.message)
        check(
            "All four maps use the identical 512 x 512 Atlas Size",
            all(image is not None and tuple(image.size[:2]) == (512, 512)
                for image in atlas_images.values()),
        )
        check(
            "Base Color is color; Roughness, Metallic, and Normal are Non-Color",
            atlas_images["BASE_COLOR"] is not None
            and not atlas_images["BASE_COLOR"].colorspace_settings.is_data
            and all(atlas_images[channel].colorspace_settings.is_data
                    for channel in ("ROUGHNESS", "METALLIC", "NORMAL")),
        )
        image_plan = images_api.build_atlas_image_plan(project)
        check(
            "All four maps carry the same authoritative layout identity and exact channel identity",
            all(
                atlas_images[channel].get(images_api.LAYOUT_IMAGE_KEY) == image_plan.layout_identity
                and atlas_images[channel].get(images_api.OUTPUT_IMAGE_KEY) == channel
                for channel in atlas_images
            ),
        )

        all_regions_match = True
        max_delta = 0.0
        for obj in objects:
            allocation = obj.adaptive_atlas
            for channel in ("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL"):
                source = object_sources[obj.name][channel]
                if channel == "NORMAL":
                    expected = baking.resample_tangent_normal_rgba(
                        read_pixels(source), int(source.size[0]), int(source.size[1]),
                        allocation.assigned_width, allocation.assigned_height,
                        source_convention="OPENGL",
                    )
                else:
                    expected = baking.resample_rgba_bilinear(
                        read_pixels(source), int(source.size[0]), int(source.size[1]),
                        allocation.assigned_width, allocation.assigned_height,
                        force_opaque=True,
                    )
                expected = representation_matched_pixels(
                    f"{PREFIX}_Expected_{channel}_{obj.name}_{token}",
                    expected,
                    allocation.assigned_width,
                    allocation.assigned_height,
                    channel != "BASE_COLOR",
                    images,
                )
                actual = region_pixels(atlas_images[channel], allocation)
                delta = maximum_delta(actual, expected)
                max_delta = max(max_delta, delta)
                all_regions_match = all_regions_match and delta <= 2.0e-6
        check(
            "Every channel transfers into the same exact object rectangles",
            all_regions_match,
            f"max pixel delta={max_delta:.9g}",
        )
        check(
            "Core PBR generation does not repack or alter object placement",
            project.region_state_json == layout_before
            and allocation_signature(objects) == allocations_before,
        )
        check(
            "Exactly the four requested standalone maps exist; no ORM is produced",
            generated.generated_channels == ("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL")
            and all(atlas_images.values())
            and bpy.data.images.get(f"{project.atlas_name}_ORM") is None,
        )

        print("\n=== 0.6.1 — Final Atlas Material ===")
        material_result = final_material.create_final_atlas_material(
            project, bpy.data.images, bpy.data.materials
        )
        material = material_result.material
        check("MAT_AdaptiveAtlas is created", material_result.success and material is not None, material_result.message)
        check(
            "The final material uses Principled BSDF and Material Output",
            material is not None
            and node_by_id(material, "ShaderNodeBsdfPrincipled") is not None
            and node_by_id(material, "ShaderNodeOutputMaterial") is not None,
        )
        uv_node = node_by_id(material, "ShaderNodeUVMap") if material else None
        texture_names = {
            "BASE_COLOR": "Adaptive Atlas Base Color",
            "ROUGHNESS": "Adaptive Atlas Roughness",
            "METALLIC": "Adaptive Atlas Metallic",
            "NORMAL": "Adaptive Atlas Normal",
        }
        texture_nodes = {
            channel: texture_by_name(material, name) if material else None
            for channel, name in texture_names.items()
        }
        check(
            "One explicit AdaptiveAtlasUV node drives every Atlas texture",
            uv_node is not None
            and uv_node.uv_map == "AdaptiveAtlasUV"
            and len([node for node in material.node_tree.nodes
                     if node.bl_idname == "ShaderNodeUVMap"]) == 1
            and all(
                texture is not None
                and same_rna(linked_from(texture.inputs["Vector"]), uv_node)
                for texture in texture_nodes.values()
            ),
        )
        check(
            "Each texture node references only its matching generated map",
            all(
                texture_nodes[channel] is not None
                and same_rna(texture_nodes[channel].image, atlas_images[channel])
                for channel in texture_nodes
            ),
        )
        principled = node_by_id(material, "ShaderNodeBsdfPrincipled") if material else None
        check(
            "Base Color, Roughness, and Metallic connect to matching Principled inputs",
            principled is not None
            and same_rna(linked_from(principled.inputs["Base Color"]), texture_nodes["BASE_COLOR"])
            and same_rna(linked_from(principled.inputs["Roughness"]), texture_nodes["ROUGHNESS"])
            and same_rna(linked_from(principled.inputs["Metallic"]), texture_nodes["METALLIC"]),
        )
        normal_map = node_by_id(material, "ShaderNodeNormalMap") if material else None
        check(
            "Normal uses Image Texture -> tangent OpenGL Normal Map -> Principled Normal",
            normal_map is not None
            and normal_map.space == "TANGENT"
            and normal_map.uv_map == "AdaptiveAtlasUV"
            and abs(normal_map.inputs["Strength"].default_value - 1.0) <= 1.0e-9
            and same_rna(linked_from(normal_map.inputs["Color"]), texture_nodes["NORMAL"])
            and same_rna(linked_from(principled.inputs["Normal"]), normal_map),
        )

        images_api.mark_destination_generated(atlas_images["ROUGHNESS"], False)
        missing_result = final_material.create_final_atlas_material(
            project, bpy.data.images, bpy.data.materials
        )
        missing_material = missing_result.material
        missing_principled = (
            node_by_id(missing_material, "ShaderNodeBsdfPrincipled")
            if missing_material else None
        )
        missing_textures = (
            [node for node in missing_material.node_tree.nodes
             if node.bl_idname == "ShaderNodeTexImage"]
            if missing_material else []
        )
        check(
            "An enabled but unavailable map stays unlinked with no channel fallback",
            missing_result.success
            and missing_result.unavailable_channels == ("ROUGHNESS",)
            and missing_principled is not None
            and len(missing_principled.inputs["Roughness"].links) == 0
            and all(not same_rna(node.image, atlas_images["ROUGHNESS"])
                    for node in missing_textures)
            and len(missing_textures) == 3,
            missing_result.message,
        )
        project.output_base_color = False
        project.output_normal = False
        subset_result = final_material.create_final_atlas_material(
            project, bpy.data.images, bpy.data.materials
        )
        subset_material = subset_result.material
        subset_textures = (
            [node for node in subset_material.node_tree.nodes
             if node.bl_idname == "ShaderNodeTexImage"]
            if subset_material else []
        )
        check(
            "Enabled/generated subsets rebuild safely with disabled inputs at defaults",
            subset_result.success
            and subset_result.connected_channels == ("METALLIC",)
            and len(subset_textures) == 1
            and same_rna(subset_textures[0].image, atlas_images["METALLIC"])
            and node_by_id(subset_material, "ShaderNodeNormalMap") is None,
            subset_result.message,
        )
        check(
            "Final material creation preserves hierarchy, allocations, UVs, and source materials",
            project.region_state_json == layout_before
            and allocation_signature(objects) == allocations_before
            and all(obj.data.materials[0] in source_materials for obj in objects),
        )
    except Exception as error:
        check("Isolated Blender 0.6.1 fixture completes", False, str(error))
    finally:
        final = bpy.data.materials.get("MAT_AdaptiveAtlas")
        if (
            final is not None
            and project is not None
            and final.get(final_material.PROJECT_MATERIAL_KEY) == project.atlas_name
        ):
            try:
                bpy.data.materials.remove(final, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"final material: {error}")
        for obj in reversed(objects):
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"object {getattr(obj, 'name', '?')}: {error}")
        for material in reversed(source_materials):
            try:
                if material.name in bpy.data.materials:
                    bpy.data.materials.remove(material, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"material {getattr(material, 'name', '?')}: {error}")
        for mesh in reversed(meshes):
            try:
                if mesh.name in bpy.data.meshes:
                    bpy.data.meshes.remove(mesh)
            except Exception as error:
                cleanup_errors.append(f"mesh {getattr(mesh, 'name', '?')}: {error}")
        seen = set()
        for image in reversed(images):
            try:
                pointer = int(image.as_pointer())
                if pointer and pointer not in seen and image.name in bpy.data.images:
                    seen.add(pointer)
                    bpy.data.images.remove(image)
            except Exception as error:
                cleanup_errors.append(f"image {getattr(image, 'name', '?')}: {error}")
        if scene is not None:
            try:
                bpy.data.scenes.remove(scene)
            except Exception as error:
                cleanup_errors.append(f"scene {getattr(scene, 'name', '?')}: {error}")
        if preserved_final is not None:
            try:
                if preserved_final.name in bpy.data.materials:
                    preserved_final.name = preserved_final_name
            except Exception as error:
                cleanup_errors.append(f"preserved final material: {error}")
    check("Temporary 0.6.1 fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))

    print(f"\n[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] Generate Base Color, Roughness, Metallic, and Normal for mixed 128/64/32 "
        "objects, inspect the four images side-by-side, and confirm every object boundary "
        "and recognizable texture feature is visually aligned with AdaptiveAtlasUV."
    )
    print(
        "[MANUAL] Create Final Atlas Material, preview MAT_AdaptiveAtlas on an appropriate "
        "temporary test mesh/material slot, and confirm color, roughness, metallic response, "
        "and tangent-space normal shading match the source appearance under moved lighting."
    )
    print(
        "[MANUAL] Toggle several OUTPUT MAPS off/on, remove one generated map, recreate the "
        "material, and confirm disabled/missing channels use Principled defaults without "
        "wrong-image fallback or changes to source objects/materials."
    )


if __name__ == "__main__":
    main()
