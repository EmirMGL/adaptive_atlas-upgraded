"""Self-contained Blender acceptance helper for Adaptive Atlas 0.3.3.

Run from Blender's Text Editor with Adaptive Atlas enabled. Automated checks
use temporary, unlinked mesh/object data-blocks and the production project UV
generator. The final lines list the separate visual checks for the artist.
"""

from __future__ import annotations

import importlib
import inspect
from pathlib import Path
from types import SimpleNamespace
import tomllib
import uuid

import bpy


PASSED = 0
FAILED = 0
FIXTURE_PREFIX = "AA_033_Pixel_UV_Fixture"
ATLAS_SIZE = 2048
REGIONS = (
    (512, 0, 0),
    (256, 512, 0),
    (128, 768, 0),
    (64, 896, 0),
    (32, 960, 0),
)
SOURCE_COORDINATES = (
    (0.0, 0.0),
    (1.0, 0.0),
    (1.0, 1.0),
    (0.0, 0.0),
    (0.5, 0.5),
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


def operator_is_registered():
    try:
        operator_rna = bpy.ops.adaptive_atlas.generate_uvs.get_rna_type()
        return operator_rna is not None and bool(
            getattr(operator_rna, "identifier", "")
        )
    except (AttributeError, ReferenceError, RuntimeError):
        return False


def create_fixture(name, size, x, y, allocator, allocation_models):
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
    set_layer_coordinates(source, SOURCE_COORDINATES)
    mesh.uv_layers.active_index = 0
    if hasattr(mesh.uv_layers, "active_render_index"):
        mesh.uv_layers.active_render_index = 0
    else:
        source.active_render = True

    obj = bpy.data.objects.new(name, mesh)
    allocation = obj.adaptive_atlas
    allocation.enabled = True
    allocation.source_uv_layer = "SourceUV"
    allocation.allocation_id = f"aa-033-{uuid.uuid4().hex}"
    allocation.requested_resolution = size
    allocation.allocation_mode = "AUTO"
    allocation.locked = False

    result = allocator.reserve(
        allocation_models.AllocationRect(
            allocation_id=allocation.allocation_id,
            x=x,
            y=y,
            width=size,
            height=size,
            owner_label=name,
        )
    )
    if not result.success:
        raise RuntimeError(result.failure.message)
    rectangle = result.allocation
    allocation.assigned_x = rectangle.x
    allocation.assigned_y = rectangle.y
    allocation.assigned_width = rectangle.width
    allocation.assigned_height = rectangle.height
    allocation.assigned_region_id = rectangle.region_id
    allocation.allocation_state = "ALLOCATED"
    allocation.allocation_message = "0.3.3 acceptance fixture"
    return obj, mesh, source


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
        ui = importlib.import_module(f"{package_name}.ui")
        manifest = tomllib.loads(
            Path(package.__file__).with_name("blender_manifest.toml").read_text(
                encoding="utf-8"
            )
        )
    except Exception as error:
        check("Adaptive Atlas 0.3.3 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.3.3 modules load", True)
    check("Extension version is 0.3.3", manifest.get("version") == "0.3.3")
    check(
        "Persistent project schema remains 4 and allocator schema remains 1",
        properties.PROJECT_DATA_SCHEMA_VERSION == 4
        and live_scene.adaptive_atlas.project_data_schema_version == 4
        and live_scene.adaptive_atlas.region_state_version == 1,
    )
    check(
        "Legacy Padding storage remains available for old project data",
        hasattr(live_scene.adaptive_atlas, "padding_pixels"),
    )
    try:
        panel_draw_source = inspect.getsource(ui.ADAPTIVEATLAS_PT_main.draw)
        padding_hidden = "padding_pixels" not in panel_draw_source
        padding_detail = ""
    except Exception as error:
        padding_hidden = False
        padding_detail = str(error)
    check(
        "Artist-facing N-panel no longer draws Padding",
        padding_hidden,
        padding_detail,
    )
    check("Generate AdaptiveAtlasUV operator is registered", operator_is_registered())

    token = uuid.uuid4().hex[:8]
    fixture_names = tuple(
        f"{FIXTURE_PREFIX}_{size}_{token}" for size, _x, _y in REGIONS
    )
    fixture_objects = []
    fixture_meshes = []
    cleanup_errors = []
    try:
        allocator = allocator_module.HierarchicalAtlasAllocator(
            ATLAS_SIZE,
            32,
            256,
        )
        sources = []
        for name, (size, x, y) in zip(fixture_names, REGIONS):
            obj, mesh, source = create_fixture(
                name,
                size,
                x,
                y,
                allocator,
                allocation_models,
            )
            fixture_objects.append(obj)
            fixture_meshes.append(mesh)
            sources.append(source)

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

        result = uv_operators.generate_scene_adaptive_atlas_uvs(scene)
        targets = tuple(
            mesh.uv_layers.get(generation.ADAPTIVE_ATLAS_UV_NAME)
            for mesh in fixture_meshes
        )
        actual = tuple(
            () if target is None else layer_coordinates(target)
            for target in targets
        )
        expected = tuple(
            generation.map_uv_coordinates_to_region(
                SOURCE_COORDINATES,
                atlas_size=ATLAS_SIZE,
                region_x=x,
                region_y=y,
                region_size=size,
            )
            for size, x, y in REGIONS
        )

        check(
            "Production generation covers 512, 256, 128, 64, and 32 regions",
            result.generated_count == len(REGIONS)
            and result.object_names == fixture_names
            and all(target is not None for target in targets),
        )
        check(
            "Every full Source 0-1 tile reaches its complete allocation corners",
            all(
                coordinates_close(actual_coordinates, expected_coordinates)
                for actual_coordinates, expected_coordinates in zip(actual, expected)
            ),
        )
        check(
            "Mixed-resolution neighboring allocations share exact U boundaries",
            all(
                left[1][0] == right[0][0]
                for left, right in zip(actual, actual[1:])
            ),
        )
        check(
            "Generated coordinates stay inside every authoritative UV rectangle",
            all(
                all(
                    rectangle.min_u <= u <= rectangle.max_u
                    and rectangle.min_v <= v <= rectangle.max_v
                    for u, v in coordinates
                )
                for coordinates, (size, x, y) in zip(actual, REGIONS)
                for rectangle in (
                    generation.pixel_region_to_uv_rect(
                        atlas_size=ATLAS_SIZE,
                        region_x=x,
                        region_y=y,
                        region_size=size,
                    ),
                )
            ),
        )
        check(
            "All Source UV coordinates remain untouched",
            source_before == tuple(layer_coordinates(layer) for layer in sources),
        )

        project.padding_pixels = 511
        uv_operators.generate_scene_adaptive_atlas_uvs(scene)
        after_legacy_padding_change = tuple(
            layer_coordinates(target) for target in targets
        )
        check(
            "Legacy Padding has zero effect on UVs or allocation boundaries",
            after_legacy_padding_change == actual
            and tuple(
                (
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                    obj.adaptive_atlas.assigned_height,
                )
                for obj in fixture_objects
            )
            == tuple((x, y, size, size) for size, x, y in REGIONS),
        )
    except Exception as error:
        check("Isolated Blender 0.3.3 fixture completes", False, str(error))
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
        "Temporary 0.3.3 data-blocks were removed",
        not cleanup_errors
        and all(name not in bpy.data.objects for name in fixture_names)
        and all(name not in bpy.data.meshes for name in fixture_names),
        "; ".join(cleanup_errors),
    )

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Open the Adaptive Atlas N-panel and confirm Padding is absent while Atlas Size, Default Cell Size, Minimum Cell Size, and Output Directory remain usable.")
    print("[MANUAL] In the UV Editor, inspect generated 512, 256, 128, 64, and 32 allocations: confirm full-tile corners sit on exact region corners, adjacent edges meet without overlap, and no inset/gutter is visible.")


if __name__ == "__main__":
    main()
