"""Bounded, deduplicated Atlas Editor Message Center model."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class MessageSeverity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


MESSAGE_PAGE_SIZE = 5


@dataclass(frozen=True, slots=True)
class MessageEntry:
    key: str
    severity: MessageSeverity
    message: str


@dataclass(frozen=True, slots=True)
class MessageCenterSnapshot:
    entries: tuple[MessageEntry, ...]
    expanded: bool
    index: int

    @property
    def current(self) -> MessageEntry | None:
        return None if not self.entries else self.entries[self.index]


_WARNING_CODES = frozenset({"ALLOCATION_MODE", "REQUESTED_RESOLUTION"})


def build_message_center(
    issues,
    status_message: str = "",
    status_severity: str = "INFO",
    *,
    expanded: bool = False,
    index: int = 0,
) -> MessageCenterSnapshot:
    """Rebuild current messages; old validation/status entries never accumulate."""
    entries: list[MessageEntry] = []
    seen: set[tuple[str, str]] = set()
    for issue in issues:
        code = str(getattr(issue, "code", "VALIDATION"))
        message = str(getattr(issue, "message", issue))
        identity = (code, message)
        if identity in seen:
            continue
        seen.add(identity)
        severity = (
            MessageSeverity.WARNING
            if code in _WARNING_CODES
            else MessageSeverity.ERROR
        )
        entries.append(MessageEntry(f"validation:{code}:{message}", severity, message))
    status = str(status_message or "").strip()
    if status:
        try:
            severity = MessageSeverity(str(status_severity))
        except ValueError:
            severity = MessageSeverity.INFO
        entries.append(MessageEntry("status:latest", severity, status))
    bounded_index = 0 if not entries else min(max(0, int(index)), len(entries) - 1)
    return MessageCenterSnapshot(tuple(entries), bool(expanded), bounded_index)
