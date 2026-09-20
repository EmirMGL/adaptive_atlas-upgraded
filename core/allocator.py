"""Deterministic, Blender-independent hierarchical atlas allocator.

The atlas is a quadtree of square power-of-two pixel regions. Coordinates use
a bottom-left origin. Children are ordered bottom-left, bottom-right, top-left,
then top-right. Region IDs are deterministic hierarchy paths scoped to one
atlas, such as ``region:r.0.3``; they do not depend on UI indexes or names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Callable, Iterable, Iterator

from .allocation_models import (
    AllocationFailure,
    AllocationRect,
    AllocationRequest,
    AllocationResult,
    NodeState,
    OverlapIssue,
    PackResult,
    RegionOperationFailure,
    RegionOperationResult,
    RegionStatus,
)
from .constants import minimum_default_cell_size


ROOT_REGION_ID = "region:r"
REGION_STATE_VERSION = 1


def _is_power_of_two(value: int) -> bool:
    return value > 0 and (value & (value - 1)) == 0


def rectangles_overlap(first: AllocationRect, second: AllocationRect) -> bool:
    """Return whether two positive-area rectangles overlap.

    Touching edges are valid and are not considered overlap.
    """
    return (
        first.x < second.x + second.width
        and first.x + first.width > second.x
        and first.y < second.y + second.height
        and first.y + first.height > second.y
    )


def validate_non_overlapping(
    allocations: Iterable[AllocationRect],
) -> tuple[OverlapIssue, ...]:
    """Return every duplicate-owner or rectangle-overlap issue."""
    rectangles = tuple(allocations)
    indexed_issues: list[tuple[int, int, OverlapIssue]] = []
    by_owner: dict[str, list[int]] = {}
    for index, rectangle in enumerate(rectangles):
        by_owner.setdefault(rectangle.allocation_id, []).append(index)

    # Duplicate ownership must be reported even when rectangles are far apart.
    for allocation_id, indices in by_owner.items():
        for offset, first_index in enumerate(indices):
            for second_index in indices[offset + 1:]:
                indexed_issues.append((
                    first_index,
                    second_index,
                    OverlapIssue(
                        first_allocation_id=allocation_id,
                        second_allocation_id=allocation_id,
                        message=f"Duplicate allocation identifier: '{allocation_id}'.",
                    ),
                ))

    # Sweep by lower Y edge. Once a later rectangle starts above the current
    # rectangle, every remaining pair is vertically separated.
    ordered = sorted(
        enumerate(rectangles),
        key=lambda item: (item[1].y, item[1].x, item[0]),
    )
    for offset, (first_index, first) in enumerate(ordered):
        for second_index, second in ordered[offset + 1:]:
            if second.y >= first.y + first.height:
                break
            if first.allocation_id == second.allocation_id:
                continue
            if not rectangles_overlap(first, second):
                continue
            lower_index, upper_index = sorted((first_index, second_index))
            earlier = rectangles[lower_index]
            later = rectangles[upper_index]
            indexed_issues.append((
                lower_index,
                upper_index,
                OverlapIssue(
                    first_allocation_id=earlier.allocation_id,
                    second_allocation_id=later.allocation_id,
                    message=(
                        f"Allocations '{earlier.allocation_id}' and "
                        f"'{later.allocation_id}' overlap."
                    ),
                ),
            ))

    indexed_issues.sort(key=lambda item: (item[0], item[1]))
    return tuple(item[2] for item in indexed_issues)


def validate_locked_allocations(
    allocations: Iterable[AllocationRect],
    atlas_size: int,
    minimum_size: int,
) -> tuple[AllocationFailure, ...]:
    """Validate locked pixel rectangles before rebuilding an allocator."""
    rectangles = tuple(allocations)
    failures: list[AllocationFailure] = []
    seen_ids: set[str] = set()

    for rect in rectangles:
        size = rect.width

        def fail(code: str, message: str) -> None:
            failures.append(
                AllocationFailure(
                    allocation_id=rect.allocation_id,
                    requested_size=size,
                    code=code,
                    message=message,
                )
            )

        if not rect.allocation_id:
            fail("EMPTY_LOCKED_ID", "Locked allocation identifier cannot be empty.")
        elif rect.allocation_id in seen_ids:
            fail(
                "DUPLICATE_LOCKED_ID",
                f"Locked allocation identifier '{rect.allocation_id}' is duplicated.",
            )
        seen_ids.add(rect.allocation_id)

        if rect.width != rect.height or not _is_power_of_two(size):
            fail(
                "INVALID_LOCKED_SIZE",
                f"Locked allocation '{rect.allocation_id}' must be a square "
                "power-of-two region.",
            )
            continue
        if size < minimum_size or size > atlas_size:
            fail(
                "LOCKED_SIZE_OUT_OF_RANGE",
                f"Locked allocation '{rect.allocation_id}' size {size} is outside "
                f"the valid range {minimum_size}..{atlas_size}.",
            )
        if (
            rect.x < 0
            or rect.y < 0
            or rect.x + rect.width > atlas_size
            or rect.y + rect.height > atlas_size
        ):
            fail(
                "LOCKED_OUT_OF_BOUNDS",
                f"Locked allocation '{rect.allocation_id}' lies outside the atlas.",
            )
        if rect.x % size != 0 or rect.y % size != 0:
            fail(
                "LOCKED_MISALIGNED",
                f"Locked allocation '{rect.allocation_id}' is not aligned to its "
                f"{size}px hierarchical grid.",
            )

    for issue in validate_non_overlapping(rectangles):
        if issue.first_allocation_id == issue.second_allocation_id:
            continue
        issue_rect = next(
            rect
            for rect in rectangles
            if rect.allocation_id == issue.second_allocation_id
        )
        failures.append(
            AllocationFailure(
                allocation_id=issue.second_allocation_id,
                requested_size=issue_rect.width,
                code="LOCKED_OVERLAP",
                message=issue.message,
            )
        )

    return tuple(failures)


@dataclass(slots=True)
class AtlasNode:
    """One stable-identity quadtree region in pixel coordinates."""

    region_id: str
    parent_region_id: str | None
    x: int
    y: int
    size: int
    state: NodeState = NodeState.FREE
    children: tuple["AtlasNode", ...] = field(default_factory=tuple)
    allocation_id: str | None = None
    owner_type: str = "OBJECT"
    owner_label: str = ""
    locked: bool = False
    error_message: str = ""

    @property
    def is_leaf(self) -> bool:
        return not self.children

    @property
    def assigned_owner_id(self) -> str | None:
        """Editor-facing alias for the existing allocation owner identity."""
        return self.allocation_id

    def split(self, minimum_size: int) -> bool:
        """Split a free leaf into four deterministic child regions."""
        if (
            self.state is not NodeState.FREE
            or not self.is_leaf
            or self.error_message
            or self.size <= minimum_size
        ):
            return False

        half = self.size // 2
        if half < minimum_size:
            return False

        child_origins = (
            (self.x, self.y),
            (self.x + half, self.y),
            (self.x, self.y + half),
            (self.x + half, self.y + half),
        )
        self.children = tuple(
            AtlasNode(
                region_id=f"{self.region_id}.{index}",
                parent_region_id=self.region_id,
                x=child_x,
                y=child_y,
                size=half,
            )
            for index, (child_x, child_y) in enumerate(child_origins)
        )
        self.state = NodeState.SPLIT
        return True

    def iter_nodes(self) -> Iterator["AtlasNode"]:
        yield self
        for child in self.children:
            yield from child.iter_nodes()

    def iter_leaves(self) -> Iterator["AtlasNode"]:
        if self.is_leaf:
            yield self
            return
        for child in self.children:
            yield from child.iter_leaves()


class HierarchicalAtlasAllocator:
    """Allocate and manually manipulate one fixed square atlas hierarchy."""

    def __init__(
        self,
        atlas_size: int,
        minimum_size: int,
        default_cell_size: int | None = None,
    ) -> None:
        default_size = atlas_size if default_cell_size is None else default_cell_size
        self._validate_configuration(atlas_size, minimum_size, default_size)
        self.atlas_size = atlas_size
        self.minimum_size = minimum_size
        self.default_cell_size = default_size
        self.root = AtlasNode(ROOT_REGION_ID, None, 0, 0, atlas_size)
        self._build_default_grid(self.root)

    @staticmethod
    def _validate_configuration(
        atlas_size: int,
        minimum_size: int,
        default_cell_size: int,
    ) -> None:
        if not _is_power_of_two(atlas_size):
            raise ValueError("Atlas size must be a positive power of two")
        if not _is_power_of_two(default_cell_size):
            raise ValueError("Default cell size must be a positive power of two")
        if not _is_power_of_two(minimum_size):
            raise ValueError("Minimum cell size must be a positive power of two")
        if default_cell_size > atlas_size:
            raise ValueError("Default cell size cannot exceed atlas size")
        if minimum_size > default_cell_size:
            raise ValueError("Minimum cell size cannot exceed default cell size")
        default_floor = minimum_default_cell_size(atlas_size)
        if default_cell_size < default_floor:
            raise ValueError(
                f"Default cell size must be at least {default_floor} "
                f"for a {atlas_size}px atlas"
            )
        if atlas_size % default_cell_size != 0:
            raise ValueError("Atlas size must be divisible by default cell size")
        ratio = default_cell_size // minimum_size
        if default_cell_size % minimum_size != 0 or not _is_power_of_two(ratio):
            raise ValueError(
                "Default cell size must reach minimum cell size by recursive halving"
            )

    def _build_default_grid(self, node: AtlasNode) -> None:
        if node.state is NodeState.FREE and node.size > self.default_cell_size:
            if not node.split(self.minimum_size):
                raise ValueError("Unable to construct the configured default cell grid")
            for child in node.children:
                self._build_default_grid(child)

    @staticmethod
    def _collapse_node(node: AtlasNode) -> None:
        node.children = ()
        node.state = NodeState.FREE
        node.allocation_id = None
        node.owner_type = "OBJECT"
        node.owner_label = ""
        node.locked = False
        node.error_message = ""

    @staticmethod
    def _clear_occupied_node(node: AtlasNode) -> None:
        node.state = NodeState.FREE
        node.allocation_id = None
        node.owner_type = "OBJECT"
        node.owner_label = ""
        node.locked = False

    @staticmethod
    def _subtree_is_completely_free(node: AtlasNode) -> bool:
        if node.error_message or node.locked or node.allocation_id is not None:
            return False
        if node.state is NodeState.FREE:
            return node.is_leaf
        if node.state is NodeState.OCCUPIED or len(node.children) != 4:
            return False
        return all(
            HierarchicalAtlasAllocator._subtree_is_completely_free(child)
            for child in node.children
        )

    def _restore_default_grid_in_free_branch(self, node: AtlasNode) -> None:
        if node.state is NodeState.FREE and node.size > self.default_cell_size:
            if node.split(self.minimum_size):
                for child in node.children:
                    self._restore_default_grid_in_free_branch(child)

    def _find_path(
        self,
        predicate: Callable[[AtlasNode], bool],
    ) -> list[AtlasNode] | None:
        def visit(node: AtlasNode, path: list[AtlasNode]) -> list[AtlasNode] | None:
            current_path = [*path, node]
            if predicate(node):
                return current_path
            for child in node.children:
                found = visit(child, current_path)
                if found is not None:
                    return found
            return None

        return visit(self.root, [])

    def find_region(self, region_id: str) -> AtlasNode | None:
        path = self._find_path(lambda node: node.region_id == region_id)
        return None if path is None else path[-1]

    def find_region_by_geometry(self, x: int, y: int, size: int) -> AtlasNode | None:
        path = self._find_path(
            lambda node: node.x == x and node.y == y and node.size == size
        )
        return None if path is None else path[-1]

    def get_parent(self, region_id: str) -> AtlasNode | None:
        node = self.find_region(region_id)
        if node is None or node.parent_region_id is None:
            return None
        return self.find_region(node.parent_region_id)

    def get_children(self, region_id: str) -> tuple[AtlasNode, ...]:
        node = self.find_region(region_id)
        return () if node is None else node.children

    def get_current_leaf_regions(
        self,
        region_id: str | None = None,
    ) -> tuple[AtlasNode, ...]:
        node = self.root if region_id is None else self.find_region(region_id)
        return () if node is None else tuple(node.iter_leaves())

    def find_node(self, allocation_id: str) -> AtlasNode | None:
        path = self._find_path(
            lambda node: (
                node.state is NodeState.OCCUPIED
                and node.allocation_id == allocation_id
            )
        )
        return None if path is None else path[-1]

    def find_owner_regions(self, allocation_id: str) -> tuple[AtlasNode, ...]:
        return tuple(
            node
            for node in self.root.iter_leaves()
            if (
                node.state is NodeState.OCCUPIED
                and node.allocation_id == allocation_id
            )
        )

    def get_descendant_status(self, region_id: str) -> RegionStatus | None:
        node = self.find_region(region_id)
        if node is None:
            return None
        if node.is_leaf:
            if node.error_message:
                return RegionStatus.ERROR
            if node.state is NodeState.OCCUPIED and node.locked:
                return RegionStatus.LOCKED
            if node.state is NodeState.OCCUPIED:
                return RegionStatus.OCCUPIED
            return RegionStatus.FREE

        descendants = tuple(
            descendant
            for child in node.children
            for descendant in child.iter_nodes()
        )
        if node.error_message or any(child.error_message for child in descendants):
            return RegionStatus.ERROR_DESCENDANT
        if any(
            child.state is NodeState.OCCUPIED and child.locked
            for child in descendants
        ):
            return RegionStatus.LOCKED_DESCENDANT
        if any(child.state is NodeState.OCCUPIED for child in descendants):
            return RegionStatus.OCCUPIED_DESCENDANT
        return RegionStatus.FREE

    def _request_failure(
        self,
        request: AllocationRequest,
        code: str,
        detail: str,
    ) -> AllocationResult:
        return AllocationResult(
            success=False,
            failure=AllocationFailure(
                allocation_id=request.allocation_id,
                requested_size=request.size,
                code=code,
                message=detail,
            ),
        )

    @staticmethod
    def _region_failure(
        region_id: str,
        code: str,
        message: str,
    ) -> RegionOperationResult:
        return RegionOperationResult(
            success=False,
            region_id=region_id,
            failure=RegionOperationFailure(region_id, code, message),
        )

    def _validate_request(
        self,
        request: AllocationRequest,
    ) -> AllocationResult | None:
        if not request.allocation_id:
            return self._request_failure(
                request,
                "EMPTY_ALLOCATION_ID",
                "Allocation identifier cannot be empty.",
            )
        if self.find_node(request.allocation_id) is not None:
            return self._request_failure(
                request,
                "DUPLICATE_ALLOCATION_ID",
                f"Allocation identifier '{request.allocation_id}' already exists.",
            )
        if not _is_power_of_two(request.size):
            return self._request_failure(
                request,
                "INVALID_SIZE",
                f"Cannot allocate {request.size}x{request.size} region: "
                "requested size must be a power of two.",
            )
        if request.size < self.minimum_size or request.size > self.atlas_size:
            return self._request_failure(
                request,
                "SIZE_OUT_OF_RANGE",
                f"Cannot allocate {request.size}x{request.size} region: "
                f"valid range is {self.minimum_size}..{self.atlas_size} pixels.",
            )
        return None

    def _select_available_node(self, requested_size: int) -> AtlasNode | None:
        candidates = []

        def visit(node: AtlasNode) -> bool:
            child_free = tuple(visit(child) for child in node.children)
            unowned = (
                not node.error_message
                and not node.locked
                and node.allocation_id is None
            )
            leaf_free = (
                unowned
                and node.state is NodeState.FREE
                and node.is_leaf
            )
            subtree_free = (
                unowned
                and node.state is NodeState.SPLIT
                and len(child_free) == 4
                and all(child_free)
            )
            if node.size >= requested_size and (leaf_free or subtree_free):
                candidates.append(node)
            return leaf_free or subtree_free

        # Compute free-subtree state once per node. The previous candidate
        # scan recursively re-walked descendants for every split node.
        visit(self.root)
        if not candidates:
            return None

        exact = [node for node in candidates if node.size == requested_size]
        if exact:
            return min(exact, key=lambda node: (node.y, node.x, node.region_id))
        return min(
            candidates,
            key=lambda node: (node.size, node.y, node.x, node.region_id),
        )

    @staticmethod
    def _occupy_node(
        node: AtlasNode,
        allocation_id: str,
        owner_type: str,
        owner_label: str,
        locked: bool,
    ) -> None:
        node.state = NodeState.OCCUPIED
        node.allocation_id = allocation_id
        node.owner_type = owner_type
        node.owner_label = owner_label
        node.locked = locked
        node.error_message = ""

    def _allocate_in_place(self, request: AllocationRequest) -> AllocationResult:
        invalid = self._validate_request(request)
        if invalid is not None:
            return invalid

        node = self._select_available_node(request.size)
        if node is None:
            return self._request_failure(
                request,
                "NO_FITTING_REGION",
                f"Cannot allocate {request.size}x{request.size} region: "
                "atlas capacity or fragmentation prevents placement.",
            )

        if node.state is NodeState.SPLIT:
            self._collapse_node(node)

        while node.size > request.size:
            if not node.split(self.minimum_size):
                return self._request_failure(
                    request,
                    "SUBDIVISION_FAILED",
                    f"Cannot subdivide {node.size}x{node.size} region to "
                    f"{request.size}x{request.size}.",
                )
            node = node.children[0]

        self._occupy_node(
            node,
            request.allocation_id,
            request.owner_type,
            request.owner_label,
            False,
        )
        return AllocationResult(success=True, allocation=self._node_to_rect(node))

    def allocate(self, request: AllocationRequest) -> AllocationResult:
        """Transactionally allocate one automatic exact-size request."""
        candidate = self.clone()
        result = candidate._allocate_in_place(request)
        if not result.success:
            return result
        errors = candidate.validate_invariants()
        if errors:
            return self._request_failure(
                request,
                "INVALID_RESULT",
                errors[0],
            )
        self.root = candidate.root
        return result

    def _reserve_in_place(self, allocation: AllocationRect) -> AllocationResult:
        request = AllocationRequest(
            allocation_id=allocation.allocation_id,
            size=allocation.width,
            owner_type=allocation.owner_type,
            owner_label=allocation.owner_label,
        )
        invalid = self._validate_request(request)
        if invalid is not None:
            return invalid
        if allocation.width != allocation.height:
            return self._request_failure(
                request,
                "INVALID_LOCKED_SIZE",
                "Reserved allocation must be square.",
            )
        if (
            allocation.x < 0
            or allocation.y < 0
            or allocation.x + allocation.width > self.atlas_size
            or allocation.y + allocation.height > self.atlas_size
        ):
            return self._request_failure(
                request,
                "LOCKED_OUT_OF_BOUNDS",
                f"Locked allocation '{allocation.allocation_id}' lies outside "
                "the atlas.",
            )
        if allocation.x % allocation.width or allocation.y % allocation.height:
            return self._request_failure(
                request,
                "LOCKED_MISALIGNED",
                f"Locked allocation '{allocation.allocation_id}' is not aligned "
                f"to its {allocation.width}px hierarchical grid.",
            )

        node = self.root
        while node.size > allocation.width:
            if node.state is NodeState.OCCUPIED:
                return self._request_failure(
                    request,
                    "LOCKED_CONFLICT",
                    f"Locked allocation '{allocation.allocation_id}' conflicts "
                    "with an occupied region.",
                )
            if node.state is NodeState.FREE and not node.split(self.minimum_size):
                return self._request_failure(
                    request,
                    "SUBDIVISION_FAILED",
                    f"Cannot reach locked allocation '{allocation.allocation_id}' "
                    "through hierarchical subdivision.",
                )
            if node.state is not NodeState.SPLIT:
                return self._request_failure(
                    request,
                    "LOCKED_CONFLICT",
                    f"Locked allocation '{allocation.allocation_id}' conflicts "
                    "with the current hierarchy.",
                )

            half = node.size // 2
            right = allocation.x >= node.x + half
            top = allocation.y >= node.y + half
            child_index = (2 if top else 0) + (1 if right else 0)
            node = node.children[child_index]

        if node.state is NodeState.SPLIT and self._subtree_is_completely_free(node):
            self._collapse_node(node)
        if node.state is not NodeState.FREE or not node.is_leaf:
            return self._request_failure(
                request,
                "LOCKED_CONFLICT",
                f"Locked allocation '{allocation.allocation_id}' conflicts with "
                "an occupied or subdivided region.",
            )
        if allocation.region_id and allocation.region_id != node.region_id:
            return self._request_failure(
                request,
                "LOCKED_REGION_ID_MISMATCH",
                f"Locked allocation '{allocation.allocation_id}' region identity "
                "does not match its pixel geometry.",
            )

        self._occupy_node(
            node,
            allocation.allocation_id,
            allocation.owner_type,
            allocation.owner_label,
            allocation.locked,
        )
        return AllocationResult(success=True, allocation=self._node_to_rect(node))

    def reserve(self, allocation: AllocationRect) -> AllocationResult:
        """Transactionally reserve exact hierarchical pixel coordinates."""
        candidate = self.clone()
        result = candidate._reserve_in_place(allocation)
        if not result.success:
            return result
        errors = candidate.validate_invariants()
        if errors:
            request = AllocationRequest(
                allocation_id=allocation.allocation_id,
                size=allocation.width,
                owner_type=allocation.owner_type,
                owner_label=allocation.owner_label,
            )
            return self._request_failure(
                request,
                "INVALID_RESULT",
                errors[0],
            )
        self.root = candidate.root
        return result

    def _collapse_after_free(self, path: list[AtlasNode]) -> None:
        freed_node = path[-1]
        if freed_node.size > self.default_cell_size:
            self._restore_default_grid_in_free_branch(freed_node)

        for parent in reversed(path[:-1]):
            if parent.size > self.default_cell_size:
                continue
            if parent.state is NodeState.SPLIT and all(
                self._subtree_is_completely_free(child)
                for child in parent.children
            ):
                self._collapse_node(parent)

    def deallocate(self, allocation_id: str) -> bool:
        """Free an unlocked allocation and perform automatic safe collapse."""
        if not allocation_id:
            return False
        path = self._find_path(
            lambda node: (
                node.state is NodeState.OCCUPIED
                and node.allocation_id == allocation_id
            )
        )
        if path is None or path[-1].locked:
            return False
        self._clear_occupied_node(path[-1])
        self._collapse_after_free(path)
        return True

    def split_region(self, region_id: str) -> RegionOperationResult:
        """Transactionally split one free leaf region."""
        candidate = self.clone()
        node = candidate.find_region(region_id)
        if node is None:
            return self._region_failure(region_id, "REGION_NOT_FOUND", "Region not found.")
        if node.state is NodeState.OCCUPIED:
            return self._region_failure(
                region_id,
                "OCCUPIED_REGION",
                "Cannot split occupied region.",
            )
        if node.state is NodeState.SPLIT or not node.is_leaf:
            return self._region_failure(
                region_id,
                "ALREADY_SPLIT",
                "Cannot split region: region is already split.",
            )
        if node.error_message:
            return self._region_failure(
                region_id,
                "REGION_ERROR",
                "Cannot split region while it contains an error or conflict.",
            )
        if node.size <= candidate.minimum_size:
            return self._region_failure(
                region_id,
                "MINIMUM_SIZE_REACHED",
                "Cannot split region: minimum cell size reached.",
            )
        if not node.split(candidate.minimum_size):
            return self._region_failure(
                region_id,
                "SPLIT_FAILED",
                "Cannot split region.",
            )

        errors = candidate.validate_invariants()
        if errors:
            return self._region_failure(region_id, "INVALID_RESULT", errors[0])
        child_ids = tuple(child.region_id for child in node.children)
        self.root = candidate.root
        return RegionOperationResult(
            success=True,
            region_id=region_id,
            affected_region_ids=child_ids,
        )

    def merge_region(self, region_id: str) -> RegionOperationResult:
        """Transactionally merge a completely free split subtree."""
        candidate = self.clone()
        node = candidate.find_region(region_id)
        if node is None:
            return self._region_failure(region_id, "REGION_NOT_FOUND", "Region not found.")
        if node.state is not NodeState.SPLIT or len(node.children) != 4:
            return self._region_failure(
                region_id,
                "NOT_SPLIT",
                "Cannot merge region: region is not split into four children.",
            )

        status = candidate.get_descendant_status(region_id)
        if status is RegionStatus.ERROR_DESCENDANT:
            return self._region_failure(
                region_id,
                "ERROR_DESCENDANT",
                "Cannot merge region: a descendant contains an error or conflict.",
            )
        if status is RegionStatus.LOCKED_DESCENDANT:
            return self._region_failure(
                region_id,
                "LOCKED_DESCENDANT",
                "Cannot merge region: a descendant allocation is locked.",
            )
        if status is RegionStatus.OCCUPIED_DESCENDANT:
            return self._region_failure(
                region_id,
                "OCCUPIED_DESCENDANT",
                "Cannot merge region: a descendant is occupied.",
            )
        if not candidate._subtree_is_completely_free(node):
            return self._region_failure(
                region_id,
                "NOT_COLLAPSIBLE",
                "Cannot merge region: descendant structure is not completely free.",
            )

        affected = tuple(child.region_id for child in node.children)
        candidate._collapse_node(node)
        errors = candidate.validate_invariants()
        if errors:
            return self._region_failure(region_id, "INVALID_RESULT", errors[0])
        self.root = candidate.root
        return RegionOperationResult(
            success=True,
            region_id=region_id,
            affected_region_ids=affected,
        )

    def reserve_region(
        self,
        region_id: str,
        owner_id: str,
        *,
        owner_type: str = "OBJECT",
        owner_label: str = "",
        locked: bool = False,
    ) -> RegionOperationResult:
        """Transactionally assign one owner to one exact free leaf."""
        if not owner_id:
            return self._region_failure(
                region_id,
                "EMPTY_OWNER_ID",
                "Allocation owner identifier cannot be empty.",
            )
        if self.find_owner_regions(owner_id):
            return self._region_failure(
                region_id,
                "OWNER_ALREADY_ALLOCATED",
                f"Owner '{owner_id}' already owns a region.",
            )

        candidate = self.clone()
        node = candidate.find_region(region_id)
        if node is None:
            return self._region_failure(region_id, "REGION_NOT_FOUND", "Region not found.")
        if node.state is NodeState.SPLIT or not node.is_leaf:
            return self._region_failure(
                region_id,
                "REGION_IS_SPLIT",
                "Cannot reserve a split region.",
            )
        if node.state is NodeState.OCCUPIED:
            return self._region_failure(
                region_id,
                "REGION_OCCUPIED",
                "Cannot reserve region: region is already occupied.",
            )
        if node.error_message:
            return self._region_failure(
                region_id,
                "REGION_ERROR",
                "Cannot reserve region while it contains an error or conflict.",
            )

        candidate._occupy_node(node, owner_id, owner_type, owner_label, locked)
        errors = candidate.validate_invariants()
        if errors:
            return self._region_failure(region_id, "INVALID_RESULT", errors[0])
        allocation = candidate._node_to_rect(node)
        self.root = candidate.root
        return RegionOperationResult(
            success=True,
            region_id=region_id,
            affected_region_ids=(region_id,),
            allocation=allocation,
            effective_size=node.size,
        )

    def place_owner_at_region(
        self,
        owner_id: str,
        target_region_id: str,
        requested_size: int,
        *,
        hint_x: int | None = None,
        hint_y: int | None = None,
        owner_type: str = "OBJECT",
        owner_label: str = "",
    ) -> RegionOperationResult:
        """Atomically place one owner at a canonical size near a free leaf.

        ``target_region_id`` identifies the clicked FREE leaf. The optional
        pixel hint selects the canonical requested-size cell containing the
        click when the selected leaf is larger than ``requested_size``.
        """
        if not owner_id:
            return self._region_failure(
                target_region_id,
                "EMPTY_OWNER_ID",
                "Allocation owner identifier cannot be empty.",
            )
        if not _is_power_of_two(requested_size):
            return self._region_failure(
                target_region_id,
                "INVALID_SIZE",
                "Requested allocation size must be a power of two.",
            )
        if (
            requested_size < self.minimum_size
            or requested_size > self.atlas_size
        ):
            return self._region_failure(
                target_region_id,
                "SIZE_OUT_OF_RANGE",
                f"Requested allocation size must be within "
                f"{self.minimum_size}..{self.atlas_size} pixels.",
            )

        source_regions = self.find_owner_regions(owner_id)
        if len(source_regions) > 1:
            return self._region_failure(
                target_region_id,
                "DUPLICATE_OWNER",
                f"Owner '{owner_id}' owns multiple regions.",
            )
        source = source_regions[0] if source_regions else None
        if source is not None and source.locked:
            return self._region_failure(
                target_region_id,
                "ALLOCATION_LOCKED",
                "Object allocation is locked.",
            )

        target = self.find_region(target_region_id)
        if target is None:
            return self._region_failure(
                target_region_id,
                "REGION_NOT_FOUND",
                "Target region not found.",
            )
        if target.state is NodeState.SPLIT or not target.is_leaf:
            return self._region_failure(
                target_region_id,
                "REGION_IS_SPLIT",
                "Target region is not a leaf.",
            )
        if target.state is NodeState.OCCUPIED:
            return self._region_failure(
                target_region_id,
                "REGION_OCCUPIED",
                "Region is already occupied.",
            )
        if target.error_message:
            return self._region_failure(
                target_region_id,
                "REGION_ERROR",
                "Target region has an unresolved conflict.",
            )

        point_x = target.x + target.size // 2 if hint_x is None else int(hint_x)
        point_y = target.y + target.size // 2 if hint_y is None else int(hint_y)
        if not (
            target.x <= point_x < target.x + target.size
            and target.y <= point_y < target.y + target.size
        ):
            return self._region_failure(
                target_region_id,
                "HINT_OUTSIDE_TARGET",
                "Placement location is outside the selected region.",
            )

        target_x = (point_x // requested_size) * requested_size
        target_y = (point_y // requested_size) * requested_size
        if requested_size >= target.size:
            canonical = self.find_region_by_geometry(
                target_x,
                target_y,
                requested_size,
            )
            if canonical is None or not self._subtree_is_completely_free(canonical):
                return self._region_failure(
                    target_region_id,
                    "TARGET_SUBTREE_NOT_FREE",
                    "Cannot form the requested region without disturbing "
                    "occupied, locked, conflicted, or invalid hierarchy state.",
                )

        candidate = self.clone()
        source_region_id = ""
        if source is not None:
            source_path = candidate._find_path(
                lambda node: (
                    node.state is NodeState.OCCUPIED
                    and node.allocation_id == owner_id
                )
            )
            if source_path is None:
                return self._region_failure(
                    target_region_id,
                    "CANDIDATE_MISMATCH",
                    "Unable to construct placement candidate.",
                )
            source_region_id = source_path[-1].region_id
            candidate._clear_occupied_node(source_path[-1])
            candidate._collapse_after_free(source_path)

        reservation = candidate._reserve_in_place(
            AllocationRect(
                allocation_id=owner_id,
                x=target_x,
                y=target_y,
                width=requested_size,
                height=requested_size,
                owner_type=owner_type,
                owner_label=owner_label,
            )
        )
        if not reservation.success or reservation.allocation is None:
            message = (
                reservation.failure.message
                if reservation.failure is not None
                else "Could not form the requested region safely."
            )
            return self._region_failure(
                target_region_id,
                "PLACEMENT_FAILED",
                message,
            )

        errors = candidate.validate_invariants()
        if errors:
            return self._region_failure(
                target_region_id,
                "INVALID_RESULT",
                errors[0],
            )
        rectangle = reservation.allocation
        affected = tuple(
            dict.fromkeys(
                item
                for item in (
                    source_region_id,
                    target_region_id,
                    rectangle.region_id,
                )
                if item
            )
        )
        self.root = candidate.root
        return RegionOperationResult(
            success=True,
            region_id=rectangle.region_id,
            source_region_id=source_region_id,
            affected_region_ids=affected,
            allocation=rectangle,
            effective_size=rectangle.width,
        )

    def free_region(self, region_id: str) -> RegionOperationResult:
        """Transactionally free one unlocked occupied leaf by stable region ID."""
        candidate = self.clone()
        path = candidate._find_path(lambda node: node.region_id == region_id)
        if path is None:
            return self._region_failure(region_id, "REGION_NOT_FOUND", "Region not found.")
        node = path[-1]
        if node.state is not NodeState.OCCUPIED:
            return self._region_failure(
                region_id,
                "REGION_NOT_OCCUPIED",
                "Cannot free region: region is not occupied.",
            )
        if node.locked:
            return self._region_failure(
                region_id,
                "ALLOCATION_LOCKED",
                "Object allocation is locked.",
            )

        candidate._clear_occupied_node(node)
        candidate._collapse_after_free(path)
        errors = candidate.validate_invariants()
        if errors:
            return self._region_failure(region_id, "INVALID_RESULT", errors[0])
        self.root = candidate.root
        return RegionOperationResult(
            success=True,
            region_id=region_id,
            affected_region_ids=(region_id,),
        )

    def move_owner(
        self,
        owner_id: str,
        target_region_id: str,
    ) -> RegionOperationResult:
        """Transactionally move one unlocked owner to an exact free leaf."""
        source_regions = self.find_owner_regions(owner_id)
        if not source_regions:
            return self._region_failure(
                target_region_id,
                "OWNER_NOT_ALLOCATED",
                f"Owner '{owner_id}' does not own a region.",
            )
        if len(source_regions) != 1:
            return self._region_failure(
                target_region_id,
                "DUPLICATE_OWNER",
                f"Owner '{owner_id}' owns multiple regions.",
            )
        source = source_regions[0]
        if source.locked:
            return self._region_failure(
                target_region_id,
                "ALLOCATION_LOCKED",
                "Object allocation is locked.",
            )
        if source.region_id == target_region_id:
            return RegionOperationResult(
                success=True,
                region_id=target_region_id,
                source_region_id=source.region_id,
                affected_region_ids=(source.region_id,),
                allocation=self._node_to_rect(source),
                effective_size=source.size,
            )

        target = self.find_region(target_region_id)
        if target is None:
            return self._region_failure(
                target_region_id,
                "REGION_NOT_FOUND",
                "Target region not found.",
            )
        if target.state is NodeState.SPLIT or not target.is_leaf:
            return self._region_failure(
                target_region_id,
                "REGION_IS_SPLIT",
                "Cannot move to a split region.",
            )
        if target.state is NodeState.OCCUPIED:
            return self._region_failure(
                target_region_id,
                "REGION_OCCUPIED",
                "Cannot move allocation: target region is occupied.",
            )
        if target.error_message:
            return self._region_failure(
                target_region_id,
                "REGION_ERROR",
                "Cannot move allocation into a region with an error or conflict.",
            )

        candidate = self.clone()
        source_path = candidate._find_path(
            lambda node: (
                node.state is NodeState.OCCUPIED
                and node.allocation_id == owner_id
            )
        )
        candidate_target = candidate.find_region(target_region_id)
        if source_path is None or candidate_target is None:
            return self._region_failure(
                target_region_id,
                "CANDIDATE_MISMATCH",
                "Unable to construct move candidate.",
            )
        candidate_source = source_path[-1]
        source_region_id = candidate_source.region_id
        owner_type = candidate_source.owner_type
        owner_label = candidate_source.owner_label

        candidate._clear_occupied_node(candidate_source)
        candidate._occupy_node(
            candidate_target,
            owner_id,
            owner_type,
            owner_label,
            False,
        )
        candidate._collapse_after_free(source_path)

        errors = candidate.validate_invariants()
        if errors:
            return self._region_failure(target_region_id, "INVALID_RESULT", errors[0])
        committed_target = candidate.find_node(owner_id)
        if committed_target is None:
            return self._region_failure(
                target_region_id,
                "INVALID_RESULT",
                "Moved allocation is missing from the candidate layout.",
            )

        allocation = candidate._node_to_rect(committed_target)
        self.root = candidate.root
        return RegionOperationResult(
            success=True,
            region_id=committed_target.region_id,
            source_region_id=source_region_id,
            affected_region_ids=(source_region_id, committed_target.region_id),
            allocation=allocation,
            effective_size=committed_target.size,
        )

    def set_region_locked(
        self,
        region_id: str,
        locked: bool,
    ) -> RegionOperationResult:
        """Transactionally set lock state on one occupied leaf region."""
        candidate = self.clone()
        node = candidate.find_region(region_id)
        if node is None:
            return self._region_failure(
                region_id,
                "REGION_NOT_FOUND",
                "Region not found.",
            )
        if node.state is not NodeState.OCCUPIED or not node.is_leaf:
            return self._region_failure(
                region_id,
                "REGION_NOT_OCCUPIED",
                "Only an occupied leaf region can be locked or unlocked.",
            )

        node.locked = bool(locked)
        errors = candidate.validate_invariants()
        if errors:
            return self._region_failure(region_id, "INVALID_RESULT", errors[0])
        allocation = candidate._node_to_rect(node)
        self.root = candidate.root
        return RegionOperationResult(
            success=True,
            region_id=region_id,
            affected_region_ids=(region_id,),
            allocation=allocation,
            effective_size=node.size,
        )

    def mark_region_error(self, region_id: str, message: str) -> bool:
        node = self.find_region(region_id)
        if node is None:
            return False
        node.error_message = message
        return True

    def clear_region_error(self, region_id: str) -> bool:
        node = self.find_region(region_id)
        if node is None:
            return False
        node.error_message = ""
        return True

    @staticmethod
    def _node_to_rect(node: AtlasNode) -> AllocationRect:
        if node.allocation_id is None:
            raise ValueError("Occupied nodes must have an allocation identifier")
        return AllocationRect(
            allocation_id=node.allocation_id,
            x=node.x,
            y=node.y,
            width=node.size,
            height=node.size,
            owner_type=node.owner_type,
            owner_label=node.owner_label,
            locked=node.locked,
            region_id=node.region_id,
        )

    def allocations(self) -> tuple[AllocationRect, ...]:
        """Return allocations ordered by deterministic tree traversal."""
        return tuple(
            self._node_to_rect(node)
            for node in self.root.iter_leaves()
            if node.state is NodeState.OCCUPIED
        )

    def validate_invariants(self) -> tuple[str, ...]:
        """Validate hierarchy, geometry, ownership, and lock invariants."""
        errors: list[str] = []
        region_ids: set[str] = set()
        owner_ids: set[str] = set()

        try:
            self._validate_configuration(
                self.atlas_size,
                self.minimum_size,
                self.default_cell_size,
            )
        except ValueError as error:
            errors.append(str(error))

        if (
            self.root.region_id != ROOT_REGION_ID
            or self.root.parent_region_id is not None
            or self.root.x != 0
            or self.root.y != 0
            or self.root.size != self.atlas_size
        ):
            errors.append("Root region geometry or identity is invalid")

        def visit(node: AtlasNode) -> None:
            if node.region_id in region_ids:
                errors.append(f"Duplicate region ID: {node.region_id}")
            region_ids.add(node.region_id)

            if (
                node.x < 0
                or node.y < 0
                or node.x + node.size > self.atlas_size
                or node.y + node.size > self.atlas_size
            ):
                errors.append(f"Region {node.region_id} is outside the atlas")
            if not _is_power_of_two(node.size) or node.size < self.minimum_size:
                errors.append(f"Region {node.region_id} has invalid size {node.size}")

            if node.state is NodeState.FREE:
                if not node.is_leaf:
                    errors.append(f"Free region {node.region_id} has children")
                if node.allocation_id is not None:
                    errors.append(f"Free region {node.region_id} owns an allocation")
                if node.locked:
                    errors.append(f"Free region {node.region_id} is locked")
            elif node.state is NodeState.OCCUPIED:
                if not node.is_leaf:
                    errors.append(f"Occupied region {node.region_id} has children")
                if not node.allocation_id:
                    errors.append(f"Occupied region {node.region_id} has no owner")
                elif node.allocation_id in owner_ids:
                    errors.append(f"Owner {node.allocation_id} owns multiple regions")
                else:
                    owner_ids.add(node.allocation_id)
            elif node.state is NodeState.SPLIT:
                if len(node.children) != 4:
                    errors.append(f"Split region {node.region_id} does not have four children")
                if node.allocation_id is not None:
                    errors.append(f"Split region {node.region_id} directly owns an allocation")
                if node.locked:
                    errors.append(f"Split region {node.region_id} is directly locked")

                half = node.size // 2
                expected = (
                    (node.x, node.y),
                    (node.x + half, node.y),
                    (node.x, node.y + half),
                    (node.x + half, node.y + half),
                )
                for index, child in enumerate(node.children):
                    expected_id = f"{node.region_id}.{index}"
                    if child.region_id != expected_id:
                        errors.append(
                            f"Child region ID {child.region_id} should be {expected_id}"
                        )
                    if child.parent_region_id != node.region_id:
                        errors.append(f"Child {child.region_id} has invalid parent ID")
                    if (
                        child.x,
                        child.y,
                        child.size,
                    ) != (*expected[index], half):
                        errors.append(f"Child {child.region_id} has invalid geometry")
                    visit(child)

        visit(self.root)
        for issue in validate_non_overlapping(self.allocations()):
            errors.append(issue.message)
        return tuple(errors)

    @staticmethod
    def _node_to_state(node: AtlasNode) -> dict:
        return {
            "region_id": node.region_id,
            "parent_region_id": node.parent_region_id,
            "x": node.x,
            "y": node.y,
            "size": node.size,
            "state": node.state.value,
            "allocation_id": node.allocation_id,
            "owner_type": node.owner_type,
            "owner_label": node.owner_label,
            "locked": node.locked,
            "error_message": node.error_message,
            "children": [
                HierarchicalAtlasAllocator._node_to_state(child)
                for child in node.children
            ],
        }

    @staticmethod
    def _node_from_state(state: dict) -> AtlasNode:
        node = AtlasNode(
            region_id=state["region_id"],
            parent_region_id=state.get("parent_region_id"),
            x=int(state["x"]),
            y=int(state["y"]),
            size=int(state["size"]),
            state=NodeState(state["state"]),
            allocation_id=state.get("allocation_id"),
            owner_type=state.get("owner_type", "OBJECT"),
            owner_label=state.get("owner_label", ""),
            locked=bool(state.get("locked", False)),
            error_message=state.get("error_message", ""),
        )
        node.children = tuple(
            HierarchicalAtlasAllocator._node_from_state(child)
            for child in state.get("children", ())
        )
        return node

    def to_state_dict(self) -> dict:
        return {
            "version": REGION_STATE_VERSION,
            "atlas_size": self.atlas_size,
            "default_cell_size": self.default_cell_size,
            "minimum_size": self.minimum_size,
            "root": self._node_to_state(self.root),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_state_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_state_dict(cls, state: dict) -> "HierarchicalAtlasAllocator":
        try:
            if int(state.get("version", 0)) != REGION_STATE_VERSION:
                raise ValueError("Unsupported region-state version")
            atlas_size = int(state["atlas_size"])
            minimum_size = int(state["minimum_size"])
            default_cell_size = int(state["default_cell_size"])
            cls._validate_configuration(atlas_size, minimum_size, default_cell_size)

            allocator = cls.__new__(cls)
            allocator.atlas_size = atlas_size
            allocator.minimum_size = minimum_size
            allocator.default_cell_size = default_cell_size
            allocator.root = cls._node_from_state(state["root"])
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            if isinstance(error, ValueError) and str(error).startswith("Unsupported"):
                raise
            raise ValueError("Malformed region state") from error
        errors = allocator.validate_invariants()
        if errors:
            raise ValueError(f"Invalid region state: {errors[0]}")
        return allocator

    @classmethod
    def from_json(cls, serialized: str) -> "HierarchicalAtlasAllocator":
        try:
            state = json.loads(serialized)
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError("Invalid serialized region state") from error
        return cls.from_state_dict(state)

    def clone(self) -> "HierarchicalAtlasAllocator":
        return self.from_state_dict(self.to_state_dict())

    @classmethod
    def pack_requests(
        cls,
        atlas_size: int,
        minimum_size: int,
        requests: Iterable[AllocationRequest],
        default_cell_size: int | None = None,
    ) -> PackResult:
        """Pack requests largest-first into a fresh region hierarchy."""
        allocator = cls(atlas_size, minimum_size, default_cell_size)
        ordered_requests = sorted(
            requests,
            key=lambda request: (-request.size, request.allocation_id),
        )

        failures: list[AllocationFailure] = []
        for request in ordered_requests:
            result = allocator.allocate(request)
            if not result.success and result.failure is not None:
                failures.append(result.failure)

        return PackResult(
            success=not failures,
            allocations=allocator.allocations(),
            failures=tuple(failures),
            region_state_json=allocator.to_json() if not failures else "",
        )


def pack_with_fixed_allocations(
    atlas_size: int,
    minimum_size: int,
    movable_requests: Iterable[AllocationRequest],
    fixed_allocations: Iterable[AllocationRect],
    default_cell_size: int | None = None,
    progress_callback=None,
) -> PackResult:
    """Build a candidate while preserving every fixed rectangle and lock flag."""
    fixed = tuple(fixed_allocations)
    try:
        allocator = HierarchicalAtlasAllocator(
            atlas_size,
            minimum_size,
            default_cell_size,
        )
    except ValueError as error:
        return PackResult(
            success=False,
            failures=(
                AllocationFailure(
                    allocation_id="",
                    requested_size=0,
                    code="INVALID_ALLOCATOR_CONFIGURATION",
                    message=str(error),
                ),
            ),
        )

    fixed_failures = validate_locked_allocations(
        fixed,
        atlas_size,
        minimum_size,
    )
    if fixed_failures:
        return PackResult(
            success=False,
            allocations=fixed,
            failures=fixed_failures,
        )

    failures: list[AllocationFailure] = []
    ordered_fixed = tuple(sorted(
        fixed,
        key=lambda item: (-item.width, item.allocation_id),
    ))
    ordered_requests = tuple(sorted(
        movable_requests,
        key=lambda request: (-request.size, request.allocation_id),
    ))
    progress_total = len(ordered_fixed) + len(ordered_requests)
    progress_done = 0

    for rect in ordered_fixed:
        # The allocator is already a private, uncommitted batch candidate.
        # Per-item clone/validation would repeat the entire growing tree.
        result = allocator._reserve_in_place(rect)
        if not result.success and result.failure is not None:
            failures.append(result.failure)
        progress_done += 1
        if progress_callback is not None:
            try:
                progress_callback(
                    progress_done,
                    progress_total,
                    f"Preserved {rect.owner_label or rect.allocation_id}",
                )
            except Exception:
                pass

    if failures:
        return PackResult(
            success=False,
            allocations=allocator.allocations(),
            failures=tuple(failures),
        )

    for request in ordered_requests:
        result = allocator._allocate_in_place(request)
        if not result.success and result.failure is not None:
            failures.append(result.failure)
        progress_done += 1
        if progress_callback is not None:
            try:
                progress_callback(
                    progress_done,
                    progress_total,
                    f"Packed {request.owner_label or request.allocation_id}",
                )
            except Exception:
                pass

    allocations = allocator.allocations()
    for issue in validate_non_overlapping(allocations):
        failures.append(
            AllocationFailure(
                allocation_id=issue.second_allocation_id,
                requested_size=0,
                code="INTERNAL_OVERLAP",
                message=issue.message,
            )
        )
    for error in allocator.validate_invariants():
        failures.append(
            AllocationFailure(
                allocation_id="",
                requested_size=0,
                code="INTERNAL_INVARIANT",
                message=error,
            )
        )

    return PackResult(
        success=not failures,
        allocations=allocations,
        failures=tuple(failures),
        region_state_json=allocator.to_json() if not failures else "",
    )


def repack_with_locked(
    atlas_size: int,
    minimum_size: int,
    unlocked_requests: Iterable[AllocationRequest],
    locked_allocations: Iterable[AllocationRect],
    default_cell_size: int | None = None,
) -> PackResult:
    """Compatibility helper preserving every locked rectangle exactly."""
    return pack_with_fixed_allocations(
        atlas_size,
        minimum_size,
        unlocked_requests,
        locked_allocations,
        default_cell_size=default_cell_size,
    )
