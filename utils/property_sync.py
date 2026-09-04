"""Runtime guards for Blender property callbacks.

These helpers are transient only. They prevent authoritative backend commits
from recursively re-entering RNA update callbacks while object metadata is
synchronized.
"""

from __future__ import annotations


_SUPPRESSED_LOCK_UPDATES: set[int] = set()


def _runtime_key(allocation) -> int:
    as_pointer = getattr(allocation, "as_pointer", None)
    if callable(as_pointer):
        try:
            return int(as_pointer())
        except (ReferenceError, TypeError, ValueError):
            pass
    return id(allocation)


def lock_update_is_suppressed(allocation) -> bool:
    """Return whether this allocation is in an internal metadata commit."""
    return _runtime_key(allocation) in _SUPPRESSED_LOCK_UPDATES


def set_locked_without_callback(allocation, locked: bool) -> None:
    """Set object lock metadata without recursively invoking synchronization."""
    key = _runtime_key(allocation)
    _SUPPRESSED_LOCK_UPDATES.add(key)
    try:
        allocation.locked = bool(locked)
    finally:
        _SUPPRESSED_LOCK_UPDATES.discard(key)
