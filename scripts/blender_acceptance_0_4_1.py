"""Self-contained Blender acceptance helper for Adaptive Atlas 0.4.1.

Run from Blender's Text Editor with Adaptive Atlas enabled. Automated checks
create isolated real Blender materials, images, nodes, meshes, and UVs; run the
read-only production analyzer; verify no source data changed; then remove all
fixtures. The short N-panel inspection remains manual.
"""

from __future__ import annotations

import importlib
from pathlib import Path
import tomllib
import uuid

import bpy


PASSED = 0
FAILED = 0
FIXTURE_PREFIX = "AA_041_Material_Analysis"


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


def socket(node, collection_name, name):
    value = getattr(node, collection_name).get(name)
    if value is None:
        raise RuntimeError(f"{node.name} has no {name} {collection_name} socket")
    return value


def graph_signature(material):
    tree = material.node_tree
    return (
        tuple(sorted((int(node.as_pointer()), node.name, node.bl_idname) for node in tree.nodes)),
        tuple(sorted(
            (
                int(link.from_node.as_pointer()),
                link.from_socket.name,
                int(link.to_node.as_pointer()),
                link.to_socket.name,
            )
            for link in tree.links
        )),
    )


def create_mesh_object(scene, name):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
        (),
        ((0, 1, 2, 3),),
    )
    uv = mesh.uv_layers.new(name="SourceUV", do_init=False)
    values = getattr(uv, "uv", None)
    coordinates = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    if values is not None:
        for item, coordinate in zip(values, coordinates):
            item.vector = coordinate
    else:
        for item, coordinate in zip(uv.data, coordinates):
            item.uv = coordinate
    if hasattr(mesh.uv_layers, "active_render_index"):
        mesh.uv_layers.active_render_index = 0
    else:
        uv.active_render = True

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.adaptive_atlas.enabled = True
    obj.adaptive_atlas.source_uv_layer = "SourceUV"
    obj.adaptive_atlas.allocation_id = f"aa-041-{uuid.uuid4().hex}"
    return obj, mesh, coordinates


def create_image(name, *, data):
    image = bpy.data.images.new(name=name, width=8, height=4, alpha=True)
    if data:
        image.colorspace_settings.name = "Non-Color"
    return image


def create_supported_material(name, images):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    principled = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")

    channel_inputs = {
        "BASE_COLOR": "Base Color",
        "ROUGHNESS": "Roughness",
        "METALLIC": "Metallic",
        "EMISSION": "Emission Color" if principled.inputs.get("Emission Color") else "Emission",
        "ALPHA": "Alpha",
    }
    for channel, input_name in channel_inputs.items():
        image_node = tree.nodes.new("ShaderNodeTexImage")
        image_node.name = channel
        image_node.image = images[channel]
        output_name = "Alpha" if channel == "ALPHA" else "Color"
        tree.links.new(
            socket(image_node, "outputs", output_name),
            socket(principled, "inputs", input_name),
        )

    normal_image = tree.nodes.new("ShaderNodeTexImage")
    normal_image.name = "NORMAL"
    normal_image.image = images["NORMAL"]
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.name = "Normal Map"
    normal_map.space = "TANGENT"
    normal_map.uv_map = "SourceUV"
    tree.links.new(
        socket(normal_image, "outputs", "Color"),
        socket(normal_map, "inputs", "Color"),
    )
    tree.links.new(
        socket(normal_map, "outputs", "Normal"),
        socket(principled, "inputs", "Normal"),
    )
    return material


