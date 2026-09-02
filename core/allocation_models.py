"""Blender-independent data contracts for atlas allocation.

Coordinates use integer pixels with a bottom-left origin. ``x`` increases to
the right and ``y`` increases upward. UV conversion is deliberately absent.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class NodeState(str, Enum):
    FREE = "FREE"
    SPLIT = "SPLIT"
    OCCUPIED = "OCCUPIED"


class RegionStatus(str, Enum):
    """Calculated status kept separate from structural node state."""

    FREE = "FREE"
    OCCUPIED = "OCCUPIED"
    LOCKED = "LOCKED"
    ERROR = "ERROR"
    OCCUPIED_DESCENDANT = "OCCUPIED_DESCENDANT"
    LOCKED_DESCENDANT = "LOCKED_DESCENDANT"
    ERROR_DESCENDANT = "ERROR_DESCENDANT"


@dataclass(frozen=True, slots=True)
class AllocationRequest:
    """One abstract square allocation request."""

    allocation_id: str
    size: int
    owner_type: str = "OBJECT"
    owner_label: str = ""


@dataclass(frozen=True, slots=True)
class AllocationRect:
    """One allocated pixel rectangle in the master atlas layout."""

    allocation_id: str
    x: int
    y: int
    width: int
    height: int
    owner_type: str = "OBJECT"
    owner_label: str = ""
    locked: bool = False
    region_id: str = ""

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def is_square(self) -> bool:
        return self.width == self.height


@dataclass(frozen=True, slots=True)
class AllocationFailure:
    """Structured failure that is safe to surface in Blender operators."""

    allocation_id: str
    requested_size: int
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class AllocationResult:
    success: bool
    allocation: AllocationRect | None = None
    failure: AllocationFailure | None = None


@dataclass(frozen=True, slots=True)
class PackResult:
    success: bool
    allocations: tuple[AllocationRect, ...] = ()
    failures: tuple[AllocationFailure, ...] = ()
    region_state_json: str = ""


@dataclass(frozen=True, slots=True)
class OverlapIssue:
    first_allocation_id: str
    second_allocation_id: str
    message: str


@dataclass(frozen=True, slots=True)
class RegionOperationFailure:
    region_id: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class RegionOperationResult:
    success: bool
    region_id: str = ""
    affected_region_ids: tuple[str, ...] = ()
    allocation: AllocationRect | None = None
    source_region_id: str = ""
    effective_size: int = 0
    failure: RegionOperationFailure | None = None
