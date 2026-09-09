"""Blender acceptance helper for Adaptive Atlas 0.6.2.

Run in Blender's Scripting workspace after installing/enabling the extension.
The automated section uses isolated temporary data. Confirmation-popup and
the physical Outliner-eye interaction remain explicitly manual.
"""

import importlib
from pathlib import Path
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_062"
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


def same_rna(left, right):
    if left is None or right is None:
        return left is right
    try:
        return int(left.as_pointer()) == int(right.as_pointer())
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        return left == right


def find_layer_collection(layer_collection, collection):
    if same_rna(getattr(layer_collection, "collection", None), collection):
        return layer_collection
    for child in getattr(layer_collection, "children", ()):
        found = find_layer_collection(child, collection)
        if found is not None:
            return found
    return None


def eye_hidden_in_every_view_layer(scene, collection):
    if collection is None or not scene.view_layers:
        return False
    layer_collections = tuple(
        find_layer_collection(view_layer.layer_collection, collection)
        for view_layer in scene.view_layers
    )
    return all(
        layer_collection is not None
        and layer_collection.hide_viewport
        and not layer_collection.exclude
        for layer_collection in layer_collections
    )


def uv_signature(mesh):
    return tuple(
        (
            layer.name,
            tuple((float(item.uv[0]), float(item.uv[1])) for item in layer.data),
        )
        for layer in mesh.uv_layers
    )


def allocation_signature(objects):
    return tuple(
        (
            obj.adaptive_atlas.allocation_id,
            obj.adaptive_atlas.enabled,
            obj.adaptive_atlas.locked,
            obj.adaptive_atlas.assigned_region_id,
            obj.adaptive_atlas.assigned_x,
            obj.adaptive_atlas.assigned_y,
            obj.adaptive_atlas.assigned_width,
            obj.adaptive_atlas.assigned_height,
        )
        for obj in objects
    )


def source_signature(objects):
    return tuple(
        (
            int(obj.as_pointer()),
            int(obj.data.as_pointer()),
            tuple(int(material.as_pointer()) for material in obj.data.materials),
            tuple(
                (
                    slot.link,
                    int(slot.material.as_pointer()) if slot.material is not None else 0,
                )
                for slot in obj.material_slots
            ),
            uv_signature(obj.data),
            tuple(collection.name for collection in obj.users_collection),
            int(obj.parent.as_pointer()) if obj.parent is not None else 0,
            tuple(float(value) for row in obj.matrix_world for value in row),
        )
        for obj in objects
    )


