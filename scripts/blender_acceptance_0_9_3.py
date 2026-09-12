"""Self-contained Blender acceptance helper for Adaptive Atlas 0.9.3.

Run from Blender's Scripting workspace after installing/enabling the extension.
The helper creates an isolated temporary Scene, deliberately injects production
failures, prints [PASS]/[FAIL] results, and does not claim the separate manual UI
checks have passed.
"""

from array import array
import importlib
from pathlib import Path
import tempfile
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_093"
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


def create_source_image(name, tracked):
    image = bpy.data.images.new(
        name, width=4, height=4, alpha=True,
        float_buffer=False, is_data=False, tiled=False,
    )
    image.pixels.foreach_set(array("f", (0.2, 0.4, 0.7, 1.0)) * 16)
    image.update()
    tracked.append(image)
    return image


def material_node_tree(material):
    """Enable legacy material nodes without touching Blender 5+'s deprecated API."""
    if tuple(bpy.app.version) < (5, 0, 0):
        material.use_nodes = True
    tree = getattr(material, "node_tree", None)
    if tree is None:
        raise RuntimeError("Blender did not create a material node tree")
    return tree


def create_material(name, image, tracked):
    material = bpy.data.materials.new(name)
    tracked.append(material)
    tree = material_node_tree(material)
    principled = next(
        node for node in tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.name = "Base Color Source"
    texture.image = image
    tree.links.new(texture.outputs["Color"], principled.inputs["Base Color"])
    tree.nodes.active = texture
    texture.select = True
    principled.select = False
    return material, texture, principled


def create_mesh_object(
    scene, name, material, tracked_objects, tracked_meshes, tracked_materials
):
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
    spare = bpy.data.materials.new(f"{name}_SpareMaterial")
    tracked_materials.append(spare)
    mesh.materials.append(spare)
    obj = bpy.data.objects.new(name, mesh)
    tracked_objects.append(obj)
    scene.collection.objects.link(obj)
    return obj


def image_pixels(image):
    values = array("f", (0.0,)) * len(image.pixels)
    image.pixels.foreach_get(values)
    return tuple(values)


def blender_data_signature():
    return (
        tuple(sorted(item.name for item in bpy.data.objects)),
        tuple(sorted(item.name for item in bpy.data.meshes)),
        tuple(sorted(item.name for item in bpy.data.materials)),
        tuple(sorted(item.name for item in bpy.data.images)),
        tuple(sorted(item.name for item in bpy.data.collections)),
    )


def blender_identity(value):
    if value is None:
        return 0
    pointer = getattr(value, "as_pointer", None)
    return int(pointer()) if callable(pointer) else id(value)


def same_blender_value(first, second):
    return blender_identity(first) == blender_identity(second)


def material_graph_signature(material):
    tree = material.node_tree
    nodes = tuple(tree.nodes)
    node_state = tuple(
        (
            blender_identity(node),
            node.name,
            node.bl_idname,
            getattr(node, "label", ""),
            bool(getattr(node, "select", False)),
            blender_identity(getattr(node, "image", None)),
        )
        for node in nodes
    )
    link_state = tuple(
        (
            blender_identity(link.from_node),
            getattr(link.from_socket, "identifier", link.from_socket.name),
            blender_identity(link.to_node),
            getattr(link.to_socket, "identifier", link.to_socket.name),
        )
        for link in tree.links
    )
    return (
        blender_identity(material),
        material.name,
        node_state,
        link_state,
        blender_identity(tree.nodes.active),
    )


def main():
    live_scene = bpy.context.scene
    live_window = getattr(bpy.context, "window", None)
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    baking = importlib.import_module(f"{package_name}.core.baking")
    constants = importlib.import_module(f"{package_name}.core.constants")
    final_material = importlib.import_module(f"{package_name}.core.final_material")
    images_api = importlib.import_module(f"{package_name}.core.images")
    image_operators = importlib.import_module(f"{package_name}.operators.images")
    project_ops = importlib.import_module(f"{package_name}.operators")
    properties = importlib.import_module(f"{package_name}.properties")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest_path = Path(package.__file__).resolve().with_name("blender_manifest.toml")
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))

    token = uuid.uuid4().hex[:8]
    scene = None
    objects = []
    meshes = []
    images = []
    tracked_materials = []
    cleanup_errors = []
    original_generate = image_operators.generate_atlas_textures
    original_write = baking._write_rgba_pixels
    original_configure_material = final_material._configure_material

    with tempfile.TemporaryDirectory(prefix="adaptive_atlas_093_") as output_directory:
        try:
            print("\n=== 0.9.3 — FAILURE RECOVERY ===")
            installed_version = manifest.get("version")
            check(
                "Extension version is 0.9.3",
                installed_version == "0.9.3",
                f"loaded {installed_version!r} from {manifest_path}",
            )
            check("Persistent project schema remains 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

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
            check("Atlas fixture initializes", initialized, message)

            source_image = create_source_image(f"{PREFIX}_Source_{token}", images)
            material, texture_node, principled = create_material(
                f"{PREFIX}_Material_{token}", source_image, tracked_materials
            )
            source = create_mesh_object(
                scene, f"{PREFIX}_SourceObject_{token}", material,
                objects, meshes, tracked_materials,
            )
            source.adaptive_atlas.enabled = True
            source.adaptive_atlas.allocation_id = f"aa-093-{uuid.uuid4().hex}"
            source.adaptive_atlas.requested_resolution = 128
            source.adaptive_atlas.source_uv_layer = "SourceUV"
            distractor = create_mesh_object(
                scene, f"{PREFIX}_Distractor_{token}", material,
                objects, meshes, tracked_materials,
            )
            packed, message = allocation_ops.run_scene_pack(scene)
            check("Fixture allocation packs", packed, message)
            uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
            check("Fixture AdaptiveAtlasUV generates", uv_result.generated_count == 1)

            source_uvs = source.data.uv_layers
            source_uvs.active_index = source_uvs.find("SourceUV")
            source_uvs["SourceUV"].active_render = True
            source_uv_items = getattr(source_uvs["SourceUV"], "uv", None)
            if source_uv_items is None:
                source_uv_items = source_uvs["SourceUV"].data
            source_uv_item = source_uv_items[0]
            if hasattr(source_uv_item, "select"):
                source_uv_item.select = True
            if hasattr(source_uv_item, "select_edge"):
                source_uv_item.select_edge = False
            uv_selection_before = tuple(
                (attribute, bool(getattr(source_uv_item, attribute)))
                for attribute in ("select", "select_edge", "select_vert", "pin_uv")
                if hasattr(source_uv_item, attribute)
            )
            source.active_material_index = 0
            for obj in scene.objects:
                obj.select_set(False)
            source.select_set(True)
            bpy.context.view_layer.objects.active = source
            original_engine = scene.render.engine
            original_active = bpy.context.view_layer.objects.active
            original_view_layer = bpy.context.view_layer
            original_area = bpy.context.area
            original_area_type = getattr(original_area, "type", None)
            original_area_ui_type = getattr(original_area, "ui_type", None)
            original_mode = source.mode
            source_material_before = material_graph_signature(material)
            data_before_injected_failure = blender_data_signature()
            injection_seen = False

            def injected_operator_failure(*_args, **_kwargs):
                nonlocal injection_seen
                injection_seen = True
                scene.render.engine = "CYCLES" if original_engine != "CYCLES" else "BLENDER_EEVEE_NEXT"
                source.select_set(False)
                distractor.select_set(True)
                bpy.context.view_layer.objects.active = distractor
                source.active_material_index = 1
                source_uvs.active_index = source_uvs.find("AdaptiveAtlasUV")
                source_uvs["AdaptiveAtlasUV"].active_render = True
                for attribute, value in uv_selection_before:
                    setattr(source_uv_item, attribute, not value)
                texture_node.select = False
                principled.select = True
                material.node_tree.nodes.active = principled
                bpy.ops.object.mode_set(mode="EDIT")
                raise RuntimeError("injected texture-generation failure")

            image_operators.generate_atlas_textures = injected_operator_failure
            operator_result = None
            operator_error = ""
            try:
                operator_result = bpy.ops.adaptive_atlas.generate_atlas_textures("EXEC_DEFAULT")
            except RuntimeError as error:
                operator_error = str(error)
            finally:
                image_operators.generate_atlas_textures = original_generate
            expected_failure = (
                injection_seen
                and (
                    operator_result == {"CANCELLED"}
                    or (
                        "Atlas texture generation failed safely" in operator_error
                        and "injected texture-generation failure" in operator_error
                    )
                )
            )
            check(
                "Intended injected texture-generation failure is recognized",
                expected_failure,
                operator_error or repr(operator_result),
            )
            if not expected_failure:
                raise RuntimeError(
                    "Unexpected injected-failure result: "
                    + (operator_error or repr(operator_result))
                )
            check(
                "Active object and selection restore after failure",
                same_blender_value(
                    bpy.context.view_layer.objects.active, original_active
                )
                and source.select_get() and not distractor.select_get(),
            )
            check("Render engine restores after failure", scene.render.engine == original_engine)
            check(
                "Mode and owning context restore after failure",
                source.mode == original_mode
                and distractor.mode == "OBJECT"
                and same_blender_value(bpy.context.scene, scene)
                and same_blender_value(
                    bpy.context.view_layer, original_view_layer
                )
                and same_blender_value(bpy.context.area, original_area)
                and getattr(bpy.context.area, "type", None) == original_area_type
                and getattr(bpy.context.area, "ui_type", None) == original_area_ui_type,
            )
            check("Active material restores after failure", source.active_material_index == 0)
            check(
                "Active and render UV roles restore after failure",
                source_uvs.active.name == "SourceUV"
                and source_uvs.active_render.name == "SourceUV",
            )
            check(
                "UV element selection restores after failure",
                uv_selection_before == tuple(
                    (attribute, bool(getattr(source_uv_item, attribute)))
                    for attribute, _value in uv_selection_before
                ),
            )
            check(
                "Image-node selection restores after failure",
                same_blender_value(
                    material.node_tree.nodes.active, texture_node
                )
                and texture_node.select and not principled.select,
            )
            check(
                "Injected failure leaves no partial generated image or Blender data",
                bpy.data.images.get(f"{project.atlas_name}_BaseColor") is None
                and blender_data_signature() == data_before_injected_failure,
            )

            generated = baking.generate_atlas_textures(
                project, (source,), bpy.data.images, channels=("BASE_COLOR",)
            )
            check("Baseline texture generates", generated.success, generated.message)
            destination = bpy.data.images.get(f"{project.atlas_name}_BaseColor")
            before_pixels = image_pixels(destination)
            before_path = destination.filepath_raw
            failed_once = False

            def fail_first_write(*args, **kwargs):
                nonlocal failed_once
                if not failed_once:
                    failed_once = True
                    raise RuntimeError("injected destination write failure")
                return original_write(*args, **kwargs)

            baking._write_rgba_pixels = fail_first_write
            failed_generation = baking.generate_atlas_textures(
                project, (source,), bpy.data.images, channels=("BASE_COLOR",)
            )
            baking._write_rgba_pixels = original_write
            check("Destination write failure is reported", not failed_generation.success, failed_generation.message)
            check(
                "Failed generation restores destination pixels and settings",
                image_pixels(destination) == before_pixels
                and destination.filepath_raw == before_path,
            )

            material_name = final_material.final_material_name(project.atlas_name)

            def fail_after_temporary_node(staging, plan):
                material_node_tree(staging).nodes.new("ShaderNodeTexImage")
                raise RuntimeError("injected material-node failure")

            final_material._configure_material = fail_after_temporary_node
            failed_material = final_material.create_final_atlas_material(
                project, bpy.data.images, bpy.data.materials
            )
            final_material._configure_material = original_configure_material
            check("Temporary-node failure is reported", not failed_material.success, failed_material.message)
            check(
                "Temporary material and nodes are removed after failure",
                bpy.data.materials.get(material_name) is None
                and not any(
                    item.name.startswith(f"{material_name}__Building")
                    for item in bpy.data.materials
                ),
            )
            check(
                "Source material remains unchanged",
                material_graph_signature(material) == source_material_before,
            )
        except Exception as error:
            check("0.9.3 acceptance fixture completes", False, str(error))
        finally:
            image_operators.generate_atlas_textures = original_generate
            baking._write_rgba_pixels = original_write
            final_material._configure_material = original_configure_material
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
    print("[MANUAL] In a normal project, select several objects and an active object, choose a non-default active UV/material/node, then cause Generate Atlas Textures to fail; confirm the viewport, Shader Editor, UV Editor, and render engine remain usable and unchanged.")
    print("[MANUAL] Repeat with an unwritable output path and confirm Save Generated Maps reports the failure without changing the active object, selection, active UV/material/image node, or source materials/images.")
    print("[MANUAL] Create a deliberate material/output-object failure and confirm no __Building material, temporary image/node, or partial output collection remains in the .blend.")


if __name__ == "__main__":
    main()
