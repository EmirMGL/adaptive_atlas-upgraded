"""Non-mutating Blender checks for Adaptive Atlas 0.2.4.

Run from Blender's Text Editor after initializing a 2048 / 256 / 32 atlas.
This script does not open or control the Atlas Editor; complete the short live
mouse checklist printed after the automated summary.
"""

from __future__ import annotations

import importlib
from pathlib import Path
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
    """Return canvas operators missing from Blender's registered RNA types."""
    operator_specs = (
        ("ADAPTIVE_ATLAS_OT_open_canvas", "adaptive_atlas.open_canvas"),
        ("ADAPTIVE_ATLAS_OT_canvas_modal", "adaptive_atlas.canvas_modal"),
    )
    unavailable = []
    for rna_identifier, bl_idname in operator_specs:
        try:
            operator_type = bpy.types.Operator.bl_rna_get_subclass_py(
                rna_identifier
            )
        except (AttributeError, RuntimeError) as error:
            unavailable.append(f"{bl_idname} ({error})")
            continue
        if operator_type is None:
            unavailable.append(f"{bl_idname} (RNA type not registered)")
        elif operator_type.bl_idname != bl_idname:
            unavailable.append(
                f"{bl_idname} (resolved to {operator_type.bl_idname})"
            )
    return tuple(unavailable)


def object_allocation_signatures(scene) -> tuple[tuple, ...]:
    return tuple(sorted(
        (
            obj.adaptive_atlas.allocation_id,
            obj.adaptive_atlas.assigned_region_id,
            obj.adaptive_atlas.assigned_x,
            obj.adaptive_atlas.assigned_y,
            obj.adaptive_atlas.assigned_width,
            obj.adaptive_atlas.assigned_height,
            bool(obj.adaptive_atlas.locked),
        )
        for obj in scene.objects
        if (
            obj.type == "MESH"
            and obj.adaptive_atlas.allocation_state == "ALLOCATED"
        )
    ))


def hierarchy_allocation_signatures(allocator) -> tuple[tuple, ...]:
    return tuple(sorted(
        (
            rect.allocation_id,
            rect.region_id,
            rect.x,
            rect.y,
            rect.width,
            rect.height,
            bool(rect.locked),
        )
        for rect in allocator.allocations()
    ))


def allocation_is_visible(rect, visible_regions) -> bool:
    """Return whether an overview record represents an allocated leaf."""
    occupied_statuses = {
        "OCCUPIED",
        "LOCKED",
        "OCCUPIED_DESCENDANT",
        "LOCKED_DESCENDANT",
    }
    return any(
        region.x <= rect.x
        and region.y <= rect.y
        and rect.x + rect.width <= region.x + region.size
        and rect.y + rect.height <= region.y + region.size
        and region.propagated_status.value in occupied_statuses
        for region in visible_regions
    )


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
        check("Adaptive Atlas 0.2.4 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.2.4 modules load", True)
    check("Extension version is 0.2.4", manifest.get("version") == "0.2.4")
    unavailable_operators = unavailable_operator_paths()
    check(
        "Canvas operators are registered in Blender RNA",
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
        print("[MANUAL] Initialize a 2048 / 256 / 32 atlas, then run again.")
        return

    before = project_snapshot(scene)
    try:
        allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
            project.region_state_json
        )
        invariant_errors = allocator.validate_invariants()
        bridge = editor.BlenderRegionBridge(scene)
        overview = bridge.get_atlas_overview_regions()
        state = editor.EditorState()
        controller = editor.AtlasCanvasController(scene, state)
        snapshot = controller.snapshot(1600, 900)
    except Exception as error:
        check("Saved hierarchy builds a canvas snapshot", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Saved hierarchy builds a canvas snapshot", True)
    check(
        "Hierarchy invariants are valid",
        not invariant_errors,
        invariant_errors[0] if invariant_errors else "",
    )
    expected_cells = (project.atlas_size // project.default_cell_size) ** 2
    check(
        "Canvas uses the complete overview frontier",
        len(snapshot.visible_regions) == len(overview)
        and {item.region_id for item in snapshot.visible_regions}
        == {item.region_id for item in overview},
        f"expected bridge/canvas agreement; default grid is {expected_cells} cells",
    )
    object_allocations = object_allocation_signatures(scene)
    hierarchy_allocations = hierarchy_allocation_signatures(allocator)
    check(
        "Object metadata and saved hierarchy allocations agree",
        object_allocations == hierarchy_allocations,
        (
            f"objects={object_allocations}; hierarchy={hierarchy_allocations}"
            if object_allocations != hierarchy_allocations
            else ""
        ),
    )
    saved_rectangles = allocator.allocations()
    check(
        "Every saved allocation is visible in the first canvas snapshot",
        all(
            allocation_is_visible(rect, snapshot.visible_regions)
            for rect in saved_rectangles
        ),
        f"saved allocations={len(saved_rectangles)}",
    )

    layout = snapshot.layout
    check(
        "Default editor width is 18% of a normal viewport",
        abs(layout.editor_rect.width / 1600.0 - 0.18) < 0.001,
    )
    check(
        "Editor opens at the bottom-right safe margin",
        abs(layout.editor_rect.y - 16.0) < 0.001
        and abs(1600.0 - layout.editor_rect.right - 16.0) < 0.001,
    )
    check(
        "Atlas canvas is square",
        layout.canvas_rect.width == layout.canvas_rect.height,
    )
    check(
        "All rendered cell centers hit their own canonical region",
        all(
            layout.region_at(*cell.screen_rect.center) == cell.region_id
            for cell in layout.visible_cell_rects
        ),
    )
    close_button = layout.button_rects[0]
    check(
        "Close button uses its canonical hit rectangle",
        layout.button_at(*close_button.screen_rect.center) == "CLOSE",
    )

    if layout.visible_cell_rects:
        target = layout.visible_cell_rects[-1]
        result = controller.select_from_layout(
            layout,
            *target.screen_rect.center,
        )
        check(
            "Canvas selection resolves the clicked stable region ID",
            result.success
            and state.canvas_selected_region_id == target.region_id,
        )

    after = project_snapshot(scene)
    check("Canvas queries and selection did not mutate project data", after == before)
    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL] In a 3D View, click Open Atlas Editor.")
    print("[MANUAL] Confirm compact first-use placement near the bottom-right.")
    print("[MANUAL] Click the four corner cells and several center cells.")
    print("[MANUAL] Confirm the highlighted cell and displayed x/y/size every time.")
    print("[MANUAL] Resize the Blender window and repeat the corner/center clicks.")
    print("[MANUAL] Orbit, pan, zoom, and select in the viewport outside the editor.")
    print("[MANUAL] Click X; confirm the overlay closes, then reopen it once.")


if __name__ == "__main__":
    main()
