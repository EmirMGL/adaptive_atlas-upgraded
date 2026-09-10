"""Combined Blender acceptance helper for Adaptive Atlas 0.7.0–0.7.2.

Run from Blender's Scripting workspace after installing/enabling the extension.
The helper creates a uniquely named isolated scene, exercises the complete core
workflow plus secondary channels and ORM, prints machine-readable PASS/FAIL
lines, and removes its temporary Blender data and saved texture files.
"""

from array import array
import importlib
from pathlib import Path
import tempfile
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_072"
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


def scalar_pixels(size, value):
    return array("f", (value, value, value, 1.0)) * (size * size)


def color_pixels(size, color):
    return array("f", (*color, 1.0)) * (size * size)


def create_image(name, size, values, *, is_data, tracked):
    image = bpy.data.images.new(
        name, width=size, height=size, alpha=True,
        float_buffer=False, is_data=is_data, tiled=False,
    )
    image.pixels.foreach_set(values)
    image.update()
    tracked.append(image)
    return image


def emission_socket(principled):
    return principled.inputs.get("Emission Color") or principled.inputs.get("Emission")


def create_source_material(
    name, sources, alpha_path, tracked,
    missing_orm_channels=(), normal_style="CONNECTED",
):
    material = bpy.data.materials.new(name)
    tracked.append(material)
    material.use_nodes = True
    tree = material.node_tree
    principled = next(
        node for node in tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    output = next(
        node for node in tree.nodes
        if node.bl_idname == "ShaderNodeOutputMaterial"
    )

    for channel, socket in (
        ("BASE_COLOR", principled.inputs["Base Color"]),
        ("ROUGHNESS", principled.inputs["Roughness"]),
        ("METALLIC", principled.inputs["Metallic"]),
        ("EMISSION", emission_socket(principled)),
    ):
        if channel in missing_orm_channels:
            continue
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.name = f"{channel} Source"
        texture.image = sources[channel]
        tree.links.new(texture.outputs["Color"], socket)

    normal_texture = tree.nodes.new("ShaderNodeTexImage")
    normal_texture.name = "NORMAL Source"
    normal_texture.image = sources["NORMAL"]
    if normal_style == "BUMP":
        bump = tree.nodes.new("ShaderNodeBump")
        tree.links.new(normal_texture.outputs["Color"], bump.inputs["Normal"])
    else:
        normal_map = tree.nodes.new("ShaderNodeNormalMap")
        normal_map.space = "TANGENT"
        normal_map.uv_map = "SourceUV"
        normal_map.inputs["Strength"].default_value = 1.0
        if hasattr(normal_map, "convention"):
            normal_map.convention = "OPENGL"
        tree.links.new(normal_texture.outputs["Color"], normal_map.inputs["Color"])
        if normal_style == "CONNECTED":
            tree.links.new(normal_map.outputs["Normal"], principled.inputs["Normal"])

    if "AO" not in missing_orm_channels:
        ao_texture = tree.nodes.new("ShaderNodeTexImage")
        ao_texture.name = "AO Source"
        ao_texture.image = sources["AO"]
        ao_node = tree.nodes.new("ShaderNodeAmbientOcclusion")
        ao_node.name = "Deliberate AO Marker"
        tree.links.new(ao_texture.outputs["Color"], ao_node.inputs["Color"])

    alpha_texture = tree.nodes.new("ShaderNodeTexImage")
    alpha_texture.name = "ALPHA Source"
    alpha_texture.image = sources["ALPHA"]
    if alpha_path == "ALPHA":
        tree.links.new(alpha_texture.outputs["Alpha"], principled.inputs["Alpha"])
    elif alpha_path == "COLOR":
        tree.links.new(alpha_texture.outputs["Color"], principled.inputs["Alpha"])
    else:
        tree.links.remove(output.inputs["Surface"].links[0])
        transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
        mix = tree.nodes.new("ShaderNodeMixShader")
        tree.links.new(alpha_texture.outputs["Alpha"], mix.inputs[0])
        tree.links.new(transparent.outputs["BSDF"], mix.inputs[1])
        tree.links.new(principled.outputs["BSDF"], mix.inputs[2])
        tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    return material


def create_object(scene, name, resolution, material, tracked_objects, tracked_meshes):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    tracked_meshes.append(mesh)
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
         (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (), ((0, 1, 2, 3),),
    )
    mesh.update()
    source_uv = mesh.uv_layers.new(name="SourceUV", do_init=False)
    for loop, coordinate in zip(
        source_uv.data,
        ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
    ):
        loop.uv = coordinate
    source_uv.active_render = True
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    tracked_objects.append(obj)
    scene.collection.objects.link(obj)
    allocation = obj.adaptive_atlas
    allocation.enabled = True
    allocation.allocation_id = f"aa-072-{uuid.uuid4().hex}"
    allocation.requested_resolution = resolution
    allocation.source_uv_layer = "SourceUV"
    return obj


def image_pixel(image, x, y):
    values = array("f", (0.0,)) * (int(image.size[0]) * int(image.size[1]) * 4)
    image.pixels.foreach_get(values)
    start = (y * int(image.size[0]) + x) * 4
    return tuple(values[start:start + 4])


def close_enough(actual, expected, tolerance=2.0e-3):
    return all(abs(a - b) <= tolerance for a, b in zip(actual, expected))


def main():
    live_scene = bpy.context.scene
    live_window = getattr(bpy.context, "window", None)
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    baking = importlib.import_module(f"{package_name}.core.baking")
    final_material = importlib.import_module(f"{package_name}.core.final_material")
    images_api = importlib.import_module(f"{package_name}.core.images")
    materials_api = importlib.import_module(f"{package_name}.core.materials")
    output_api = importlib.import_module(f"{package_name}.core.output_objects")
    project_ops = importlib.import_module(f"{package_name}.operators")
    properties = importlib.import_module(f"{package_name}.properties")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )

    token = uuid.uuid4().hex[:8]
    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    cleanup_errors = []
    output_collection = None
    with tempfile.TemporaryDirectory(prefix="aa_accept_072_") as output_directory:
        try:
            print("\n=== 0.7.0 — CHECKPOINT E: END-TO-END CORE WORKFLOW ===")
            check("Extension version is 0.7.2", manifest.get("version") == "0.7.2")
            check("Persistent project schema remains 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)
            scene = bpy.data.scenes.new(f"{PREFIX}_Scene_{token}")
            if live_window is not None:
                live_window.scene = scene
            project = scene.adaptive_atlas
            project.atlas_name = f"{PREFIX}_{token}"
            project.atlas_size = 512
            project.default_cell_size = 128
            project.minimum_region_size = 32
            project.output_directory = output_directory
            for definition in images_api.CHANNEL_DEFINITIONS:
                setattr(project, definition.property_name, True)
            project.packed_orm = True
            initialized, message = project_ops.initialize_atlas_project(scene)
            check("Atlas hierarchy initializes", initialized, message)

            specifications = (
                ("AlphaSocket", 128, "ALPHA", 0.2, 0.35, 0.1, (), "CONNECTED"),
                ("ColorSocket", 64, "COLOR", 0.5, 0.6, 0.45, ("AO",), "NORMAL_MAP"),
                ("TransparentMix", 32, "MIX", 0.8, 0.85, 0.9, ("ROUGHNESS", "METALLIC"), "BUMP"),
            )
            for (
                label, resolution, alpha_path, ao_value, roughness_value,
                metallic_value, missing_orm_channels, normal_style,
            ) in specifications:
                source_size = 4
                source_images = {
                    "BASE_COLOR": create_image(
                        f"{PREFIX}_{label}_Base_{token}", source_size,
                        color_pixels(source_size, (0.25, 0.5, 0.75)),
                        is_data=False, tracked=images,
                    ),
                    "ROUGHNESS": create_image(
                        f"{PREFIX}_{label}_Rough_{token}", source_size,
                        scalar_pixels(source_size, roughness_value),
                        is_data=True, tracked=images,
                    ),
                    "METALLIC": create_image(
                        f"{PREFIX}_{label}_Metal_{token}", source_size,
                        scalar_pixels(source_size, metallic_value),
                        is_data=True, tracked=images,
                    ),
                    "NORMAL": create_image(
                        f"{PREFIX}_{label}_Normal_{token}", source_size,
                        color_pixels(source_size, (0.5, 0.5, 1.0)),
                        is_data=True, tracked=images,
                    ),
                    "AO": create_image(
                        f"{PREFIX}_{label}_AO_{token}", source_size,
                        scalar_pixels(source_size, ao_value),
                        is_data=True, tracked=images,
                    ),
                    "EMISSION": create_image(
                        f"{PREFIX}_{label}_Emission_{token}", source_size,
                        color_pixels(source_size, (0.1, 0.2, 0.3)),
                        is_data=False, tracked=images,
                    ),
                    "ALPHA": create_image(
                        f"{PREFIX}_{label}_Alpha_{token}", source_size,
                        array("f", (0.7, 0.7, 0.7, 0.7)) * (source_size * source_size),
                        is_data=alpha_path == "COLOR", tracked=images,
                    ),
                }
                material = create_source_material(
                    f"{PREFIX}_{label}_Material_{token}",
                    source_images,
                    alpha_path,
                    materials,
                    missing_orm_channels,
                    normal_style,
                )
                create_object(
                    scene, f"{PREFIX}_{label}_{token}", resolution,
                    material, objects, meshes,
                )
            packed, message = allocation_ops.run_scene_pack(scene)
            check("Mixed 128/64/32 objects pack in one master layout", packed, message)
            locked, message = allocation_ops.set_objects_locked(
                scene, (objects[0],), True
            )
            check("Lock state is synchronized through the allocation backend", locked, message)
            uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
            check("AdaptiveAtlasUV is generated for every allocated object", uv_result.generated_count == 3)
            layout_before = project.region_state_json
            allocation_before = tuple(
                (obj.adaptive_atlas.assigned_region_id,
                 obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y,
                 obj.adaptive_atlas.assigned_width, obj.adaptive_atlas.locked)
                for obj in objects
            )

            print("\n=== 0.7.1 — SECONDARY CHANNELS ===")
            reports = tuple(materials_api.analyze_object_materials(obj) for obj in objects)
            ao_records = tuple(
                report.records_for_channel("AO")[0] for report in reports
            )
            check(
                "AO is recognized only through Image Texture -> Ambient Occlusion",
                sum(record.supported for record in ao_records) == 2
                and any(
                    record.status == "AO_SOURCE_MISSING"
                    and record.constant_value == 1.0
                    for record in ao_records
                ),
            )
            check(
                "All agreed Alpha source hierarchies are recognized",
                all(report.records_for_channel("ALPHA")[0].supported for report in reports),
            )
            check(
                "Connected and floating Normal Map/Bump sources are recognized",
                tuple(
                    report.records_for_channel("NORMAL")[0].normal_path
                    for report in reports
                ) == ("NORMAL_MAP", "FLOATING_NORMAL_MAP", "FLOATING_IMAGE_VIA_BUMP"),
            )
            generated = baking.generate_atlas_textures(
                project, objects, bpy.data.images,
                channels=tuple(definition.channel for definition in images_api.CHANNEL_DEFINITIONS),
                allow_missing_sources=True,
            )
            expected_outputs = tuple(definition.channel for definition in images_api.CHANNEL_DEFINITIONS) + ("ORM",)
            check("Core, secondary, and ORM outputs generate together", generated.success, generated.message)
            check("Exactly seven standalone maps plus ORM are generated", generated.generated_channels == expected_outputs)
            check(
                "Texture generation preserves layout, lock, and allocation ownership",
                project.region_state_json == layout_before
                and allocation_before == tuple(
                    (obj.adaptive_atlas.assigned_region_id,
                     obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y,
                     obj.adaptive_atlas.assigned_width, obj.adaptive_atlas.locked)
                    for obj in objects
                ),
            )

            print("\n=== 0.7.2 — OPTIONAL ORM PACKING ===")
            orm = bpy.data.images.get(f"{project.atlas_name}_ORM")
            check(
                "ORM is one Non-Color Atlas-size packed destination",
                orm is not None and tuple(orm.size[:2]) == (512, 512)
                and orm.colorspace_settings.is_data,
            )
            orm_matches = True
            expected_by_width = {
                resolution: (
                    1.0 if "AO" in missing else ao,
                    0.5 if "ROUGHNESS" in missing else roughness,
                    0.0 if "METALLIC" in missing else metallic,
                    1.0,
                )
                for _label, resolution, _path, ao, roughness, metallic, missing, _normal
                in specifications
            }
            for obj in objects:
                allocation = obj.adaptive_atlas
                actual = image_pixel(orm, allocation.assigned_x, allocation.assigned_y)
                orm_matches = orm_matches and close_enough(
                    actual, expected_by_width[allocation.assigned_width]
                )
            check("ORM packs R=AO, G=Roughness, B=Metallic in owned regions", orm_matches)

            first_allocation = objects[0].adaptive_atlas
            image_plan = images_api.build_atlas_image_plan(project)
            generated_destinations = tuple(
                bpy.data.images.get(destination.image_name)
                for destination in image_plan.destinations
            )
            output_samples_before = tuple(
                image_pixel(
                    image,
                    first_allocation.assigned_x,
                    first_allocation.assigned_y,
                )
                for image in generated_destinations
            )
            invalid_roughness = next(
                image for image in images
                if "AlphaSocket_Rough" in image.name
            )
            valid_roughness_pixels = array("f", (0.0,)) * len(invalid_roughness.pixels)
            invalid_roughness.pixels.foreach_get(valid_roughness_pixels)
            invalid_roughness.pixels.foreach_set(
                array("f", (0.1, 0.5, 0.9, 1.0))
                * (int(invalid_roughness.size[0]) * int(invalid_roughness.size[1]))
            )
            orm_preflight_error = ""
            try:
                orm_preflights = baking.inspect_selected_texture_transfers(
                    project,
                    objects,
                    tuple(definition.channel for definition in images_api.CHANNEL_DEFINITIONS),
                )
                baking.preflight_orm_sources(project, orm_preflights)
            except baking.ORMPackingError as error:
                orm_preflight_error = str(error)
            output_samples_after = tuple(
                image_pixel(
                    image,
                    first_allocation.assigned_x,
                    first_allocation.assigned_y,
                )
                for image in generated_destinations
            )
            invalid_roughness.pixels.foreach_set(valid_roughness_pixels)
            invalid_roughness.update()
            check(
                "ORM incompatibility is reported by object/channel before outputs change",
                "AlphaSocket" in orm_preflight_error
                and "Roughness" in orm_preflight_error
                and "grayscale" in orm_preflight_error
                and output_samples_after == output_samples_before,
                orm_preflight_error,
            )

            material_result = final_material.create_final_atlas_material(
                project, bpy.data.images, bpy.data.materials,
            )
            check(
                "Final material uses generated core, AO, Emission, and Alpha maps",
                material_result.success
                and set(material_result.connected_channels) == {
                    "BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL", "AO", "EMISSION", "ALPHA",
                },
                material_result.message,
            )
            final_nodes = material_result.material.node_tree.nodes
            final_principled = final_nodes.get("Principled BSDF")
            final_normal_map = final_nodes.get("Normal Map")
            final_ao = final_nodes.get("Ambient Occlusion")
            texture_order = tuple(
                node.name for node in sorted(
                    (node for node in final_nodes if node.bl_idname == "ShaderNodeTexImage"),
                    key=lambda node: node.location.y,
                    reverse=True,
                )
            )
            check(
                "Final texture nodes use the requested vertical order",
                texture_order == (
                    "Atlas AO Image", "Adaptive Atlas Base Color",
                    "Adaptive Atlas Metallic", "Adaptive Atlas Roughness",
                    "Adaptive Atlas Alpha", "Atlas Normal Image",
                    "Adaptive Atlas Emission",
                ),
            )
            check(
                "Final Normal uses Atlas Normal Image -> Normal Map -> Principled Normal",
                final_normal_map is not None
                and final_normal_map.inputs["Color"].links[0].from_node.name == "Atlas Normal Image"
                and final_principled.inputs["Normal"].links[0].from_node == final_normal_map,
            )
            check(
                "Final AO uses a floating Atlas AO Image -> Ambient Occlusion node",
                final_ao is not None
                and final_ao.inputs["Color"].links[0].from_node.name == "Atlas AO Image"
                and not any(socket.links for socket in final_ao.outputs),
            )
            output_result = output_api.create_output_objects(
                scene, bpy.data.materials, bpy.data.collections,
                bpy.data.objects, bpy.data.meshes,
            )
            output_collection = output_result.collection
            check(
                "Non-destructive output copies are created with originals intact",
                output_result.success and len(output_result.created_names) == 3
                and all(obj.name in bpy.data.objects for obj in objects),
                output_result.message,
            )
            saved = baking.save_generated_maps(
                project, bpy.data.images,
                resolve_path=bpy.path.abspath,
            )
            check(
                "Seven standalone maps plus ORM save without touching sources",
                saved.success and len(saved.filepaths) == 8
                and all(Path(path).is_file() for path in saved.filepaths),
                saved.message,
            )
        except Exception as error:
            check("Combined 0.7.0–0.7.2 fixture completes", False, str(error))
        finally:
            for obj in tuple(bpy.data.objects):
                if PREFIX in obj.name:
                    try:
                        bpy.data.objects.remove(obj, do_unlink=True)
                    except Exception as error:
                        cleanup_errors.append(f"object {obj.name}: {error}")
            for collection in tuple(bpy.data.collections):
                if PREFIX in collection.name:
                    try:
                        bpy.data.collections.remove(collection)
                    except Exception as error:
                        cleanup_errors.append(f"collection {collection.name}: {error}")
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
                    if live_window is not None and live_window.scene is scene:
                        live_window.scene = live_scene
                    bpy.data.scenes.remove(scene)
                except Exception as error:
                    cleanup_errors.append(f"scene {scene.name}: {error}")

    check("Temporary acceptance fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"\n[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Open Atlas Editor and verify the 128/64/32 allocations, owner selection, lock display, navigation, and direct actions remain aligned with the generated textures.")
    print("[MANUAL] Compare all seven standalone Atlas images to the three source materials; verify complete-image/full-region alignment, AO only from the deliberate AO-node marker, Emission color, and all three Alpha paths.")
    print("[MANUAL] Preview the generated shared material on output copies in Material Preview/Rendered modes; verify the Normal Map result, floating AO marker, Emission, and Dithered Alpha while originals remain unchanged.")
    print("[MANUAL] Inspect ORM channels individually and verify R=AO, G=Roughness, B=Metallic; disable the three standalone maps, regenerate ORM, save/reopen the .blend, and confirm only ORM is exported and layout/locks remain unchanged.")
    print("[MANUAL] Remove or make one ORM dependency incompatible and verify ORM fails clearly without replacing the last valid packed image.")


if __name__ == "__main__":
    main()
