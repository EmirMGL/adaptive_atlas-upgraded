"""Transient Atlas Editor state containing stable identifiers only."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class EditorState:
    """Runtime-only editor state; never stores allocator nodes or objects."""

    view_region_id: str = ""
    selected_region_id: str = ""
    hovered_region_id: str = ""
    status_message: str = ""
    refresh_revision: int = 0

    def request_refresh(self) -> int:
        """Advance and return the revision observed by future UI consumers."""
        self.refresh_revision += 1
        return self.refresh_revision