def create_source(scene, name, resolution, tracked_objects, tracked_meshes, tracked_materials):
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
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    # Reproduce the material-slot condition that object.copy() preserves. Output
    # creation must replace this effective object override with the Atlas material.
    obj.material_slots[0].link = "OBJECT"
    obj.material_slots[0].material = material
    allocation = obj.adaptive_atlas
    allocation.enabled = True
    allocation.allocation_id = f"aa-062-{uuid.uuid4().hex}"
    allocation.requested_resolution = resolution
    allocation.source_uv_layer = "SourceUV"
    tracked_objects.append(obj)
    tracked_meshes.append(mesh)
    tracked_materials.append(material)
    return obj


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    output_api = importlib.import_module(f"{package_name}.core.output_objects")
    final_material_api = importlib.import_module(f"{package_name}.core.final_material")
    constants = importlib.import_module(f"{package_name}.core.constants")
    properties = importlib.import_module(f"{package_name}.properties")
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    project_ops = importlib.import_module(f"{package_name}.operators")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )

    print("\n=== 0.6.2 — Non-destructive Output Objects ===")
    check("Extension version is 0.6.2", manifest.get("version") == "0.6.2")
    check("Persistent project schema remains version 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    token = uuid.uuid4().hex[:8]
    scene = None
    other_scene = None
    project = None
    other_project = None
    sources = []
    tracked_objects = []
    tracked_meshes = []
    tracked_materials = []
    tracked_collections = []
    generated_materials = []
    cleanup_errors = []
    try:
        scene = bpy.data.scenes.new(f"{PREFIX}_Scene_{token}")
        project = scene.adaptive_atlas
        project.atlas_name = f"{PREFIX}_{token}"
        project.atlas_size = constants.ATLAS_SIZE_OPTIONS[0]
        project.default_cell_size = 64
        project.minimum_region_size = 32
        project.output_base_color = False
        project.output_roughness = False
        project.output_metallic = False
        project.output_normal = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Isolated authoritative Atlas layout initializes", initialized, message)

        parent = bpy.data.objects.new(f"{PREFIX}_Parent_{token}", None)
        scene.collection.objects.link(parent)
        tracked_objects.append(parent)
        for index, resolution in enumerate((64, 32)):
            obj = create_source(
                scene,
                f"{PREFIX}_Source_{index}_{token}",
                resolution,
                tracked_objects,
                tracked_meshes,
                tracked_materials,
            )
            obj.location = (index * 2.0, index * -0.75, index * 0.25)
            if index == 0:
                world = obj.matrix_world.copy()
                obj.parent = parent
                obj.matrix_world = world
            sources.append(obj)

        packed, message = allocation_ops.run_scene_pack(scene)
        check("Mixed participating objects are allocated", packed, message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check(
            "Every source has accepted AdaptiveAtlasUV",
            uv_result.generated_count == 2
            and all(
                obj.data.uv_layers.get("AdaptiveAtlasUV") is not None
                for obj in sources
            ),
        )
        material_result = final_material_api.create_final_atlas_material(
            project, bpy.data.images, bpy.data.materials
        )
        final_material = material_result.material
        if final_material is not None:
            generated_materials.append(final_material)
        check(
            "Accepted Atlas-scoped material exists for the current layout",
            material_result.success
            and final_material is not None
            and final_material.name
            == final_material_api.final_material_name(project.atlas_name),
            material_result.message,
        )

        hierarchy_before = project.region_state_json
        allocations_before = allocation_signature(sources)
        source_before = source_signature(sources)
        images_before = tuple(image.name for image in bpy.data.images)
        no_output_before = not any(
            collection.get(output_api.MANAGED_OUTPUT_KEY, False)
            and collection.get(output_api.PROJECT_OUTPUT_KEY, "") == project.atlas_name
            for collection in bpy.data.collections
        )
        check("No output set is created automatically", no_output_before)

        created = output_api.create_output_objects(
            scene,
            bpy.data.materials,
            bpy.data.collections,
            bpy.data.objects,
            bpy.data.meshes,
        )
        output_collection = created.collection
        if output_collection is not None:
            tracked_collections.append(output_collection)
        check("Deliberate creation builds one complete output set", created.success, created.message)
        outputs = tuple(output_collection.objects) if output_collection else ()
        check(
            "Dedicated output collection starts eye-hidden and render-hidden without exclusion",
            output_collection is not None
            and output_collection.name
            == output_api.output_collection_name(project.atlas_name)
            and not output_collection.hide_viewport
            and output_collection.hide_render
            and eye_hidden_in_every_view_layer(scene, output_collection),
        )
        active_output_layer = (
            find_layer_collection(
                scene.view_layers[0].layer_collection,
                output_collection,
            )
            if output_collection is not None and scene.view_layers
            else None
        )
        if active_output_layer is not None:
            active_output_layer.hide_viewport = False
            output_collection.hide_render = False
        toggles_enabled = (
            active_output_layer is not None
            and not active_output_layer.hide_viewport
            and not active_output_layer.exclude
            and not output_collection.hide_viewport
            and not output_collection.hide_render
        )
        if active_output_layer is not None:
            active_output_layer.hide_viewport = True
            output_collection.hide_render = True
        check(
            "Normal Outliner eye and camera states remain independently toggleable",
            toggles_enabled,
        )
        check(
            "Output objects remain separate and leave source collections",
            len(outputs) == len(sources)
            and len({int(obj.as_pointer()) for obj in outputs}) == len(sources)
            and all(tuple(obj.users_collection) == (output_collection,) for obj in outputs),
        )
        check(
            "Every output owns an independent mesh with the exact accepted Atlas UV",
            len(outputs) == len(sources)
            and all(
                not same_rna(output.data, source.data)
                and uv_signature(output.data)[-1] == uv_signature(source.data)[-1]
                for source, output in zip(sources, outputs)
            ),
        )
        check(
            "Every output uses only its Atlas-scoped material and is not a duplicate allocation owner",
            all(
                len(output.data.materials) == 1
                and same_rna(output.data.materials[0], final_material)
                and len(output.material_slots) == 1
                and output.material_slots[0].link == "DATA"
                and same_rna(output.material_slots[0].material, final_material)
                and not output.adaptive_atlas.enabled
                and not output.adaptive_atlas.allocation_id
                for output in outputs
            ),
        )
        check(
            "Source meshes, materials, UVs, hierarchy, allocation, and images remain unchanged",
            source_signature(sources) == source_before
            and allocation_signature(sources) == allocations_before
            and project.region_state_json == hierarchy_before
            and tuple(image.name for image in bpy.data.images) == images_before,
        )

        old_output_pointers = tuple(int(obj.as_pointer()) for obj in outputs)
        refused = output_api.create_output_objects(
            scene,
            bpy.data.materials,
            bpy.data.collections,
            bpy.data.objects,
            bpy.data.meshes,
        )
        check(
            "Existing output is untouched without confirmed replacement",
            not refused.success
            and tuple(int(obj.as_pointer()) for obj in output_collection.objects)
            == old_output_pointers,
            refused.message,
        )

        # Simulate an output carrying an older same-Atlas generated material
        # override. Confirmed rebuild must replace it on every new output.
        stale_output_material = bpy.data.materials.new(
            f"{PREFIX}_StaleOutputMaterial_{token}"
        )
        stale_output_material[final_material_api.MANAGED_MATERIAL_KEY] = True
        stale_output_material[final_material_api.PROJECT_MATERIAL_KEY] = project.atlas_name
        generated_materials.append(stale_output_material)
        outputs[0].material_slots[0].link = "OBJECT"
        outputs[0].material_slots[0].material = stale_output_material

        other_scene = bpy.data.scenes.new(f"{PREFIX}_OtherScene_{token}")
        other_project = other_scene.adaptive_atlas
        other_project.atlas_name = f"{PREFIX}_Other_{token}"
        other_project.atlas_size = constants.ATLAS_SIZE_OPTIONS[0]
        other_project.default_cell_size = 64
        other_project.minimum_region_size = 32
        other_project.output_base_color = False
        other_project.output_roughness = False
        other_project.output_metallic = False
        other_project.output_normal = False
        other_initialized, other_message = project_ops.initialize_atlas_project(
            other_scene
        )
        other_source = create_source(
            other_scene,
            f"{PREFIX}_OtherSource_{token}",
            32,
            tracked_objects,
            tracked_meshes,
            tracked_materials,
        )
        other_packed, other_pack_message = allocation_ops.run_scene_pack(other_scene)
        other_uv = uv_ops.generate_scene_adaptive_atlas_uvs(other_scene)
        other_material_result = final_material_api.create_final_atlas_material(
            other_project, bpy.data.images, bpy.data.materials
        )
        other_material = other_material_result.material
        if other_material is not None:
            generated_materials.append(other_material)
        other_output = output_api.create_output_objects(
            other_scene,
            bpy.data.materials,
            bpy.data.collections,
            bpy.data.objects,
            bpy.data.meshes,
        )
        if other_output.collection is not None:
            tracked_collections.append(other_output.collection)
        other_output_objects = (
            tuple(other_output.collection.objects) if other_output.collection else ()
        )
        check(
            "A second Atlas creates its own material and output collection",
            other_initialized
            and other_packed
            and other_uv.generated_count == 1
            and other_material_result.success
            and other_output.success
            and not same_rna(final_material, other_material)
            and output_collection is not other_output.collection
            and other_material.name
            == final_material_api.final_material_name(other_project.atlas_name)
            and other_output.collection.name
            == output_api.output_collection_name(other_project.atlas_name)
            and len(other_output_objects) == 1
            and len(other_output_objects[0].material_slots) == 1
            and other_output_objects[0].material_slots[0].link == "DATA"
            and same_rna(
                other_output_objects[0].material_slots[0].material,
                other_material,
            ),
            "; ".join(
                (
                    other_message,
                    other_pack_message,
                    other_material_result.message,
                    other_output.message,
                )
            ),
        )

        unrelated = bpy.data.collections.new(f"{PREFIX}_Unrelated_{token}")
        scene.collection.children.link(unrelated)
        tracked_collections.append(unrelated)
        replaced = output_api.create_output_objects(
            scene,
            bpy.data.materials,
            bpy.data.collections,
            bpy.data.objects,
            bpy.data.meshes,
            replace_existing=True,
        )
        if replaced.collection is not None:
            tracked_collections.append(replaced.collection)
        replacement_outputs = tuple(replaced.collection.objects) if replaced.collection else ()
        check(
            "Confirmed replace rebuilds only the current managed output set",
            replaced.success
            and replaced.replaced
            and len(replacement_outputs) == len(sources)
            and all(int(obj.as_pointer()) not in old_output_pointers for obj in replacement_outputs)
            and all(
                len(obj.data.materials) == 1
                and same_rna(obj.data.materials[0], final_material)
                and len(obj.material_slots) == 1
                and obj.material_slots[0].link == "DATA"
                and same_rna(obj.material_slots[0].material, final_material)
                for obj in replacement_outputs
            )
            and unrelated.name in bpy.data.collections,
            replaced.message,
        )
        check(
            "Replacing one Atlas does not modify the other Atlas resources",
            other_material.name in bpy.data.materials
            and other_output.collection.name in bpy.data.collections
            and tuple(other_output.collection.objects) == other_output_objects
            and all(
                same_rna(obj.data.materials[0], other_material)
                and obj.material_slots[0].link == "DATA"
                and same_rna(obj.material_slots[0].material, other_material)
                for obj in other_output_objects
            ),
        )
        check(
            "Replacement still leaves every source and authoritative datum unchanged",
            source_signature(sources) == source_before
            and allocation_signature(sources) == allocations_before
            and project.region_state_json == hierarchy_before
            and tuple(image.name for image in bpy.data.images) == images_before,
        )

        final_material[final_material_api.LAYOUT_MATERIAL_KEY] = "stale"
        stale = output_api.create_output_objects(
            scene,
            bpy.data.materials,
            bpy.data.collections,
            bpy.data.objects,
            bpy.data.meshes,
            replace_existing=True,
        )
        check(
            "Stale material fails before changing the existing output set",
            not stale.success
            and tuple(replaced.collection.objects) == replacement_outputs,
            stale.message,
        )
        final_material[final_material_api.LAYOUT_MATERIAL_KEY] = replaced.collection[
            output_api.LAYOUT_OUTPUT_KEY
        ]
    except Exception as error:
        check("Isolated Blender 0.6.2 fixture completes", False, str(error))
    finally:
        project_names = {
            item.atlas_name
            for item in (project, other_project)
            if item is not None
        }
        for obj in tuple(bpy.data.objects):
            try:
                if obj.name.startswith(PREFIX) or (
                    obj.get(output_api.PROJECT_OUTPUT_KEY, "") in project_names
                ):
                    bpy.data.objects.remove(obj, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"object {getattr(obj, 'name', '?')}: {error}")
        for collection in tuple(bpy.data.collections):
            try:
                if collection.name.startswith(PREFIX) or (
                    collection.get(output_api.PROJECT_OUTPUT_KEY, "") in project_names
                ):
                    bpy.data.collections.remove(collection, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"collection {getattr(collection, 'name', '?')}: {error}")
        for final in reversed(generated_materials):
            try:
                if final.name in bpy.data.materials:
                    bpy.data.materials.remove(final, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"final material: {error}")
        for material in reversed(tracked_materials):
            try:
                if material.name in bpy.data.materials:
                    bpy.data.materials.remove(material, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(f"source material: {error}")
        for mesh in tuple(bpy.data.meshes):
            try:
                if mesh.name.startswith(PREFIX):
                    bpy.data.meshes.remove(mesh)
            except Exception as error:
                cleanup_errors.append(f"mesh {getattr(mesh, 'name', '?')}: {error}")
        if scene is not None:
            try:
                bpy.data.scenes.remove(scene)
            except Exception as error:
                cleanup_errors.append(f"scene: {error}")
        if other_scene is not None:
            try:
                bpy.data.scenes.remove(other_scene)
            except Exception as error:
                cleanup_errors.append(f"other scene: {error}")
    check("Temporary 0.6.2 fixtures were removed", not cleanup_errors, "; ".join(cleanup_errors))

    print(f"\n[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] Press Create Output Objects and confirm the popup clearly says participating "
        "objects will be duplicated, sources remain unchanged, and the output collection starts hidden."
    )
    print(
        "[MANUAL] Cancel the first popup and verify nothing is created; create once, press the button "
        "again, cancel replacement, and verify the existing output set is untouched."
    )
    print(
        "[MANUAL] Confirm replacement, then inspect the Outliner: one Adaptive Atlas Output collection "
        "exists, its normal eye and camera both start off while neither collection exclusion nor global "
        "viewport disable is active, copies are separate, "
        "and sources remain in "
        "their original collections with their original materials and UV maps."
    )
    print(
        "[MANUAL] Toggle the output collection's eye and camera independently; then reveal it and confirm every "
        "copy uses its current Atlas-scoped material through AdaptiveAtlasUV and matches the accepted Atlas layout."
    )


if __name__ == "__main__":
    main()
