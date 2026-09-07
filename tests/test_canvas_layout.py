"""Pure tests through milestone 0.2.7 for the interactive Atlas canvas."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest

from adaptive_atlas.core.allocation_models import NodeState, RegionStatus
from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator
from adaptive_atlas.editor import (
    AtlasCanvasController,
    EditorSelectionKind,
    EditorState,
    OBJECT_HIGHLIGHT_STRENGTH,
    ObjectHighlightKind,
    RegionObjectHighlight,
    compute_editor_layout,
    region_display_label,
    region_info_lines,
    resolve_region_selection_presentations,
)


def _scene(allocator: HierarchicalAtlasAllocator):
    return SimpleNamespace(
        objects=[],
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


class _SelectableMesh:
    def __init__(self, name, allocation):
        self.name = name
        self.type = "MESH"
        self.adaptive_atlas = allocation
        self.selected = False
        self.selected_in_view_layer = None

    def select_set(self, state, *, view_layer=None):
        self.selected = state
        self.selected_in_view_layer = view_layer

    def select_get(self, *, view_layer=None):
        self.selected_in_view_layer = view_layer
        return self.selected


class _LayerObjects(list):
    active = None


def _allocated_mesh(name, owner_uuid, region, *, locked=False):
    return _SelectableMesh(
        name,
        SimpleNamespace(
            enabled=True,
            allocation_id=owner_uuid,
            owner_type="OBJECT",
            requested_resolution=region.size,
            allocation_mode="AUTO",
            locked=locked,
            assigned_x=region.x,
            assigned_y=region.y,
            assigned_width=region.size,
            assigned_height=region.size,
            assigned_region_id=region.region_id,
            allocation_state="ALLOCATED",
            allocation_message="Packed",
        ),
    )


def _unallocated_mesh(name, *, requested=128, mode="AUTO"):
    return _SelectableMesh(
        name,
        SimpleNamespace(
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
        ),
    )


class CanvasLayoutTests(unittest.TestCase):
    def test_artist_cell_addresses_use_top_left_row_major_tiers(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        bridge = AtlasCanvasController(_scene(allocator), EditorState()).bridge
        by_geometry = {
            (region.x, region.y, region.size): region
            for region in bridge.get_atlas_overview_regions()
        }

        top_left = by_geometry[(0, 1792, 256)]
        top_right = by_geometry[(1792, 1792, 256)]
        second_row_left = by_geometry[(0, 1536, 256)]
        bottom_right = by_geometry[(1792, 0, 256)]
        self.assertEqual((1, 1, 1), (top_left.cell_number, top_left.row, top_left.column))
        self.assertEqual((8, 1, 8), (top_right.cell_number, top_right.row, top_right.column))
        self.assertEqual(
            (9, 2, 1),
            (second_row_left.cell_number, second_row_left.row, second_row_left.column),
        )
        self.assertEqual(
            (64, 8, 8),
            (bottom_right.cell_number, bottom_right.row, bottom_right.column),
        )
        self.assertEqual(
            (
                "Resolution tier: 256",
                "Cell 1 · R1 C1",
                "Pixel: x=0, y=1792 · Size: 256",
                "State: FREE · Status: F",
            ),
            region_info_lines(top_left),
        )

        nested_allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = nested_allocator.find_region_by_geometry(256, 256, 256)
        self.assertTrue(nested_allocator.split_region(parent.region_id).success)
        scene = _scene(nested_allocator)
        children = AtlasCanvasController(
            scene,
            EditorState(view_region_id=parent.region_id),
        ).snapshot(1200, 800).visible_regions
        child_by_geometry = {(item.x, item.y): item for item in children}
        self.assertEqual(
            (3, 1, 3),
            (
                child_by_geometry[(256, 384)].cell_number,
                child_by_geometry[(256, 384)].row,
                child_by_geometry[(256, 384)].column,
            ),
        )
        self.assertEqual(
            (8, 2, 4),
            (
                child_by_geometry[(384, 256)].cell_number,
                child_by_geometry[(384, 256)].row,
                child_by_geometry[(384, 256)].column,
            ),
        )

    def test_structural_first_visual_labels_distinguish_descendant_state(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        scene = _scene(allocator)
        bridge = AtlasCanvasController(scene, EditorState()).bridge
        self.assertEqual("S", region_display_label(bridge.find_region(parent.region_id)))

        child = allocator.find_region_by_geometry(0, 0, 128)
        self.assertTrue(allocator.reserve_region(child.region_id, "owner").success)
        scene.adaptive_atlas.region_state_json = allocator.to_json()
        self.assertEqual("S-O", region_display_label(bridge.find_region(parent.region_id)))
        self.assertEqual("O", region_display_label(bridge.find_region(child.region_id)))

        self.assertTrue(allocator.set_region_locked(child.region_id, True).success)
        scene.adaptive_atlas.region_state_json = allocator.to_json()
        self.assertEqual("S-L", region_display_label(bridge.find_region(parent.region_id)))
        self.assertEqual("L", region_display_label(bridge.find_region(child.region_id)))

        self.assertTrue(allocator.set_region_locked(child.region_id, False).success)
        scene.adaptive_atlas.region_state_json = allocator.to_json()
        self.assertEqual("S-O", region_display_label(bridge.find_region(parent.region_id)))

    def test_active_object_highlights_exact_region_or_visible_ancestor(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        child = allocator.find_region_by_geometry(256, 256, 128)
        self.assertTrue(
            allocator.reserve_region(
                child.region_id,
                "owner-a",
                owner_label="Object A",
            ).success
        )
        scene = _scene(allocator)
        owner = _allocated_mesh("Object A", "owner-a", child)
        scene.objects.append(owner)

        overview = AtlasCanvasController(scene, EditorState()).snapshot(
            1200,
            800,
            active_object=owner,
        )
        self.assertEqual(parent.region_id, overview.active_object_region_id)
        self.assertTrue(overview.active_object_region_is_ancestor)

        entered = AtlasCanvasController(
            scene,
            EditorState(view_region_id=parent.region_id),
        ).snapshot(1200, 800, active_object=owner)
        self.assertEqual(child.region_id, entered.active_object_region_id)
        self.assertFalse(entered.active_object_region_is_ancestor)

        owner.adaptive_atlas.enabled = False
        disabled = AtlasCanvasController(scene, EditorState()).snapshot(
            1200,
            800,
            active_object=owner,
        )
        self.assertEqual("", disabled.active_object_region_id)

    def test_object_highlights_use_strongest_state_once_per_visible_region(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        child_a, child_b = allocator.get_children(parent.region_id)[:2]
        other = allocator.find_region_by_geometry(256, 0, 256)
        self.assertTrue(allocator.reserve_region(child_a.region_id, "owner-a").success)
        self.assertTrue(allocator.reserve_region(child_b.region_id, "owner-b").success)
        self.assertTrue(allocator.reserve_region(other.region_id, "owner-c").success)
        scene = _scene(allocator)
        owner_a = _allocated_mesh("Object A", "owner-a", child_a)
        owner_b = _allocated_mesh("Object B", "owner-b", child_b)
        owner_c = _allocated_mesh("Object C", "owner-c", other)
        scene.objects.extend((owner_a, owner_b, owner_c))
        state = EditorState(
            canvas_selected_region_id=allocator.find_region_by_geometry(
                256,
                256,
                256,
            ).region_id,
        )
        controller = AtlasCanvasController(scene, state)

        first = controller.snapshot(
            1200,
            800,
            active_object=owner_a,
            selected_objects=(owner_a, owner_b, owner_c),
        )
        highlights = {item.region_id: item for item in first.object_highlights}
        self.assertEqual(2, len(highlights))
        self.assertIs(ObjectHighlightKind.ACTIVE, highlights[parent.region_id].kind)
        self.assertEqual(
            OBJECT_HIGHLIGHT_STRENGTH[ObjectHighlightKind.ACTIVE],
            highlights[parent.region_id].strength,
        )
        self.assertTrue(highlights[parent.region_id].is_ancestor)
        self.assertIs(ObjectHighlightKind.SELECTED, highlights[other.region_id].kind)
        self.assertEqual(
            OBJECT_HIGHLIGHT_STRENGTH[ObjectHighlightKind.SELECTED],
            highlights[other.region_id].strength,
        )
        self.assertNotEqual(
            first.selected_region.region_id,
            first.active_object_region_id,
        )
        duplicated = replace(
            first,
            object_highlights=(
                RegionObjectHighlight(
                    parent.region_id,
                    ObjectHighlightKind.CONTEXTUAL,
                    0.25,
                    True,
                ),
                RegionObjectHighlight(
                    parent.region_id,
                    ObjectHighlightKind.SELECTED,
                    0.60,
                    True,
                ),
                RegionObjectHighlight(
                    parent.region_id,
                    ObjectHighlightKind.ACTIVE,
                    1.0,
                    True,
                ),
            ),
        )
        resolved_parent = tuple(
            item
            for item in resolve_region_selection_presentations(duplicated)
            if item.region_id == parent.region_id
        )
        self.assertEqual(1, len(resolved_parent))
        self.assertIs(ObjectHighlightKind.ACTIVE, resolved_parent[0].object_kind)
        self.assertEqual(1.0, resolved_parent[0].object_strength)

        selected_only = controller.snapshot(
            1200,
            800,
            active_object=None,
            selected_objects=(owner_a, owner_b),
        )
        self.assertEqual(1, len(selected_only.object_highlights))
        self.assertIs(
            ObjectHighlightKind.SELECTED,
            selected_only.object_highlights[0].kind,
        )
        self.assertEqual(
            OBJECT_HIGHLIGHT_STRENGTH[ObjectHighlightKind.SELECTED],
            selected_only.object_highlights[0].strength,
        )

        state.contextual_owner_uuid = "owner-a"
        second = controller.snapshot(
            1200,
            800,
            active_object=owner_c,
            selected_objects=(owner_c,),
        )
        highlights = {item.region_id: item for item in second.object_highlights}
        self.assertIs(
            ObjectHighlightKind.CONTEXTUAL,
            highlights[parent.region_id].kind,
        )
        self.assertEqual(
            OBJECT_HIGHLIGHT_STRENGTH[ObjectHighlightKind.CONTEXTUAL],
            highlights[parent.region_id].strength,
        )
        self.assertIs(ObjectHighlightKind.ACTIVE, highlights[other.region_id].kind)

        owner_a.adaptive_atlas.enabled = False
        stale_removed = controller.snapshot(
            1200,
            800,
            active_object=owner_c,
            selected_objects=(owner_c,),
        )
        self.assertNotIn(
            parent.region_id,
            {item.region_id for item in stale_removed.object_highlights},
        )
        self.assertEqual("", state.contextual_owner_uuid)

        owner_a.adaptive_atlas.enabled = True
        state.contextual_owner_uuid = "owner-b"
        scene.objects.remove(owner_b)
        deleted_removed = controller.snapshot(
            1200,
            800,
            active_object=owner_c,
            selected_objects=(owner_c,),
        )
        self.assertNotIn(
            parent.region_id,
            {item.region_id for item in deleted_removed.object_highlights},
        )
        self.assertEqual("", state.contextual_owner_uuid)

        state.contextual_owner_uuid = "owner-a"
        self.assertTrue(controller.bridge.free_region(child_a.region_id).success)
        freed_removed = controller.snapshot(
            1200,
            800,
            active_object=owner_c,
            selected_objects=(owner_c,),
        )
        self.assertNotIn(
            parent.region_id,
            {item.region_id for item in freed_removed.object_highlights},
        )
        self.assertEqual("", state.contextual_owner_uuid)

    def test_highlights_follow_authoritative_region_after_move(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        source, destination = allocator.get_current_leaf_regions()[:2]
        self.assertTrue(allocator.reserve_region(source.region_id, "owner-a").success)
        scene = _scene(allocator)
        owner = _allocated_mesh("Object A", "owner-a", source)
        scene.objects.append(owner)
        controller = AtlasCanvasController(scene, EditorState())

        before = controller.snapshot(
            1200,
            800,
            active_object=owner,
            selected_objects=(owner,),
        )
        self.assertEqual(source.region_id, before.active_object_region_id)
        self.assertTrue(controller.bridge.move_object(owner, destination.region_id).success)
        after = controller.snapshot(
            1200,
            800,
            active_object=owner,
            selected_objects=(owner,),
        )
        self.assertEqual(destination.region_id, after.active_object_region_id)
        self.assertNotIn(
            source.region_id,
            {item.region_id for item in after.object_highlights},
        )

    def test_normal_clicking_occupied_region_replaces_object_selection(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        target = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(
            allocator.reserve_region(
                target.region_id,
                "stable-owner",
                owner_label="Renamed Owner",
            ).success
        )
        scene = _scene(allocator)
        owner = _allocated_mesh("Renamed Owner", "stable-owner", target)
        other = _SelectableMesh(
            "Already Selected",
            SimpleNamespace(enabled=False, allocation_id=""),
        )
        other.selected = True
        scene.objects.extend((owner, other))
        layer_objects = _LayerObjects((owner, other))
        view_layer = SimpleNamespace(objects=layer_objects)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        snapshot = controller.snapshot(1200, 800)
        target_cell = next(
            cell
            for cell in snapshot.layout.visible_cell_rects
            if cell.region_id == target.region_id
        )
        persistent_before = scene.adaptive_atlas.region_state_json

        result = controller.select_from_layout(
            snapshot.layout,
            *target_cell.screen_rect.center,
            view_layer=view_layer,
        )

        self.assertTrue(result.success)
        self.assertIs(owner, view_layer.objects.active)
        self.assertTrue(owner.selected)
        self.assertIs(view_layer, owner.selected_in_view_layer)
        self.assertFalse(other.selected)
        self.assertEqual(target.region_id, state.canvas_selected_region_id)
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

        other.selected = True
        result = controller.select_from_layout(
            snapshot.layout,
            *target_cell.screen_rect.center,
            view_layer=view_layer,
        )
        self.assertTrue(result.success)
        self.assertTrue(owner.selected)
        self.assertFalse(other.selected)
        self.assertIs(owner, view_layer.objects.active)

    def test_normal_occupied_replacement_leaves_no_previous_object_highlight(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        first, second = allocator.get_current_leaf_regions()[:2]
        self.assertTrue(allocator.reserve_region(first.region_id, "owner-a").success)
        self.assertTrue(allocator.reserve_region(second.region_id, "owner-b").success)
        scene = _scene(allocator)
        owner_a = _allocated_mesh("Object A", "owner-a", first)
        owner_b = _allocated_mesh("Object B", "owner-b", second)
        scene.objects.extend((owner_a, owner_b))
        objects = _LayerObjects((owner_a, owner_b))
        view_layer = SimpleNamespace(objects=objects)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        snapshot = controller.snapshot(1200, 800)
        cells = {
            cell.region_id: cell.screen_rect.center
            for cell in snapshot.layout.visible_cell_rects
        }

        controller.select_from_layout(
            snapshot.layout,
            *cells[first.region_id],
            view_layer=view_layer,
        )
        controller.snapshot(
            1200,
            800,
            active_object=owner_a,
            selected_objects=(owner_a,),
        )
        controller.select_from_layout(
            snapshot.layout,
            *cells[second.region_id],
            view_layer=view_layer,
        )
        replaced = controller.snapshot(
            1200,
            800,
            active_object=owner_b,
            selected_objects=(owner_b,),
        )
        highlights = {item.region_id: item for item in replaced.object_highlights}

        self.assertFalse(owner_a.selected)
        self.assertTrue(owner_b.selected)
        self.assertIs(owner_b, objects.active)
        self.assertNotIn(first.region_id, highlights)
        self.assertIs(ObjectHighlightKind.ACTIVE, highlights[second.region_id].kind)
        self.assertEqual(1.0, highlights[second.region_id].strength)
        self.assertEqual("", state.contextual_owner_uuid)

    def test_shift_free_toggle_resolves_one_overlay_then_none_repeatedly(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        initial = controller.snapshot(1200, 800)
        region = initial.visible_regions[0]
        cell = initial.layout.visible_cell_rects[0]

        for _cycle in range(5):
            controller.select_from_layout(
                initial.layout,
                *cell.screen_rect.center,
                extend=True,
            )
            selected = controller.snapshot(1200, 800)
            resolved = resolve_region_selection_presentations(selected)
            self.assertEqual((region.region_id,), selected.selected_free_region_ids)
            self.assertEqual(1, len(resolved))
            self.assertEqual(region.region_id, resolved[0].region_id)
            self.assertIs(EditorSelectionKind.FREE_GROUP, resolved[0].editor_kind)
            self.assertIsNone(resolved[0].object_kind)

            controller.select_from_layout(
                initial.layout,
                *cell.screen_rect.center,
                extend=True,
            )
            deselected = controller.snapshot(1200, 800)
            self.assertEqual((), deselected.selected_free_region_ids)
            self.assertIsNone(deselected.selected_region)
            self.assertEqual((), resolve_region_selection_presentations(deselected))

    def test_shift_click_adds_and_toggles_occupied_owners(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        first, second, free = allocator.get_current_leaf_regions()[:3]
        self.assertTrue(allocator.reserve_region(first.region_id, "owner-a").success)
        self.assertTrue(allocator.reserve_region(second.region_id, "owner-b").success)
        scene = _scene(allocator)
        owner_a = _allocated_mesh("Object A", "owner-a", first)
        owner_b = _allocated_mesh("Object B", "owner-b", second)
        scene.objects.extend((owner_a, owner_b))
        objects = _LayerObjects((owner_a, owner_b))
        view_layer = SimpleNamespace(objects=objects)
        controller = AtlasCanvasController(scene, EditorState())
        snapshot = controller.snapshot(1200, 800)
        cells = {
            cell.region_id: cell.screen_rect.center
            for cell in snapshot.layout.visible_cell_rects
        }

        controller.select_from_layout(
            snapshot.layout,
            *cells[free.region_id],
            view_layer=view_layer,
            extend=True,
        )
        self.assertEqual((free.region_id,), controller.state.selected_free_region_ids)
        self.assertFalse(owner_a.selected)
        self.assertFalse(owner_b.selected)

        controller.select_from_layout(
            snapshot.layout,
            *cells[first.region_id],
            view_layer=view_layer,
            extend=True,
        )
        self.assertEqual((), controller.state.selected_free_region_ids)
        controller.select_from_layout(
            snapshot.layout,
            *cells[second.region_id],
            view_layer=view_layer,
            extend=True,
        )
        self.assertTrue(owner_a.selected)
        self.assertTrue(owner_b.selected)
        self.assertIs(owner_b, view_layer.objects.active)

        controller.select_from_layout(
            snapshot.layout,
            *cells[second.region_id],
            view_layer=view_layer,
            extend=True,
        )
        self.assertTrue(owner_a.selected)
        self.assertFalse(owner_b.selected)
        self.assertIs(owner_a, view_layer.objects.active)
        toggled = controller.snapshot(
            1200,
            800,
            active_object=owner_a,
            selected_objects=(owner_a,),
        )
        object_highlights = {
            item.region_id: item for item in toggled.object_highlights
        }
        self.assertNotIn(second.region_id, object_highlights)
        self.assertIs(
            ObjectHighlightKind.ACTIVE,
            object_highlights[first.region_id].kind,
        )

        controller.select_from_layout(
            snapshot.layout,
            *cells[first.region_id],
            view_layer=view_layer,
            extend=True,
        )
        self.assertFalse(owner_a.selected)
        self.assertIsNone(view_layer.objects.active)

    def test_default_layout_is_compact_bottom_right_and_square(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        controller = AtlasCanvasController(_scene(allocator), EditorState())
        layout = controller.snapshot(1600, 900).layout

        self.assertAlmostEqual(0.18, layout.editor_rect.width / 1600.0)
        self.assertAlmostEqual(16.0, 1600.0 - layout.editor_rect.right)
        self.assertAlmostEqual(16.0, layout.editor_rect.y)
        self.assertEqual(layout.canvas_rect.width, layout.canvas_rect.height)
        self.assertLessEqual(layout.editor_rect.right, 1600.0)
        self.assertLessEqual(layout.editor_rect.top, 900.0)

    def test_pixel_origin_and_y_axis_map_bottom_left_to_screen(self):
        regions = (
            SimpleNamespace(region_id="bottom-left", x=0, y=0, size=256),
            SimpleNamespace(region_id="bottom-right", x=256, y=0, size=256),
            SimpleNamespace(region_id="top-left", x=0, y=256, size=256),
            SimpleNamespace(region_id="top-right", x=256, y=256, size=256),
        )
        layout = compute_editor_layout(1200, 800, 512, regions)
        cells = {cell.region_id: cell.screen_rect for cell in layout.visible_cell_rects}

        self.assertEqual(layout.canvas_rect.x, cells["bottom-left"].x)
        self.assertEqual(layout.canvas_rect.y, cells["bottom-left"].y)
        self.assertGreater(cells["top-left"].y, cells["bottom-left"].y)
        self.assertGreater(cells["bottom-right"].x, cells["bottom-left"].x)
        self.assertEqual(layout.canvas_rect.right, cells["top-right"].right)
        self.assertEqual(layout.canvas_rect.top, cells["top-right"].top)

    def test_every_cell_center_hits_the_same_canonical_record(self):
        allocator = HierarchicalAtlasAllocator(2048, 32, 256)
        controller = AtlasCanvasController(_scene(allocator), EditorState())
        snapshot = controller.snapshot(1920, 1080)

        self.assertEqual(64, len(snapshot.layout.visible_cell_rects))
        for cell in snapshot.layout.visible_cell_rects:
            self.assertEqual(
                cell.region_id,
                snapshot.layout.region_at(*cell.screen_rect.center),
            )
        buttons = {
            button.action: button for button in snapshot.layout.button_rects
        }
        self.assertEqual(
            {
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
                "PACK_ALL",
                "INCLUDE_MANUAL",
                "VALIDATE",
                "EXPAND",
                "UNDO_ATLAS",
                "REDO_ATLAS",
                "MESSAGE_TOGGLE",
            },
            set(buttons),
        )
        for action, button in buttons.items():
            self.assertEqual(
                action,
                snapshot.layout.button_at(*button.screen_rect.center),
            )
            self.assertEqual(
                "",
                snapshot.layout.region_at(*button.screen_rect.center),
            )

    def test_selection_changes_only_transient_state(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        snapshot = controller.snapshot(1200, 800)
        target = snapshot.layout.visible_cell_rects[-1]
        persistent_before = scene.adaptive_atlas.region_state_json

        result = controller.select_from_layout(
            snapshot.layout,
            *target.screen_rect.center,
        )

        self.assertTrue(result.success)
        self.assertEqual(target.region_id, state.canvas_selected_region_id)
        self.assertIn("Selected:", state.status_message)
        self.assertEqual(
            state.status_message,
            controller.snapshot(1200, 800).status_message,
        )
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

    def test_manual_assignment_move_lock_unlock_and_free_use_bridge_state(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        split_parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(split_parent.region_id).success)
        scene = _scene(allocator)
        owner = _unallocated_mesh("Object A", requested=256)
        scene.objects.append(owner)
        state = EditorState(view_region_id=split_parent.region_id)
        controller = AtlasCanvasController(scene, state)

        nested = controller.snapshot(1200, 800, active_object=owner)
        target_128 = nested.visible_regions[0]
        target_cell = next(
            cell
            for cell in nested.layout.visible_cell_rects
            if cell.region_id == target_128.region_id
        )
        controller.select_from_layout(nested.layout, *target_cell.screen_rect.center)
        self.assertTrue(controller.snapshot(1200, 800, owner).assign_enabled)
        assigned = controller.assign_selected(owner)
        self.assertTrue(assigned.success)
        self.assertEqual(split_parent.region_id, owner.adaptive_atlas.assigned_region_id)
        self.assertEqual(256, owner.adaptive_atlas.requested_resolution)
        self.assertEqual("MANUAL", owner.adaptive_atlas.allocation_mode)

        overview = controller.snapshot(1200, 800, active_object=owner)
        target_256 = next(
            region
            for region in overview.visible_regions
            if (region.x, region.y, region.size) == (256, 0, 256)
        )
        target_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == target_256.region_id
        )
        controller.select_from_layout(overview.layout, *target_cell.screen_rect.center)
        moved = controller.assign_selected(owner)
        self.assertTrue(moved.success)
        self.assertEqual(target_256.region_id, owner.adaptive_atlas.assigned_region_id)
        self.assertEqual(256, owner.adaptive_atlas.requested_resolution)
        self.assertEqual("MANUAL", owner.adaptive_atlas.allocation_mode)
        after_move = HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        self.assertIs(
            NodeState.FREE,
            after_move.find_region(split_parent.region_id).state,
        )
        self.assertEqual(1, len(after_move.find_owner_regions(owner.adaptive_atlas.allocation_id)))

        locked = controller.perform_selected_allocation_action("LOCK")
        self.assertTrue(locked.success)
        locked_state = scene.adaptive_atlas.region_state_json
        locked_metadata = tuple(owner.adaptive_atlas.__dict__.values())

        overview = controller.snapshot(1200, 800, active_object=owner)
        blocked_target = next(
            region
            for region in overview.visible_regions
            if (region.x, region.y, region.size) == (0, 256, 256)
        )
        blocked_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == blocked_target.region_id
        )
        controller.select_from_layout(
            overview.layout,
            *blocked_cell.screen_rect.center,
        )
        blocked = controller.assign_selected(owner)
        self.assertFalse(blocked.success)
        self.assertIn("locked", blocked.message.lower())
        self.assertEqual(locked_state, scene.adaptive_atlas.region_state_json)
        self.assertEqual(locked_metadata, tuple(owner.adaptive_atlas.__dict__.values()))

        overview = controller.snapshot(1200, 800, active_object=owner)
        owner_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == owner.adaptive_atlas.assigned_region_id
        )
        controller.select_from_layout(overview.layout, *owner_cell.screen_rect.center)
        self.assertTrue(
            controller.perform_selected_allocation_action("UNLOCK").success
        )
        overview = controller.snapshot(1200, 800, active_object=owner)
        blocked_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == blocked_target.region_id
        )
        controller.select_from_layout(
            overview.layout,
            *blocked_cell.screen_rect.center,
        )
        self.assertTrue(controller.assign_selected(owner).success)
        self.assertEqual(blocked_target.region_id, owner.adaptive_atlas.assigned_region_id)

        latest = controller.snapshot(1200, 800, active_object=owner)
        self.assertTrue(latest.lock_enabled)
        self.assertTrue(latest.free_enabled)
        self.assertFalse(latest.unlock_enabled)
        self.assertTrue(controller.perform_selected_allocation_action("FREE").success)
        self.assertEqual("UNALLOCATED", owner.adaptive_atlas.allocation_state)
        self.assertEqual("", owner.adaptive_atlas.assigned_region_id)
        self.assertEqual(256, owner.adaptive_atlas.requested_resolution)

    def test_manual_larger_leaf_uses_click_location_without_changing_request(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        self.assertTrue(allocator.merge_region("region:r").success)
        scene = _scene(allocator)
        owner = _unallocated_mesh("Object A", requested=256)
        scene.objects.append(owner)
        controller = AtlasCanvasController(scene, EditorState())
        snapshot = controller.snapshot(1200, 800, active_object=owner)
        cell = snapshot.layout.visible_cell_rects[0]
        click = (
            cell.screen_rect.x + cell.screen_rect.width * 0.2,
            cell.screen_rect.y + cell.screen_rect.height * 0.2,
        )

        self.assertTrue(
            controller.select_from_layout(snapshot.layout, *click).success
        )
        result = controller.assign_selected(owner)

        self.assertTrue(result.success)
        self.assertEqual(256, owner.adaptive_atlas.requested_resolution)
        self.assertEqual((0, 0, 256, 256), (
            owner.adaptive_atlas.assigned_x,
            owner.adaptive_atlas.assigned_y,
            owner.adaptive_atlas.assigned_width,
            owner.adaptive_atlas.assigned_height,
        ))
        restored = HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        self.assertEqual(1, len(restored.find_owner_regions(
            owner.adaptive_atlas.allocation_id
        )))
        self.assertIs(NodeState.SPLIT, restored.root.state)

    def test_manual_collapse_rejection_and_failed_move_restore_everything(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        blocked_parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(blocked_parent.region_id).success)
        blocked_child, occupied_sibling = allocator.get_children(
            blocked_parent.region_id
        )[:2]
        self.assertTrue(
            allocator.reserve_region(occupied_sibling.region_id, "other").success
        )
        source = allocator.find_region_by_geometry(256, 0, 256)
        self.assertTrue(allocator.reserve_region(source.region_id, "owner-a").success)
        scene = _scene(allocator)
        owner = _allocated_mesh("Object A", "owner-a", source)
        owner.adaptive_atlas.requested_resolution = 256
        other = _allocated_mesh("Other", "other", occupied_sibling)
        scene.objects.extend((owner, other))
        before_project = scene.adaptive_atlas.region_state_json
        before_object = tuple(owner.adaptive_atlas.__dict__.values())
        bridge = AtlasCanvasController(scene, EditorState()).bridge

        result = bridge.assign_object(
            owner,
            blocked_child.region_id,
            hint_x=blocked_child.x,
            hint_y=blocked_child.y,
        )

        self.assertFalse(result.success)
        self.assertIn("without disturbing", result.message)
        self.assertEqual(before_project, scene.adaptive_atlas.region_state_json)
        self.assertEqual(before_object, tuple(owner.adaptive_atlas.__dict__.values()))
        restored = HierarchicalAtlasAllocator.from_json(before_project)
        self.assertEqual(source.region_id, restored.find_node("owner-a").region_id)
        self.assertEqual(
            occupied_sibling.region_id,
            restored.find_node("other").region_id,
        )

    def test_legacy_auto_resolution_is_rejected_without_mutation(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        parent = allocator.root
        self.assertTrue(allocator.split_region(parent.region_id).success)
        target = allocator.get_children(parent.region_id)[0]
        scene = _scene(allocator)
        owner = _unallocated_mesh("Auto Object", requested=0, mode="AUTO")
        scene.objects.append(owner)

        before = scene.adaptive_atlas.region_state_json
        result = AtlasCanvasController(scene, EditorState()).bridge.assign_object(
            owner,
            target.region_id,
        )

        self.assertFalse(result.success)
        self.assertIn("explicit numeric resolution", result.message)
        self.assertEqual(0, owner.adaptive_atlas.requested_resolution)
        self.assertEqual("AUTO", owner.adaptive_atlas.allocation_mode)
        self.assertEqual(0, owner.adaptive_atlas.assigned_width)
        self.assertEqual("", owner.adaptive_atlas.assigned_region_id)
        self.assertEqual(before, scene.adaptive_atlas.region_state_json)

    def test_manual_collapse_rejects_locked_and_conflicted_subtrees_cleanly(self):
        for condition in ("LOCKED", "CONFLICT"):
            with self.subTest(condition=condition):
                allocator = HierarchicalAtlasAllocator(256, 32, 256)
                self.assertTrue(allocator.split_region(allocator.root.region_id).success)
                target, blocker = allocator.root.children[:2]
                if condition == "LOCKED":
                    self.assertTrue(
                        allocator.reserve_region(
                            blocker.region_id,
                            "blocker",
                            locked=True,
                        ).success
                    )
                else:
                    self.assertTrue(
                        allocator.mark_region_error(blocker.region_id, "conflict")
                    )
                scene = _scene(allocator)
                owner = _unallocated_mesh("Object A", requested=256)
                scene.objects.append(owner)
                before_project = scene.adaptive_atlas.region_state_json
                before_object = tuple(owner.adaptive_atlas.__dict__.values())

                result = AtlasCanvasController(
                    scene,
                    EditorState(),
                ).bridge.assign_object(owner, target.region_id)

                self.assertFalse(result.success)
                self.assertEqual(before_project, scene.adaptive_atlas.region_state_json)
                self.assertEqual(
                    before_object,
                    tuple(owner.adaptive_atlas.__dict__.values()),
                )

    def test_double_click_context_assigns_enters_and_never_steals(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        split_parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(split_parent.region_id).success)
        occupied = allocator.find_region_by_geometry(256, 0, 256)
        self.assertTrue(allocator.reserve_region(occupied.region_id, "other").success)
        scene = _scene(allocator)
        active = _unallocated_mesh("Active")
        other = _allocated_mesh("Other", "other", occupied)
        scene.objects.extend((active, other))
        controller = AtlasCanvasController(scene, EditorState())
        overview = controller.snapshot(1200, 800, active_object=active)

        split_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == split_parent.region_id
        )
        entered = controller.activate_from_layout(
            overview.layout,
            *split_cell.screen_rect.center,
            active_object=active,
        )
        self.assertTrue(entered.success)
        self.assertEqual(split_parent.region_id, controller.state.view_region_id)

        nested = controller.snapshot(1200, 800, active_object=active)
        free_cell = nested.layout.visible_cell_rects[0]
        assigned = controller.activate_from_layout(
            nested.layout,
            *free_cell.screen_rect.center,
            active_object=active,
        )
        self.assertTrue(assigned.success)
        self.assertEqual(free_cell.region_id, active.adaptive_atlas.assigned_region_id)

        controller.back()
        overview = controller.snapshot(1200, 800, active_object=active)
        occupied_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == occupied.region_id
        )
        before = scene.adaptive_atlas.region_state_json
        rejected = controller.activate_from_layout(
            overview.layout,
            *occupied_cell.screen_rect.center,
            active_object=active,
        )
        self.assertFalse(rejected.success)
        self.assertIn("occupied", rejected.message.lower())
        self.assertEqual(before, scene.adaptive_atlas.region_state_json)
        self.assertEqual(free_cell.region_id, active.adaptive_atlas.assigned_region_id)

    def test_saved_allocations_are_visible_immediately_without_repacking(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        target = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(
            allocator.reserve_region(
                target.region_id,
                "saved-owner",
                owner_label="Saved Object",
            ).success
        )
        saved_json = allocator.to_json()
        restored = HierarchicalAtlasAllocator.from_json(saved_json)
        scene = _scene(restored)

        snapshot = AtlasCanvasController(scene, EditorState()).snapshot(1200, 800)
        occupied = next(
            region
            for region in snapshot.visible_regions
            if region.region_id == target.region_id
        )

        self.assertIs(NodeState.OCCUPIED, occupied.structural_state)
        self.assertEqual("saved-owner", occupied.owner_uuid)
        self.assertEqual("Saved Object", occupied.owner_label)
        self.assertEqual(saved_json, scene.adaptive_atlas.region_state_json)

    def test_canvas_enters_direct_children_and_backs_one_level(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        split_child = allocator.find_region_by_geometry(256, 256, 128)
        self.assertTrue(allocator.split_region(split_child.region_id).success)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        persistent_before = scene.adaptive_atlas.region_state_json

        overview = controller.snapshot(1200, 800)
        parent_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == parent.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                overview.layout,
                *parent_cell.screen_rect.center,
            ).success
        )
        self.assertIn("Enter to open", state.status_message)
        entered_parent = controller.enter_selected()
        children_128 = controller.snapshot(1200, 800)

        self.assertTrue(entered_parent.success)
        self.assertEqual(parent.region_id, state.view_region_id)
        self.assertEqual(4, len(children_128.visible_regions))
        self.assertEqual(
            {node.region_id for node in allocator.get_children(parent.region_id)},
            {record.region_id for record in children_128.visible_regions},
        )
        self.assertEqual(
            ["Atlas 512", "Cell 2 (256)"],
            [item.label for item in children_128.breadcrumbs],
        )
        self.assertEqual(
            children_128.layout.canvas_rect.x,
            min(
                cell.screen_rect.x
                for cell in children_128.layout.visible_cell_rects
            ),
        )
        self.assertEqual(
            children_128.layout.canvas_rect.y,
            min(
                cell.screen_rect.y
                for cell in children_128.layout.visible_cell_rects
            ),
        )
        self.assertEqual(
            children_128.layout.canvas_rect.right,
            max(
                cell.screen_rect.right
                for cell in children_128.layout.visible_cell_rects
            ),
        )
        self.assertEqual(
            children_128.layout.canvas_rect.top,
            max(
                cell.screen_rect.top
                for cell in children_128.layout.visible_cell_rects
            ),
        )

        split_cell = next(
            cell
            for cell in children_128.layout.visible_cell_rects
            if cell.region_id == split_child.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                children_128.layout,
                *split_cell.screen_rect.center,
            ).success
        )
        self.assertTrue(controller.enter_selected().success)
        children_64 = controller.snapshot(1200, 800)

        self.assertEqual(split_child.region_id, state.view_region_id)
        self.assertEqual(4, len(children_64.visible_regions))
        self.assertTrue(
            all(item.size == 64 for item in children_64.visible_regions)
        )
        self.assertEqual(
            ["Atlas 512", "Cell 2 (256)", "Cell 7 (128)"],
            [item.label for item in children_64.breadcrumbs],
        )

        self.assertTrue(controller.back().success)
        back_to_128 = controller.snapshot(1200, 800)
        self.assertEqual(parent.region_id, state.view_region_id)
        self.assertEqual(split_child.region_id, back_to_128.selected_region.region_id)

        self.assertTrue(controller.back().success)
        back_to_overview = controller.snapshot(1200, 800)
        self.assertEqual("", state.view_region_id)
        self.assertEqual(parent.region_id, back_to_overview.selected_region.region_id)
        self.assertEqual(
            ["Atlas 512"],
            [item.label for item in back_to_overview.breadcrumbs],
        )
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

    def test_shift_selecting_four_free_siblings_enables_canonical_merge(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        scene = _scene(allocator)
        state = EditorState(view_region_id=parent.region_id)
        controller = AtlasCanvasController(scene, state)
        snapshot = controller.snapshot(1200, 800)
        children = snapshot.visible_regions
        cells = {
            cell.region_id: cell.screen_rect.center
            for cell in snapshot.layout.visible_cell_rects
        }
        unrelated = _SelectableMesh(
            "Unrelated",
            SimpleNamespace(enabled=False, allocation_id=""),
        )
        unrelated.selected = True
        objects = _LayerObjects((unrelated,))
        objects.active = unrelated
        view_layer = SimpleNamespace(objects=objects)
        persistent_before = scene.adaptive_atlas.region_state_json

        controller.select_from_layout(
            snapshot.layout,
            *cells[children[0].region_id],
            view_layer=view_layer,
        )
        for child in children[1:]:
            controller.select_from_layout(
                snapshot.layout,
                *cells[child.region_id],
                view_layer=view_layer,
                extend=True,
            )

        ready = controller.snapshot(1200, 800)
        self.assertEqual(
            {child.region_id for child in children},
            set(ready.selected_free_region_ids),
        )
        self.assertTrue(ready.merge_enabled)
        self.assertEqual(parent.region_id, ready.merge_target_region_id)
        self.assertIn("Merge target", ready.merge_selected_summary)
        self.assertTrue(unrelated.selected)
        self.assertIs(unrelated, objects.active)
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

        result = controller.merge_selected_or_current()
        self.assertTrue(result.success)
        self.assertEqual((), state.selected_free_region_ids)
        merged = controller.bridge.find_region(parent.region_id)
        self.assertIs(NodeState.FREE, merged.structural_state)
        restored = HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        self.assertEqual((), restored.validate_invariants())

    def test_free_multiselect_rejects_wrong_counts_and_arbitrary_neighbors(self):
        allocator = HierarchicalAtlasAllocator(1024, 32, 256)
        scene = _scene(allocator)
        visible = AtlasCanvasController(scene, EditorState()).snapshot(
            1200,
            800,
        ).visible_regions
        by_geometry = {(item.x, item.y): item for item in visible}
        arbitrary = tuple(
            by_geometry[position].region_id
            for position in ((256, 0), (512, 0), (256, 256), (512, 256))
        )
        cases = {
            "fewer": tuple(item.region_id for item in visible[:3]),
            "more": tuple(item.region_id for item in visible[:5]),
            "arbitrary": arbitrary,
        }
        for label, selected_ids in cases.items():
            with self.subTest(label=label):
                state = EditorState(
                    canvas_selected_region_id=selected_ids[-1],
                    selected_free_region_ids=selected_ids,
                )
                controller = AtlasCanvasController(scene, state)
                before = scene.adaptive_atlas.region_state_json
                snapshot = controller.snapshot(1200, 800)
                result = controller.merge_selected_or_current()
                self.assertFalse(snapshot.merge_enabled)
                self.assertFalse(result.success)
                self.assertIn("exactly four canonical", result.message)
                self.assertEqual(before, scene.adaptive_atlas.region_state_json)

    def test_free_multiselect_rejects_occupied_locked_and_conflicted_siblings(self):
        for condition in ("occupied", "locked", "conflicted"):
            with self.subTest(condition=condition):
                allocator = HierarchicalAtlasAllocator(256, 32, 256)
                parent = allocator.find_region_by_geometry(0, 0, 256)
                self.assertTrue(allocator.split_region(parent.region_id).success)
                children = allocator.get_children(parent.region_id)
                invalid = children[0]
                if condition in {"occupied", "locked"}:
                    self.assertTrue(
                        allocator.reserve_region(invalid.region_id, "owner").success
                    )
                    if condition == "locked":
                        self.assertTrue(
                            allocator.set_region_locked(invalid.region_id, True).success
                        )
                else:
                    invalid.error_message = "Fixture conflict"
                scene = _scene(allocator)
                state = EditorState(
                    view_region_id=parent.region_id,
                    canvas_selected_region_id=children[-1].region_id,
                    selected_free_region_ids=tuple(
                        child.region_id for child in children
                    ),
                )
                controller = AtlasCanvasController(scene, state)
                before = scene.adaptive_atlas.region_state_json
                snapshot = controller.snapshot(1200, 800)
                result = controller.merge_selected_or_current()
                self.assertFalse(snapshot.merge_enabled)
                self.assertFalse(result.success)
                self.assertEqual(before, scene.adaptive_atlas.region_state_json)

    def test_enter_and_back_preserve_blender_object_selection(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        scene = _scene(allocator)
        state = EditorState(canvas_selected_region_id=parent.region_id)
        controller = AtlasCanvasController(scene, state)
        selected = _SelectableMesh(
            "Selected Object",
            SimpleNamespace(enabled=False, allocation_id=""),
        )
        selected.selected = True

        self.assertTrue(controller.enter_selected().success)
        self.assertTrue(selected.selected)
        self.assertTrue(controller.back().success)
        self.assertTrue(selected.selected)

    def test_enter_rejects_leaf_and_back_at_overview_without_mutation(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        persistent_before = scene.adaptive_atlas.region_state_json

        controller.snapshot(1200, 800)
        enter_result = controller.enter_selected()
        back_result = controller.back()

        self.assertFalse(enter_result.success)
        self.assertFalse(back_result.success)
        self.assertEqual("", state.view_region_id)
        self.assertEqual(persistent_before, scene.adaptive_atlas.region_state_json)

    def test_canvas_split_merge_nested_flow_and_navigation_repair(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        scene = _scene(allocator)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)

        overview = controller.snapshot(1200, 800)
        parent_cell = next(
            cell
            for cell in overview.layout.visible_cell_rects
            if cell.region_id == parent.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                overview.layout,
                *parent_cell.screen_rect.center,
            ).success
        )
        self.assertTrue(controller.snapshot(1200, 800).split_enabled)
        split_revision = state.refresh_revision
        self.assertTrue(controller.split_selected().success)
        self.assertGreater(state.refresh_revision, split_revision)

        split_parent = controller.snapshot(1200, 800)
        self.assertIs(NodeState.SPLIT, split_parent.selected_region.structural_state)
        self.assertFalse(split_parent.split_enabled)
        self.assertTrue(split_parent.merge_enabled)
        self.assertEqual(parent.region_id, split_parent.merge_target_region_id)
        self.assertTrue(controller.enter_selected().success)

        children = controller.snapshot(1200, 800)
        child = next(
            region
            for region in children.visible_regions
            if (region.x, region.y) == (256, 256)
        )
        child_cell = next(
            cell
            for cell in children.layout.visible_cell_rects
            if cell.region_id == child.region_id
        )
        self.assertTrue(
            controller.select_from_layout(
                children.layout,
                *child_cell.screen_rect.center,
            ).success
        )
        self.assertTrue(controller.split_selected().success)
        self.assertTrue(controller.enter_selected().success)

        grandchildren = controller.snapshot(1200, 800)
        self.assertEqual(4, len(grandchildren.visible_regions))
        self.assertTrue(
            all(region.size == 64 for region in grandchildren.visible_regions)
        )
        self.assertEqual(child.region_id, grandchildren.merge_target_region_id)
        self.assertTrue(grandchildren.merge_enabled)

        self.assertTrue(controller.merge_selected_or_current().success)
        after_child_merge = controller.snapshot(1200, 800)
        self.assertEqual(parent.region_id, state.view_region_id)
        self.assertEqual(child.region_id, after_child_merge.selected_region.region_id)
        self.assertIs(NodeState.FREE, after_child_merge.selected_region.structural_state)
        self.assertEqual(parent.region_id, after_child_merge.merge_target_region_id)

        self.assertTrue(controller.merge_selected_or_current().success)
        after_parent_merge = controller.snapshot(1200, 800)
        self.assertEqual("", state.view_region_id)
        self.assertEqual(parent.region_id, after_parent_merge.selected_region.region_id)
        self.assertIs(NodeState.FREE, after_parent_merge.selected_region.structural_state)
        restored = HierarchicalAtlasAllocator.from_json(
            scene.adaptive_atlas.region_state_json
        )
        self.assertEqual((), restored.validate_invariants())

    def test_canvas_split_and_merge_rejections_preserve_persistent_state(self):
        allocator = HierarchicalAtlasAllocator(256, 32, 256)
        parent = allocator.find_region_by_geometry(0, 0, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)
        occupied = allocator.find_region_by_geometry(0, 0, 128)
        self.assertTrue(
            allocator.reserve_region(occupied.region_id, "occupied-owner").success
        )
        scene = _scene(allocator)
        controller = AtlasCanvasController(scene, EditorState())
        before_merge = scene.adaptive_atlas.region_state_json

        merge_snapshot = controller.snapshot(1200, 800)
        self.assertFalse(merge_snapshot.merge_enabled)
        merge_result = controller.merge_selected_or_current()
        self.assertFalse(merge_result.success)
        self.assertIn("occupied", merge_result.message.lower())
        self.assertEqual(before_merge, scene.adaptive_atlas.region_state_json)

        minimum = allocator.find_region_by_geometry(128, 0, 128)
        self.assertTrue(allocator.split_region(minimum.region_id).success)
        minimum_leaf = allocator.find_region_by_geometry(128, 0, 64)
        self.assertTrue(allocator.split_region(minimum_leaf.region_id).success)
        floor = allocator.find_region_by_geometry(128, 0, 32)
        scene.adaptive_atlas.region_state_json = allocator.to_json()
        floor_state = EditorState(view_region_id=minimum_leaf.region_id)
        floor_controller = AtlasCanvasController(scene, floor_state)
        floor_snapshot = floor_controller.snapshot(1200, 800)
        floor_cell = next(
            cell
            for cell in floor_snapshot.layout.visible_cell_rects
            if cell.region_id == floor.region_id
        )
        self.assertTrue(
            floor_controller.select_from_layout(
                floor_snapshot.layout,
                *floor_cell.screen_rect.center,
            ).success
        )
        before_split = scene.adaptive_atlas.region_state_json
        self.assertFalse(floor_controller.snapshot(1200, 800).split_enabled)
        split_result = floor_controller.split_selected()
        self.assertFalse(split_result.success)
        self.assertIn("minimum cell size", split_result.message.lower())
        self.assertEqual(before_split, scene.adaptive_atlas.region_state_json)

    def test_canvas_merge_rejects_locked_and_conflicted_descendants(self):
        for condition in ("locked", "conflicted"):
            with self.subTest(condition=condition):
                allocator = HierarchicalAtlasAllocator(256, 32, 256)
                parent = allocator.find_region_by_geometry(0, 0, 256)
                self.assertTrue(allocator.split_region(parent.region_id).success)
                child = allocator.find_region_by_geometry(0, 0, 128)
                if condition == "locked":
                    self.assertTrue(
                        allocator.reserve_region(
                            child.region_id,
                            "locked-owner",
                        ).success
                    )
                    self.assertTrue(
                        allocator.set_region_locked(child.region_id, True).success
                    )
                else:
                    child.error_message = "Fixture conflict"

                scene = _scene(allocator)
                controller = AtlasCanvasController(scene, EditorState())
                before = scene.adaptive_atlas.region_state_json
                snapshot = controller.snapshot(1200, 800)
                result = controller.merge_selected_or_current()

                self.assertFalse(snapshot.merge_enabled)
                self.assertFalse(result.success)
                self.assertIn(condition[:-2], result.message.lower())
                self.assertEqual(before, scene.adaptive_atlas.region_state_json)

    def test_entered_view_refreshes_authoritative_propagated_statuses(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        parent = allocator.find_region_by_geometry(256, 256, 256)
        self.assertTrue(allocator.split_region(parent.region_id).success)

        locked_parent = allocator.find_region_by_geometry(256, 256, 128)
        self.assertTrue(allocator.split_region(locked_parent.region_id).success)
        locked_leaf = allocator.find_region_by_geometry(256, 256, 64)
        self.assertTrue(
            allocator.reserve_region(locked_leaf.region_id, "locked").success
        )
        self.assertTrue(
            allocator.set_region_locked(locked_leaf.region_id, True).success
        )

        occupied_leaf = allocator.find_region_by_geometry(384, 256, 128)
        self.assertTrue(
            allocator.reserve_region(occupied_leaf.region_id, "occupied").success
        )

        occupied_parent = allocator.find_region_by_geometry(256, 384, 128)
        self.assertTrue(allocator.split_region(occupied_parent.region_id).success)
        occupied_child = allocator.find_region_by_geometry(256, 384, 64)
        self.assertTrue(
            allocator.reserve_region(
                occupied_child.region_id,
                "occupied-descendant",
            ).success
        )

        state = EditorState(view_region_id=parent.region_id)
        snapshot = AtlasCanvasController(
            _scene(allocator),
            state,
        ).snapshot(1200, 800)
        by_id = {region.region_id: region for region in snapshot.visible_regions}

        self.assertIs(
            RegionStatus.LOCKED_DESCENDANT,
            by_id[locked_parent.region_id].propagated_status,
        )
        self.assertIs(
            RegionStatus.OCCUPIED,
            by_id[occupied_leaf.region_id].propagated_status,
        )
        self.assertIs(
            RegionStatus.OCCUPIED_DESCENDANT,
            by_id[occupied_parent.region_id].propagated_status,
        )

    def test_invalid_saved_view_returns_to_overview(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        state = EditorState(view_region_id="region:missing")
        snapshot = AtlasCanvasController(_scene(allocator), state).snapshot(1200, 800)

        self.assertEqual("", state.view_region_id)
        self.assertEqual(4, len(snapshot.visible_regions))

    def test_small_viewport_clamps_without_leaving_the_region(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        layout = AtlasCanvasController(
            _scene(allocator),
            EditorState(),
        ).snapshot(260, 340).layout

        self.assertGreaterEqual(layout.editor_rect.x, 0.0)
        self.assertGreaterEqual(layout.editor_rect.y, 0.0)
        self.assertLessEqual(layout.editor_rect.right, 260.0)
        self.assertLessEqual(layout.editor_rect.top, 340.0)
        self.assertEqual(layout.canvas_rect.width, layout.canvas_rect.height)


if __name__ == "__main__":
    unittest.main()
