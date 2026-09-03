"""Non-mutating Blender-side checks for Adaptive Atlas 0.2.3.

Run this from Blender's Text Editor after completing the short manual inspector
workflow printed at the end. Run it again after saving and reopening the file.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
import tomllib

import bpy


PASSED = 0
FAILED = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
        return
    FAILED += 1
    suffix = f" — {detail}" if detail else ""
    print(f"[FAIL] {label}{suffix}")


def project_snapshot(scene) -> tuple:
    project = scene.adaptive_atlas
    objects = tuple(sorted(
        (
            obj.name,
            obj.adaptive_atlas.allocation_id,
            obj.adaptive_atlas.enabled,
            obj.adaptive_atlas.requested_resolution,
            obj.adaptive_atlas.locked,
            obj.adaptive_atlas.assigned_region_id,
            obj.adaptive_atlas.assigned_x,
            obj.adaptive_atlas.assigned_y,
            obj.adaptive_atlas.assigned_width,
            obj.adaptive_atlas.assigned_height,
            obj.adaptive_atlas.allocation_state,
        )
        for obj in scene.objects
        if obj.type == "MESH"
    ))
    return (
        project.atlas_size,
        project.default_cell_size,
        project.minimum_region_size,
        project.padding_pixels,
        project.region_state_version,
        project.region_state_json,
        objects,
    )


def unavailable_operator_paths() -> tuple[str, ...]:
    """Return inspector operators unavailable through Blender's call API."""
    operator_names = (
        "inspector_select_region",
        "inspector_navigate",
        "inspector_region_action",
    )
    unavailable = []
    for operator_name in operator_names:
        path = f"bpy.ops.adaptive_atlas.{operator_name}"
        try:
            operator = getattr(bpy.ops.adaptive_atlas, operator_name)
            if not operator.poll():
                unavailable.append(f"{path} (poll returned False)")
        except (AttributeError, RuntimeError) as error:
            unavailable.append(f"{path} ({error})")
    return tuple(unavailable)


def overview_detail(regions) -> str:
    histogram = {
        size: sum(region.size == size for region in regions)
        for size in sorted({region.size for region in regions})
    }
    return f"{len(regions)} records; size histogram {histogram}"


def verify_deep_overview_frontier(editor, allocator_module) -> tuple[bool, str]:
    """Exercise 256 -> 128 -> occupied 64 without touching Blender data."""
    allocator = allocator_module.HierarchicalAtlasAllocator(2048, 32, 256)
    parent = allocator.find_region_by_geometry(0, 0, 256)
    split_256 = allocator.split_region(parent.region_id)
    child_128 = allocator.get_children(parent.region_id)[0]
    split_128 = allocator.split_region(child_128.region_id)
    child_64 = allocator.get_children(child_128.region_id)[0]
    reserve_64 = allocator.reserve_region(child_64.region_id, "acceptance-owner")
    if not all((split_256.success, split_128.success, reserve_64.success)):
        return False, "Could not construct the in-memory deep hierarchy."

    project = SimpleNamespace(
        atlas_size=2048,
        default_cell_size=256,
        minimum_region_size=32,
        region_state_json=allocator.to_json(),
        region_state_version=1,
    )
    scene = SimpleNamespace(adaptive_atlas=project, objects=[])
    regions = editor.BlenderRegionBridge(scene).get_atlas_overview_regions()
    condition = (
        len(regions) == 64
        and all(region.size == 256 for region in regions)
        and sum(region.region_id == parent.region_id for region in regions) == 1
        and child_128.region_id not in {region.region_id for region in regions}
        and child_64.region_id not in {region.region_id for region in regions}
    )
    return condition, overview_detail(regions)