def create_unsupported_material(name):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    principled = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    noise = tree.nodes.new("ShaderNodeTexNoise")
    tree.links.new(
        socket(noise, "outputs", "Fac"),
        socket(principled, "inputs", "Roughness"),
    )
    missing_image = tree.nodes.new("ShaderNodeTexImage")
    tree.links.new(
        socket(missing_image, "outputs", "Color"),
        socket(principled, "inputs", "Metallic"),
    )
    return material


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    materials_module = importlib.import_module(f"{package_name}.core.materials")
    properties = importlib.import_module(f"{package_name}.properties")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )
    check("Extension version is 0.4.1", manifest.get("version") == "0.4.1")
    check(
        "Persistent project schema remains version 4",
        properties.PROJECT_DATA_SCHEMA_VERSION == 4
        and live_scene.adaptive_atlas.project_data_schema_version == 4,
    )

    token = uuid.uuid4().hex[:8]
    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    cleanup_errors = []
    try:
        scene = bpy.data.scenes.new(f"{FIXTURE_PREFIX}_Scene_{token}")
        supported_obj, supported_mesh, source_coordinates = create_mesh_object(
            scene, f"{FIXTURE_PREFIX}_Supported_{token}"
        )
        unsupported_obj, unsupported_mesh, _ = create_mesh_object(
            scene, f"{FIXTURE_PREFIX}_Unsupported_{token}"
        )
        objects.extend((supported_obj, unsupported_obj))
        meshes.extend((supported_mesh, unsupported_mesh))

        channel_data = {
            "BASE_COLOR": False,
            "ROUGHNESS": True,
            "METALLIC": True,
            "NORMAL": True,
            "EMISSION": False,
            "ALPHA": False,
        }
        channel_images = {}
        for channel, is_data in channel_data.items():
            image = create_image(f"{FIXTURE_PREFIX}_{channel}_{token}", data=is_data)
            images.append(image)
            channel_images[channel] = image

        supported_material = create_supported_material(
            f"{FIXTURE_PREFIX}_Supported_Material_{token}", channel_images
        )
        unsupported_material = create_unsupported_material(
            f"{FIXTURE_PREFIX}_Unsupported_Material_{token}"
        )
        materials.extend((supported_material, unsupported_material))
        supported_mesh.materials.append(supported_material)
        unsupported_mesh.materials.append(unsupported_material)

        images_before = datablock_identity(bpy.data.images)
        materials_before = datablock_identity(bpy.data.materials)
        supported_graph_before = graph_signature(supported_material)
        unsupported_graph_before = graph_signature(unsupported_material)
        uv_before = supported_obj.adaptive_atlas.source_uv_layer

        supported = materials_module.analyze_object_materials(supported_obj)
        unsupported = materials_module.analyze_object_materials(unsupported_obj)

        check(
            "All six intended channels are independently discovered",
            supported.supported_channels == materials_module.MATERIAL_CHANNELS
            and len(supported.channels) == 6,
        )
        check(
            "Supported records include image, dimensions, UV, data interpretation, and path",
            all(
                record.image is not None
                and record.image_size == (8, 4)
                and record.source_uv_layer == "SourceUV"
                and record.uv_source == "ACTIVE_RENDER_UV"
                and record.data_interpretation
                and record.connection_path
                for record in supported.channels
            ),
        )
        normal = supported.records_for_channel("NORMAL")[0]
        check(
            "Normal requires a non-color tangent-space Normal Map path",
            normal.supported
            and normal.is_data
            and normal.normal_space == "TANGENT"
            and len(normal.connection_path) == 4,
        )
        unsupported_codes = {issue.code for issue in unsupported.issues}
        check(
            "Constant, procedural, and missing-image inputs produce explicit diagnostics",
            {
                "CONSTANT_INPUT_UNSUPPORTED",
                "PROCEDURAL_PATH_UNSUPPORTED",
                "MISSING_IMAGE",
            }.issubset(unsupported_codes),
            ", ".join(sorted(unsupported_codes)),
        )
        check(
            "Analysis creates no images or materials",
            datablock_identity(bpy.data.images) == images_before
            and datablock_identity(bpy.data.materials) == materials_before,
        )
        check(
            "Analysis does not alter material graphs, material slots, or Source UV designation",
            graph_signature(supported_material) == supported_graph_before
            and graph_signature(unsupported_material) == unsupported_graph_before
            and supported_mesh.materials[0] == supported_material
            and unsupported_mesh.materials[0] == unsupported_material
            and supported_obj.adaptive_atlas.source_uv_layer == uv_before
            and uv_before == "SourceUV",
        )
        check(
            "Analysis creates no Atlas image or texture-transfer output",
            len(supported_mesh.uv_layers) == 1
            and supported_mesh.uv_layers.get("AdaptiveAtlasUV") is None
            and source_coordinates == ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
        )
    except Exception as error:
        check("Isolated Blender 0.4.1 material fixture completes", False, str(error))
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

    check("Temporary material-analysis fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] Open an accepted 0.4.0 project and confirm its hierarchy, "
        "allocations, locks, Source UVs, and AdaptiveAtlasUV layers are unchanged."
    )
    print(
        "[MANUAL] Select a participating mesh with direct Principled Image "
        "Texture channels; confirm Material Analysis shows each source image, "
        "Source UV, and color/data interpretation."
    )
    print(
        "[MANUAL] Try constant and procedural inputs and confirm clear unsupported "
        "messages; verify no material nodes, images, or UV data are modified."
    )


if __name__ == "__main__":
    main()
