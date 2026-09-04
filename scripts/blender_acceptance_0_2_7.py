"""Blender acceptance helper for Adaptive Atlas 0.2.7.

Run from Blender's Text Editor with Adaptive Atlas enabled and an initialized,
packed test atlas. Automated checks print PASS/FAIL and never open or drive the
Atlas Editor. Live mouse, drawing, Outliner, and save/reopen checks remain in
the separate manual section printed at the end.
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


def fixture_scene(allocator):
    return SimpleNamespace(
        objects=[],
        adaptive_atlas=SimpleNamespace(
            atlas_size=allocator.atlas_size,
            default_cell_size=allocator.default_cell_size,
            minimum_region_size=allocator.minimum_size,
            region_state_json=allocator.to_json(),
            region_state_version=1,
        ),
    )


class SelectableMesh:
    def __init__(self, name, allocation):
        self.name = name
        self.type = "MESH"
        self.adaptive_atlas = allocation
        self.selected = False

    def select_get(self, *, view_layer=None):
        del view_layer
        return self.selected

    def select_set(self, state, *, view_layer=None):
        del view_layer
        self.selected = bool(state)


class LayerObjects(list):
    active = None


def allocated_mesh(name, owner_uuid, region):
    return SelectableMesh(
        name,
        SimpleNamespace(
            enabled=True,
            allocation_id=owner_uuid,
            owner_type="OBJECT",
            requested_resolution=region.size,
            allocation_mode="AUTOMATIC",
            locked=False,
            assigned_x=region.x,
            assigned_y=region.y,
            assigned_width=region.size,
            assigned_height=region.size,
            assigned_region_id=region.region_id,
            allocation_state="ALLOCATED",
            allocation_message="Packed",
        ),
    )


def cell_centers(snapshot) -> dict[str, tuple[float, float]]:
    return {
        cell.region_id: cell.screen_rect.center
        for cell in snapshot.layout.visible_cell_rects
    }


def test_addressing(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(2048, 32, 256)
    controller = editor.AtlasCanvasController(
        fixture_scene(allocator),
        editor.EditorState(),
    )
    overview = controller.snapshot(1600, 900)
    by_geometry = {
        (region.x, region.y, region.size): region
        for region in overview.visible_regions
    }
    expected = {
        (0, 1792, 256): (1, 1, 1),
        (1792, 1792, 256): (8, 1, 8),
        (0, 1536, 256): (9, 2, 1),
        (1792, 0, 256): (64, 8, 8),
    }
    check(
        "8x8 frontier uses top-left, row-major Cell/R/C addressing",
        all(
            (
                by_geometry[geometry].cell_number,
                by_geometry[geometry].row,
                by_geometry[geometry].column,
            )
            == address
            for geometry, address in expected.items()
        ),
    )
    check(
        "Resolution-tier detail text matches the same Cell/R/C geometry",
        editor.region_info_lines(by_geometry[(0, 1792, 256)])[:3]
        == (
            "Resolution tier: 256",
            "Cell 1 · R1 C1",
            "Pixel: x=0, y=1792 · Size: 256",
        ),
    )

    nested_allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    parent = nested_allocator.find_region_by_geometry(256, 256, 256)
    nested_allocator.split_region(parent.region_id)
    nested = editor.AtlasCanvasController(
        fixture_scene(nested_allocator),
        editor.EditorState(view_region_id=parent.region_id),
    ).snapshot(1200, 800)
    children = {(region.x, region.y): region for region in nested.visible_regions}
    check(
        "Nested children derive absolute addresses at their own 128 tier",
        (
            children[(256, 384)].cell_number,
            children[(256, 384)].row,
            children[(256, 384)].column,
        )
        == (3, 1, 3)
        and (
            children[(384, 256)].cell_number,
            children[(384, 256)].row,
            children[(384, 256)].column,
        )
        == (8, 2, 4),
    )


def test_visual_status(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
    parent = allocator.find_region_by_geometry(0, 0, 256)
    allocator.split_region(parent.region_id)
    child = allocator.find_region_by_geometry(0, 0, 128)
    scene = fixture_scene(allocator)
    bridge = editor.BlenderRegionBridge(scene)
    check(
        "Empty split presents as S",
        editor.region_display_label(bridge.find_region(parent.region_id)) == "S",
    )

    allocator.reserve_region(child.region_id, "status-owner")
    scene.adaptive_atlas.region_state_json = allocator.to_json()
    check(
        "Occupied descendant presents parent S-O and direct leaf O",
        editor.region_display_label(bridge.find_region(parent.region_id)) == "S-O"
        and editor.region_display_label(bridge.find_region(child.region_id)) == "O",
    )

    allocator.set_region_locked(child.region_id, True)
    scene.adaptive_atlas.region_state_json = allocator.to_json()
    check(
        "Locked descendant presents parent S-L and direct leaf L",
        editor.region_display_label(bridge.find_region(parent.region_id)) == "S-L"
        and editor.region_display_label(bridge.find_region(child.region_id)) == "L",
    )

    allocator.set_region_locked(child.region_id, False)
    scene.adaptive_atlas.region_state_json = allocator.to_json()
    check(
        "Unlock refreshes derived parent presentation back to S-O",
        editor.region_display_label(bridge.find_region(parent.region_id)) == "S-O",
    )


def test_selection_contract(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    first, second = allocator.get_current_leaf_regions()[:2]
    allocator.reserve_region(first.region_id, "owner-a")
    allocator.reserve_region(second.region_id, "owner-b")
    scene = fixture_scene(allocator)
    owner_a = allocated_mesh("Object A", "owner-a", first)
    owner_b = allocated_mesh("Object B", "owner-b", second)
    unrelated = SelectableMesh(
        "Unrelated",
        SimpleNamespace(enabled=False, allocation_id=""),
    )
    unrelated.selected = True
    scene.objects.extend((owner_a, owner_b, unrelated))
    objects = LayerObjects((owner_a, owner_b, unrelated))
    objects.active = unrelated
    view_layer = SimpleNamespace(objects=objects)
    state = editor.EditorState()
    controller = editor.AtlasCanvasController(scene, state)
    snapshot = controller.snapshot(1200, 800)
    centers = cell_centers(snapshot)

    controller.select_from_layout(
        snapshot.layout,
        *centers[first.region_id],
        view_layer=view_layer,
    )
    check(
        "Normal occupied click replaces Blender object selection",
        owner_a.selected
        and not owner_b.selected
        and not unrelated.selected
        and objects.active is owner_a,
    )

    controller.snapshot(
        1200,
        800,
        active_object=owner_a,
        selected_objects=(owner_a,),
    )
    controller.select_from_layout(
        snapshot.layout,
        *centers[second.region_id],
        view_layer=view_layer,
    )
    replaced = controller.snapshot(
        1200,
        800,
        active_object=owner_b,
        selected_objects=(owner_b,),
    )
    highlights = {item.region_id: item for item in replaced.object_highlights}
    check(
        "Normal replacement leaves the previous occupied cell at 0%",
        first.region_id not in highlights
        and highlights.get(second.region_id) is not None
        and highlights[second.region_id].kind is editor.ObjectHighlightKind.ACTIVE
        and highlights[second.region_id].strength == 1.0
        and not state.contextual_owner_uuid,
    )

    controller.select_from_layout(
        snapshot.layout,
        *centers[first.region_id],
        view_layer=view_layer,
    )

    controller.select_from_layout(
        snapshot.layout,
        *centers[second.region_id],
        view_layer=view_layer,
        extend=True,
    )
    check(
        "Shift-click adds an occupied owner and makes it active",
        owner_a.selected and owner_b.selected and objects.active is owner_b,
    )
    controller.select_from_layout(
        snapshot.layout,
        *centers[second.region_id],
        view_layer=view_layer,
        extend=True,
    )
    check(
        "Shift-click toggles a selected owner off with a practical active fallback",
        owner_a.selected and not owner_b.selected and objects.active is owner_a,
    )


def test_highlight_contract(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(512, 32, 256)
    parent = allocator.find_region_by_geometry(0, 0, 256)
    allocator.split_region(parent.region_id)
    child_a, child_b = allocator.get_children(parent.region_id)[:2]
    other = allocator.find_region_by_geometry(256, 0, 256)
    allocator.reserve_region(child_a.region_id, "owner-a")
    allocator.reserve_region(child_b.region_id, "owner-b")
    allocator.reserve_region(other.region_id, "owner-c")
    scene = fixture_scene(allocator)
    owner_a = allocated_mesh("Object A", "owner-a", child_a)
    owner_b = allocated_mesh("Object B", "owner-b", child_b)
    owner_c = allocated_mesh("Object C", "owner-c", other)
    scene.objects.extend((owner_a, owner_b, owner_c))
    state = editor.EditorState()
    controller = editor.AtlasCanvasController(scene, state)

    state.contextual_owner_uuid = "owner-a"
    snapshot = controller.snapshot(
        1200,
        800,
        active_object=owner_a,
        selected_objects=(owner_a, owner_b, owner_c),
    )
    highlights = {item.region_id: item for item in snapshot.object_highlights}
    active = highlights.get(parent.region_id)
    selected = highlights.get(other.region_id)
    check(
        "Hierarchy propagation uses one strongest active highlight per visible cell",
        len(highlights) == 2
        and active is not None
        and active.kind is editor.ObjectHighlightKind.ACTIVE
        and active.strength == 1.0
        and active.is_ancestor,
    )
    check(
        "Selected non-active objects use the 60% highlight state",
        selected is not None
        and selected.kind is editor.ObjectHighlightKind.SELECTED
        and selected.strength == 0.60,
    )

    selected_only = controller.snapshot(
        1200,
        800,
        active_object=None,
        selected_objects=(owner_a, owner_b),
    )
    check(
        "Multiple selected descendants do not stack highlight opacity",
        len(selected_only.object_highlights) == 1
        and selected_only.object_highlights[0].kind
        is editor.ObjectHighlightKind.SELECTED
        and selected_only.object_highlights[0].strength == 0.60,
    )

    snapshot = controller.snapshot(
        1200,
        800,
        active_object=owner_c,
        selected_objects=(owner_c,),
    )
    highlights = {item.region_id: item for item in snapshot.object_highlights}
    contextual = highlights.get(parent.region_id)
    check(
        "Intentional context uses the 25% highlight state",
        contextual is not None
        and contextual.kind is editor.ObjectHighlightKind.CONTEXTUAL
        and contextual.strength == 0.25,
    )

    owner_a.adaptive_atlas.enabled = False
    snapshot = controller.snapshot(
        1200,
        800,
        active_object=owner_c,
        selected_objects=(owner_c,),
    )
    check(
        "Disabled or stale context leaves no phantom highlight",
        parent.region_id
        not in {item.region_id for item in snapshot.object_highlights}
        and not state.contextual_owner_uuid,
    )

    owner_a.adaptive_atlas.enabled = True
    state.contextual_owner_uuid = "owner-b"
    scene.objects.remove(owner_b)
    deleted_snapshot = controller.snapshot(
        1200,
        800,
        active_object=owner_c,
        selected_objects=(owner_c,),
    )
    deleted_clean = (
        parent.region_id
        not in {item.region_id for item in deleted_snapshot.object_highlights}
        and not state.contextual_owner_uuid
    )
    state.contextual_owner_uuid = "owner-a"
    freed = controller.bridge.free_region(child_a.region_id)
    freed_snapshot = controller.snapshot(
        1200,
        800,
        active_object=owner_c,
        selected_objects=(owner_c,),
    )
    check(
        "Deleted and freed owners leave no phantom highlight",
        deleted_clean
        and freed.success
        and parent.region_id
        not in {item.region_id for item in freed_snapshot.object_highlights}
        and not state.contextual_owner_uuid,
    )

    destination = allocator.find_region_by_geometry(256, 256, 256)
    before_region_id = other.region_id
    moved = controller.bridge.move_object(owner_c, destination.region_id)
    snapshot = controller.snapshot(
        1200,
        800,
        active_object=owner_c,
        selected_objects=(owner_c,),
    )
    check(
        "Highlight follows the authoritative allocation after movement",
        moved.success
        and snapshot.active_object_region_id == destination.region_id
        and before_region_id
        not in {item.region_id for item in snapshot.object_highlights},
    )


def test_free_merge_contract(editor, allocator_module) -> None:
    allocator = allocator_module.HierarchicalAtlasAllocator(256, 32, 256)
    parent = allocator.find_region_by_geometry(0, 0, 256)
    allocator.split_region(parent.region_id)
    scene = fixture_scene(allocator)
    state = editor.EditorState(view_region_id=parent.region_id)
    controller = editor.AtlasCanvasController(scene, state)
    snapshot = controller.snapshot(1200, 800)
    centers = cell_centers(snapshot)
    children = snapshot.visible_regions
    selected_object = SelectableMesh(
        "Selected Object",
        SimpleNamespace(enabled=False, allocation_id=""),
    )
    selected_object.selected = True
    objects = LayerObjects((selected_object,))
    objects.active = selected_object
    view_layer = SimpleNamespace(objects=objects)
    before = scene.adaptive_atlas.region_state_json

    toggle_clean = True
    for _cycle in range(3):
        controller.select_from_layout(
            snapshot.layout,
            *centers[children[0].region_id],
            view_layer=view_layer,
            extend=True,
        )
        selected = controller.snapshot(1200, 800)
        selected_visuals = editor.resolve_region_selection_presentations(
            selected
        )
        controller.select_from_layout(
            snapshot.layout,
            *centers[children[0].region_id],
            view_layer=view_layer,
            extend=True,
        )
        deselected = controller.snapshot(1200, 800)
        toggle_clean = toggle_clean and (
            len(selected_visuals) == 1
            and selected_visuals[0].editor_kind
            is editor.EditorSelectionKind.FREE_GROUP
            and not editor.resolve_region_selection_presentations(deselected)
        )
    check(
        "Repeated FREE Shift-toggle resolves one highlight then none",
        toggle_clean,
    )

    controller.select_from_layout(
        snapshot.layout,
        *centers[children[0].region_id],
        view_layer=view_layer,
    )
    for child in children[1:]:
        controller.select_from_layout(
            snapshot.layout,
            *centers[child.region_id],
            view_layer=view_layer,
            extend=True,
        )
    ready = controller.snapshot(1200, 800)
    check(
        "Free-region multiselection is separate from Blender object selection",
        selected_object.selected
        and objects.active is selected_object
        and len(ready.selected_free_region_ids) == 4,
    )
    check(
        "Exactly four canonical FREE siblings enable their existing parent merge",
        ready.merge_enabled
        and ready.merge_target_region_id == parent.region_id
        and scene.adaptive_atlas.region_state_json == before,
    )
    result = controller.merge_selected_or_current()
    check(
        "Canonical four-sibling merge succeeds and preserves invariants",
        result.success
        and not state.selected_free_region_ids
        and not allocator_module.HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        ).validate_invariants(),
    )

    invalid_allocator = allocator_module.HierarchicalAtlasAllocator(
        1024,
        32,
        256,
    )
    invalid_scene = fixture_scene(invalid_allocator)
    visible = editor.AtlasCanvasController(
        invalid_scene,
        editor.EditorState(),
    ).snapshot(1200, 800).visible_regions
    by_geometry = {(item.x, item.y): item for item in visible}
    arbitrary = tuple(
        by_geometry[position].region_id
        for position in ((256, 0), (512, 0), (256, 256), (512, 256))
    )
    unchanged = invalid_scene.adaptive_atlas.region_state_json
    invalid_state = editor.EditorState(
        canvas_selected_region_id=arbitrary[-1],
        selected_free_region_ids=arbitrary,
    )
    invalid_controller = editor.AtlasCanvasController(
        invalid_scene,
        invalid_state,
    )
    invalid_snapshot = invalid_controller.snapshot(1200, 800)
    invalid_result = invalid_controller.merge_selected_or_current()
    check(
        "Arbitrary neighboring FREE cells are rejected without mutation",
        not invalid_snapshot.merge_enabled
        and not invalid_result.success
        and invalid_scene.adaptive_atlas.region_state_json == unchanged,
    )

    navigation_allocator = allocator_module.HierarchicalAtlasAllocator(
        512,
        32,
        256,
    )
    navigation_parent = navigation_allocator.find_region_by_geometry(0, 0, 256)
    navigation_allocator.split_region(navigation_parent.region_id)
    navigation_state = editor.EditorState(
        canvas_selected_region_id=navigation_parent.region_id,
    )
    navigation_controller = editor.AtlasCanvasController(
        fixture_scene(navigation_allocator),
        navigation_state,
    )
    selected_object.selected = True
    entered = navigation_controller.enter_selected()
    backed = navigation_controller.back()
    check(
        "Enter and Back preserve Blender object selection",
        entered.success and backed.success and selected_object.selected,
    )


def test_current_scene(editor, allocator_module, scene) -> None:
    before = project_snapshot(scene)
    try:
        allocator = allocator_module.HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        bridge = editor.BlenderRegionBridge(scene)
        view_layer = bpy.context.view_layer
        selected_objects = tuple(
            obj
            for obj in view_layer.objects
            if obj.select_get(view_layer=view_layer)
        )
        overview = editor.AtlasCanvasController(
            scene,
            editor.EditorState(),
        ).snapshot(
            1600,
            900,
            active_object=view_layer.objects.active,
            selected_objects=selected_objects,
        )
        errors = allocator.validate_invariants()
    except Exception as error:
        check("Current hierarchy supports 0.2.7 queries", False, str(error))
        return

    check("Current hierarchy supports 0.2.7 queries", bool(overview.visible_regions))
    check(
        "Current hierarchy invariants remain valid",
        not errors,
        errors[0] if errors else "",
    )
    addresses_valid = all(
        region.cell_number >= 1
        and region.row >= 1
        and region.column >= 1
        and region.cell_number
        == ((region.row - 1) * (scene.adaptive_atlas.atlas_size // region.size))
        + region.column
        for region in overview.visible_regions
    )
    check("All current visible regions expose valid derived addresses", addresses_valid)

    allocated = [
        obj
        for obj in scene.objects
        if obj.type == "MESH"
        and obj.adaptive_atlas.enabled
        and obj.adaptive_atlas.allocation_state == "ALLOCATED"
        and obj.adaptive_atlas.assigned_region_id
    ]
    if allocated:
        owner = allocated[0]
        exact = bridge.resolve_object_to_region(owner)
        visible, is_ancestor = bridge.visible_region_for_object(
            owner,
            (region.region_id for region in overview.visible_regions),
        )
        check("Participating object resolves by stable UUID", exact is not None)
        check(
            "Object maps to its exact overview cell or visible ancestor",
            visible is not None
            and (
                visible.region_id == exact.region_id
                or is_ancestor
            ),
        )
    else:
        check(
            "Participating object resolves by stable UUID",
            False,
            "Pack at least one participating mesh before running this helper.",
        )
        check(
            "Object maps to its exact overview cell or visible ancestor",
            False,
            "No allocated participating mesh is available.",
        )

    check(
        "0.2.7 queries do not mutate project or allocation data",
        project_snapshot(scene) == before,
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
        allocator_module = importlib.import_module(f"{package_name}.core.allocator")
        manifest_path = Path(package.__file__).with_name("blender_manifest.toml")
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as error:
        check("Adaptive Atlas 0.2.7 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.2.7 modules load", True)
    check("Extension version is 0.2.7", manifest.get("version") == "0.2.7")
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
        test_current_scene(editor, allocator_module, scene)
    else:
        check(
            "Current hierarchy supports 0.2.7 queries",
            False,
            "Initialize and pack the atlas before running this helper.",
        )
    test_addressing(editor, allocator_module)
    test_visual_status(editor, allocator_module)
    test_selection_contract(editor, allocator_module)
    test_highlight_contract(editor, allocator_module)
    test_free_merge_contract(editor, allocator_module)

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL UI CHECKS - automated checks above do not prove these]")
    print("[MANUAL] In a packed test atlas, normal-click occupied A then B;")
    print("[MANUAL] confirm B is 100% active and A has no residual highlight.")
    print("[MANUAL] Shift-click one FREE cell twice through several cycles;")
    print("[MANUAL] confirm one orange border when on and no border when off.")
    print("[MANUAL] Confirm occupied Shift-add/toggle and ancestor highlights")
    print("[MANUAL] remain single, strongest-state-wins indications.")
    print("[MANUAL] Confirm four FREE siblings still preview and Merge Selected.")
    print("[MANUAL] Spot-check Outliner refresh, Resolution tier/Cell/R/C,")
    print("[MANUAL] Enter/Back preservation, and viewport pass-through.")


if __name__ == "__main__":
    main()
