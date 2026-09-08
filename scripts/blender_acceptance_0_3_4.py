"""Self-contained Blender acceptance helper for Adaptive Atlas 0.3.4.

Run from Blender's Text Editor with Adaptive Atlas enabled. The automated
checks use temporary, unlinked data-blocks and the production project-level UV
generator. Live save/reopen and UV Editor inspection remain manual.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
import tomllib
import uuid

import bpy


PASSED = 0
FAILED = 0
FIXTURE_PREFIX = "AA_034_UV_Regeneration_Fixture"
ATLAS_SIZE = 512
SOURCE_COORDINATES = (
    (0.20, 0.35),
    (0.50, 0.35),
    (0.50, 0.65),
    (0.20, 0.35),
    (0.50, 0.65),
    (0.20, 0.65),
)
FULL_TILE_COORDINATES = (
    (0.0, 0.0),
    (1.0, 0.0),
    (1.0, 1.0),
    (0.0, 0.0),
    (1.0, 1.0),
    (0.0, 1.0),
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


def create_fixture(name, source_coordinates):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        (
            (0.0, 0.0, 0.0),
            (1.0, 0.0, 0.0),
            (1.0, 1.0, 0.0),
            (0.0, 1.0, 0.0),
        ),
        (),
        ((0, 1, 2), (0, 2, 3)),
    )
    source = mesh.uv_layers.new(name="SourceUV", do_init=False)
    set_layer_coordinates(source, source_coordinates)
    obj = bpy.data.objects.new(name, mesh)
    allocation = obj.adaptive_atlas
    allocation.enabled = True
    allocation.source_uv_layer = source.name
    allocation.allocation_id = f"aa-034-{uuid.uuid4().hex}"
    allocation.allocation_mode = "AUTO"
    allocation.locked = False
    return obj, mesh, source


def rebuild_layout(objects, specifications, allocator_module, allocation_models):
    allocator = allocator_module.HierarchicalAtlasAllocator(ATLAS_SIZE, 32, 256)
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
        allocation.locked = locked
        allocation.assigned_x = rectangle.x
        allocation.assigned_y = rectangle.y
        allocation.assigned_width = rectangle.width
        allocation.assigned_height = rectangle.height
        allocation.assigned_region_id = rectangle.region_id
        allocation.allocation_state = "ALLOCATED"
        allocation.allocation_message = "0.3.4 acceptance fixture"
    return allocator


def main():
    print("[AUTOMATED BLENDER CHECKS]")
    live_scene = bpy.context.scene
    if not hasattr(live_scene, "adaptive_atlas"):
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
        manifest = tomllib.loads(
            Path(package.__file__).with_name("blender_manifest.toml").read_text(
                encoding="utf-8"
            )
        )
    except Exception as error:
        check("Adaptive Atlas 0.3.4 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.3.4 modules load", True)
    check("Extension version is 0.4.0", manifest.get("version") == "0.4.0")
    check(
        "Persistent project schema remains 4 and allocator schema remains 1",
        properties.PROJECT_DATA_SCHEMA_VERSION == 4
        and live_scene.adaptive_atlas.project_data_schema_version == 4
        and live_scene.adaptive_atlas.region_state_version == 1,
    )

    token = uuid.uuid4().hex[:8]
    fixture_names = tuple(
        f"{FIXTURE_PREFIX}_{suffix}_{token}" for suffix in ("A", "B", "C")
    )
    fixture_objects = []
    fixture_meshes = []
    cleanup_errors = []
    try:
        source_sets = (SOURCE_COORDINATES, FULL_TILE_COORDINATES, SOURCE_COORDINATES)
        sources = []
        for name, coordinates in zip(fixture_names, source_sets):
            obj, mesh, source = create_fixture(name, coordinates)
            fixture_objects.append(obj)
            fixture_meshes.append(mesh)
            sources.append(source)

        unrelated_coordinates = tuple((0.125, 0.875) for _ in SOURCE_COORDINATES)
        unrelated = fixture_meshes[0].uv_layers.new(
            name="Lightmap", do_init=False
        )
        set_layer_coordinates(unrelated, unrelated_coordinates)
        fixture_meshes[0].uv_layers.active_index = 1
        if hasattr(fixture_meshes[0].uv_layers, "active_render_index"):
            fixture_meshes[0].uv_layers.active_render_index = 0
        else:
            sources[0].active_render = True

        initial_specs = (
            (256, 128, 128, False),
            (0, 256, 256, False),
            (448, 64, 64, False),
        )
        allocator = rebuild_layout(
            fixture_objects,
            initial_specs,
            allocator_module,
            allocation_models,
        )
        project = SimpleNamespace(
            atlas_size=ATLAS_SIZE,
            default_cell_size=256,
            minimum_region_size=32,
            padding_pixels=0,
            initialized=True,
            region_state_json=allocator.to_json(),
        )
        scene = SimpleNamespace(
            adaptive_atlas=project,
            objects=tuple(fixture_objects),
        )
        source_before = tuple(layer_coordinates(layer) for layer in sources)
        unrelated_before = layer_coordinates(unrelated)
        active_before = active_layer_name(fixture_meshes[0])
        render_before = render_layer_name(fixture_meshes[0])

        first = uv_operators.generate_scene_adaptive_atlas_uvs(scene)
        targets = tuple(
            mesh.uv_layers.get(generation.ADAPTIVE_ATLAS_UV_NAME)
            for mesh in fixture_meshes
        )
        first_output = tuple(layer_coordinates(layer) for layer in targets)
        expected_initial = tuple(
            generation.map_uv_coordinates_to_region(
                coordinates,
                atlas_size=ATLAS_SIZE,
                region_x=x,
                region_y=y,
                region_size=size,
            )
            for coordinates, (x, y, size, _locked) in zip(
                source_sets, initial_specs
            )
        )
        check(
            "Mixed valid allocation sizes use canonical region geometry",
            first.generated_count == 3
            and all(
                coordinates_close(actual, expected)
                for actual, expected in zip(first_output, expected_initial)
            ),
        )

        for _attempt in range(4):
            uv_operators.generate_scene_adaptive_atlas_uvs(scene)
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
            "Repeated regeneration is identical with no cumulative transform",
            repeated_output == first_output,
        )
        check(
            "Regeneration creates no duplicate AdaptiveAtlasUV layers",
            all(
                names == (generation.ADAPTIVE_ATLAS_UV_NAME,)
                for names in generated_names
            ),
        )

        moved_specs = (
            (384, 0, 64, True),
            (0, 256, 256, False),
            (256, 0, 128, False),
        )
        moved_allocator = rebuild_layout(
            fixture_objects,
            moved_specs,
            allocator_module,
            allocation_models,
        )
        project.region_state_json = moved_allocator.to_json()
        uv_operators.generate_scene_adaptive_atlas_uvs(scene)
        moved_output = tuple(layer_coordinates(layer) for layer in targets)
        expected_moved = tuple(
            generation.map_uv_coordinates_to_region(
                coordinates,
                atlas_size=ATLAS_SIZE,
                region_x=x,
                region_y=y,
                region_size=size,
            )
            for coordinates, (x, y, size, _locked) in zip(source_sets, moved_specs)
        )
        check(
            "Move and allocation-size change regenerate from original Source UV",
            moved_output != first_output
            and all(
                coordinates_close(actual, expected)
                for actual, expected in zip(moved_output, expected_moved)
            ),
        )

        uv_operators.generate_scene_adaptive_atlas_uvs(scene)
        check(
            "Unchanged locked allocation regenerates to identical coordinates",
            tuple(layer_coordinates(layer) for layer in targets) == moved_output,
        )
        check(
            "Source, unrelated UV data, and Active/Render roles stay unchanged",
            tuple(layer_coordinates(layer) for layer in sources) == source_before
            and layer_coordinates(unrelated) == unrelated_before
            and active_layer_name(fixture_meshes[0]) == active_before
            and render_layer_name(fixture_meshes[0]) == render_before,
        )

        targets_before_failure = tuple(layer_coordinates(layer) for layer in targets)
        outside = list(source_sets[2])
        outside[0] = (-0.01, outside[0][1])
        set_layer_coordinates(sources[2], outside)
        outside_before = layer_coordinates(sources[2])
        rejected = False
        rejection_message = ""
        try:
            uv_operators.generate_scene_adaptive_atlas_uvs(scene)
        except generation.UVGenerationError as error:
            rejected = True
            rejection_message = str(error)
        check(
            "Outside-0-1 Source UV rejects without corrupting valid objects",
            rejected
            and "outside 0-1" in rejection_message
            and layer_coordinates(sources[2]) == outside_before
            and tuple(layer_coordinates(layer) for layer in targets)
            == targets_before_failure,
            rejection_message,
        )
        set_layer_coordinates(sources[2], source_sets[2])

        fixture_objects[2].adaptive_atlas.assigned_x = 500
        invalid_allocation_rejected = False
        try:
            uv_operators.generate_scene_adaptive_atlas_uvs(scene)
        except generation.UVGenerationError:
            invalid_allocation_rejected = True
        check(
            "Invalid allocation fails before any UV target is modified",
            invalid_allocation_rejected
            and tuple(layer_coordinates(layer) for layer in targets)
            == targets_before_failure,
        )
    except Exception as error:
        check("Isolated Blender 0.3.4 fixture completes", False, str(error))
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

    check(
        "Temporary 0.3.4 data-blocks were removed",
        not cleanup_errors
        and all(name not in bpy.data.objects for name in fixture_names)
        and all(name not in bpy.data.meshes for name in fixture_names),
        "; ".join(cleanup_errors),
    )

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print(
        "[MANUAL] On a real allocated mesh, generate twice, move/repack it, "
        "change its allocation size, and regenerate; compare Source UV and "
        "AdaptiveAtlasUV in the UV Editor and confirm exact full-tile mapping "
        "with no drift or duplicate layer."
    )
    print(
        "[MANUAL] Save/reopen the .blend, regenerate once more, and confirm "
        "Source/unrelated UV maps plus Active/Render UV choices are unchanged; "
        "repeat with one locked unchanged allocation."
    )


if __name__ == "__main__":
    main()
