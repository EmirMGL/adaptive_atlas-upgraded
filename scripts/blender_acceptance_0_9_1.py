"""Focused Blender acceptance helper for Adaptive Atlas 0.9.1.

Run from Blender's Scripting workspace after installing/enabling the extension.
The helper creates and removes an isolated scene and prints machine-readable
PASS/FAIL output. Interactive button presentation remains a short manual check.
"""

from array import array
import importlib
from pathlib import Path
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_091"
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


def solid_pixels(size, color):
    return array("f", (*color, 1.0)) * (size * size)


def create_source_image(name, color, tracked):
    image = bpy.data.images.new(
        name, width=4, height=4, alpha=True,
        float_buffer=False, is_data=False, tiled=False,
    )
    image.pixels.foreach_set(solid_pixels(4, color))
    image.update()
    tracked.append(image)
    return image


def create_material(name, image, tracked):
    material = bpy.data.materials.new(name)
    tracked.append(material)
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
    data = obj.adaptive_atlas
    data.enabled = True
    data.allocation_id = f"aa-091-{uuid.uuid4().hex}"
    data.requested_resolution = resolution
    data.source_uv_layer = "SourceUV"
    return obj


def allocation_snapshot(objects):
    return tuple(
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


def uv_snapshot(objects):
    return tuple(
        tuple(tuple(item.uv) for item in obj.data.uv_layers["AdaptiveAtlasUV"].data)
        for obj in objects
    )


def image_pixel(image, x, y):
    pixels = array("f", (0.0,)) * (int(image.size[0]) * int(image.size[1]) * 4)
    image.pixels.foreach_get(pixels)
    start = (y * int(image.size[0]) + x) * 4
    return tuple(pixels[start:start + 4])


def close_enough(actual, expected, tolerance=2.0e-3):
    return all(abs(a - b) <= tolerance for a, b in zip(actual, expected))


def rna_type_is_registered(base_type, rna_identifier, bl_idname):
    """Verify a real registered Blender RNA type and its public idname."""
    resolver = getattr(
        base_type,
        "bl_rna_get_subclass_py",
        None,
    )
    if not callable(resolver):
        return False
    try:
        operator_type = resolver(rna_identifier, None)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        return False
    return (
        operator_type is not None
        and getattr(operator_type, "bl_idname", "") == bl_idname
    )


def addon_keymap_is_registered(
    idname,
    event_type,
    property_name="",
    property_value=None,
):
    """Find exactly one shortcut in Blender's user-configurable add-on keymap."""
    window_manager = getattr(bpy.context, "window_manager", None)
    keyconfigs = getattr(window_manager, "keyconfigs", None)
    addon = getattr(keyconfigs, "addon", None)
    if addon is None:
        return False
    try:
        keymap = addon.keymaps.get("Object Mode")
    except (AttributeError, ReferenceError, RuntimeError):
        return False
    if keymap is None:
        return False
    matches = 0
    for item in keymap.keymap_items:
        try:
            matches_event = (
                item.idname == idname
                and item.type == event_type
                and item.value == "PRESS"
                and item.alt
                and not item.ctrl
                and not item.shift
                and not item.oskey
            )
            matches_property = not property_name or (
                getattr(item.properties, property_name, None) == property_value
            )
        except (AttributeError, ReferenceError, RuntimeError):
            continue
        if matches_event and matches_property:
            matches += 1
    return matches == 1


def main():
    live_scene = bpy.context.scene
    live_window = getattr(bpy.context, "window", None)
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    allocation_ops = importlib.import_module(f"{package_name}.operators.allocation")
    baking = importlib.import_module(f"{package_name}.core.baking")
    constants = importlib.import_module(f"{package_name}.core.constants")
    images_api = importlib.import_module(f"{package_name}.core.images")
    project_ops = importlib.import_module(f"{package_name}.operators")
    properties = importlib.import_module(f"{package_name}.properties")
    ui_api = importlib.import_module(f"{package_name}.ui")
    uv_ops = importlib.import_module(f"{package_name}.operators.uv")
    manifest = tomllib.loads(
        Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
    )

    scene = None
    objects = []
    meshes = []
    materials = []
    images = []
    cleanup_errors = []
    token = uuid.uuid4().hex[:8]
    try:
        print("\n=== 0.9.1 — INCREMENTAL PRODUCTION WORKFLOW ===")
        check("Extension version is 0.9.1", manifest.get("version") == "0.9.1")
        check("Project schema remains 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)
        check(
            "Lock All Existing operator is registered",
            rna_type_is_registered(
                bpy.types.Operator,
                "ADAPTIVE_ATLAS_OT_lock_all_existing",
                "adaptive_atlas.lock_all_existing",
            ),
        )
        check(
            "Pack New Only operator is registered",
            rna_type_is_registered(
                bpy.types.Operator,
                "ADAPTIVE_ATLAS_OT_pack_new_only",
                "adaptive_atlas.pack_new_only",
            ),
        )
        check(
            "Repack Unlocked operator remains registered",
            rna_type_is_registered(
                bpy.types.Operator,
                "ADAPTIVE_ATLAS_OT_repack_unlocked",
                "adaptive_atlas.repack_unlocked",
            ),
        )
        check(
            "Adaptive Atlas Quick Pie is registered",
            rna_type_is_registered(
                bpy.types.Menu,
                "ADAPTIVEATLAS_MT_quick_pie",
                "ADAPTIVEATLAS_MT_quick_pie",
            ),
        )
        check(
            "Adaptive Atlas Quick Pie operator is registered",
            rna_type_is_registered(
                bpy.types.Operator,
                "ADAPTIVE_ATLAS_OT_quick_pie",
                "adaptive_atlas.quick_pie",
            ),
        )
        try:
            ui_api.register_keymaps()
            ui_api.register_keymaps()
            keymap_cycle_clean = len(ui_api._ADDON_KEYMAPS) == 3
            keymap_cycle_detail = ""
        except Exception as error:
            keymap_cycle_clean = False
            keymap_cycle_detail = str(error)
        check(
            "Shortcut keymaps re-register without stale duplicates",
            keymap_cycle_clean,
            keymap_cycle_detail,
        )
        check(
            "Alt+D opens the Adaptive Atlas Quick Pie through the add-on keymap",
            addon_keymap_is_registered(
                "adaptive_atlas.quick_pie",
                "D",
            ),
        )
        check(
            "Alt+E invokes Atlas Undo through the add-on keymap",
            addon_keymap_is_registered(
                "adaptive_atlas.atlas_history",
                "E",
                "action",
                "UNDO",
            ),
        )
        check(
            "Alt+R invokes Atlas Redo through the add-on keymap",
            addon_keymap_is_registered(
                "adaptive_atlas.atlas_history",
                "R",
                "action",
                "REDO",
            ),
        )

        scene = bpy.data.scenes.new(f"{PREFIX}_Scene_{token}")
        if live_window is not None:
            live_window.scene = scene
        project = scene.adaptive_atlas
        project.atlas_name = f"{PREFIX}_{token}"
        project.atlas_size = constants.ATLAS_SIZE_OPTIONS[0]
        project.default_cell_size = 128
        project.minimum_region_size = 32
        for definition in images_api.CHANNEL_DEFINITIONS:
            setattr(project, definition.property_name, definition.channel == "BASE_COLOR")
        project.packed_orm = False
        initialized, message = project_ops.initialize_atlas_project(scene)
        check("Atlas initializes", initialized, message)

        for label, resolution, color in (
            ("ExistingA", 128, (0.2, 0.3, 0.4)),
            ("ExistingB", 64, (0.5, 0.6, 0.7)),
        ):
            image = create_source_image(f"{PREFIX}_{label}_{token}", color, images)
            material = create_material(f"{PREFIX}_{label}_Mat_{token}", image, materials)
            create_object(
                scene, f"{PREFIX}_{label}_{token}", resolution, material,
                objects, meshes,
            )
        packed, message = allocation_ops.run_scene_pack(scene)
        check("Initial allocations pack", packed, message)
        uv_result = uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check("Initial AdaptiveAtlasUV maps generate", uv_result.generated_count == 2)
        generated = baking.generate_atlas_textures(
            project, tuple(objects), bpy.data.images, channels=("BASE_COLOR",),
        )
        check("Full Atlas texture generation succeeds", generated.success, generated.message)

        locked_geometry = allocation_snapshot(objects)
        locked_uvs = uv_snapshot(objects)
        locked, message = allocation_ops.set_objects_locked(scene, tuple(objects), True)
        check("Lock All Existing locks the complete current layout", locked, message)
        check(
            "Lock All Existing changes no allocation geometry",
            tuple(item[:-1] for item in locked_geometry)
            == tuple(item[:-1] for item in allocation_snapshot(objects)),
        )

        new_image = create_source_image(
            f"{PREFIX}_New_{token}", (0.8, 0.2, 0.1), images,
        )
        new_material = create_material(
            f"{PREFIX}_New_Mat_{token}", new_image, materials,
        )
        new_object = create_object(
            scene, f"{PREFIX}_New_{token}", 32, new_material, objects, meshes,
        )
        new_object.adaptive_atlas.allocation_mode = "MANUAL"
        before_new_pack = allocation_snapshot(objects[:2])
        packed_new = allocation_ops.run_scene_pack_result(
            scene, scope_objects=(new_object,), include_manual=True,
        )
        check("Pack New Only allocates the new object", packed_new.mutated, packed_new.message)
        check(
            "Pack New Only preserves all existing locked rectangles",
            before_new_pack == allocation_snapshot(objects[:2]),
        )
        check(
            "Pack New Only preserves the new object's Manual policy",
            new_object.adaptive_atlas.allocation_mode == "MANUAL",
        )
        uv_ops.generate_scene_adaptive_atlas_uvs(scene)
        check("Existing locked UV positions remain byte-for-byte stable", locked_uvs == uv_snapshot(objects[:2]))
        texture_layout = project.region_state_json
        destination = bpy.data.images.get(f"{project.atlas_name}_BaseColor")
        old_samples = tuple(
            image_pixel(destination, obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y)
            for obj in objects[:2]
        )
        new_image.pixels.foreach_set(solid_pixels(4, (0.1, 0.8, 0.3)))
        new_image.update()
        regenerated = baking.generate_atlas_textures(
            project,
            tuple(objects),
            bpy.data.images,
            channels=("BASE_COLOR",),
        )
        check(
            "Full texture generation includes the newly packed object",
            regenerated.success and new_object.name in regenerated.object_names,
            regenerated.message,
        )
        check(
            "Full regeneration preserves unchanged locked texture content",
            old_samples == tuple(
                image_pixel(destination, obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y)
                for obj in objects[:2]
            ),
        )
        check(
            "Changed Base Color reaches only the new object's current region",
            close_enough(
                image_pixel(
                    destination,
                    new_object.adaptive_atlas.assigned_x,
                    new_object.adaptive_atlas.assigned_y,
                ),
                (0.1, 0.8, 0.3, 1.0),
            ),
        )
        check("Texture actions never mutate the master hierarchy", project.region_state_json == texture_layout)

        before_repack = allocation_snapshot(objects[:2])
        repacked = allocation_ops.run_scene_pack_result(
            scene, scope_objects=None, include_manual=True,
        )
        check("Repack Unlocked completes through the canonical allocator", repacked.mutated, repacked.message)
        check("Repack Unlocked preserves every locked allocation", before_repack == allocation_snapshot(objects[:2]))
    except Exception as error:
        check("0.9.1 acceptance fixture completes", False, str(error))
    finally:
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
    print("[MANUAL] In Object Mode, exercise Alt+D, Alt+E, and Alt+R with the Atlas Editor both open and closed; confirm the Quick Pie and Atlas-local history win over Blender's linked-duplicate and clear-rotation defaults.")
    print("[MANUAL] Confirm no Quick Pie launcher, permanent Production Workflow section, or incremental texture-regeneration control appears anywhere; inspect the Quick Pie sub-pies for Editing, Layout, and the three Production Workflow actions.")


if __name__ == "__main__":
    main()
