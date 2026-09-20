"""Comprehensive read-only production preflight for Adaptive Atlas."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Iterable

from ..core.allocator import HierarchicalAtlasAllocator
from ..core.baking import (
    TextureTransferError,
    inspect_texture_transfer,
    preflight_orm_sources,
    validate_texture_output,
)
from ..core.images import CHANNEL_DEFINITIONS, ORM_SOURCE_CHANNELS
from ..core.materials import cached_analyze_object_materials
from ..core.uv import cached_analyze_source_uv
from ..core.uv_generation import (
    UVGenerationError,
    validate_object_adaptive_atlas_uv,
)
from .analysis import largest_available_region_size, validate_atlas_project


PREFLIGHT_CATEGORIES = (
    "PROJECT",
    "ALLOCATION",
    "OBJECT",
    "MATERIAL",
    "IMAGE",
    "UV",
)
PREFLIGHT_PHASES = frozenset({"GENERATION", "EXPORT"})

_PROJECT_CODES = frozenset({
    "PROJECT_SETTINGS",
    "PROJECT_HIERARCHY_MISMATCH",
})
_ALLOCATION_CODES = frozenset({
    "REGION_HIERARCHY",
    "PIXEL_RECTANGLE",
    "DUPLICATE_OWNERSHIP",
    "OBJECT_REGION_MISMATCH",
    "INVALID_LOCK",
})
_IMAGE_MATERIAL_CODES = frozenset({
    "MISSING_IMAGE",
    "EMPTY_IMAGE",
    "COLOR_SPACE_MISMATCH",
    "UNSUPPORTED_IMAGE_OUTPUT",
    "COLOR_OUTPUT_REQUIRED",
})
_UV_MATERIAL_CODES = frozenset({
    "UV_LAYER_MISSING",
    "SOURCE_UV_NOT_DESIGNATED",
    "SOURCE_UV_MISMATCH",
    "NORMAL_UV_MISMATCH",
    "UNSUPPORTED_UV_PATH",
})


@dataclass(frozen=True, slots=True)
class CompletePreflightIssue:
    category: str
    severity: str
    code: str
    message: str
    object_name: str = ""
    channel: str = ""
    confirmable: bool = False

    @property
    def display_message(self) -> str:
        context = []
        if self.object_name:
            context.append(self.object_name)
        if self.channel:
            context.append(self.channel.replace("_", " ").title())
        suffix = f" ({' / '.join(context)})" if context else ""
        return f"[{self.category}] {self.message}{suffix}"


@dataclass(frozen=True, slots=True)
class CompletePreflightReport:
    phase: str
    issues: tuple[CompletePreflightIssue, ...]
    participating_count: int
    allocated_count: int
    required_channels: tuple[str, ...]
    transfer_preflights: tuple = ()
    texture_output: object | None = None

    @property
    def errors(self) -> tuple[CompletePreflightIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "ERROR")

    @property
    def warnings(self) -> tuple[CompletePreflightIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "WARNING")

    @property
    def valid(self) -> bool:
        return not self.errors

    @property
    def confirmation_required(self) -> bool:
        return any(issue.confirmable for issue in self.warnings)

    @property
    def summary(self) -> str:
        if self.errors:
            return (
                f"Complete preflight failed with {len(self.errors)} error(s) "
                f"and {len(self.warnings)} warning(s)."
            )
        return (
            f"Complete preflight passed for {self.participating_count} participating "
            f"object(s) with {len(self.warnings)} warning(s)."
        )

    def issues_for(self, category: str) -> tuple[CompletePreflightIssue, ...]:
        return tuple(issue for issue in self.issues if issue.category == category)


def _required_channels(project) -> tuple[str, ...]:
    return tuple(
        definition.channel
        for definition in CHANNEL_DEFINITIONS
        if bool(getattr(project, definition.property_name, False))
        or (
            bool(getattr(project, "packed_orm", False))
            and definition.channel in ORM_SOURCE_CHANNELS
        )
    )


def _category_for_project_issue(code: str) -> str:
    if code in _PROJECT_CODES:
        return "PROJECT"
    if code in _ALLOCATION_CODES:
        return "ALLOCATION"
    return "OBJECT"


def _category_for_material_issue(code: str) -> str:
    if code in _IMAGE_MATERIAL_CODES:
        return "IMAGE"
    if code in _UV_MATERIAL_CODES:
        return "UV"
    return "MATERIAL"


def _append(
    issues: list[CompletePreflightIssue],
    category: str,
    severity: str,
    code: str,
    message: str,
    *,
    object_name: str = "",
    channel: str = "",
    confirmable: bool = False,
) -> None:
    issues.append(CompletePreflightIssue(
        category=category,
        severity=severity,
        code=code,
        message=str(message),
        object_name=str(object_name or ""),
        channel=str(channel or ""),
        confirmable=bool(confirmable),
    ))


def _unique_sorted(
    issues: Iterable[CompletePreflightIssue],
) -> tuple[CompletePreflightIssue, ...]:
    unique = {
        (
            issue.category,
            issue.severity,
            issue.code,
            issue.object_name,
            issue.channel,
            issue.message,
            issue.confirmable,
        ): issue
        for issue in issues
    }
    category_order = {name: index for index, name in enumerate(PREFLIGHT_CATEGORIES)}
    return tuple(sorted(
        unique.values(),
        key=lambda issue: (
            category_order.get(issue.category, len(category_order)),
            0 if issue.severity == "ERROR" else 1,
            issue.object_name,
            issue.channel,
            issue.code,
            issue.message,
        ),
    ))


def run_complete_preflight(
    scene,
    images,
    *,
    phase: str = "GENERATION",
    output_ids: tuple[str, ...] | None = None,
    resolve_path=None,
    path_exists=os.path.exists,
    path_is_dir=os.path.isdir,
    path_access=os.access,
) -> CompletePreflightReport:
    """Collect all significant generation/export readiness issues without writes."""
    phase = str(phase or "GENERATION").upper()
    if phase not in PREFLIGHT_PHASES:
        raise ValueError(f"Unknown complete preflight phase: {phase}")

    issues: list[CompletePreflightIssue] = []
    project = scene.adaptive_atlas
    all_objects = tuple(getattr(scene, "objects", ()))
    enabled_objects = tuple(
        obj
        for obj in all_objects
        if bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
    )
    participants = tuple(
        obj
        for obj in enabled_objects
        if getattr(obj, "type", None) == "MESH"
        and getattr(obj, "data", None) is not None
    )
    allocated = tuple(
        obj
        for obj in participants
        if str(getattr(obj.adaptive_atlas, "allocation_state", "")) == "ALLOCATED"
    )
    channels = _required_channels(project)
    serialized = str(getattr(project, "region_state_json", "") or "")
    allocator = None
    if serialized:
        try:
            allocator = HierarchicalAtlasAllocator.from_json(serialized)
        except (TypeError, ValueError):
            pass

    if not bool(getattr(project, "initialized", False)):
        _append(issues, "PROJECT", "ERROR", "PROJECT_NOT_INITIALIZED", "Initialize the Atlas layout first.")
    if not str(getattr(project, "region_state_json", "") or ""):
        _append(issues, "PROJECT", "ERROR", "HIERARCHY_MISSING", "The Atlas project has no stored region hierarchy.")
    if not channels:
        _append(
            issues,
            "PROJECT",
            "ERROR",
            "NO_OUTPUTS_SELECTED",
            "Enable at least one Output Map or the ORM Packed Map.",
        )

    for item in validate_atlas_project(scene, allocator=allocator).issues:
        _append(
            issues,
            _category_for_project_issue(item.code),
            "ERROR",
            item.code,
            item.message,
        )

    for obj in enabled_objects:
        name = str(getattr(obj, "name", "<unnamed>"))
        if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
            _append(
                issues,
                "OBJECT",
                "ERROR",
                "PARTICIPANT_NOT_MESH",
                "Participating object is not a usable mesh.",
                object_name=name,
            )

    if not participants:
        _append(issues, "OBJECT", "ERROR", "NO_PARTICIPATING_MESHES", "No participating mesh objects are available.")

    for obj in participants:
        data = obj.adaptive_atlas
        name = str(getattr(obj, "name", "<unnamed>"))
        if not str(getattr(data, "allocation_id", "") or "").strip():
            _append(
                issues,
                "OBJECT",
                "ERROR",
                "OBJECT_ID_MISSING",
                "Participating object has no stable owner UUID.",
                object_name=name,
            )
        if str(getattr(data, "allocation_state", "")) != "ALLOCATED":
            _append(
                issues,
                "OBJECT",
                "ERROR",
                "OBJECT_UNALLOCATED",
                "Participating mesh has no assigned Atlas region.",
                object_name=name,
            )

    if allocator is not None:
        largest = largest_available_region_size(allocator)
        raw_free = allocator.atlas_size * allocator.atlas_size - sum(
            rectangle.area for rectangle in allocator.allocations()
        )
        for obj in participants:
            data = obj.adaptive_atlas
            if str(getattr(data, "allocation_state", "")) == "ALLOCATED":
                continue
            requested = int(getattr(data, "requested_resolution", 0))
            if requested <= 0 or requested <= largest:
                continue
            fragmented = raw_free >= requested * requested
            _append(
                issues,
                "ALLOCATION",
                "ERROR",
                "FRAGMENTATION" if fragmented else "CAPACITY",
                (
                    f"No contiguous {requested} x {requested} region is recoverable; "
                    + ("free space is fragmented." if fragmented else "Atlas capacity is insufficient.")
                ),
                object_name=str(getattr(obj, "name", "<unnamed>")),
            )

    material_analyses = {}
    validated_uv_objects: set[int] = set()
    for obj in participants:
        name = str(getattr(obj, "name", "<unnamed>"))
        uv_analysis = cached_analyze_source_uv(obj)
        for item in uv_analysis.issues:
            severity = "ERROR" if item.code == "OUTSIDE_01" else item.severity
            _append(
                issues,
                "UV",
                severity,
                item.code,
                item.message,
                object_name=name,
            )
        if obj in allocated:
            try:
                validate_object_adaptive_atlas_uv(obj, int(project.atlas_size))
            except UVGenerationError as error:
                _append(
                    issues,
                    "UV",
                    "ERROR",
                    "ADAPTIVE_ATLAS_UV_INVALID",
                    str(error),
                    object_name=name,
                )
            else:
                validated_uv_objects.add(id(obj))

        material = cached_analyze_object_materials(obj)
        material_analyses[id(obj)] = material
        checked_images = set()
        for record in material.channels:
            if record.channel not in channels or not record.supported or record.image is None:
                continue
            image_identity = id(record.image)
            if image_identity in checked_images:
                continue
            checked_images.add(image_identity)
            size = record.image_size
            expected_values = 0 if size is None else int(size[0]) * int(size[1]) * 4
            try:
                readable_values = len(record.image.pixels)
            except (AttributeError, ReferenceError, RuntimeError, TypeError) as error:
                readable_values = -1
                detail = f": {error}"
            else:
                detail = ""
            if expected_values <= 0 or readable_values < expected_values:
                _append(
                    issues,
                    "IMAGE",
                    "ERROR",
                    "SOURCE_IMAGE_UNREADABLE",
                    (
                        f"Source image '{record.image_name or '<unnamed>'}' pixels "
                        f"are not readable at the reported dimensions{detail}."
                    ),
                    object_name=name,
                    channel=record.channel,
                )
        relevant = tuple(
            item
            for item in material.issues
            if item.channel is None or item.channel in channels
        )
        for item in relevant:
            _append(
                issues,
                _category_for_material_issue(item.code),
                "WARNING",
                item.code,
                item.message,
                object_name=item.object_name,
                channel=str(item.channel or ""),
                confirmable=item.severity == "ERROR",
            )

    preflights = ()
    if allocated and channels:
        successful_preflights = []
        validated_allocation_scopes: set[tuple] = set()
        for channel in channels:
            try:
                channel_preflight = inspect_texture_transfer(
                    project,
                    allocated,
                    channel,
                    material_analyses=material_analyses,
                    validated_uv_objects=validated_uv_objects,
                    validated_allocation_scopes=validated_allocation_scopes,
                )
            except TextureTransferError as error:
                _append(
                    issues,
                    "MATERIAL",
                    "ERROR",
                    "TRANSFER_PREFLIGHT_FAILED",
                    str(error),
                    channel=channel,
                )
                continue
            successful_preflights.append(channel_preflight)
            for missing in channel_preflight.missing_sources:
                reason = str(missing.reason)
                category = "IMAGE" if "image" in reason.lower() else "MATERIAL"
                _append(
                    issues,
                    category,
                    "WARNING",
                    "SUPPORTED_SOURCE_MISSING",
                    reason,
                    object_name=missing.object_name,
                    channel=missing.channel,
                    confirmable=True,
                )
        preflights = tuple(successful_preflights)

    if bool(getattr(project, "packed_orm", False)) and preflights:
        try:
            preflight_orm_sources(project, preflights, validate_only=True)
        except TextureTransferError as error:
            _append(
                issues,
                "MATERIAL",
                "ERROR",
                "ORM_SOURCE_INVALID",
                str(error),
                channel="ORM",
            )

    output = validate_texture_output(
        project,
        images,
        output_ids=output_ids,
        require_generated=phase == "EXPORT",
        resolve_path=resolve_path,
        path_exists=path_exists,
        path_is_dir=path_is_dir,
        path_access=path_access,
    )
    for item in output.issues:
        category = "PROJECT" if "Output Directory" in item.message else "IMAGE"
        _append(
            issues,
            category,
            item.severity,
            "OUTPUT_PATH" if category == "PROJECT" else "OUTPUT_STATUS",
            item.message,
            channel=item.output_id,
        )

    return CompletePreflightReport(
        phase=phase,
        issues=_unique_sorted(issues),
        participating_count=len(participants),
        allocated_count=len(allocated),
        required_channels=channels,
        transfer_preflights=preflights,
        texture_output=output,
    )


def format_complete_preflight(
    report: CompletePreflightReport,
    *,
    limit: int | None = None,
) -> tuple[str, ...]:
    """Return deterministic artist-facing lines suitable for Blender dialogs."""
    lines = tuple(issue.display_message for issue in report.issues)
    if limit is None or len(lines) <= max(0, int(limit)):
        return lines
    visible = lines[:max(0, int(limit))]
    return visible + (f"… {len(lines) - len(visible)} additional issue(s) not shown.",)
