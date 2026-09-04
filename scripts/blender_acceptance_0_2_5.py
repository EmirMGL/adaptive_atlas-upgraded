"""Automated and manual Blender acceptance helper for Adaptive Atlas 0.2.5.

Run this file from Blender's Text Editor with Adaptive Atlas enabled. Automated
checks use an in-memory hierarchy and query the current Scene without opening or
controlling the Atlas Editor. Complete the separately printed manual UI checks.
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
    suffix = f" - {detail}" if detail else ""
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
    """Return operators absent from Blender's callable operator registry."""
    operator_paths = (
        "adaptive_atlas.open_canvas",
        "adaptive_atlas.canvas_modal",
    )
    unavailable = []
    for bl_idname in operator_paths:
        namespace_name, operator_name = bl_idname.split(".", 1)
        rna_identifier = f"{namespace_name.upper()}_OT_{operator_name}"
        try:
            namespace = getattr(bpy.ops, namespace_name)
            operator = getattr(namespace, operator_name)
            operator_rna = operator.get_rna_type()
        except (AttributeError, KeyError, RuntimeError, TypeError) as error:
            unavailable.append(f"{bl_idname} ({error})")
            continue
        actual_identifier = getattr(operator_rna, "identifier", "")
        if actual_identifier != rna_identifier:
            unavailable.append(
                f"{bl_idname} (resolved to {actual_identifier or 'unknown RNA'})"
            )
    return tuple(unavailable)


