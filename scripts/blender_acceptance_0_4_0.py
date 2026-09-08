"""Self-contained Blender acceptance helper for Adaptive Atlas 0.4.0.

Run from Blender's Text Editor with Adaptive Atlas enabled. The automated
checks create a temporary Blender Scene with real mesh and UV data-blocks,
exercise the production project-level generator, and remove every fixture.
Atlas Editor interaction and visual UV Editor inspection remain manual.
"""

from __future__ import annotations

import importlib
from pathlib import Path
import tomllib
import uuid

import bpy


PASSED = 0
FAILED = 0
FIXTURE_PREFIX = "AA_040_Stable_UV_Atlas"
ATLAS_SIZE = 1024

# Four triangles around a center vertex provide real loop data containing the
# complete source-tile corners and center. The order matches create_fixture().
SOURCE_COORDINATES = (
    (0.0, 0.0),
    (1.0, 0.0),
    (0.5, 0.5),
    (1.0, 0.0),
    (1.0, 1.0),
    (0.5, 0.5),
    (1.0, 1.0),
    (0.0, 1.0),
    (0.5, 0.5),
    (0.0, 1.0),
    (0.0, 0.0),
    (0.5, 0.5),
)

OFF_CENTER_COORDINATES = tuple(
    (0.20 + 0.30 * source_u, 0.35 + 0.30 * source_v)
    for source_u, source_v in SOURCE_COORDINATES
)

INITIAL_SPECS = (
    (0, 512, 512, True),
    (512, 512, 256, False),
    (768, 512, 128, False),
    (896, 512, 64, False),
    (960, 512, 32, False),
)

CHANGED_SPECS = (
    (0, 512, 512, True),       # locked and intentionally unchanged
    (512, 256, 256, False),    # moved, same size
    (768, 384, 64, False),     # moved and resized from 128 to 64
    (896, 512, 64, False),
    (960, 512, 32, False),
)


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))


def layer_coordinates(layer):
    values = getattr(layer, "uv", None)
    if values is not None:
        return tuple(tuple(float(axis) for axis in item.vector) for item in values)
    return tuple(tuple(float(axis) for axis in item.uv) for item in layer.data)


def set_layer_coordinates(layer, coordinates):
    values = getattr(layer, "uv", None)
    if values is not None:
        for item, coordinate in zip(values, coordinates):
            item.vector = coordinate
        return
    for item, coordinate in zip(layer.data, coordinates):
        item.uv = coordinate


def coordinates_close(left, right, epsilon=1.0e-7):
    return len(left) == len(right) and all(
        abs(left_axis - right_axis) <= epsilon
        for left_pair, right_pair in zip(left, right)
        for left_axis, right_axis in zip(left_pair, right_pair)
    )


def operator_is_registered(operator_name):
    """Resolve registered operator RNA without assuming a bpy.types attribute."""
    try:
        operator = getattr(bpy.ops.adaptive_atlas, operator_name)
        operator_rna = operator.get_rna_type()
        return operator_rna is not None and bool(
            getattr(operator_rna, "identifier", "")
        )
    except (AttributeError, ReferenceError, RuntimeError):
        return False


def expected_coordinates(source, x, y, size):
    """Independent checkpoint oracle from the accepted Blueprint equation."""
    min_u = x / ATLAS_SIZE
    min_v = y / ATLAS_SIZE
    width = size / ATLAS_SIZE
    height = size / ATLAS_SIZE
    return tuple(
        (min_u + source_u * width, min_v + source_v * height)
        for source_u, source_v in source
    )


def active_layer_name(mesh):
    layer = getattr(mesh.uv_layers, "active", None)
    return getattr(layer, "name", None)


def render_layer_name(mesh):
    layer = getattr(mesh.uv_layers, "active_render", None)
    if layer is not None:
        return getattr(layer, "name", None)
    for candidate in mesh.uv_layers:
        if bool(getattr(candidate, "active_render", False)):
            return candidate.name
    return None


def datablock_identity(collection):
    return tuple(sorted(int(item.as_pointer()) for item in collection))


def create_fixture(scene, name, source_coordinates):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        (
            (0.0, 0.0, 0.0),
            (1.0, 0.0, 0.0),
            (1.0, 1.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.5, 0.5, 0.0),
        ),
        (),
        (
            (0, 1, 4),
            (1, 2, 4),
            (2, 3, 4),
            (3, 0, 4),
        ),
    )
    source = mesh.uv_layers.new(name="SourceUV", do_init=False)
    set_layer_coordinates(source, source_coordinates)
    unrelated = mesh.uv_layers.new(name="Lightmap", do_init=False)
    unrelated_coordinates = tuple((0.125, 0.875) for _item in source_coordinates)
    set_layer_coordinates(unrelated, unrelated_coordinates)
    mesh.uv_layers.active_index = 1
    if hasattr(mesh.uv_layers, "active_render_index"):
        mesh.uv_layers.active_render_index = 0
    else:
        source.active_render = True

    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    allocation = obj.adaptive_atlas
    allocation.enabled = True
    allocation.source_uv_layer = source.name
    allocation.allocation_id = f"aa-040-{uuid.uuid4().hex}"
    allocation.allocation_mode = "AUTO"
    return obj, mesh, source, unrelated, unrelated_coordinates


