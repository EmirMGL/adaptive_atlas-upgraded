"""Blender-light statistics and preflight checks for an atlas project."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.allocation_models import NodeState
from ..core.allocator import HierarchicalAtlasAllocator
from ..core.constants import available_requested_resolutions
from ..utils.validation import validate_project_settings


VALID_ALLOCATION_MODES = frozenset({"AUTO", "MANUAL"})
LEGACY_ALLOCATION_MODES = frozenset({"AUTOMATIC"})


@dataclass(frozen=True, slots=True)
class AtlasStatistics:
    atlas_width: int
    atlas_height: int
    allocated_pixel_area: int
    raw_free_pixel_area: int
    usage_percentage: float
    allocation_count: int
    locked_count: int
    largest_available_region: int
    warning_count: int
    has_conflicts: bool


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class AtlasValidationReport:
    issues: tuple[ValidationIssue, ...]

    @property
    def valid(self) -> bool:
        return not self.issues


def _walk_nodes(node):
    yield node
    for child in node.children:
        yield from _walk_nodes(child)


def _subtree_is_available(node) -> bool:
    if node.error_message or node.locked or node.allocation_id:
        return False
    if node.state is NodeState.FREE:
        return not node.children
    if node.state is not NodeState.SPLIT or len(node.children) != 4:
        return False
    return all(_subtree_is_available(child) for child in node.children)


def largest_available_region_size(allocator: HierarchicalAtlasAllocator) -> int:
    """Return the largest canonical square recoverable without moving owners."""
    return max(
        (
            node.size
            for node in _walk_nodes(allocator.root)
            if _subtree_is_available(node)
        ),
        default=0,
    )


def compute_atlas_statistics(
    allocator: HierarchicalAtlasAllocator,
) -> AtlasStatistics:
    allocations = allocator.allocations()
    allocated_area = sum(rect.area for rect in allocations)
    atlas_area = allocator.atlas_size * allocator.atlas_size
    warnings = tuple(
        node.error_message
        for node in _walk_nodes(allocator.root)
        if node.error_message
    )
    return AtlasStatistics(
        atlas_width=allocator.atlas_size,
        atlas_height=allocator.atlas_size,
        allocated_pixel_area=allocated_area,
        raw_free_pixel_area=max(0, atlas_area - allocated_area),
        usage_percentage=(100.0 * allocated_area / atlas_area),
        allocation_count=len(allocations),
        locked_count=sum(1 for rect in allocations if rect.locked),
        largest_available_region=largest_available_region_size(allocator),
        warning_count=len(warnings),
        has_conflicts=bool(warnings),
    )


def validate_atlas_project(
    scene,
    *,
    allow_legacy_modes: bool = False,
    allow_legacy_resolution: bool = False,
    allocator: HierarchicalAtlasAllocator | None = None,
) -> AtlasValidationReport:
    """Validate the hierarchy and object allocation metadata."""
    issues: list[ValidationIssue] = []
    project = scene.adaptive_atlas
    for message in validate_project_settings(
        int(project.atlas_size),
        int(project.default_cell_size),
        int(project.minimum_region_size),
    ):
        issues.append(ValidationIssue("PROJECT_SETTINGS", message))

    serialized = str(getattr(project, "region_state_json", "") or "")
    if serialized and allocator is None:
        try:
            allocator = HierarchicalAtlasAllocator.from_json(serialized)
        except (TypeError, ValueError) as error:
            issues.append(
                ValidationIssue(
                    "REGION_HIERARCHY",
                    f"Stored atlas region state is invalid: {error}",
                )
            )
        else:
            expected = (
                int(project.atlas_size),
                int(project.default_cell_size),
                int(project.minimum_region_size),
            )
            actual = (
                allocator.atlas_size,
                allocator.default_cell_size,
                allocator.minimum_size,
            )
            if actual != expected:
                issues.append(
                    ValidationIssue(
                        "PROJECT_HIERARCHY_MISMATCH",
                        "Stored hierarchy dimensions do not match project settings.",
                    )
                )
            for message in allocator.validate_invariants():
                issues.append(ValidationIssue("REGION_HIERARCHY", message))
    elif serialized and allocator is not None:
        expected = (
            int(project.atlas_size),
            int(project.default_cell_size),
            int(project.minimum_region_size),
        )
        actual = (
            allocator.atlas_size,
            allocator.default_cell_size,
            allocator.minimum_size,
        )
        if actual != expected:
            issues.append(
                ValidationIssue(
                    "PROJECT_HIERARCHY_MISMATCH",
                    "Stored hierarchy dimensions do not match project settings.",
                )
            )
        for message in allocator.validate_invariants():
            issues.append(ValidationIssue("REGION_HIERARCHY", message))
    elif bool(getattr(project, "initialized", False)):
        issues.append(
            ValidationIssue(
                "REGION_HIERARCHY",
                "Initialized atlas has no stored region hierarchy.",
            )
        )

    objects = tuple(
        obj
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and hasattr(obj, "adaptive_atlas")
    )
    by_owner: dict[str, list] = {}
    allowed_resolutions = set(
        available_requested_resolutions(
            int(project.atlas_size),
            int(project.minimum_region_size),
        )
    )
    allowed_modes = set(VALID_ALLOCATION_MODES)
    if allow_legacy_modes:
        allowed_modes.update(LEGACY_ALLOCATION_MODES)

    for obj in objects:
        data = obj.adaptive_atlas
        name = getattr(obj, "name", "<unnamed>")
        mode = str(getattr(data, "allocation_mode", "") or "")
        if mode not in allowed_modes:
            issues.append(
                ValidationIssue(
                    "ALLOCATION_MODE",
                    f"Object '{name}' has invalid Allocation Mode '{mode}'.",
                )
            )

        owner_id = str(getattr(data, "allocation_id", "") or "").strip()
        if owner_id:
            by_owner.setdefault(owner_id, []).append(obj)
        allocated = getattr(data, "allocation_state", "") == "ALLOCATED"
        enabled = bool(getattr(data, "enabled", False))
        locked = bool(getattr(data, "locked", False))
        requested = int(getattr(data, "requested_resolution", 0))
        if enabled or allocated:
            if requested <= 0 and not allow_legacy_resolution:
                issues.append(
                    ValidationIssue(
                        "REQUESTED_RESOLUTION",
                        f"Object '{name}' must use an explicit numeric resolution.",
                    )
                )
            elif requested > 0 and requested not in allowed_resolutions:
                issues.append(
                    ValidationIssue(
                        "REQUESTED_RESOLUTION",
                        f"Object '{name}' requests unsupported resolution {requested}.",
                    )
                )
        if allocated and not enabled:
            issues.append(
                ValidationIssue(
                    "PARTICIPATION",
                    f"Object '{name}' is allocated but Use in Atlas is disabled.",
                )
            )
        if locked and not allocated:
            issues.append(
                ValidationIssue(
                    "INVALID_LOCK",
                    f"Object '{name}' is locked without a valid allocation.",
                )
            )
        if not allocated:
            continue
        if not owner_id:
            issues.append(
                ValidationIssue(
                    "DUPLICATE_OWNERSHIP",
                    f"Allocated object '{name}' has no owner UUID.",
                )
            )
            continue

        rectangle = (
            int(data.assigned_x),
            int(data.assigned_y),
            int(data.assigned_width),
            int(data.assigned_height),
        )
        x, y, width, height = rectangle
        if (
            width <= 0
            or width != height
            or x < 0
            or y < 0
            or x + width > int(project.atlas_size)
            or y + height > int(project.atlas_size)
        ):
            issues.append(
                ValidationIssue(
                    "PIXEL_RECTANGLE",
                    f"Object '{name}' has an invalid assigned pixel rectangle.",
                )
            )
        if requested > 0 and requested != width:
            issues.append(
                ValidationIssue(
                    "REQUESTED_RESOLUTION",
                    f"Object '{name}' requested {requested} but owns {width}.",
                )
            )
        if allocator is None:
            continue
        node = allocator.find_region(str(data.assigned_region_id))
        if node is None:
            issues.append(
                ValidationIssue(
                    "OBJECT_REGION_MISMATCH",
                    f"Object '{name}' references a missing region.",
                )
            )
        elif (
            node.state is not NodeState.OCCUPIED
            or node.allocation_id != owner_id
            or (node.x, node.y, node.size, node.size) != rectangle
            or bool(node.locked) != locked
        ):
            issues.append(
                ValidationIssue(
                    "OBJECT_REGION_MISMATCH",
                    f"Object '{name}' metadata does not match its occupied region.",
                )
            )

    for owner_id, owners in by_owner.items():
        if len(owners) > 1:
            issues.append(
                ValidationIssue(
                    "DUPLICATE_OWNERSHIP",
                    f"Owner UUID '{owner_id}' is used by multiple mesh objects.",
                )
            )

    if allocator is not None:
        for rectangle in allocator.allocations():
            owners = by_owner.get(rectangle.allocation_id, ())
            if len(owners) != 1:
                issues.append(
                    ValidationIssue(
                        "OBJECT_REGION_MISMATCH",
                        f"Region '{rectangle.region_id}' does not resolve to exactly one object.",
                    )
                )
            else:
                data = owners[0].adaptive_atlas
                if (
                    not data.enabled
                    or data.allocation_state != "ALLOCATED"
                    or data.assigned_region_id != rectangle.region_id
                ):
                    issues.append(
                        ValidationIssue(
                            "OBJECT_REGION_MISMATCH",
                            f"Region '{rectangle.region_id}' owner metadata is not allocated consistently.",
                        )
                    )

    # Stable ordering makes reports and regression tests deterministic.
    unique = {
        (issue.code, issue.message): issue
        for issue in issues
    }
    return AtlasValidationReport(
        tuple(unique[key] for key in sorted(unique))
    )