def main() -> None:
    scene = bpy.context.scene
    if not hasattr(scene, "adaptive_atlas"):
        check("Adaptive Atlas is enabled for the current Scene", False)
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    try:
        package_name = type(scene.adaptive_atlas).__module__.rsplit(
            ".properties",
            1,
        )[0]
        package = importlib.import_module(package_name)
        editor = importlib.import_module(f"{package_name}.editor")
        allocator_module = importlib.import_module(
            f"{package_name}.core.allocator"
        )
        manifest_path = Path(package.__file__).with_name("blender_manifest.toml")
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as error:
        check("Adaptive Atlas 0.2.3 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.2.3 modules load", True)
    check("Extension version is 0.2.3", manifest.get("version") == "0.2.3")
    unavailable_operators = unavailable_operator_paths()
    check(
        "Inspector operators are registered and callable",
        not unavailable_operators,
        "Unavailable operators: " + "; ".join(unavailable_operators),
    )

    project = scene.adaptive_atlas
    check("Atlas is initialized", bool(project.region_state_json))
    check("Atlas Size is 2048", project.atlas_size == 2048)
    check("Default Cell Size is 256", project.default_cell_size == 256)
    check("Minimum Cell Size is 32", project.minimum_region_size == 32)
    check(
        "Persistent region schema remains version 1",
        project.region_state_version == 1,
    )

    if not project.region_state_json:
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        print("[MANUAL] Initialize the atlas and complete the inspector workflow.")
        return

    before = project_snapshot(scene)
    try:
        allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
            project.region_state_json
        )
        invariant_errors = allocator.validate_invariants()
        bridge = editor.BlenderRegionBridge(scene)
        overview = bridge.get_atlas_overview_regions()
    except Exception as error:
        check("Saved hierarchy loads through the bridge", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Saved hierarchy loads through the bridge", True)
    check(
        "Hierarchy invariants are valid",
        not invariant_errors,
        invariant_errors[0] if invariant_errors else "",
    )
    expected_default_cells = (
        project.atlas_size // project.default_cell_size
    ) ** 2
    represented_default_cells = sum(
        (region.size // project.default_cell_size) ** 2
        for region in overview
        if region.size >= project.default_cell_size
    )
    valid_overview_sizes = all(
        region.size >= project.default_cell_size
        and region.size % project.default_cell_size == 0
        for region in overview
    )
    check(
        "Overview represents 64 Default Cell frontier cells",
        expected_default_cells == 64
        and valid_overview_sizes
        and represented_default_cells == expected_default_cells,
        (
            f"expected {expected_default_cells} cells; represented "
            f"{represented_default_cells}; {overview_detail(overview)}; "
            f"loaded from {package.__file__}"
        ),
    )

    deep_frontier_ok, deep_frontier_detail = verify_deep_overview_frontier(
        editor,
        allocator_module,
    )
    check(
        "Deep 128/64 descendants keep exactly 64 overview regions",
        deep_frontier_ok,
        deep_frontier_detail,
    )

    split_256 = [
        region
        for region in overview
        if region.size == 256 and region.structural_state.value == "SPLIT"
    ]
    check(
        "At least one 256 region remains split after the manual workflow",
        bool(split_256),
    )
    if split_256:
        children = bridge.get_visible_regions(split_256[0].region_id)
        check("Split 256 exposes exactly four children", len(children) == 4)
        check(
            "Split 256 children are all 128 regions",
            len(children) == 4 and all(child.size == 128 for child in children),
        )
        check(
            "Split parent remains one overview region",
            sum(
                region.region_id == split_256[0].region_id
                for region in overview
            )
            == 1,
        )
        breadcrumb_sizes = [
            item.size for item in bridge.get_breadcrumb_path(split_256[0].region_id)
        ]
        check("Breadcrumb is Atlas > 256", breadcrumb_sizes == [2048, 256])

    after = project_snapshot(scene)
    check("Bridge queries did not mutate project or object data", after == before)
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL] Confirm region buttons select the displayed region.")
    print("[MANUAL] Confirm Enter shows four direct children and Back moves one level.")
    print("[MANUAL] Confirm Split and Merge refresh the inspector immediately.")
    print("[MANUAL] Save/reopen, then run this script again to verify persistence.")


if __name__ == "__main__":
    main()
