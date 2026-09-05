"""Blender acceptance helper for Adaptive Atlas 0.2.8.

Run from Blender's Text Editor with Adaptive Atlas enabled. These automated
checks do not open, click, or otherwise drive the Atlas Editor. Live drawing,
mouse input, workspace switching, and viewport pass-through remain in the
short manual checklist printed at the end.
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


def allocation_data(*, allocation_id: str = "", requested: int = 128):
    return SimpleNamespace(
        enabled=True,
        allocation_id=allocation_id,
        owner_type="OBJECT",
        requested_resolution=requested,
        allocation_mode="AUTOMATIC",
        locked=False,
        assigned_x=-1,
        assigned_y=-1,
        assigned_width=0,
        assigned_height=0,
        assigned_region_id="",
        allocation_state="UNALLOCATED",
        allocation_message="",
    )


class Mesh:
    def __init__(self, name: str, data=None):
        self.name = name
        self.type = "MESH"
        self.adaptive_atlas = data or allocation_data()


def fixture_scene(allocator, objects=()):
    return SimpleNamespace(
        objects=list(objects),
        adaptive_atlas=SimpleNamespace(
            atlas_size=allocator.atlas_size,
            default_cell_size=allocator.default_cell_size,
            minimum_region_size=allocator.minimum_size,
            initialized=True,
            last_pack_success=False,
            last_pack_message="",
            region_state_json=allocator.to_json(),
            region_state_version=1,
        ),
    )


def select_region(controller, snapshot, region_id: str) -> None:
    cell = next(
        item
        for item in snapshot.layout.visible_cell_rects
        if item.region_id == region_id
    )
    result = controller.select_from_layout(
        snapshot.layout,
        *cell.screen_rect.center,
    )
    if not result.success:
        raise AssertionError(result.message)


def project_snapshot(scene) -> tuple:
    project = scene.adaptive_atlas
    return (
        project.atlas_size,
        project.default_cell_size,
        project.minimum_region_size,
        project.padding_pixels,
        project.region_state_version,
        project.region_state_json,
        tuple(
            sorted(
                (
                    obj.name,
                    obj.adaptive_atlas.allocation_id,
                    obj.adaptive_atlas.requested_resolution,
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


def test_layout_actions(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    active = Mesh("Active")
    scene = fixture_scene(allocator, (active,))
    snapshot = editor.AtlasCanvasController(
        scene,
        editor.EditorState(),
    ).snapshot(1200, 800, active_object=active)
    expected = {
        "CLOSE",
        "BACK",
        "ENTER",
        "SPLIT",
        "MERGE",
        "ASSIGN",
        "LOCK",
        "UNLOCK",
        "FREE",
        "PACK",
        "REPACK",
    }
    buttons = {
        item.action: item.screen_rect for item in snapshot.layout.button_rects
    }
    check("All 0.2.8 editor controls have canonical layout records", set(buttons) == expected)
    check(
        "Every editor control center hits only its canonical button",
        all(
            snapshot.layout.button_at(*rect.center) == action
            and not snapshot.layout.region_at(*rect.center)
            for action, rect in buttons.items()
        ),
    )


def test_manual_actions(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    active = Mesh("Object A", allocation_data(requested=256))
    scene = fixture_scene(allocator, (active,))
    state = editor.EditorState()
    controller = editor.AtlasCanvasController(scene, state)

    overview = controller.snapshot(1200, 800, active_object=active)
    target_256 = overview.visible_regions[0]
    select_region(controller, overview, target_256.region_id)
    assigned = controller.assign_selected(active)
    check(
        "Manual 256 request assigns directly to a FREE 256 leaf",
        assigned.success
        and active.adaptive_atlas.assigned_region_id == target_256.region_id
        and active.adaptive_atlas.requested_resolution == 256
        and active.adaptive_atlas.allocation_mode == "MANUAL",
        assigned.message,
    )

    locked = controller.perform_selected_allocation_action("LOCK")
    before_locked_move = (
        scene.adaptive_atlas.region_state_json,
        tuple(active.adaptive_atlas.__dict__.values()),
    )
    overview = controller.snapshot(1200, 800, active_object=active)
    other_target = next(
        region
        for region in overview.visible_regions
        if (region.x, region.y, region.size) == (256, 0, 256)
    )
    select_region(controller, overview, other_target.region_id)
    rejected = controller.assign_selected(active)
    check(
        "Locked move rejects without any hierarchy or metadata mutation",
        locked.success
        and not rejected.success
        and before_locked_move
        == (
            scene.adaptive_atlas.region_state_json,
            tuple(active.adaptive_atlas.__dict__.values()),
        ),
        rejected.message,
    )

    overview = controller.snapshot(1200, 800, active_object=active)
    select_region(controller, overview, active.adaptive_atlas.assigned_region_id)
    unlocked = controller.perform_selected_allocation_action("UNLOCK")
    overview = controller.snapshot(1200, 800, active_object=active)
    select_region(controller, overview, other_target.region_id)
    second_move = controller.assign_selected(active)
    check(
        "Explicit Unlock permits the same move",
        unlocked.success
        and second_move.success
        and active.adaptive_atlas.assigned_region_id == other_target.region_id,
        second_move.message,
    )

    current = controller.snapshot(1200, 800, active_object=active)
    freed = controller.perform_selected_allocation_action("FREE")
    check(
        "Free clears assignment while preserving requested resolution",
        current.free_enabled
        and freed.success
        and active.adaptive_atlas.allocation_state == "UNALLOCATED"
        and not active.adaptive_atlas.assigned_region_id
        and active.adaptive_atlas.requested_resolution == 256,
        freed.message,
    )

    smaller_allocator = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
    smaller_allocator.split_region(smaller_allocator.root.region_id)
    smaller_owner = Mesh("Manual Smaller", allocation_data(requested=256))
    smaller_scene = fixture_scene(smaller_allocator, (smaller_owner,))
    smaller_controller = editor.AtlasCanvasController(
        smaller_scene,
        editor.EditorState(view_region_id=smaller_allocator.root.region_id),
    )
    smaller_view = smaller_controller.snapshot(1200, 800, smaller_owner)
    clicked_128 = smaller_view.visible_regions[0]
    select_region(smaller_controller, smaller_view, clicked_128.region_id)
    collapsed = smaller_controller.assign_selected(smaller_owner)
    check(
        "Manual 256 request collapses a safely FREE containing subtree",
        collapsed.success
        and smaller_owner.adaptive_atlas.requested_resolution == 256
        and smaller_owner.adaptive_atlas.assigned_region_id
        == smaller_allocator.root.region_id,
        collapsed.message,
    )

    larger_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    larger_allocator.merge_region(larger_allocator.root.region_id)
    larger_owner = Mesh("Manual Larger", allocation_data(requested=256))
    larger_scene = fixture_scene(larger_allocator, (larger_owner,))
    larger_controller = editor.AtlasCanvasController(
        larger_scene,
        editor.EditorState(),
    )
    larger_view = larger_controller.snapshot(1200, 800, larger_owner)
    cell = larger_view.layout.visible_cell_rects[0]
    click = (
        cell.screen_rect.x + cell.screen_rect.width * 0.2,
        cell.screen_rect.y + cell.screen_rect.height * 0.2,
    )
    larger_controller.select_from_layout(larger_view.layout, *click)
    subdivided = larger_controller.assign_selected(larger_owner)
    check(
        "Manual 256 request subdivides a FREE 512 at the clicked location",
        subdivided.success
        and larger_owner.adaptive_atlas.requested_resolution == 256
        and (
            larger_owner.adaptive_atlas.assigned_x,
            larger_owner.adaptive_atlas.assigned_y,
            larger_owner.adaptive_atlas.assigned_width,
        )
        == (0, 0, 256),
        subdivided.message,
    )

    blocked_allocator = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
    blocked_allocator.split_region(blocked_allocator.root.region_id)
    clicked, sibling = blocked_allocator.root.children[:2]
    blocked_allocator.reserve_region(sibling.region_id, "blocker")
    blocked_owner = Mesh("Blocked", allocation_data(requested=256))
    blocker = Mesh("Blocker", allocation_data(allocation_id="blocker", requested=128))
    blocker.adaptive_atlas.allocation_state = "ALLOCATED"
    blocker.adaptive_atlas.assigned_region_id = sibling.region_id
    blocker.adaptive_atlas.assigned_x = sibling.x
    blocker.adaptive_atlas.assigned_y = sibling.y
    blocker.adaptive_atlas.assigned_width = sibling.size
    blocker.adaptive_atlas.assigned_height = sibling.size
    blocked_scene = fixture_scene(blocked_allocator, (blocked_owner, blocker))
    before = (
        blocked_scene.adaptive_atlas.region_state_json,
        tuple(blocked_owner.adaptive_atlas.__dict__.values()),
    )
    blocked = editor.BlenderRegionBridge(blocked_scene).assign_object(
        blocked_owner,
        clicked.region_id,
    )
    check(
        "Unsafe canonical collapse rejects with no partial mutation",
        not blocked.success
        and before
        == (
            blocked_scene.adaptive_atlas.region_state_json,
            tuple(blocked_owner.adaptive_atlas.__dict__.values()),
        ),
        blocked.message,
    )

    auto_allocator = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
    auto_allocator.split_region(auto_allocator.root.region_id)
    auto_target = auto_allocator.root.children[0]
    auto_owner = Mesh("Auto", allocation_data(requested=0))
    auto_scene = fixture_scene(auto_allocator, (auto_owner,))
    auto_result = editor.BlenderRegionBridge(auto_scene).assign_object(
        auto_owner,
        auto_target.region_id,
    )
    check(
        "AUTO adopts clicked effective size without becoming manual",
        auto_result.success
        and auto_owner.adaptive_atlas.requested_resolution == 0
        and auto_owner.adaptive_atlas.allocation_mode == "AUTOMATIC"
        and auto_owner.adaptive_atlas.assigned_width == 128,
        auto_result.message,
    )


def test_double_click_actions(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    split = allocator.find_region_by_geometry(0, 0, 256)
    allocator.split_region(split.region_id)
    owner = Mesh("Double Click", allocation_data(requested=128))
    scene = fixture_scene(allocator, (owner,))
    controller = editor.AtlasCanvasController(scene, editor.EditorState())
    overview = controller.snapshot(1200, 800, owner)
    split_cell = next(
        item for item in overview.layout.visible_cell_rects
        if item.region_id == split.region_id
    )
    entered = controller.activate_from_layout(
        overview.layout,
        *split_cell.screen_rect.center,
        active_object=owner,
    )
    nested = controller.snapshot(1200, 800, owner)
    free_cell = nested.layout.visible_cell_rects[0]
    assigned = controller.activate_from_layout(
        nested.layout,
        *free_cell.screen_rect.center,
        active_object=owner,
    )
    check(
        "SPLIT and FREE double-click contracts enter and assign",
        entered.success
        and assigned.success
        and owner.adaptive_atlas.assigned_width == 128,
        assigned.message,
    )


def test_pack_backend(allocation_module, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    first = Mesh("Pack A", allocation_data(requested=256))
    second = Mesh("Pack B", allocation_data(requested=128))
    scene = fixture_scene(allocator, (first, second))
    packed, message = allocation_module.run_scene_pack(scene)
    check(
        "Editor Pack backend assigns enabled objects transactionally",
        packed
        and first.adaptive_atlas.allocation_state == "ALLOCATED"
        and second.adaptive_atlas.allocation_state == "ALLOCATED",
        message,
    )

    bridge = importlib.import_module(
        allocation_module.__package__.rsplit(".operators", 1)[0] + ".editor"
    ).BlenderRegionBridge(scene)
    locked = bridge.lock_region(first.adaptive_atlas.assigned_region_id)
    locked_rect = (
        first.adaptive_atlas.assigned_region_id,
        first.adaptive_atlas.assigned_x,
        first.adaptive_atlas.assigned_y,
        first.adaptive_atlas.assigned_width,
        first.adaptive_atlas.assigned_height,
    )
    repacked, message = allocation_module.run_scene_pack(scene)
    check(
        "Editor Repack backend preserves locked region identity and geometry",
        locked.success
        and repacked
        and first.adaptive_atlas.locked
        and locked_rect
        == (
            first.adaptive_atlas.assigned_region_id,
            first.adaptive_atlas.assigned_x,
            first.adaptive_atlas.assigned_y,
            first.adaptive_atlas.assigned_width,
            first.adaptive_atlas.assigned_height,
        ),
        message,
    )


def test_workspace_resources(canvas_module, editor) -> None:
    class PointerValue:
        def __init__(self, pointer, **values):
            self.pointer = pointer
            self.__dict__.update(values)

        def as_pointer(self):
            return self.pointer

    region = PointerValue(303, type="WINDOW")
    area = PointerValue(202, type="VIEW_3D", regions=[region])
    owner_screen = PointerValue(404, areas=[area])
    away_screen = PointerValue(405, areas=[])
    window = PointerValue(101, screen=away_screen)
    window_manager = SimpleNamespace(windows=[window])
    state = editor.EditorState(
        view_region_id="region:r.0",
        canvas_selected_region_id="region:r.0.1",
        selected_free_region_ids=("region:r.0.1", "region:r.0.2"),
    )
    before = (
        state.view_region_id,
        state.canvas_selected_region_id,
        state.selected_free_region_ids,
    )
    survives = canvas_module._owner_area_still_exists(
        window_manager,
        owner_screen,
        (101, 202, 303),
    )
    check(
        "Inactive workspace keeps the exact owning 3D View session attachable",
        survives
        and before
        == (
            state.view_region_id,
            state.canvas_selected_region_id,
            state.selected_free_region_ids,
        ),
    )
    resolved_area, resolved_region = canvas_module._resolve_owner_area_region(
        owner_screen,
        (101, 202, 303),
    )
    restore_fields = set(canvas_module._CanvasRestoreState.__slots__)
    check(
        "Workspace restore re-resolves Area/Region and retains no stale UI wrappers",
        resolved_area is area
        and resolved_region is region
        and "area" not in restore_fields
        and "region" not in restore_fields,
    )
    owner_screen.areas.clear()
    check(
        "Deleted or changed owning area is rejected instead of migrating",
        not canvas_module._owner_area_still_exists(
            window_manager,
            owner_screen,
            (101, 202, 303),
        ),
    )


def main() -> None:
    print("[AUTOMATED BLENDER CHECKS]")
    scene = bpy.context.scene
    if not hasattr(scene, "adaptive_atlas"):
        check("Adaptive Atlas is enabled for the current Scene", False)
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    try:
        package_name = type(scene.adaptive_atlas).__module__.rsplit(".properties", 1)[0]
        package = importlib.import_module(package_name)
        editor = importlib.import_module(f"{package_name}.editor")
        allocator_module = importlib.import_module(f"{package_name}.core.allocator")
        allocation_module = importlib.import_module(f"{package_name}.operators.allocation")
        canvas_module = importlib.import_module(f"{package_name}.operators.canvas")
        manifest = tomllib.loads(
            Path(package.__file__)
            .with_name("blender_manifest.toml")
            .read_text(encoding="utf-8")
        )
    except Exception as error:
        check("Adaptive Atlas 0.2.8 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.2.8 modules load", True)
    check("Extension version is 0.2.8", manifest.get("version") == "0.2.8")
    check("Persistent project schema remains version 1", scene.adaptive_atlas.region_state_version == 1)

    before = project_snapshot(scene)
    test_layout_actions(editor, allocator_module)
    test_manual_actions(editor, allocator_module)
    test_double_click_actions(editor, allocator_module)
    test_pack_backend(allocation_module, allocator_module)
    test_workspace_resources(canvas_module, editor)
    check("Acceptance helper does not mutate the live Blender project", project_snapshot(scene) == before)

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL UI CHECKS - automated checks above do not prove these]")
    print("[MANUAL] With Requested Resolution 256, place on FREE 256, 128, and 512;")
    print("[MANUAL] confirm canonical collapse/subdivision and request remains 256.")
    print("[MANUAL] Confirm an occupied/locked/conflicted required subtree rejects cleanly.")
    print("[MANUAL] Place AUTO on a FREE leaf; confirm effective size changes but mode stays AUTO.")
    print("[MANUAL] Lock A, confirm move and Free reject; Unlock, then confirm move succeeds.")
    print("[MANUAL] Double-click FREE to assign and SPLIT to enter; confirm occupied never steals.")
    print("[MANUAL] Use Pack and Repack; confirm locked regions remain exact and failures roll back.")
    print("[MANUAL] With the editor open, switch Layout -> Shading -> Layout;")
    print("[MANUAL] repeat the switch and exercise every editor action after each return;")
    print("[MANUAL] confirm state returns once, with no ghost/duplicate handlers or actions.")
    print("[MANUAL] Confirm orbit/pan/selection still pass through outside the editor.")


if __name__ == "__main__":
    main()