def test_navigation_fixture(editor, allocator_module, canvas_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    parent_256 = allocator.find_region_by_geometry(256, 256, 256)
    check("Navigation fixture has a 256 region", parent_256 is not None)
    if parent_256 is None:
        return
    check(
        "Navigation fixture splits the 256 region",
        allocator.split_region(parent_256.region_id).success,
    )
    split_128 = allocator.find_region_by_geometry(256, 256, 128)
    check("Navigation fixture has a 128 child", split_128 is not None)
    if split_128 is None:
        return
    check(
        "Navigation fixture splits the 128 region",
        allocator.split_region(split_128.region_id).success,
    )
    locked_64 = allocator.find_region_by_geometry(256, 256, 64)
    check(
        "Navigation fixture occupies a 64 descendant",
        allocator.reserve_region(locked_64.region_id, "locked-owner").success,
    )
    check(
        "Navigation fixture locks that 64 descendant",
        allocator.set_region_locked(locked_64.region_id, True).success,
    )
    occupied_128 = allocator.find_region_by_geometry(384, 256, 128)
    check(
        "Navigation fixture occupies a direct 128 child",
        allocator.reserve_region(
            occupied_128.region_id,
            "occupied-owner",
        ).success,
    )

    project = SimpleNamespace(
        atlas_size=512,
        default_cell_size=256,
        minimum_region_size=32,
        region_state_json=allocator.to_json(),
        region_state_version=1,
    )
    scene = SimpleNamespace(objects=[], adaptive_atlas=project)
    state = editor.EditorState()
    controller = editor.AtlasCanvasController(scene, state)
    persistent_before = project.region_state_json

    overview = controller.snapshot(1200, 800)
    buttons = {
        item.action: item.screen_rect for item in overview.layout.button_rects
    }
    check(
        "Canonical layout exposes Close, Back, and Enter hitboxes",
        set(buttons) == {"CLOSE", "BACK", "ENTER"},
    )
    check(
        "Each navigation button center hits its own canonical record",
        all(
            overview.layout.button_at(*rect.center) == action
            for action, rect in buttons.items()
        ),
    )

    parent_cell = next(
        cell
        for cell in overview.layout.visible_cell_rects
        if cell.region_id == parent_256.region_id
    )
    controller.select_from_layout(overview.layout, *parent_cell.screen_rect.center)
    entered_256 = controller.enter_selected()
    children_128 = controller.snapshot(1200, 800)
    check("Enter opens the selected split 256 region", entered_256.success)
    check(
        "Entered 256 view shows only four direct 128 children",
        len(children_128.visible_regions) == 4
        and all(item.size == 128 for item in children_128.visible_regions),
    )
    records_128 = {
        item.region_id: item for item in children_128.visible_regions
    }
    check(
        "Split child with locked descendant renders as locked",
        records_128[split_128.region_id].propagated_status.value
        == "LOCKED_DESCENDANT"
        and canvas_module._region_style(records_128[split_128.region_id])[1]
        == "L",
    )
    check(
        "Occupied direct child renders as occupied",
        records_128[occupied_128.region_id].propagated_status.value
        == "OCCUPIED"
        and canvas_module._region_style(records_128[occupied_128.region_id])[1]
        == "O",
    )
    check(
        "256 breadcrumb is artist-facing",
        [item.label for item in children_128.breadcrumbs]
        == ["Atlas 512", "256 Region"],
    )

    child_cell = next(
        cell
        for cell in children_128.layout.visible_cell_rects
        if cell.region_id == split_128.region_id
    )
    controller.select_from_layout(
        children_128.layout,
        *child_cell.screen_rect.center,
    )
    entered_128 = controller.enter_selected()
    children_64 = controller.snapshot(1200, 800)
    check("Enter opens the selected split 128 region", entered_128.success)
    check(
        "Entered 128 view shows only four direct 64 children",
        len(children_64.visible_regions) == 4
        and all(item.size == 64 for item in children_64.visible_regions),
    )
    locked_record = next(
        item
        for item in children_64.visible_regions
        if item.region_id == locked_64.region_id
    )
    check(
        "Locked leaf remains visually locked after nested Enter",
        locked_record.propagated_status.value == "LOCKED"
        and canvas_module._region_style(locked_record)[1] == "L",
    )
    check(
        "Nested breadcrumb shows Atlas > 256 > 128",
        [item.size for item in children_64.breadcrumbs] == [512, 256, 128],
    )

    first_back = controller.back()
    back_to_128 = controller.snapshot(1200, 800)
    check(
        "First Back returns exactly to the 128-child context",
        first_back.success
        and state.view_region_id == parent_256.region_id
        and back_to_128.selected_region.region_id == split_128.region_id,
    )
    second_back = controller.back()
    back_to_overview = controller.snapshot(1200, 800)
    check(
        "Second Back returns exactly to Atlas overview",
        second_back.success
        and not state.view_region_id
        and back_to_overview.selected_region.region_id == parent_256.region_id,
    )
    check(
        "Enter and Back did not mutate the fixture hierarchy",
        project.region_state_json == persistent_before,
    )

    class RedrawArea:
        def __init__(self):
            self.redraws = 0

        def tag_redraw(self) -> None:
            self.redraws += 1

    area = RedrawArea()
    running_canvas = SimpleNamespace(
        _running=True,
        _scene_pointer=canvas_module._pointer(scene),
        _snapshot=object(),
        _area=area,
    )
    canvas_key = ("acceptance", id(scene))
    canvas_module._ACTIVE_CANVASES[canvas_key] = running_canvas
    runtime_state = editor.get_editor_state(scene)
    revision_before = runtime_state.refresh_revision
    try:
        canvas_module.notify_canvas_data_changed(scene)
        check(
            "Backend state notification invalidates the canvas snapshot",
            running_canvas._snapshot is None,
        )
        check(
            "Backend state notification redraws the owning 3D View",
            area.redraws == 1
            and runtime_state.refresh_revision == revision_before + 1,
        )
    finally:
        canvas_module._ACTIVE_CANVASES.pop(canvas_key, None)


def main() -> None:
    print("[AUTOMATED BLENDER CHECKS]")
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
        canvas_module = importlib.import_module(
            f"{package_name}.operators.canvas"
        )
        manifest_path = Path(package.__file__).with_name("blender_manifest.toml")
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as error:
        check("Adaptive Atlas 0.2.5 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.2.5 modules load", True)
    check("Extension version is 0.2.5", manifest.get("version") == "0.2.5")
    unavailable = unavailable_operator_paths()
    check(
        "Canvas operators are registered in Blender RNA",
        not unavailable,
        "Unavailable operators: " + "; ".join(unavailable),
    )
    check(
        "Persistent region schema remains version 1",
        scene.adaptive_atlas.region_state_version == 1,
    )

    if scene.adaptive_atlas.region_state_json:
        before = project_snapshot(scene)
        try:
            allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
                scene.adaptive_atlas.region_state_json
            )
            invariant_errors = allocator.validate_invariants()
            controller = editor.AtlasCanvasController(
                scene,
                editor.EditorState(),
            )
            snapshot = controller.snapshot(1600, 900)
            current_query_ok = bool(snapshot.visible_regions)
        except Exception as error:
            current_query_ok = False
            invariant_errors = (str(error),)
            query_detail = str(error)
        else:
            query_detail = ""
        check(
            "Current saved hierarchy builds a canvas snapshot",
            current_query_ok,
            query_detail,
        )
        check(
            "Current saved hierarchy invariants are valid",
            not invariant_errors,
            invariant_errors[0] if invariant_errors else "",
        )
        check(
            "Current Scene project data is unchanged by canvas queries",
            project_snapshot(scene) == before,
        )
    else:
        check(
            "Current saved hierarchy builds a canvas snapshot",
            False,
            "Initialize an atlas before running acceptance.",
        )

    test_navigation_fixture(editor, allocator_module, canvas_module)

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL UI CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Use the N-panel inspector to prepare a split 256 region")
    print("[MANUAL] with one split 128 child, then return to Atlas overview.")
    print("[MANUAL] Open Atlas Editor in that same 3D View.")
    print("[MANUAL] Select the split 256 cell and click Enter.")
    print("[MANUAL] Confirm exactly four 128 children and breadcrumb Atlas > 256.")
    print("[MANUAL] Select the split 128 child and click Enter.")
    print("[MANUAL] Confirm exactly four 64 children and breadcrumb Atlas > 256 > 128.")
    print("[MANUAL] Click Back once; confirm the four 128 children return.")
    print("[MANUAL] Click Back again; confirm Atlas overview returns.")
    print("[MANUAL] Confirm selection, Enter, and Back never alter the hierarchy.")
    print("[MANUAL] With Atlas Editor open, use Lock Selected and Unlock Selected.")
    print("[MANUAL] Confirm the affected cell changes immediately without clicking it.")
    print("[MANUAL] Toggle the existing Locked checkbox on the same allocation.")
    print("[MANUAL] Confirm it matches the operators and also redraws immediately.")
    print("[MANUAL] Orbit/pan/zoom outside the editor and confirm pass-through.")


if __name__ == "__main__":
    main()
