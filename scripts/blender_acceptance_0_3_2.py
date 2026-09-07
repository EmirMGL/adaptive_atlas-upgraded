"""Self-contained Blender acceptance helper for Adaptive Atlas 0.3.2.

Run from Blender's Text Editor with Adaptive Atlas enabled. The helper uses
temporary, unlinked mesh/object data-blocks, calls the production project UV
generator, verifies exact results, and removes every temporary data-block.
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
FIXTURE_PREFIX = "AA_032_UV_Generation_Fixture"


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


def close_pair(left, right, epsilon=1.0e-7):
    return all(abs(a - b) <= epsilon for a, b in zip(left, right))


def coordinates_close(left, right, epsilon=1.0e-7):
    return len(left) == len(right) and all(
        close_pair(left_pair, right_pair, epsilon)
        for left_pair, right_pair in zip(left, right)
    )


def coordinate_bounds(coordinates):
    return (
        min(value[0] for value in coordinates),
        min(value[1] for value in coordinates),
        max(value[0] for value in coordinates),
        max(value[1] for value in coordinates),
    )


def operator_is_registered():
    try:
        operator_rna = bpy.ops.adaptive_atlas.generate_uvs.get_rna_type()
        return operator_rna is not None and bool(
            getattr(operator_rna, "identifier", "")
        )
    except (AttributeError, ReferenceError, RuntimeError):
        return False


def main():
    print("[AUTOMATED BLENDER CHECKS]")
    live_scene = bpy.context.scene
    if not hasattr(live_scene, "adaptive_atlas"):
        check("Adaptive Atlas is enabled", False)
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    try:
        package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".properties", 1)[0]
        package = importlib.import_module(package_name)
        allocation_models = importlib.import_module(
            f"{package_name}.core.allocation_models"
        )
        allocator_module = importlib.import_module(f"{package_name}.core.allocator")
        generation = importlib.import_module(f"{package_name}.core.uv_generation")
        uv_operators = importlib.import_module(f"{package_name}.operators.uv")
        properties = importlib.import_module(f"{package_name}.properties")
        manifest = tomllib.loads(
            Path(package.__file__).with_name("blender_manifest.toml").read_text(
                encoding="utf-8"
            )
        )
    except Exception as error:
        check("Adaptive Atlas 0.3.2 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.3.2 modules load", True)
    check("Extension version is 0.3.2", manifest.get("version") == "0.3.2")
    check(
        "Project schema remains 4 and allocator schema remains 1",
        properties.PROJECT_DATA_SCHEMA_VERSION == 4
        and live_scene.adaptive_atlas.project_data_schema_version == 4
        and live_scene.adaptive_atlas.region_state_version == 1,
    )
    check("Generate AdaptiveAtlasUV operator is registered", operator_is_registered())

    fixture_token = uuid.uuid4().hex[:8]
    fixture_names = (
        f"{FIXTURE_PREFIX}_A_{fixture_token}",
        f"{FIXTURE_PREFIX}_B_{fixture_token}",
    )
    fixture_meshes = []
    fixture_objects = []
    cleanup_errors = []
    try:
        fixture_mesh = bpy.data.meshes.new(fixture_names[0])
        fixture_meshes.append(fixture_mesh)
        fixture_mesh.from_pydata(
            (
                (0.0, 0.0, 0.0),
                (1.0, 0.0, 0.0),
                (1.0, 1.0, 0.0),
                (0.0, 1.0, 0.0),
            ),
            (),
            ((0, 1, 2), (0, 2, 3)),
        )
        source = fixture_mesh.uv_layers.new(name="SourceUV", do_init=False)
        source_coordinates = (
            (0.20, 0.35),
            (0.50, 0.35),
            (0.50, 0.65),
            (0.20, 0.35),
            (0.50, 0.65),
            (0.20, 0.65),
        )
        set_layer_coordinates(source, source_coordinates)
        fixture_mesh.uv_layers.active_index = 0
        if hasattr(fixture_mesh.uv_layers, "active_render_index"):
            fixture_mesh.uv_layers.active_render_index = 0
        else:
            source.active_render = True

        fixture_object = bpy.data.objects.new(fixture_names[0], fixture_mesh)
        fixture_objects.append(fixture_object)
        allocation = fixture_object.adaptive_atlas
        allocation.enabled = True
        allocation.source_uv_layer = "SourceUV"
        allocation.allocation_id = "aa-032-fixture-owner"
        allocation.requested_resolution = 128
        allocation.allocation_mode = "AUTO"
        allocation.locked = False

        second_mesh = bpy.data.meshes.new(fixture_names[1])
        fixture_meshes.append(second_mesh)
        second_mesh.from_pydata(
            (
                (0.0, 0.0, 0.0),
                (1.0, 0.0, 0.0),
                (1.0, 1.0, 0.0),
                (0.0, 1.0, 0.0),
            ),
            (),
            ((0, 1, 2), (0, 2, 3)),
        )
        second_source = second_mesh.uv_layers.new(name="SourceUV", do_init=False)
        second_source_coordinates = (
            (0.0, 0.0),
            (1.0, 0.0),
            (1.0, 1.0),
            (0.0, 0.0),
            (1.0, 1.0),
            (0.0, 1.0),
        )
        set_layer_coordinates(second_source, second_source_coordinates)
        second_mesh.uv_layers.active_index = 0
        if hasattr(second_mesh.uv_layers, "active_render_index"):
            second_mesh.uv_layers.active_render_index = 0
        else:
            second_source.active_render = True

        second_object = bpy.data.objects.new(fixture_names[1], second_mesh)
        fixture_objects.append(second_object)
        second_allocation = second_object.adaptive_atlas
        second_allocation.enabled = True
        second_allocation.source_uv_layer = "SourceUV"
        second_allocation.allocation_id = "aa-032-fixture-owner-b"
        second_allocation.requested_resolution = 256
        second_allocation.allocation_mode = "AUTO"
        second_allocation.locked = False

        allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
        reserved = allocator.reserve(
            allocation_models.AllocationRect(
                allocation_id=allocation.allocation_id,
                x=256,
                y=128,
                width=128,
                height=128,
                owner_label=fixture_object.name,
            )
        )
        if not reserved.success:
            raise RuntimeError(reserved.failure.message)
        rectangle = reserved.allocation
        allocation.assigned_x = rectangle.x
        allocation.assigned_y = rectangle.y
        allocation.assigned_width = rectangle.width
        allocation.assigned_height = rectangle.height
        allocation.assigned_region_id = rectangle.region_id
        allocation.allocation_state = "ALLOCATED"
        allocation.allocation_message = "Acceptance fixture allocation"

        second_reserved = allocator.reserve(
            allocation_models.AllocationRect(
                allocation_id=second_allocation.allocation_id,
                x=0,
                y=256,
                width=256,
                height=256,
                owner_label=second_object.name,
            )
        )
        if not second_reserved.success:
            raise RuntimeError(second_reserved.failure.message)
        second_rectangle = second_reserved.allocation
        second_allocation.assigned_x = second_rectangle.x
        second_allocation.assigned_y = second_rectangle.y
        second_allocation.assigned_width = second_rectangle.width
        second_allocation.assigned_height = second_rectangle.height
        second_allocation.assigned_region_id = second_rectangle.region_id
        second_allocation.allocation_state = "ALLOCATED"
        second_allocation.allocation_message = "Acceptance fixture allocation"

        fixture_project = SimpleNamespace(
            atlas_size=512,
            default_cell_size=256,
            minimum_region_size=32,
            padding_pixels=32,
            initialized=True,
            region_state_json=allocator.to_json(),
        )
        fixture_scene = SimpleNamespace(
            adaptive_atlas=fixture_project,
            objects=(fixture_object, second_object),
        )
        source_before = layer_coordinates(source)
        second_source_before = layer_coordinates(second_source)
        active_before = fixture_mesh.uv_layers.active_index
        render_before = getattr(fixture_mesh.uv_layers, "active_render_index", None)
        second_active_before = second_mesh.uv_layers.active_index
        second_render_before = getattr(second_mesh.uv_layers, "active_render_index", None)

        first_result = uv_operators.generate_scene_adaptive_atlas_uvs(fixture_scene)
        target = fixture_mesh.uv_layers.get(generation.ADAPTIVE_ATLAS_UV_NAME)
        second_target = second_mesh.uv_layers.get(generation.ADAPTIVE_ATLAS_UV_NAME)
        target_coordinates = () if target is None else layer_coordinates(target)
        second_target_coordinates = (
            () if second_target is None else layer_coordinates(second_target)
        )
        expected_target_coordinates = tuple(
            (0.5 + u * 0.25, 0.25 + v * 0.25)
            for u, v in source_coordinates
        )
        expected_bounds = (0.55, 0.3375, 0.625, 0.4125)
        second_expected_coordinates = tuple(
            (u * 0.5, 0.5 + v * 0.5)
            for u, v in second_source_coordinates
        )
        second_expected_bounds = (0.0, 0.5, 0.5, 1.0)

        check(
            "Generation processes every participating fixture object",
            first_result.generated_count == 2
            and first_result.object_names == fixture_names,
        )
        check(
            "Exact AdaptiveAtlasUV layer is created on every participant",
            target is not None
            and target.name == "AdaptiveAtlasUV"
            and second_target is not None
            and second_target.name == "AdaptiveAtlasUV",
        )
        check(
            "All Source UV coordinates remain untouched",
            layer_coordinates(source) == source_before
            and layer_coordinates(second_source) == second_source_before,
        )
        check(
            "Small off-center Source UV keeps its exact proportional position",
            bool(target_coordinates)
            and coordinates_close(target_coordinates, expected_target_coordinates)
            and close_pair(coordinate_bounds(target_coordinates), expected_bounds)
            and bool(second_target_coordinates)
            and coordinates_close(
                second_target_coordinates,
                second_expected_coordinates,
            )
            and close_pair(
                coordinate_bounds(second_target_coordinates),
                second_expected_bounds,
            ),
            f"actual bounds={coordinate_bounds(target_coordinates) if target_coordinates else None}",
        )
        check(
            "Full 0-1 Source UV touches exact allocation boundaries with no padding",
            close_pair(
                coordinate_bounds(second_target_coordinates),
                second_expected_bounds,
            ),
            f"actual bounds={coordinate_bounds(second_target_coordinates) if second_target_coordinates else None}",
        )
        check(
            "Active and Render UV selections remain unchanged",
            fixture_mesh.uv_layers.active_index == active_before
            and getattr(fixture_mesh.uv_layers, "active_render_index", None) == render_before
            and second_mesh.uv_layers.active_index == second_active_before
            and getattr(second_mesh.uv_layers, "active_render_index", None) == second_render_before,
        )

        set_layer_coordinates(target, ((99.0, 99.0),) * len(target_coordinates))
        second_result = uv_operators.generate_scene_adaptive_atlas_uvs(fixture_scene)
        check(
            "Regeneration reads Source UV rather than transformed AdaptiveAtlasUV",
            second_result.generated_count == 2
            and coordinates_close(
                layer_coordinates(target),
                expected_target_coordinates,
            )
            and layer_coordinates(source) == source_before,
        )

        target_before_rejection = layer_coordinates(target)
        second_target_before_rejection = layer_coordinates(second_target)
        outside_coordinates = list(source_coordinates)
        outside_coordinates[0] = (-0.01, outside_coordinates[0][1])
        set_layer_coordinates(source, outside_coordinates)
        outside_source_before = layer_coordinates(source)
        rejected_cleanly = False
        rejection_message = ""
        try:
            uv_operators.generate_scene_adaptive_atlas_uvs(fixture_scene)
        except generation.UVGenerationError as error:
            rejected_cleanly = True
            rejection_message = str(error)
        check(
            "Outside-0-1 Source UV is rejected without clamping or other-object mutation",
            rejected_cleanly
            and "outside 0-1" in rejection_message
            and layer_coordinates(source) == outside_source_before
            and layer_coordinates(target) == target_before_rejection
            and layer_coordinates(second_target) == second_target_before_rejection,
            rejection_message,
        )
        set_layer_coordinates(source, source_coordinates)
    except Exception as error:
        check("Isolated Blender UV-generation fixture completes", False, str(error))
    finally:
        for fixture_object in reversed(fixture_objects):
            try:
                bpy.data.objects.remove(fixture_object, do_unlink=True)
            except Exception as error:
                cleanup_errors.append(str(error))
        for fixture_mesh in reversed(fixture_meshes):
            try:
                if fixture_mesh.name in bpy.data.meshes:
                    bpy.data.meshes.remove(fixture_mesh)
            except Exception as error:
                cleanup_errors.append(str(error))

    check(
        "Temporary UV-generation data-blocks were removed",
        not cleanup_errors
        and all(name not in bpy.data.objects for name in fixture_names)
        and all(name not in bpy.data.meshes for name in fixture_names),
        "; ".join(cleanup_errors),
    )

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL UI CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Run generation on an allocated mesh whose Source UV is a small off-center island, then compare SourceUV and AdaptiveAtlasUV in the UV Editor: confirm the island stays proportionally small and off-center inside the owned cell, with no fitting, centering, or inset.")


if __name__ == "__main__":
    main()
