"""Self-contained Blender acceptance helper for Adaptive Atlas 0.3.0.

Run from Blender's Text Editor with Adaptive Atlas enabled. This script does
not open, click, resize, move, or otherwise control Blender UI. It exercises
only Python-verifiable contracts against isolated in-memory fixtures and
prints the remaining live UI checks separately.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
import tomllib

import bpy


PASSED = 0
FAILED = 0


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))


def allocation_data(requested, *, mode="AUTO"):
    return SimpleNamespace(
        enabled=True,
        allocation_id="",
        owner_type="OBJECT",
        requested_resolution=requested,
        allocation_mode=mode,
        locked=False,
        assigned_x=-1,
        assigned_y=-1,
        assigned_width=0,
        assigned_height=0,
        assigned_region_id="",
        allocation_state="UNALLOCATED",
        allocation_message="",
    )


def mesh(name, requested, *, mode="AUTO"):
    return SimpleNamespace(
        name=name,
        type="MESH",
        adaptive_atlas=allocation_data(requested, mode=mode),
    )


def project(allocator):
    return SimpleNamespace(
        atlas_size=allocator.atlas_size,
        default_cell_size=allocator.default_cell_size,
        minimum_region_size=allocator.minimum_size,
        initialized=True,
        last_pack_success=False,
        last_pack_message="",
        region_state_json=allocator.to_json(),
        region_state_version=1,
        project_data_schema_version=3,
        project_data_schema_error="",
    )


def snapshot_live(scene):
    data = scene.adaptive_atlas
    return (
        data.atlas_size,
        data.default_cell_size,
        data.minimum_region_size,
        data.padding_pixels,
        data.region_state_json,
        tuple(
            sorted(
                (
                    obj.name,
                    obj.adaptive_atlas.enabled,
                    obj.adaptive_atlas.allocation_id,
                    obj.adaptive_atlas.requested_resolution,
                    obj.adaptive_atlas.allocation_mode,
                    obj.adaptive_atlas.locked,
                    obj.adaptive_atlas.assigned_region_id,
                    obj.adaptive_atlas.assigned_x,
                    obj.adaptive_atlas.assigned_y,
                    obj.adaptive_atlas.assigned_width,
                    obj.adaptive_atlas.assigned_height,
                )
                for obj in scene.objects
                if obj.type == "MESH" and hasattr(obj, "adaptive_atlas")
            )
        ),
    )


def main():
    print("[AUTOMATED BLENDER CHECKS]")
    live_scene = bpy.context.scene
    if not hasattr(live_scene, "adaptive_atlas"):
        check("Adaptive Atlas is enabled", False)
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return
    before = snapshot_live(live_scene)
    try:
        package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".properties", 1)[0]
        package = importlib.import_module(package_name)
        allocator_module = importlib.import_module(f"{package_name}.core.allocator")
        editor = importlib.import_module(f"{package_name}.editor")
        allocation = importlib.import_module(f"{package_name}.operators.allocation")
        canvas = importlib.import_module(f"{package_name}.operators.canvas")
        operator_registry = importlib.import_module(f"{package_name}.operators")
        properties = importlib.import_module(f"{package_name}.properties")
        preferences = importlib.import_module(f"{package_name}.preferences")
        future_modules = tuple(
            importlib.import_module(f"{package_name}.core.{name}")
            for name in ("uv", "materials", "images", "baking")
        )
        manifest = tomllib.loads(
            Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
        )
    except Exception as error:
        check("Adaptive Atlas 0.3.0 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.3.0 modules load", True)
    check("Extension version is 0.3.0", manifest.get("version") == "0.3.0")
    check(
        "UV, material, image, and baking milestones remain absent",
        all(
            not any(name for name in vars(module) if not name.startswith("__"))
            for module in future_modules
        ),
    )
    check(
        "Project-data schema is separate and current",
        properties.PROJECT_DATA_SCHEMA_VERSION == 3
        and live_scene.adaptive_atlas.region_state_version == 1,
    )

    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    fixture = SimpleNamespace(
        objects=[mesh("A", 128), mesh("B", 128), mesh("Manual", 64, mode="MANUAL"), mesh("Locked", 64)],
        adaptive_atlas=project(allocator),
    )
    packed, message = allocation.run_scene_pack(fixture, include_manual=True)
    check("Isolated fixture packs transactionally", packed, message)
    allocation.set_objects_locked(fixture, (fixture.objects[3],), True)
    fixed_before = {
        obj.name: (obj.adaptive_atlas.assigned_region_id, obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y)
        for obj in fixture.objects[1:]
    }
    packed, message = allocation.run_scene_pack(
        fixture,
        scope_objects=(fixture.objects[0], fixture.objects[2], fixture.objects[3]),
        include_manual=False,
    )
    fixed_after = {
        obj.name: (obj.adaptive_atlas.assigned_region_id, obj.adaptive_atlas.assigned_x, obj.adaptive_atlas.assigned_y)
        for obj in fixture.objects[1:]
    }
    check("Pack preserves unselected, MANUAL, and locked obstacles", packed and fixed_before == fixed_after, message)
    packed, message = allocation.run_scene_pack(
        fixture,
        scope_objects=fixture.objects,
        include_manual=True,
    )
    check(
        "Include Manual permits scope without changing MANUAL policy or locks",
        packed
        and fixture.objects[2].adaptive_atlas.allocation_mode == "MANUAL"
        and fixed_before["Locked"] == (
            fixture.objects[3].adaptive_atlas.assigned_region_id,
            fixture.objects[3].adaptive_atlas.assigned_x,
            fixture.objects[3].adaptive_atlas.assigned_y,
        ),
        message,
    )
    locked_only_before = (
        fixture.adaptive_atlas.region_state_json,
        tuple(vars(fixture.objects[3].adaptive_atlas).items()),
    )
    locked_only = allocation.run_scene_pack_result(
        fixture,
        scope_objects=(fixture.objects[3],),
        include_manual=True,
    )
    check(
        "Locked-only Pack is a structured clean no-op",
        locked_only.no_op
        and not locked_only.mutated
        and locked_only.message == allocation.NO_MOVABLE_PACK_MESSAGE
        and locked_only_before == (
            fixture.adaptive_atlas.region_state_json,
            tuple(vars(fixture.objects[3].adaptive_atlas).items()),
        ),
        locked_only.message,
    )

    mode_before = fixture.adaptive_atlas.region_state_json
    changed, message = allocation.set_objects_allocation_mode(
        fixture, fixture.objects[:2], "MANUAL"
    )
    check("Allocation Mode edit changes policy only", changed and mode_before == fixture.adaptive_atlas.region_state_json, message)

    filtered_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    filtered_valid = mesh("Valid", 128)
    filtered_off = mesh("Disabled", 128)
    filtered_off.adaptive_atlas.enabled = False
    filtered_camera = SimpleNamespace(name="Camera", type="CAMERA")
    filtered = SimpleNamespace(
        objects=[filtered_valid, filtered_off, filtered_camera],
        adaptive_atlas=project(filtered_allocator),
    )
    packed, message = allocation.run_scene_pack(
        filtered,
        scope_objects=filtered.objects,
    )
    check(
        "Pack filters disabled and unsupported selected objects",
        packed
        and filtered_valid.adaptive_atlas.allocation_state == "ALLOCATED"
        and filtered_off.adaptive_atlas.allocation_state == "UNALLOCATED",
        message,
    )
    empty = SimpleNamespace(
        objects=[filtered_off, filtered_camera],
        adaptive_atlas=project(filtered_allocator),
    )
    empty_before = tuple(vars(empty.adaptive_atlas).items())
    packed, message = allocation.run_scene_pack(empty)
    check(
        "Pack All with no eligible meshes is a clean non-mutating no-op",
        not packed
        and message == "No eligible Atlas objects to pack."
        and empty_before == tuple(vars(empty.adaptive_atlas).items()),
        message,
    )

    impossible_allocator = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
    impossible = SimpleNamespace(
        objects=[mesh("One", 128), mesh("Two", 128)],
        adaptive_atlas=project(impossible_allocator),
    )
    allocation.run_scene_pack(impossible)
    impossible_before = (
        impossible.adaptive_atlas.region_state_json,
        tuple((obj.adaptive_atlas.requested_resolution, obj.adaptive_atlas.assigned_region_id) for obj in impossible.objects),
    )
    changed, _message = allocation.set_objects_resolution(impossible, impossible.objects, 256)
    impossible_after = (
        impossible.adaptive_atlas.region_state_json,
        tuple((obj.adaptive_atlas.requested_resolution, obj.adaptive_atlas.assigned_region_id) for obj in impossible.objects),
    )
    check("Impossible batch resolution change rolls back exactly", not changed and impossible_before == impossible_after)

    layout = editor.compute_editor_layout(
        1600,
        1000,
        512,
        editor.BlenderRegionBridge(fixture).get_atlas_overview_regions(),
        geometry=editor.EditorGeometry(250, 100, 420, 720),
    )
    actions = {item.action for item in layout.button_rects}
    expected_actions = {
        "CLOSE", "EXPAND", "BACK", "ENTER", "SPLIT", "MERGE", "ASSIGN",
        "LOCK", "UNLOCK", "FREE", "PACK", "PACK_ALL", "INCLUDE_MANUAL", "VALIDATE",
        "UNDO_ATLAS", "REDO_ATLAS", "MESSAGE_TOGGLE",
    }
    check("Checkpoint A editor controls use canonical layout records", actions == expected_actions)
    check(
        "Resized editor retains square canvas and exact hitboxes",
        layout.canvas_rect.width == layout.canvas_rect.height
        and all(layout.button_at(*item.screen_rect.center) == item.action for item in layout.button_rects)
        and all(layout.region_at(*item.screen_rect.center) == item.region_id for item in layout.visible_cell_rects),
    )
    resize_directions = {item.direction for item in layout.resize_handles}
    check(
        "All four editor edges and corners use canonical resize hitboxes",
        resize_directions == {
            "LEFT", "RIGHT", "TOP", "BOTTOM",
            "TOP_LEFT", "TOP_RIGHT", "BOTTOM_LEFT", "BOTTOM_RIGHT",
        }
        and all(layout.resize_at(*item.screen_rect.center) == item.direction for item in layout.resize_handles),
    )
    clamped = editor.clamp_editor_geometry(editor.EditorGeometry(5000, -50, 300, 500), 1200, 800)
    check("Off-screen geometry shifts before shrinking", clamped.width == 300 and clamped.height == 500 and clamped.y == 16)

    stats = editor.compute_atlas_statistics(
        allocator_module.HierarchicalAtlasAllocator.from_json(fixture.adaptive_atlas.region_state_json)
    )
    check(
        "Statistics distinguish raw free area and largest allocatable region",
        stats.raw_free_pixel_area >= 0 and stats.largest_available_region >= 0,
    )
    report = editor.validate_atlas_project(fixture)
    check("Allocation preflight accepts the valid fixture", report.valid, report.issues[0].message if report.issues else "")
    detail_lines = editor.validation_issue_detail_lines(
        (
            editor.ValidationIssue(
                "OBJECT_REGION_MISMATCH",
                "Object 'Crate' references a missing region.",
            ),
        ),
        width=32,
        max_lines=3,
    )
    check(
        "Warning details expose the canonical validation reason",
        "missing region" in " ".join(detail_lines),
    )

    manual_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    manual_owner = mesh("Manual Placement", 128, mode="AUTO")
    manual_fixture = SimpleNamespace(
        objects=[manual_owner],
        adaptive_atlas=project(manual_allocator),
    )
    manual_target = manual_allocator.find_region_by_geometry(0, 0, 256)
    editor.clear_atlas_history(manual_fixture)
    manual_before = editor.begin_atlas_transaction(manual_fixture)
    assigned, message = allocation.assign_object_to_region(
        manual_fixture,
        manual_owner,
        manual_target.region_id,
    )
    check(
        "Manual Assign changes Allocation Mode AUTO to MANUAL only on success",
        assigned
        and manual_owner.adaptive_atlas.allocation_mode == "MANUAL"
        and manual_owner.adaptive_atlas.requested_resolution == 128,
        message,
    )
    recorded = editor.commit_atlas_transaction(
        manual_fixture,
        "Assign",
        manual_before,
    )
    undo_success, undo_message = editor.undo_atlas(manual_fixture)
    undo_restored = (
        manual_owner.adaptive_atlas.allocation_mode == "AUTO"
        and manual_owner.adaptive_atlas.allocation_state == "UNALLOCATED"
    )
    redo_success, redo_message = editor.redo_atlas(manual_fixture)
    check(
        "Atlas-local Undo/Redo restores full manual placement transaction",
        recorded
        and undo_success
        and undo_restored
        and redo_success
        and manual_owner.adaptive_atlas.allocation_mode == "MANUAL"
        and manual_owner.adaptive_atlas.allocation_state == "ALLOCATED",
        f"{undo_message}; {redo_message}",
    )
    entry = editor.get_atlas_history(manual_fixture).undo_entries[-1]
    check(
        "Atlas-local history contains stable values and owner UUIDs only",
        isinstance(entry.label, str)
        and all(isinstance(item.owner_uuid, str) for item in entry.before.objects)
        and all(
            isinstance(value, (str, int, float, bool, type(None)))
            for snapshot in (entry.before, entry.after)
            for value in snapshot.project_values
        ),
    )
    selection_state = editor.EditorState()
    selection_controller = editor.AtlasCanvasController(
        manual_fixture,
        selection_state,
    )
    selected_snapshot = selection_controller.snapshot(
        1200,
        800,
        active_object=manual_owner,
        selected_objects=(manual_owner,),
    )
    editor_selection_id = selected_snapshot.selected_region.region_id
    deselected_snapshot = selection_controller.snapshot(
        1200,
        800,
        active_object=manual_owner,
        selected_objects=(),
    )
    check(
        "Deselection clears Blender-linked highlights but preserves Atlas selection",
        bool(selected_snapshot.object_highlights)
        and not deselected_snapshot.object_highlights
        and selection_state.active_owner_uuid == ""
        and deselected_snapshot.selected_region.region_id == editor_selection_id,
    )

    messages = editor.build_message_center(
        (
            editor.ValidationIssue("REGION_HIERARCHY", "Broken hierarchy"),
            editor.ValidationIssue("REQUESTED_RESOLUTION", "Resolution warning"),
            editor.ValidationIssue("REGION_HIERARCHY", "Broken hierarchy"),
        ),
        "Latest status",
        "INFO",
        expanded=True,
        index=99,
    )
    message_layout = editor.compute_editor_layout(
        1600,
        1000,
        512,
        editor.BlenderRegionBridge(fixture).get_atlas_overview_regions(),
        geometry=editor.EditorGeometry(250, 100, 420, 720),
        message_panel_expanded=True,
    )
    check(
        "Message Center is deduplicated, severity-aware, and bounded",
        len(messages.entries) == 3
        and messages.index == 2
        and tuple(item.severity.value for item in messages.entries)
        == ("ERROR", "WARNING", "INFO")
        and layout.message_panel_rect is None
        and message_layout.message_panel_rect is not None
        and message_layout.editor_rect == layout.editor_rect
        and message_layout.interaction_rect.contains(
            *message_layout.message_panel_rect.center
        ),
    )
    rejected_owner = mesh("Rejected Placement", 128, mode="AUTO")
    rejected_owner.adaptive_atlas.locked = True
    manual_fixture.objects.append(rejected_owner)
    rejected_allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
        manual_fixture.adaptive_atlas.region_state_json
    )
    rejected_target = next(
        node
        for node in rejected_allocator.get_current_leaf_regions()
        if node.is_leaf and node.state.value == "FREE"
    )
    rejected, message = allocation.assign_object_to_region(
        manual_fixture,
        rejected_owner,
        rejected_target.region_id,
    )
    check(
        "Rejected manual Assign preserves previous Allocation Mode",
        not rejected and rejected_owner.adaptive_atlas.allocation_mode == "AUTO",
        message,
    )

    free_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    free_fixture = SimpleNamespace(
        objects=[mesh("Free A", 128), mesh("Free B", 128)],
        adaptive_atlas=project(free_allocator),
    )
    allocation.run_scene_pack(free_fixture)
    freed, message = allocation.set_objects_free(free_fixture, free_fixture.objects)
    check(
        "Atlas Editor/N-panel backend Free handles one atomic selected batch",
        freed and all(obj.adaptive_atlas.allocation_state == "UNALLOCATED" for obj in free_fixture.objects),
        message,
    )

    deleted_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    deleted_owner = mesh("Deleted Owner", 128)
    kept_owner = mesh("Kept Owner", 128)
    deleted_fixture = SimpleNamespace(
        objects=[deleted_owner, kept_owner],
        adaptive_atlas=project(deleted_allocator),
    )
    allocation.run_scene_pack(deleted_fixture)
    deleted_id = deleted_owner.adaptive_atlas.allocation_id
    kept_id = kept_owner.adaptive_atlas.allocation_id
    deleted_fixture.objects.remove(deleted_owner)
    reconciled, message = allocation.reconcile_scene_allocations(deleted_fixture)
    reconciled_allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
        deleted_fixture.adaptive_atlas.region_state_json
    )
    check(
        "Deleted allocation owners reconcile without disturbing live owners",
        reconciled
        and reconciled_allocator.find_node(deleted_id) is None
        and reconciled_allocator.find_node(kept_id) is not None,
        message,
    )

    legacy = SimpleNamespace(
        objects=fixture.objects,
        adaptive_atlas=SimpleNamespace(**vars(fixture.adaptive_atlas)),
    )
    legacy.adaptive_atlas.project_data_schema_version = 1
    for obj in legacy.objects:
        obj.adaptive_atlas.allocation_mode = "MANUAL"
    legacy_before = legacy.adaptive_atlas.region_state_json
    migrated, message = properties.migrate_project_schema(legacy)
    check(
        "Schema 1 migration preserves geometry and prior movable behavior",
        migrated
        and legacy.adaptive_atlas.region_state_json == legacy_before
        and all(obj.adaptive_atlas.allocation_mode == "AUTO" for obj in legacy.objects),
        message,
    )
    legacy_auto_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    legacy_auto = SimpleNamespace(
        objects=[mesh("Legacy Allocated AUTO", 128), mesh("Legacy Empty AUTO", 128)],
        adaptive_atlas=project(legacy_auto_allocator),
    )
    allocation.run_scene_pack(
        legacy_auto,
        scope_objects=(legacy_auto.objects[0],),
    )
    legacy_auto.adaptive_atlas.project_data_schema_version = 2
    legacy_auto.objects[0].adaptive_atlas.requested_resolution = 0
    legacy_auto.objects[1].adaptive_atlas.requested_resolution = 0
    legacy_auto_before = (
        legacy_auto.adaptive_atlas.region_state_json,
        legacy_auto.objects[0].adaptive_atlas.assigned_region_id,
    )
    migrated, message = properties.migrate_project_schema(legacy_auto)
    check(
        "Legacy Resolution AUTO migrates to explicit numeric sizes without movement",
        migrated
        and legacy_auto.adaptive_atlas.project_data_schema_version == 3
        and legacy_auto.objects[0].adaptive_atlas.requested_resolution
        == legacy_auto.objects[0].adaptive_atlas.assigned_width
        and legacy_auto.objects[1].adaptive_atlas.requested_resolution > 0
        and legacy_auto_before == (
            legacy_auto.adaptive_atlas.region_state_json,
            legacy_auto.objects[0].adaptive_atlas.assigned_region_id,
        ),
        message,
    )
    check(
        "Batch confirmation routing detects only structural consequences",
        allocation.batch_resolution_confirmation_counts(fixture.objects[:2], 256)[2] > 0
        and allocation.batch_resolution_confirmation_counts(fixture.objects[:2], 128)[2] == 0,
    )

    class DeadModal:
        def __getattribute__(self, name):
            if name in {"_running", "as_pointer"}:
                raise ReferenceError("StructRNA has been removed")
            return object.__getattribute__(self, name)

    check(
        "Removed modal StructRNA is classified as closed safely",
        not canvas._canvas_operator_is_live(DeadModal()),
    )
    history_session = canvas._CanvasHistorySession(
        key=(1, 2, 3),
        screen_pointer=4,
        scene_name="Scene",
    )
    check(
        "Undo/Redo restore identity retains no Blender RNA references",
        all(
            isinstance(value, (int, str, tuple))
            for value in (
                history_session.key,
                history_session.screen_pointer,
                history_session.scene_name,
            )
        ),
    )
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    check(
        "Undo/Redo synchronization handlers are registered",
        handlers is None
        or (
            canvas._history_pre in handlers.undo_pre
            and canvas._history_post in handlers.undo_post
        and (
            not hasattr(handlers, "redo_pre")
            or canvas._history_pre in handlers.redo_pre
        )
        and (
            not hasattr(handlers, "redo_post")
            or canvas._history_post in handlers.redo_post
            )
        ),
    )
    check(
        "Include Manual uses the exact artist-facing label and depressed state",
        canvas._include_manual_button_state(False) == ("Include Manual", False)
        and canvas._include_manual_button_state(True) == ("Include Manual", True),
    )

    mutation_classes = (
        canvas.ADAPTIVEATLAS_OT_canvas_action,
        allocation.ADAPTIVEATLAS_OT_pack_allocations,
        allocation.ADAPTIVEATLAS_OT_pack_all,
        allocation.ADAPTIVEATLAS_OT_set_allocation_mode,
        allocation.ADAPTIVEATLAS_OT_set_participation,
        allocation.ADAPTIVEATLAS_OT_set_batch_resolution,
        allocation.ADAPTIVEATLAS_OT_lock_selected,
        allocation.ADAPTIVEATLAS_OT_unlock_selected,
        allocation.ADAPTIVEATLAS_OT_free_selected,
    )
    check(
        "Atlas mutations use local history instead of Blender Undo flags",
        all("UNDO" not in cls.bl_options for cls in mutation_classes)
        and "UNDO" not in canvas.ADAPTIVEATLAS_OT_atlas_history.bl_options,
    )
    check(
        "UI preference operations do not create project Undo",
        "UNDO" not in preferences.ADAPTIVEATLAS_OT_reset_editor_colors.bl_options
        and "UNDO" not in preferences.ADAPTIVEATLAS_OT_reset_editor_color.bl_options,
    )
    check("Atlas Editor ships a complete default visual theme", len(preferences.DEFAULT_EDITOR_COLORS) >= 13)
    isolated_preferences = SimpleNamespace(**preferences.DEFAULT_EDITOR_COLORS)
    isolated_preferences.free_color = (1.0, 0.0, 0.0, 1.0)
    isolated_preferences.locked_color = (0.0, 1.0, 0.0, 1.0)
    reset_one = preferences.reset_editor_color(isolated_preferences, "free_color")
    check(
        "Individual color reset changes only the requested theme field",
        reset_one
        and isolated_preferences.free_color
        == preferences.DEFAULT_EDITOR_COLORS["free_color"]
        and isolated_preferences.locked_color == (0.0, 1.0, 0.0, 1.0),
    )
    check(
        "Region Inspector operators are retired from registration",
        not operator_registry.registered_legacy_inspector_operators()
        and not any(
            getattr(cls, "bl_idname", "").startswith(
                "adaptive_atlas.inspector_"
            )
            for cls in operator_registry._CLASSES
        ),
        ", ".join(operator_registry.registered_legacy_inspector_operators()),
    )
    check("Acceptance helper did not mutate the live Blender project", snapshot_live(live_scene) == before)

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL UI CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Resize from every edge/corner and drag the editor; close/reopen and verify geometry returns.")
    print("[MANUAL] Toggle Expanded/Compact; Compact must restore its preferred geometry.")
    print("[MANUAL] Change .blend files and restart Blender with saved preferences; geometry/theme remain.")
    print("[MANUAL] Customize colors/opacities; verify each per-color Reset changes only that color, then verify Reset All.")
    print("[MANUAL] Confirm the N-panel has project/batch object settings and no Region Inspector controls.")
    print("[MANUAL] Verify active/secondary highlights clear correctly and breadcrumbs show Cell identity.")
    print("[MANUAL] Pack a locked-only scope: clean status, no traceback/Undo entry, editor stays open; then verify mixed locked + AUTO packing.")
    print("[MANUAL] Verify Mixed batch UI and explicit Use/Resolution/Mode/Lock/Unlock/Free edits.")
    print("[MANUAL] Confirm paired controls and Include Manual visibly illuminate their uniform ON state.")
    print("[MANUAL] Reject locked double-click placement, then close/reopen immediately with no stale active button.")
    print("[MANUAL] Delete allocated unlocked and locked objects while the editor is open; space/stats refresh immediately.")
    print("[MANUAL] Verify both confirmation dialogs, Don't ask again, persistence, and re-enable.")
    print("[MANUAL] Use editor Undo/Redo and Alt+U/Alt+Shift+U through Atlas mutations; verify one step per successful transaction.")
    print("[MANUAL] Use Ctrl+Z/Ctrl+Shift+Z for unrelated Blender edits; editor must remain visible and never crash/traceback.")
    print("[MANUAL] Assign/move an AUTO object manually; verify MANUAL afterward, Atlas Undo restores AUTO+placement, and Atlas Redo reapplies both.")
    print("[MANUAL] Create many mixed validation messages; toggle the attached side panel and verify bounded Prev/Next pages while primary controls stay fixed.")
    print("[MANUAL] Confirm rejected actions and navigation/preferences do not add mutation steps.")
    print("[MANUAL] Run Validate Atlas on valid and deliberately invalid allocation metadata.")
    print("[MANUAL] Repeat open/close, workspace switches, resize, save/reopen, and viewport PASS_THROUGH checks.")


if __name__ == "__main__":
    main()
