"""Blender acceptance helper for Adaptive Atlas 0.2.6.

Run this file from Blender's Text Editor with Adaptive Atlas enabled. It does
not open or control the Atlas Editor. Automated Python checks print PASS/FAIL;
the final section lists the small live UI and save/reopen checks for the artist.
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
    objects = tuple(
        sorted(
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
        )
    )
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
    unavailable = []
    for bl_idname in (
        "adaptive_atlas.open_canvas",
        "adaptive_atlas.canvas_modal",
    ):
        namespace_name, operator_name = bl_idname.split(".", 1)
        expected = f"{namespace_name.upper()}_OT_{operator_name}"
        try:
            operator = getattr(getattr(bpy.ops, namespace_name), operator_name)
            actual = getattr(operator.get_rna_type(), "identifier", "")
        except (AttributeError, KeyError, RuntimeError, TypeError) as error:
            unavailable.append(f"{bl_idname} ({error})")
            continue
        if actual != expected:
            unavailable.append(
                f"{bl_idname} (resolved to {actual or 'unknown RNA'})"
            )
    return tuple(unavailable)


def select_region(controller, snapshot, region_id: str) -> bool:
    cell = next(
        (
            item
            for item in snapshot.layout.visible_cell_rects
            if item.region_id == region_id
        ),
        None,
    )
    return bool(
        cell is not None
        and controller.select_from_layout(
            snapshot.layout,
            *cell.screen_rect.center,
        ).success
    )


def test_split_merge_fixture(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    parent_256 = allocator.find_region_by_geometry(256, 256, 256)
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

    overview = controller.snapshot(1200, 800)
    buttons = {
        item.action: item.screen_rect for item in overview.layout.button_rects
    }
    check(
        "Canvas exposes canonical Close/Back/Enter/Split/Merge hitboxes",
        set(buttons) == {"CLOSE", "BACK", "ENTER", "SPLIT", "MERGE"},
    )
    check(
        "Every button center hits its own canonical record",
        all(
            overview.layout.button_at(*rect.center) == action
            and not overview.layout.region_at(*rect.center)
            for action, rect in buttons.items()
        ),
    )

    check(
        "Fixture selects the free 256 region",
        select_region(controller, overview, parent_256.region_id),
    )
    split_256 = controller.split_selected()
    after_split_256 = controller.snapshot(1200, 800)
    check("Canvas Split changes the selected 256 to SPLIT", split_256.success)
    check(
        "Split refreshes selected state and contextual action availability",
        after_split_256.selected_region.structural_state.value == "SPLIT"
        and not after_split_256.split_enabled
        and after_split_256.merge_enabled,
    )
    children_128 = controller.bridge.get_children(parent_256.region_id)
    check(
        "256 split creates exactly four canonical 128 children",
        {(item.x, item.y, item.size) for item in children_128}
        == {
            (256, 256, 128),
            (384, 256, 128),
            (256, 384, 128),
            (384, 384, 128),
        },
    )

    check("Enter opens the split 256", controller.enter_selected().success)
    view_128 = controller.snapshot(1200, 800)
    target_128 = next(
        item for item in view_128.visible_regions if (item.x, item.y) == (256, 256)
    )
    check(
        "Fixture selects one free 128 child",
        select_region(controller, view_128, target_128.region_id),
    )
    check("Canvas Split changes the selected 128", controller.split_selected().success)
    check("Enter opens the split 128", controller.enter_selected().success)
    view_64 = controller.snapshot(1200, 800)
    check(
        "Entered 128 shows exactly four direct 64 children",
        len(view_64.visible_regions) == 4
        and all(item.size == 64 for item in view_64.visible_regions),
    )
    check(
        "Merge targets the currently viewed split parent",
        view_64.merge_enabled
        and view_64.merge_target_region_id == target_128.region_id,
    )

    merge_128 = controller.merge_selected_or_current()
    after_merge_128 = controller.snapshot(1200, 800)
    merged_128 = controller.bridge.find_region(target_128.region_id)
    check("Canvas Merge collapses the viewed 128", merge_128.success)
    check(
        "Merging viewed 128 returns to valid 256 context",
        state.view_region_id == parent_256.region_id
        and after_merge_128.selected_region.region_id == target_128.region_id
        and merged_128.is_leaf
        and merged_128.structural_state.value == "FREE",
    )

    merge_256 = controller.merge_selected_or_current()
    after_merge_256 = controller.snapshot(1200, 800)
    merged_256 = controller.bridge.find_region(parent_256.region_id)
    check("Canvas Merge collapses the viewed 256", merge_256.success)
    check(
        "Merging viewed 256 returns to Atlas overview",
        not state.view_region_id
        and after_merge_256.selected_region.region_id == parent_256.region_id
        and merged_256.is_leaf
        and merged_256.structural_state.value == "FREE",
    )
    restored = allocator_module.HierarchicalAtlasAllocator.from_json(
        project.region_state_json
    )
    check(
        "Final split/merge hierarchy round-trips with valid invariants",
        not restored.validate_invariants(),
    )

    blocked = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
    blocked_parent = blocked.find_region_by_geometry(0, 0, 256)
    blocked.split_region(blocked_parent.region_id)
    blocked_child = blocked.find_region_by_geometry(0, 0, 128)
    blocked.reserve_region(blocked_child.region_id, "occupied-owner")
    blocked_project = SimpleNamespace(
        atlas_size=256,
        default_cell_size=256,
        minimum_region_size=32,
        region_state_json=blocked.to_json(),
        region_state_version=1,
    )
    blocked_scene = SimpleNamespace(objects=[], adaptive_atlas=blocked_project)
    blocked_controller = editor.AtlasCanvasController(
        blocked_scene,
        editor.EditorState(),
    )
    blocked_before = blocked_project.region_state_json
    blocked_result = blocked_controller.merge_selected_or_current()
    check(
        "Merge rejects an occupied descendant without mutation",
        not blocked_result.success
        and "occupied" in blocked_result.message.lower()
        and blocked_project.region_state_json == blocked_before,
    )

    for condition in ("locked", "conflicted"):
        rejected = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
        rejected_parent = rejected.find_region_by_geometry(0, 0, 256)
        rejected.split_region(rejected_parent.region_id)
        rejected_child = rejected.find_region_by_geometry(0, 0, 128)
        if condition == "locked":
            rejected.reserve_region(rejected_child.region_id, "locked-owner")
            rejected.set_region_locked(rejected_child.region_id, True)
        else:
            rejected_child.error_message = "Fixture conflict"
        rejected_project = SimpleNamespace(
            atlas_size=256,
            default_cell_size=256,
            minimum_region_size=32,
            region_state_json=rejected.to_json(),
            region_state_version=1,
        )
        rejected_controller = editor.AtlasCanvasController(
            SimpleNamespace(objects=[], adaptive_atlas=rejected_project),
            editor.EditorState(),
        )
        rejected_before = rejected_project.region_state_json
        rejected_snapshot = rejected_controller.snapshot(1200, 800)
        rejected_result = rejected_controller.merge_selected_or_current()
        check(
            f"Merge rejects a {condition} descendant without mutation",
            not rejected_snapshot.merge_enabled
            and not rejected_result.success
            and condition[:-2] in rejected_result.message.lower()
            and rejected_project.region_state_json == rejected_before,
        )


def test_stabilization_fixtures(
    allocator_module,
    constants_module,
    validation_module,
    operators_module,
    allocation_module,
) -> None:
    expected_floors = ((2048, 128), (4096, 256), (8192, 512))
    for atlas_size, expected in expected_floors:
        check(
            f"{atlas_size} atlas Default Cell minimum is {expected}",
            constants_module.minimum_default_cell_size(atlas_size) == expected,
        )

    valid_defaults = constants_module.available_default_cell_sizes(8192, 32)
    check(
        "Default Cell choices enforce the 16x16 frontier limit",
        valid_defaults
        and valid_defaults[0] == 512
        and all(size >= 512 for size in valid_defaults),
    )
    invalid_errors = validation_module.validate_project_settings(
        8192,
        256,
        32,
    )
    check(
        "Central project validation rejects an undersized Default Cell",
        any("at least 512" in error for error in invalid_errors),
    )
    try:
        allocator_module.HierarchicalAtlasAllocator(8192, 32, 256)
    except ValueError as error:
        allocator_rejected = "at least 512" in str(error)
    else:
        allocator_rejected = False
    check(
        "Allocator rejects an undersized Default Cell when UI is bypassed",
        allocator_rejected,
    )
    check(
        "Minimum Cell Size remains independently available below Default Cell",
        16 in constants_module.available_minimum_cell_sizes(512)
        and not validation_module.validate_project_settings(8192, 512, 16),
    )

    old_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    old_region = old_allocator.find_region_by_geometry(0, 0, 256)
    old_allocator.reserve_region(old_region.region_id, "stable-owner")
    old_allocator.set_region_locked(old_region.region_id, True)
    allocation = SimpleNamespace(
        enabled=True,
        allocation_id="stable-owner",
        owner_type="OBJECT",
        requested_resolution=256,
        allocation_mode="AUTOMATIC",
        locked=True,
        assigned_x=old_region.x,
        assigned_y=old_region.y,
        assigned_width=old_region.size,
        assigned_height=old_region.size,
        assigned_region_id=old_region.region_id,
        allocation_state="ALLOCATED",
        allocation_message="Locked",
    )
    obj = SimpleNamespace(
        name="Stabilization Fixture",
        type="MESH",
        adaptive_atlas=allocation,
    )
    project = SimpleNamespace(
        atlas_size=2048,
        default_cell_size=128,
        minimum_region_size=32,
        initialized=False,
        last_pack_success=True,
        last_pack_message="Old atlas",
        region_state_json=old_allocator.to_json(),
        region_state_version=1,
    )
    scene = SimpleNamespace(objects=[obj], adaptive_atlas=project)
    initialized, initialize_message = operators_module.initialize_atlas_project(
        scene
    )
    check(
        "Reinitialize replaces the old hierarchy",
        initialized
        and "initialized" in initialize_message.lower()
        and project.region_state_json != old_allocator.to_json(),
    )
    check(
        "Reinitialize clears lock, region, rectangle, and allocation state",
        not allocation.locked
        and not allocation.assigned_region_id
        and (
            allocation.assigned_x,
            allocation.assigned_y,
            allocation.assigned_width,
            allocation.assigned_height,
        )
        == (-1, -1, 0, 0)
        and allocation.allocation_state == "UNALLOCATED",
    )
    check(
        "Reinitialize preserves stable identity, participation, and request",
        allocation.allocation_id == "stable-owner"
        and allocation.enabled
        and allocation.requested_resolution == 256
        and allocation.allocation_mode == "AUTOMATIC",
    )
    fresh_allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
        project.region_state_json
    )
    check(
        "Fresh hierarchy contains no stale object ownership",
        fresh_allocator.find_node("stable-owner") is None
        and not fresh_allocator.validate_invariants(),
    )

    reports = []
    pack_result = allocation_module._run_transactional_pack(
        SimpleNamespace(report=lambda levels, message: reports.append((levels, message))),
        SimpleNamespace(scene=scene),
    )
    check(
        "Pack Allocations succeeds after reinitialize cleanup",
        pack_result == {"FINISHED"}
        and allocation.allocation_state == "ALLOCATED"
        and not allocation.locked
        and bool(allocation.assigned_region_id),
    )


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
        constants_module = importlib.import_module(
            f"{package_name}.core.constants"
        )
        validation_module = importlib.import_module(
            f"{package_name}.utils.validation"
        )
        operators_module = importlib.import_module(
            f"{package_name}.operators"
        )
        allocation_module = importlib.import_module(
            f"{package_name}.operators.allocation"
        )
        manifest_path = Path(package.__file__).with_name("blender_manifest.toml")
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as error:
        check("Adaptive Atlas 0.2.6 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.2.6 modules load", True)
    check("Extension version is 0.2.6", manifest.get("version") == "0.2.6")
    unavailable = unavailable_operator_paths()
    check(
        "Canvas operators are registered in Blender RNA",
        not unavailable,
        "; ".join(unavailable),
    )
    check(
        "Persistent region schema remains version 1",
        scene.adaptive_atlas.region_state_version == 1,
    )

    if scene.adaptive_atlas.region_state_json:
        before = project_snapshot(scene)
        try:
            saved = allocator_module.HierarchicalAtlasAllocator.from_json(
                scene.adaptive_atlas.region_state_json
            )
            snapshot = editor.AtlasCanvasController(
                scene,
                editor.EditorState(),
            ).snapshot(1600, 900)
            errors = saved.validate_invariants()
        except Exception as error:
            snapshot = None
            errors = (str(error),)
        check(
            "Current saved hierarchy builds a canvas snapshot",
            snapshot is not None and bool(snapshot.visible_regions),
        )
        check(
            "Current saved hierarchy invariants are valid",
            not errors,
            errors[0] if errors else "",
        )
        check(
            "Current Scene data is unchanged by canvas queries",
            project_snapshot(scene) == before,
        )
    else:
        check(
            "Current saved hierarchy builds a canvas snapshot",
            False,
            "Initialize an atlas before running acceptance.",
        )

    test_split_merge_fixture(editor, allocator_module)
    test_stabilization_fixtures(
        allocator_module,
        constants_module,
        validation_module,
        operators_module,
        allocation_module,
    )

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL UI CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Use Atlas 512 / Default 256 / Minimum 32 and initialize.")
    print("[MANUAL] Open Atlas Editor in the invoking 3D View.")
    print("[MANUAL] Select a FREE 256 and click Split; confirm four 128 children.")
    print("[MANUAL] Enter it, select a FREE 128, and click Split.")
    print("[MANUAL] Enter the 128; confirm exactly four 64 children.")
    print("[MANUAL] Click Merge; confirm return to the four-128 context.")
    print("[MANUAL] Click Merge again; confirm return to Atlas overview.")
    print("[MANUAL] Confirm occupied/locked/conflicted descendants reject Merge.")
    print("[MANUAL] Pack and lock an object, change Atlas Size, then Initialize.")
    print("[MANUAL] Confirm its lock/old assignment clear and Pack succeeds again.")
    print("[MANUAL] Confirm Default Cell menus start at 128/256/512 for")
    print("[MANUAL] Atlas sizes 2048/4096/8192 while Minimum Cell stays unchanged.")
    print("[MANUAL] Save, close, reopen; confirm exact hierarchy persists.")
    print("[MANUAL] Orbit/pan/zoom outside the editor; confirm pass-through.")


if __name__ == "__main__":
    main()
