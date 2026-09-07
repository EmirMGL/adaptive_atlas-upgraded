"""Transient Atlas Editor state containing stable identifiers only."""

from __future__ import annotations

from dataclasses import dataclass


_EDITOR_STATES: dict[int, "EditorState"] = {}


@dataclass(slots=True)
class EditorState:
    """Runtime-only editor state; never stores allocator nodes or objects."""

    view_region_id: str = ""
    selected_region_id: str = ""
    canvas_selected_region_id: str = ""
    canvas_selection_initialized: bool = False
    selected_free_region_ids: tuple[str, ...] = ()
    placement_hint_region_id: str = ""
    placement_hint_x: int = -1
    placement_hint_y: int = -1
    hovered_region_id: str = ""
    active_owner_uuid: str = ""
    contextual_owner_uuid: str = ""
    status_message: str = ""
    status_severity: str = "INFO"
    message_center_expanded: bool = False
    message_center_index: int = 0
    include_manual: bool = False
    refresh_revision: int = 0

    def request_refresh(self) -> int:
        """Advance and return the revision observed by future UI consumers."""
        self.refresh_revision += 1
        return self.refresh_revision


def _scene_runtime_key(scene) -> int:
    as_pointer = getattr(scene, "as_pointer", None)
    return int(as_pointer()) if callable(as_pointer) else id(scene)


def get_editor_state(scene) -> EditorState:
    """Return transient identifier-only state for one runtime Scene."""
    key = _scene_runtime_key(scene)
    state = _EDITOR_STATES.get(key)
    if state is None:
        state = EditorState()
        _EDITOR_STATES[key] = state
    return state


def reset_editor_state(scene) -> EditorState:
    """Replace transient state after explicit project reinitialization."""
    state = EditorState()
    _EDITOR_STATES[_scene_runtime_key(scene)] = state
    return state


def clear_editor_states() -> None:
    """Discard all runtime state during extension unregistration."""
    _EDITOR_STATES.clear()