def rebuild_layout(
    objects,
    specifications,
    allocator_module,
    allocation_models,
    set_locked_without_callback,
):
    allocator = allocator_module.HierarchicalAtlasAllocator(
        ATLAS_SIZE,
        32,
        256,
    )
    for obj, (x, y, size, locked) in zip(objects, specifications):
        allocation = obj.adaptive_atlas
        result = allocator.reserve(
            allocation_models.AllocationRect(
                allocation_id=allocation.allocation_id,
                x=x,
                y=y,
                width=size,
                height=size,
                owner_label=obj.name,
                locked=locked,
            )
        )
        if not result.success:
            raise RuntimeError(result.failure.message)
        rectangle = result.allocation
        allocation.requested_resolution = size
        set_locked_without_callback(allocation, locked)
        allocation.assigned_x = rectangle.x
        allocation.assigned_y = rectangle.y
        allocation.assigned_width = rectangle.width
        allocation.assigned_height = rectangle.height
        allocation.assigned_region_id = rectangle.region_id
        allocation.allocation_state = "ALLOCATED"
        allocation.allocation_message = "0.4.0 Checkpoint B fixture"
    return allocator


def main():
    print("[AUTOMATED BLENDER CHECKS]")
    live_scene = getattr(bpy.context, "scene", None)
    if live_scene is None or not hasattr(live_scene, "adaptive_atlas"):
        check("Adaptive Atlas is enabled", False)
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    try:
        package_name = type(live_scene.adaptive_atlas).__module__.rsplit(
            ".properties", 1
        )[0]
        package = importlib.import_module(package_name)
        allocation_models = importlib.import_module(
            f"{package_name}.core.allocation_models"
        )
        allocator_module = importlib.import_module(
            f"{package_name}.core.allocator"
        )
        generation = importlib.import_module(
            f"{package_name}.core.uv_generation"
        )
        uv_operators = importlib.import_module(f"{package_name}.operators.uv")
        properties = importlib.import_module(f"{package_name}.properties")
        property_sync = importlib.import_module(
            f"{package_name}.utils.property_sync"
        )
        validation = importlib.import_module(f"{package_name}.editor.analysis")
        manifest = tomllib.loads(
            Path(package.__file__).with_name("blender_manifest.toml").read_text(
                encoding="utf-8"
            )
        )
    except Exception as error:
        check("Adaptive Atlas 0.4.0 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.4.0 modules load", True)
    check("Extension version is 0.4.1", manifest.get("version") == "0.4.1")
    check(
        "Persistent project schema remains 4 and allocator schema remains 1",
        properties.PROJECT_DATA_SCHEMA_VERSION == 4
        and live_scene.adaptive_atlas.project_data_schema_version == 4
        and live_scene.adaptive_atlas.region_state_version == 1,
    )
    check(
        "Atlas Editor and AdaptiveAtlasUV operators are registered",
        operator_is_registered("open_canvas")
        and operator_is_registered("generate_uvs"),
    )

    token = uuid.uuid4().hex[:8]
    scene_name = f"{FIXTURE_PREFIX}_Scene_{token}"
    fixture_scene = None
    fixture_objects = []
    fixture_meshes = []
    fixture_object_names = []
    fixture_mesh_names = []
    cleanup_errors = []
    images_before = datablock_identity(bpy.data.images)
    materials_before = datablock_identity(bpy.data.materials)

    try:
        fixture_scene = bpy.data.scenes.new(scene_name)
        project = fixture_scene.adaptive_atlas
        project.atlas_size = ATLAS_SIZE
        project.default_cell_size = 256
        project.minimum_region_size = 32
        project.initialized = True
        project.padding_pixels = 31

        sources = []
        unrelated_layers = []
        unrelated_before = []
        active_before = []
        render_before = []
        source_sets = (
            SOURCE_COORDINATES,
            SOURCE_COORDINATES,
            OFF_CENTER_COORDINATES,
            SOURCE_COORDINATES,
            SOURCE_COORDINATES,
        )
        for index, source_coordinates in enumerate(source_sets):
            name = f"{FIXTURE_PREFIX}_{index + 1}_{token}"
            obj, mesh, source, unrelated, unrelated_coordinates = create_fixture(
                fixture_scene,
                name,
                source_coordinates,
            )
            fixture_objects.append(obj)
            fixture_meshes.append(mesh)
            fixture_object_names.append(obj.name)
            fixture_mesh_names.append(mesh.name)
            sources.append(source)
            unrelated_layers.append(unrelated)
            unrelated_before.append(unrelated_coordinates)
            active_before.append(active_layer_name(mesh))
            render_before.append(render_layer_name(mesh))

        source_before = tuple(layer_coordinates(layer) for layer in sources)
        allocator = rebuild_layout(
            fixture_objects,
            INITIAL_SPECS,
            allocator_module,
            allocation_models,
            property_sync.set_locked_without_callback,
        )
        project.region_state_json = allocator.to_json()

        report = validation.validate_atlas_project(fixture_scene)
        check(
            "Real Blender Scene allocations match one valid canonical hierarchy",
            report.valid and len(allocator.allocations()) == len(INITIAL_SPECS),
            report.issues[0].message if report.issues else "",
        )

        first = uv_operators.generate_scene_adaptive_atlas_uvs(fixture_scene)
        targets = tuple(
            mesh.uv_layers.get(generation.ADAPTIVE_ATLAS_UV_NAME)
            for mesh in fixture_meshes
        )
        first_output = tuple(layer_coordinates(layer) for layer in targets)
        expected_initial = tuple(
            expected_coordinates(source, x, y, size)
            for source, (x, y, size, _locked) in zip(source_sets, INITIAL_SPECS)
        )
        check(
            "512/256/128/64/32 allocations use exact canonical pixel geometry",
            first.generated_count == len(INITIAL_SPECS)
            and all(
                coordinates_close(actual, expected)
                for actual, expected in zip(first_output, expected_initial)
            ),
        )
        off_center_x, off_center_y, off_center_size, _locked = INITIAL_SPECS[2]
        off_center_min_u = off_center_x / ATLAS_SIZE
        off_center_min_v = off_center_y / ATLAS_SIZE
        off_center_max_u = (off_center_x + off_center_size) / ATLAS_SIZE
        off_center_max_v = (off_center_y + off_center_size) / ATLAS_SIZE
        check(
            "Off-center Source UV stays proportionally off-center without fitting",
            coordinates_close(first_output[2], expected_initial[2])
            and min(u for u, _v in first_output[2]) > off_center_min_u
            and min(v for _u, v in first_output[2]) > off_center_min_v
            and max(u for u, _v in first_output[2]) < off_center_max_u
            and max(v for _u, v in first_output[2]) < off_center_max_v,
        )

        first_x, first_y, first_size, _locked = INITIAL_SPECS[0]
        expected_markers = {
            (first_x / ATLAS_SIZE, first_y / ATLAS_SIZE),
            (
                (first_x + first_size / 2.0) / ATLAS_SIZE,
                (first_y + first_size / 2.0) / ATLAS_SIZE,
            ),
            (
                (first_x + first_size) / ATLAS_SIZE,
                (first_y + first_size) / ATLAS_SIZE,
            ),
        }
        check(
            "Source UV corner and center markers map to allocation corner/center",
            all(
                any(coordinates_close((actual,), (expected,)) for actual in first_output[0])
                for expected in expected_markers
            ),
        )

        for _attempt in range(4):
            uv_operators.generate_scene_adaptive_atlas_uvs(fixture_scene)
        repeated_output = tuple(layer_coordinates(layer) for layer in targets)
        generated_names = tuple(
            tuple(
                layer.name
                for layer in mesh.uv_layers
                if generation.is_adaptive_atlas_uv_layer_name(layer.name)
            )
            for mesh in fixture_meshes
        )
        check(
            "Repeated regeneration is deterministic with no cumulative UV drift",
            repeated_output == first_output,
        )
        check(
            "AdaptiveAtlasUV exists exactly once with no .001/.002 duplicates",
            all(
                names == (generation.ADAPTIVE_ATLAS_UV_NAME,)
                for names in generated_names
            ),
        )

        # Corrupt the prior generated output deliberately. Correct regeneration
        # must ignore it and use SourceUV plus the new canonical allocation.
        set_layer_coordinates(
            targets[1],
            tuple((9.0, 9.0) for _item in source_sets[1]),
        )
        set_layer_coordinates(
            targets[2],
            tuple((-9.0, -9.0) for _item in source_sets[2]),
        )
        changed_allocator = rebuild_layout(
            fixture_objects,
            CHANGED_SPECS,
            allocator_module,
            allocation_models,
            property_sync.set_locked_without_callback,
        )
        project.region_state_json = changed_allocator.to_json()
        changed_report = validation.validate_atlas_project(fixture_scene)
        uv_operators.generate_scene_adaptive_atlas_uvs(fixture_scene)
        changed_output = tuple(layer_coordinates(layer) for layer in targets)
        expected_changed = tuple(
            expected_coordinates(source, x, y, size)
            for source, (x, y, size, _locked) in zip(source_sets, CHANGED_SPECS)
        )
        check(
            "Unlocked move/resize regenerates from Source UV and current allocation",
            changed_report.valid
            and changed_output[1] != first_output[1]
            and changed_output[2] != first_output[2]
            and coordinates_close(changed_output[1], expected_changed[1])
            and coordinates_close(changed_output[2], expected_changed[2]),
            changed_report.issues[0].message if changed_report.issues else "",
        )
        check(
            "Unchanged locked allocation retains identical generated placement",
            changed_output[0] == first_output[0]
            and fixture_objects[0].adaptive_atlas.locked,
        )

        check(
            "Source UV, unrelated UV layers, and Active/Render roles are unchanged",
            tuple(layer_coordinates(layer) for layer in sources) == source_before
            and tuple(layer_coordinates(layer) for layer in unrelated_layers)
            == tuple(unrelated_before)
            and tuple(active_layer_name(mesh) for mesh in fixture_meshes)
            == tuple(active_before)
            and tuple(render_layer_name(mesh) for mesh in fixture_meshes)
            == tuple(render_before),
        )
        check(
            "Legacy Padding remains inactive for generated UV placement",
            all(
                coordinates_close(actual, expected)
                for actual, expected in zip(changed_output, expected_changed)
            ),
        )

        targets_before_failure = tuple(layer_coordinates(layer) for layer in targets)
        invalid_source = list(source_before[-1])
        invalid_source[0] = (-0.01, invalid_source[0][1])
        set_layer_coordinates(sources[-1], invalid_source)
        invalid_source_before_generation = layer_coordinates(sources[-1])
        rejected = False
        rejection_message = ""
        try:
            uv_operators.generate_scene_adaptive_atlas_uvs(fixture_scene)
        except generation.UVGenerationError as error:
            rejected = True
            rejection_message = str(error)
        check(
            "Source UV outside 0-1 rejects project-wide without partial corruption",
            rejected
            and "outside 0-1" in rejection_message
            and layer_coordinates(sources[-1]) == invalid_source_before_generation
            and tuple(layer_coordinates(layer) for layer in targets)
            == targets_before_failure,
            rejection_message,
        )
        set_layer_coordinates(sources[-1], source_before[-1])

        check(
            "Checkpoint operations create no images, materials, or material slots",
            datablock_identity(bpy.data.images) == images_before
            and datablock_identity(bpy.data.materials) == materials_before
            and all(len(obj.material_slots) == 0 for obj in fixture_objects),
        )
    except Exception as error:
        check("Isolated Blender 0.4.0 checkpoint fixture completes", False, str(error))
    finally:
        for obj in reversed(fixture_objects):
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(str(error))
        for mesh in reversed(fixture_meshes):
            try:
                if mesh.name in bpy.data.meshes:
                    bpy.data.meshes.remove(mesh)
            except Exception as error:
                cleanup_errors.append(str(error))
        if fixture_scene is not None:
            try:
                bpy.data.scenes.remove(fixture_scene)
            except Exception as error:
                cleanup_errors.append(str(error))

    check(
        "Temporary Checkpoint B Scene, objects, and meshes were removed",
        not cleanup_errors
        and scene_name not in bpy.data.scenes
        and all(name not in bpy.data.objects for name in fixture_object_names)
        and all(name not in bpy.data.meshes for name in fixture_mesh_names),
        "; ".join(cleanup_errors),
    )

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] Open Atlas Editor on an existing accepted project and verify "
        "the saved hierarchy, owners, mixed allocation sizes, and locked region "
        "are stable before and after Generate AdaptiveAtlasUV."
    )
    print(
        "[MANUAL] In the UV Editor, compare Source UV and AdaptiveAtlasUV for "
        "corner, center, and off-center points across several allocation sizes; "
        "confirm exact full-region placement with no fitting, inset, or gutter."
    )
    print(
        "[MANUAL] Regenerate twice, move/repack one unlocked object, change its "
        "requested allocation size, and regenerate; verify no drift/duplicates "
        "and verify an unchanged locked object's UV placement stays identical."
    )
    print(
        "[MANUAL] Save/reopen the .blend and regenerate once more; confirm Source "
        "UV, unrelated UV layers, Active/Render choices, materials, and images "
        "remain unchanged."
    )


if __name__ == "__main__":
    main()
