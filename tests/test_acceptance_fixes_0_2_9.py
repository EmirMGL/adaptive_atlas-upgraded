"""Regression coverage for the final 0.2.9 acceptance fixes."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from types import SimpleNamespace
import unittest

from adaptive_atlas.core.allocation_models import AllocationRect
from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator
from adaptive_atlas.editor.canvas import AtlasCanvasController
from adaptive_atlas.editor.history import (
    begin_atlas_transaction,
    capture_atlas_snapshot,
    clear_atlas_history,
    commit_atlas_transaction,
    get_atlas_history,
    redo_atlas,
    undo_atlas,
)
from adaptive_atlas.editor.layout import EditorGeometry, compute_editor_layout
from adaptive_atlas.editor.messages import MessageSeverity, build_message_center
from adaptive_atlas.editor.analysis import ValidationIssue
from adaptive_atlas.editor.state import EditorState


def _project(allocator):
    return SimpleNamespace(
        atlas_name="AdaptiveAtlas",
        atlas_size=allocator.atlas_size,
        default_cell_size=allocator.default_cell_size,
        minimum_region_size=allocator.minimum_size,
        padding_pixels=0,
        output_directory="//",
        initialized=True,
        last_pack_success=False,
        last_pack_message="",
        region_state_json=allocator.to_json(),
        region_state_version=1,
        project_data_schema_version=3,
        project_data_schema_error="",
    )


def _data(*, owner_uuid="", enabled=True, resolution=128, mode="AUTO"):
    return SimpleNamespace(
        allocation_id=owner_uuid,
        owner_type="OBJECT",
        enabled=enabled,
        requested_resolution=resolution,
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


def _mesh(name, data):
    return SimpleNamespace(name=name, type="MESH", adaptive_atlas=data)


def _scene(*objects):
    allocator = HierarchicalAtlasAllocator(512, 32, 256)
    return SimpleNamespace(objects=list(objects), adaptive_atlas=_project(allocator))


def _assert_primitive_tree(test_case, value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return
    if isinstance(value, tuple):
        for item in value:
            _assert_primitive_tree(test_case, item)
        return
    if is_dataclass(value):
        for field in fields(value):
            _assert_primitive_tree(test_case, getattr(value, field.name))
        return
    test_case.fail(f"History retained a non-serializable reference: {type(value)!r}")


class AtlasLocalHistoryTests(unittest.TestCase):
    def test_manual_assign_is_one_transaction_and_restores_auto_policy(self):
        owner = _mesh("Owner", _data(mode="AUTO"))
        scene = _scene(owner)
        clear_atlas_history(scene)
        state = EditorState()
        controller = AtlasCanvasController(scene, state)
        controller.snapshot(1200, 800)

        before = begin_atlas_transaction(scene)
        result = controller.assign_selected(owner)
        self.assertTrue(result.success, result.message)
        self.assertTrue(commit_atlas_transaction(scene, "Assign", before))
        self.assertEqual(1, len(get_atlas_history(scene).undo_entries))
        self.assertEqual("MANUAL", owner.adaptive_atlas.allocation_mode)

        self.assertTrue(undo_atlas(scene)[0])
        self.assertEqual("AUTO", owner.adaptive_atlas.allocation_mode)
        self.assertEqual("UNALLOCATED", owner.adaptive_atlas.allocation_state)
        self.assertTrue(redo_atlas(scene)[0])
        self.assertEqual("MANUAL", owner.adaptive_atlas.allocation_mode)
        self.assertEqual("ALLOCATED", owner.adaptive_atlas.allocation_state)
        operations = (
            ("Lock", controller.bridge.lock_region),
            ("Unlock", controller.bridge.unlock_region),
            ("Free", controller.bridge.free_region),
        )
        for label, operation in operations:
            before = begin_atlas_transaction(scene)
            outcome = operation(owner.adaptive_atlas.assigned_region_id)
            self.assertTrue(outcome.success, outcome.message)
            self.assertTrue(commit_atlas_transaction(scene, label, before))
        self.assertEqual(4, len(get_atlas_history(scene).undo_entries))

    def test_history_labels_cover_mutation_boundaries_noops_and_branching(self):
        scene = _scene(_mesh("Owner", _data()))
        clear_atlas_history(scene)
        labels = (
            "Free", "Lock", "Unlock", "Resolution", "Allocation Mode",
            "Participation", "Split", "Merge", "Pack", "Pack All", "Batch",
            "Hierarchy Collapse",
        )
        for index, label in enumerate(labels):
            before = begin_atlas_transaction(scene)
            scene.adaptive_atlas.last_pack_message = f"{index}:{label}"
            self.assertTrue(commit_atlas_transaction(scene, label, before))
        history = get_atlas_history(scene)
        self.assertEqual(labels, tuple(entry.label for entry in history.undo_entries))

        before = begin_atlas_transaction(scene)
        self.assertFalse(commit_atlas_transaction(scene, "No-op", before))
        self.assertEqual(len(labels), len(history.undo_entries))

        self.assertTrue(undo_atlas(scene)[0])
        self.assertTrue(history.can_redo)
        before = begin_atlas_transaction(scene)
        scene.adaptive_atlas.last_pack_message = "new branch"
        commit_atlas_transaction(scene, "Branch", before)
        self.assertFalse(history.can_redo)

    def test_hierarchy_split_undo_redo_and_snapshot_reference_safety(self):
        scene = _scene()
        clear_atlas_history(scene)
        controller = AtlasCanvasController(scene, EditorState())
        controller.snapshot(1200, 800)
        before = begin_atlas_transaction(scene)
        self.assertTrue(controller.split_selected().success)
        commit_atlas_transaction(scene, "Split", before)
        split_json = scene.adaptive_atlas.region_state_json
        self.assertNotEqual(before.project_values[9], split_json)
        _assert_primitive_tree(self, capture_atlas_snapshot(scene))
        _assert_primitive_tree(self, get_atlas_history(scene).undo_entries[0])
        self.assertTrue(undo_atlas(scene)[0])
        self.assertTrue(redo_atlas(scene)[0])
        self.assertEqual(split_json, scene.adaptive_atlas.region_state_json)
        before_merge = begin_atlas_transaction(scene)
        self.assertTrue(controller.merge_selected_or_current().success)
        self.assertTrue(commit_atlas_transaction(scene, "Merge", before_merge))


class MessageCenterTests(unittest.TestCase):
    def test_empty_single_mixed_deduped_and_temporary_replacement(self):
        self.assertEqual((), build_message_center(()).entries)
        issues = (
            ValidationIssue("REGION_HIERARCHY", "broken hierarchy"),
            ValidationIssue("REQUESTED_RESOLUTION", "resolution warning"),
            ValidationIssue("REGION_HIERARCHY", "broken hierarchy"),
        )
        center = build_message_center(issues, "latest status", "INFO")
        self.assertEqual(3, len(center.entries))
        self.assertEqual(
            (MessageSeverity.ERROR, MessageSeverity.WARNING, MessageSeverity.INFO),
            tuple(entry.severity for entry in center.entries),
        )
        replaced = build_message_center((), "replacement", "ERROR")
        self.assertEqual(1, len(replaced.entries))
        self.assertEqual("replacement", replaced.current.message)

    def test_long_overflow_browsing_is_bounded_and_layout_never_reflows(self):
        issues = tuple(
            ValidationIssue("REGION_HIERARCHY", f"{index} " + "long " * 80)
            for index in range(50)
        )
        center = build_message_center(issues, expanded=True, index=999)
        self.assertEqual(49, center.index)
        self.assertEqual(50, len(center.entries))
        collapsed = build_message_center(issues, expanded=False, index=center.index)
        self.assertFalse(collapsed.expanded)
        regions = (SimpleNamespace(region_id="r", x=0, y=0, size=512),)
        compact = compute_editor_layout(1200, 800, 512, regions)
        expanded = compute_editor_layout(
            1200,
            800,
            512,
            regions,
            message_panel_expanded=True,
        )
        self.assertIsNone(compact.message_panel_rect)
        self.assertIsNotNone(expanded.message_panel_rect)
        self.assertGreaterEqual(
            expanded.message_panel_rect.x,
            expanded.editor_rect.right,
        )
        self.assertEqual(compact.editor_rect, expanded.editor_rect)
        self.assertEqual(compact.canvas_rect, expanded.canvas_rect)
        self.assertEqual(compact.info_rect, expanded.info_rect)
        self.assertEqual(20.0, compact.message_indicator_rect.height)
        self.assertTrue(
            expanded.interaction_rect.contains(*expanded.message_panel_rect.center)
        )
        self.assertEqual(
            "MESSAGE_CLOSE",
            expanded.button_at(
                *next(
                    button.screen_rect.center
                    for button in expanded.button_rects
                    if button.action == "MESSAGE_CLOSE"
                )
            ),
        )

        centered = EditorGeometry(440.0, 16.0, 220.0, 700.0)
        left = compute_editor_layout(
            1200,
            800,
            512,
            regions,
            geometry=centered,
            message_panel_expanded=True,
            message_panel_side="LEFT",
        )
        right = compute_editor_layout(
            1200,
            800,
            512,
            regions,
            geometry=centered,
            message_panel_expanded=True,
            message_panel_side="RIGHT",
        )
        self.assertLessEqual(left.message_panel_rect.right, left.editor_rect.x)
        self.assertGreaterEqual(right.message_panel_rect.x, right.editor_rect.right)
        self.assertEqual(left.editor_rect, right.editor_rect)
        self.assertEqual(left.canvas_rect, right.canvas_rect)

    def test_controller_toggle_closes_automatically_when_messages_resolve(self):
        scene = _scene()
        state = EditorState(status_message="Temporary status")
        controller = AtlasCanvasController(scene, state)
        compact = controller.snapshot(1200, 800)
        self.assertIsNone(compact.layout.message_panel_rect)
        self.assertTrue(controller.message_center_action("MESSAGE_TOGGLE").success)
        expanded = controller.snapshot(1200, 800)
        self.assertIsNotNone(expanded.layout.message_panel_rect)
        self.assertEqual(compact.layout.editor_rect, expanded.layout.editor_rect)

        state.status_message = ""
        resolved = controller.snapshot(1200, 800)
        self.assertFalse(state.message_center_expanded)
        self.assertIsNone(resolved.layout.message_panel_rect)


class BlenderSelectionPresentationTests(unittest.TestCase):
    def _allocated_fixture(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 256)
        target = allocator.find_region_by_geometry(0, 0, 256)
        reserved = allocator.reserve(
            AllocationRect("owner", 0, 0, 256, 256, region_id=target.region_id)
        )
        self.assertTrue(reserved.success)
        data = _data(owner_uuid="owner", resolution=256)
        data.assigned_x = data.assigned_y = 0
        data.assigned_width = data.assigned_height = 256
        data.assigned_region_id = target.region_id
        data.allocation_state = "ALLOCATED"
        owner = _mesh("Owner", data)
        scene = SimpleNamespace(objects=[owner], adaptive_atlas=_project(allocator))
        return scene, owner

    def test_deselect_and_nonparticipating_active_clear_only_blender_highlights(self):
        scene, owner = self._allocated_fixture()
        state = EditorState(canvas_selected_region_id="region:r.0", canvas_selection_initialized=True)
        controller = AtlasCanvasController(scene, state)
        selected = controller.snapshot(1200, 800, owner, (owner,))
        self.assertTrue(selected.object_highlights)
        editor_region = selected.selected_region.region_id

        deselected = controller.snapshot(1200, 800, owner, ())
        self.assertEqual((), deselected.object_highlights)
        self.assertEqual("", state.active_owner_uuid)
        self.assertEqual(editor_region, deselected.selected_region.region_id)

        owner.adaptive_atlas.enabled = False
        nonparticipating = controller.snapshot(1200, 800, owner, (owner,))
        self.assertEqual((), nonparticipating.object_highlights)
        self.assertEqual(editor_region, nonparticipating.selected_region.region_id)

    def test_deleted_contextual_owner_is_cleared_without_losing_editor_selection(self):
        scene, owner = self._allocated_fixture()
        state = EditorState(
            canvas_selected_region_id="region:r.0",
            canvas_selection_initialized=True,
            contextual_owner_uuid="owner",
        )
        controller = AtlasCanvasController(scene, state)
        scene.objects.remove(owner)
        snapshot = controller.snapshot(1200, 800, None, ())
        self.assertEqual("", state.contextual_owner_uuid)
        self.assertEqual("region:r.0", snapshot.selected_region.region_id)
        self.assertEqual((), snapshot.object_highlights)


if __name__ == "__main__":
    unittest.main()
