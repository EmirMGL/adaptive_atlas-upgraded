"""Deterministic image transfer and optional ORM packing.

This module transfers compatible Image Texture pixels directly; it never calls
Blender's render/bake operators and therefore cannot include scene lighting or
rendered shading. The complete source image maps to the complete canonical
owned region, matching the already-generated ``AdaptiveAtlasUV`` transform.
Base Color image transfer is supported. Base Color, Roughness, Metallic, and tangent-space Normal
transfer remain supported;
image-backed AO, Emission, and Alpha share this one transfer backend. Normal
pixels are decoded, convention-normalized, resampled, and renormalized as
vectors instead of being treated as ordinary RGB artwork.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from math import floor, isclose, isfinite, sqrt
import os
from typing import Iterable, Sequence

from .images import (
    ORM_SOURCE_CHANNELS,
    _restore_image_configuration,
    _snapshot_image_configuration,
    build_atlas_image_plan,
    create_destination_images,
    current_destination_unsaved_issue,
    current_generated_destination_issue,
    is_current_generated_destination,
    mark_destination_generated,
    mark_destination_saved,
)
from .materials import cached_analyze_object_materials
from .uv_generation import (
    ADAPTIVE_ATLAS_UV_NAME,
    UVGenerationError,
    validate_object_adaptive_atlas_uv,
)


SUPPORTED_SOURCE_TYPES = frozenset({"FILE", "GENERATED"})


class TextureTransferError(RuntimeError):
    """A clean, artist-facing supported-channel transfer failure."""


class BaseColorTransferError(TextureTransferError):
    """A clean, artist-facing Base Color transfer failure."""


class RoughnessTransferError(TextureTransferError):
    """A clean, artist-facing Roughness transfer failure."""


class MetallicTransferError(TextureTransferError):
    """A clean, artist-facing Metallic transfer failure."""


class NormalTransferError(TextureTransferError):
    """A clean, artist-facing tangent-space Normal transfer failure."""


class AOTransferError(TextureTransferError):
    """A clean, artist-facing image-backed AO transfer failure."""


class EmissionTransferError(TextureTransferError):
    """A clean, artist-facing Emission transfer failure."""


class AlphaTransferError(TextureTransferError):
    """A clean, artist-facing Alpha transfer failure."""


class ORMPackingError(TextureTransferError):
    """A clean failure when compatible AO/Roughness/Metallic data is absent."""


@dataclass(frozen=True, slots=True)
class TransferChannelDefinition:
    channel: str
    label: str
    error_type: type[TextureTransferError]


TRANSFER_CHANNELS = {
    "BASE_COLOR": TransferChannelDefinition(
        "BASE_COLOR", "Base Color", BaseColorTransferError,
    ),
    "ROUGHNESS": TransferChannelDefinition(
        "ROUGHNESS", "Roughness", RoughnessTransferError,
    ),
    "METALLIC": TransferChannelDefinition(
        "METALLIC", "Metallic", MetallicTransferError,
    ),
    "NORMAL": TransferChannelDefinition(
        "NORMAL", "Normal", NormalTransferError,
    ),
    "AO": TransferChannelDefinition(
        "AO", "Ambient Occlusion", AOTransferError,
    ),
    "EMISSION": TransferChannelDefinition(
        "EMISSION", "Emission", EmissionTransferError,
    ),
    "ALPHA": TransferChannelDefinition(
        "ALPHA", "Alpha", AlphaTransferError,
    ),
}


@dataclass(frozen=True, slots=True)
class TextureTransferPlan:
    object_name: str
    owner_uuid: str
    source_image: object
    source_image_name: str
    source_width: int
    source_height: int
    region_x: int
    region_y: int
    region_size: int
    channel: str = "BASE_COLOR"
    channel_label: str = "Base Color"
    source_output: str = "Color"
    normal_convention: str | None = None
    normal_path: str | None = None
    value_inverted: bool = False


@dataclass(frozen=True, slots=True)
class PreparedTextureRegion:
    plan: TextureTransferPlan
    pixels: array


@dataclass(frozen=True, slots=True)
class MissingTextureSource:
    """One allocated object that cannot provide a supported channel source."""

    object_name: str
    reason: str
    channel: str = "BASE_COLOR"
    channel_label: str = "Base Color"
    owner_uuid: str = ""
    region_x: int = 0
    region_y: int = 0
    region_size: int = 0
    orm_fallback_value: float | None = None
    orm_fallback_source: str = ""

    @property
    def display_message(self) -> str:
        return f"{self.channel_label} — Object '{self.object_name}': {self.reason}"


@dataclass(frozen=True, slots=True)
class TextureTransferPreflight:
    plans: tuple[TextureTransferPlan, ...]
    missing_sources: tuple[MissingTextureSource, ...]
    allocated_object_names: tuple[str, ...]

    @property
    def missing_signature(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            (issue.channel, issue.object_name, issue.reason)
            for issue in self.missing_sources
        )


@dataclass(frozen=True, slots=True)
class AtlasTextureGenerationResult:
    success: bool
    message: str
    object_names: tuple[str, ...] = ()
    created_names: tuple[str, ...] = ()
    reused_names: tuple[str, ...] = ()
    missing_sources: tuple[MissingTextureSource, ...] = ()
    confirmation_required: bool = False
    generated_channels: tuple[str, ...] = ()
    unchanged_channels: tuple[str, ...] = ()

    @property
    def transferred_count(self) -> int:
        return len(self.object_names)


@dataclass(frozen=True, slots=True)
class GeneratedMapSaveResult:
    success: bool
    message: str
    filepath: str = ""
    output_id: str = ""


@dataclass(frozen=True, slots=True)
class GeneratedMapsSaveResult:
    success: bool
    message: str
    filepaths: tuple[str, ...] = ()
    skipped_channels: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TextureOutputValidationIssue:
    severity: str
    message: str
    output_id: str = ""


@dataclass(frozen=True, slots=True)
class TextureOutputValidationResult:
    valid: bool
    message: str
    issues: tuple[TextureOutputValidationIssue, ...] = ()
    existing_filepaths: tuple[str, ...] = ()
    unsaved_channels: tuple[str, ...] = ()
    saveable_channels: tuple[str, ...] = ()


# Keep earlier public aliases valid for existing callers and projects.
BaseColorTransferPlan = TextureTransferPlan
PreparedBaseColorRegion = PreparedTextureRegion
MissingBaseColorSource = MissingTextureSource
BaseColorTransferPreflight = TextureTransferPreflight
BaseColorGenerationResult = AtlasTextureGenerationResult
RoughnessTransferPlan = TextureTransferPlan
PreparedRoughnessRegion = PreparedTextureRegion
MissingRoughnessSource = MissingTextureSource
RoughnessTransferPreflight = TextureTransferPreflight
RoughnessGenerationResult = AtlasTextureGenerationResult
MetallicTransferPlan = TextureTransferPlan
PreparedMetallicRegion = PreparedTextureRegion
MissingMetallicSource = MissingTextureSource
MetallicTransferPreflight = TextureTransferPreflight
MetallicGenerationResult = AtlasTextureGenerationResult
NormalTransferPlan = TextureTransferPlan
PreparedNormalRegion = PreparedTextureRegion
MissingNormalSource = MissingTextureSource
NormalTransferPreflight = TextureTransferPreflight
NormalGenerationResult = AtlasTextureGenerationResult
AOTransferPlan = TextureTransferPlan
PreparedAORegion = PreparedTextureRegion
MissingAOSource = MissingTextureSource
AOTransferPreflight = TextureTransferPreflight
AOGenerationResult = AtlasTextureGenerationResult
EmissionTransferPlan = TextureTransferPlan
PreparedEmissionRegion = PreparedTextureRegion
MissingEmissionSource = MissingTextureSource
EmissionTransferPreflight = TextureTransferPreflight
EmissionGenerationResult = AtlasTextureGenerationResult
AlphaTransferPlan = TextureTransferPlan
PreparedAlphaRegion = PreparedTextureRegion
MissingAlphaSource = MissingTextureSource
AlphaTransferPreflight = TextureTransferPreflight
AlphaGenerationResult = AtlasTextureGenerationResult
BaseColorSaveResult = GeneratedMapSaveResult


def _image_identity(image) -> int:
    pointer = getattr(image, "as_pointer", None)
    if callable(pointer):
        try:
            return int(pointer())
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    return id(image)


def _read_rgba_pixels(image, width: int, height: int) -> array:
    expected = int(width) * int(height) * 4
    pixels = getattr(image, "pixels", None)
    if pixels is None:
        raise BaseColorTransferError(
            f"Source image '{getattr(image, 'name', '<unnamed>')}' has no pixel buffer."
        )
    try:
        actual = len(pixels)
    except (ReferenceError, RuntimeError, TypeError) as error:
        raise BaseColorTransferError(
            f"Source image '{getattr(image, 'name', '<unnamed>')}' pixels are unreadable: {error}"
        ) from error
    if actual != expected:
        raise BaseColorTransferError(
            f"Image '{getattr(image, 'name', '<unnamed>')}' pixel buffer has "
            f"{actual} values; expected {expected} RGBA values."
        )

    values = array("f", [0.0]) * expected
    try:
        foreach_get = getattr(pixels, "foreach_get", None)
        if callable(foreach_get):
            foreach_get(values)
        else:
            values[:] = array("f", pixels)
    except (ReferenceError, RuntimeError, TypeError, ValueError) as error:
        raise BaseColorTransferError(
            f"Could not read source image '{getattr(image, 'name', '<unnamed>')}': {error}"
        ) from error
    return values


def _write_rgba_pixels(
    image,
    values: Sequence[float],
    *,
    channel_label: str = "Base Color",
    error_type: type[TextureTransferError] = BaseColorTransferError,
) -> None:
    pixels = getattr(image, "pixels", None)
    if pixels is None or len(pixels) != len(values):
        raise error_type(
            f"{channel_label} destination pixel buffer is unavailable."
        )
    foreach_set = getattr(pixels, "foreach_set", None)
    if callable(foreach_set):
        foreach_set(values)
    else:
        pixels[:] = values
    update = getattr(image, "update", None)
    if callable(update):
        update()


def resample_rgba_bilinear(
    source_pixels: Sequence[float],
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
    *,
    force_opaque: bool = False,
) -> array:
    """Resample a complete bottom-left-origin RGBA image deterministically.

    Pixel centers are mapped between the complete source and destination
    extents and clamped at the outermost source texels. Equal-sized transfers
    preserve source values exactly (apart from optional Base Color opacity).
    """
    source_width = int(source_width)
    source_height = int(source_height)
    target_width = int(target_width)
    target_height = int(target_height)
    if min(source_width, source_height, target_width, target_height) <= 0:
        raise BaseColorTransferError("Image dimensions must be positive.")
    expected = source_width * source_height * 4
    if len(source_pixels) != expected:
        raise BaseColorTransferError(
            f"Source pixel buffer has {len(source_pixels)} values; expected {expected}."
        )

    if source_width == target_width and source_height == target_height:
        result = array("f", source_pixels)
        if force_opaque:
            for index in range(3, len(result), 4):
                result[index] = 1.0
        return result

    result = array("f", [0.0]) * (target_width * target_height * 4)
    scale_x = source_width / target_width
    scale_y = source_height / target_height
    for target_y in range(target_height):
        source_y = (target_y + 0.5) * scale_y - 0.5
        y0 = max(0, min(source_height - 1, floor(source_y)))
        y1 = min(source_height - 1, y0 + 1)
        fraction_y = max(0.0, min(1.0, source_y - y0))
        for target_x in range(target_width):
            source_x = (target_x + 0.5) * scale_x - 0.5
            x0 = max(0, min(source_width - 1, floor(source_x)))
            x1 = min(source_width - 1, x0 + 1)
            fraction_x = max(0.0, min(1.0, source_x - x0))
            target_index = (target_y * target_width + target_x) * 4
            for channel in range(4):
                if force_opaque and channel == 3:
                    result[target_index + channel] = 1.0
                    continue
                p00 = source_pixels[(y0 * source_width + x0) * 4 + channel]
                p10 = source_pixels[(y0 * source_width + x1) * 4 + channel]
                p01 = source_pixels[(y1 * source_width + x0) * 4 + channel]
                p11 = source_pixels[(y1 * source_width + x1) * 4 + channel]
                lower = p00 + (p10 - p00) * fraction_x
                upper = p01 + (p11 - p01) * fraction_x
                result[target_index + channel] = lower + (upper - lower) * fraction_y
    return result


def resample_tangent_normal_rgba(
    source_pixels: Sequence[float],
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
    *,
    source_convention: str = "OPENGL",
) -> array:
    """Resample encoded tangent normals and return canonical OpenGL vectors.

    Normal RGB is first interpreted as signed XYZ data. DirectX green is
    converted to Blender's OpenGL convention, bilinear filtering covers the
    complete source image, and every resulting vector is normalized before it
    is encoded back into non-color RGB. Alpha is always opaque. A perfectly
    cancelling filtered vector resolves to the neutral tangent normal rather
    than producing an undefined direction.
    """
    convention = str(source_convention or "OPENGL").upper()
    if convention not in {"OPENGL", "DIRECTX"}:
        raise NormalTransferError(
            f"Normal convention '{source_convention}' is unsupported."
        )

    converted = array("f", source_pixels)
    expected = int(source_width) * int(source_height) * 4
    if len(converted) != expected:
        raise NormalTransferError(
            f"Source pixel buffer has {len(converted)} values; expected {expected}."
        )
    for index in range(0, len(converted), 4):
        for component in range(3):
            value = float(converted[index + component])
            if not isfinite(value) or value < 0.0 or value > 1.0:
                raise NormalTransferError(
                    "Tangent-space Normal RGB values must be finite data in the 0-1 range."
                )
        if convention == "DIRECTX":
            converted[index + 1] = 1.0 - converted[index + 1]

    filtered = resample_rgba_bilinear(
        converted,
        source_width,
        source_height,
        target_width,
        target_height,
        force_opaque=True,
    )
    for index in range(0, len(filtered), 4):
        x = filtered[index] * 2.0 - 1.0
        y = filtered[index + 1] * 2.0 - 1.0
        z = filtered[index + 2] * 2.0 - 1.0
        length = sqrt(x * x + y * y + z * z)
        if length <= 1.0e-12:
            x, y, z = 0.0, 0.0, 1.0
        else:
            x, y, z = x / length, y / length, z / length
        filtered[index] = max(0.0, min(1.0, x * 0.5 + 0.5))
        filtered[index + 1] = max(0.0, min(1.0, y * 0.5 + 0.5))
        filtered[index + 2] = max(0.0, min(1.0, z * 0.5 + 0.5))
        filtered[index + 3] = 1.0
    return filtered


def _transfer_channel(channel: str) -> TransferChannelDefinition:
    try:
        return TRANSFER_CHANNELS[str(channel)]
    except KeyError as error:
        raise TextureTransferError(
            f"Texture channel '{channel}' is not supported."
        ) from error


def _validate_adaptive_atlas_uv(
    obj,
    atlas_size: int,
    definition: TransferChannelDefinition | None = None,
) -> None:
    definition = definition or TRANSFER_CHANNELS["BASE_COLOR"]
    error_type = definition.error_type
    try:
        validate_object_adaptive_atlas_uv(obj, atlas_size)
    except UVGenerationError as error:
        raise error_type(str(error)) from error


def _channel_source_for_object(
    obj,
    definition: TransferChannelDefinition,
    material_analysis=None,
):
    error_type = definition.error_type
    name = str(getattr(obj, "name", "<unnamed>"))
    analysis = (
        cached_analyze_object_materials(obj)
        if material_analysis is None else material_analysis
    )
    records = analysis.records_for_channel(definition.channel)
    if not records:
        raise error_type(
            f"Object '{name}' has no {definition.label} material analysis record."
        )
    unsupported = next((record for record in records if not record.supported), None)
    if unsupported is not None:
        reason = (
            unsupported.issues[0].message
            if unsupported.issues
            else f"unsupported {definition.label} source"
        )
        material = unsupported.material_name or "<No Material>"
        raise error_type(
            f"Object '{name}', material '{material}', {definition.label}: {reason}"
        )
    images = {_image_identity(record.image): record.image for record in records}
    if len(images) != 1:
        raise error_type(
            f"Object '{name}' uses multiple {definition.label} source images across its "
            "material slots; one object-owned region requires one complete source image."
        )
    source_outputs = {str(record.source_output or "") for record in records}
    if len(source_outputs) != 1:
        raise error_type(
            f"Object '{name}' uses inconsistent {definition.label} Image Texture "
            "outputs across its material slots."
        )
    inversions = {bool(getattr(record, "value_inverted", False)) for record in records}
    if len(inversions) != 1:
        raise error_type(
            f"Object '{name}' uses inconsistent {definition.label} transparency "
            "orientation across its material slots."
        )
    if definition.channel == "NORMAL":
        conventions = {
            str(record.normal_convention or "OPENGL").upper()
            for record in records
        }
        if len(conventions) != 1:
            raise error_type(
                f"Object '{name}' uses inconsistent Normal Map conventions across "
                "its material slots."
            )
    record = records[0]
    source_type = str(record.image_source or "").upper()
    if source_type not in SUPPORTED_SOURCE_TYPES:
        raise error_type(
            f"Object '{name}', {definition.label} image '{record.image_name}': source type "
            f"'{source_type or '<unknown>'}' is unsupported for deterministic transfer."
        )
    return record.image, record


def _source_issue_reason(
    object_name: str,
    error: TextureTransferError,
    definition: TransferChannelDefinition,
) -> str:
    """Remove redundant object wording while preserving the precise diagnostic."""
    reason = str(error).strip()
    prefix = f"Object '{object_name}'"
    if reason.startswith(prefix):
        reason = reason[len(prefix):].lstrip(" ,:")
    return reason or (
        f"No supported image-backed {definition.label} source was found."
    )


def _orm_fallback_for_object(obj, channel: str) -> tuple[float | None, str]:
    """Resolve one safe per-object scalar when an ORM image source is absent."""
    if channel not in ORM_SOURCE_CHANNELS:
        return None, ""
    records = cached_analyze_object_materials(obj).records_for_channel(channel)
    if not records or any(record.supported for record in records):
        return None, ""
    values = tuple(getattr(record, "constant_value", None) for record in records)
    if any(value is None for value in values):
        return None, ""
    first = float(values[0])
    if any(
        not isclose(first, float(value), rel_tol=0.0, abs_tol=1.0e-6)
        for value in values[1:]
    ):
        return None, ""
    source = (
        "channel default"
        if all(record.material_name is None for record in records)
        else "unlinked material value"
    )
    return first, source


def format_missing_texture_sources(
    issues: Iterable[MissingTextureSource],
    *,
    limit: int = 12,
) -> str:
    issues = tuple(issues)
    noun = "object/channel combination" if len(issues) == 1 else "object/channel combinations"
    lines = [
        f"{len(issues)} allocated {noun} are missing a supported image source:",
    ]
    visible = issues[:max(0, int(limit))]
    lines.extend(f"- {issue.display_message}" for issue in visible)
    hidden_count = len(issues) - len(visible)
    if hidden_count:
        lines.append(f"- … {hidden_count} additional combination(s) not shown.")
    lines.append(
        "Continue to generate available texture data and leave those channel regions at their defined backgrounds?"
    )
    return "\n".join(lines)


def format_missing_base_color_sources(
    issues: Iterable[MissingBaseColorSource],
) -> str:
    return format_missing_texture_sources(issues)


def format_missing_roughness_sources(
    issues: Iterable[MissingRoughnessSource],
) -> str:
    return format_missing_texture_sources(issues)


def format_missing_metallic_sources(
    issues: Iterable[MissingMetallicSource],
) -> str:
    return format_missing_texture_sources(issues)


def format_missing_normal_sources(
    issues: Iterable[MissingNormalSource],
) -> str:
    return format_missing_texture_sources(issues)


def format_missing_ao_sources(issues: Iterable[MissingAOSource]) -> str:
    return format_missing_texture_sources(issues)


def format_missing_emission_sources(
    issues: Iterable[MissingEmissionSource],
) -> str:
    return format_missing_texture_sources(issues)


def format_missing_alpha_sources(issues: Iterable[MissingAlphaSource]) -> str:
    return format_missing_texture_sources(issues)


def inspect_texture_transfer(
    project,
    objects: Iterable[object],
    channel: str,
    *,
    material_analyses: dict[int, object] | None = None,
    validated_uv_objects: set[int] | None = None,
    validated_allocation_scopes: set[tuple] | None = None,
) -> TextureTransferPreflight:
    """Preflight every allocation and classify source absence without mutation."""
    definition = _transfer_channel(channel)
    error_type = definition.error_type
    atlas_size = int(getattr(project, "atlas_size", 0))
    if atlas_size <= 0:
        raise error_type("Atlas Size must be positive.")

    plans = []
    missing_sources = []
    allocations = []
    for obj in objects:
        name = str(getattr(obj, "name", "<unnamed>"))
        if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
            raise error_type(f"Object '{name}' is not a mesh.")
        allocation = getattr(obj, "adaptive_atlas", None)
        if allocation is None or not bool(getattr(allocation, "enabled", False)):
            raise error_type(
                f"Object '{name}' is not enabled for Adaptive Atlas."
            )
        if str(getattr(allocation, "allocation_state", "")) != "ALLOCATED":
            raise error_type(
                f"Object '{name}' has no assigned Atlas region."
            )
        x = int(getattr(allocation, "assigned_x", -1))
        y = int(getattr(allocation, "assigned_y", -1))
        width = int(getattr(allocation, "assigned_width", 0))
        height = int(getattr(allocation, "assigned_height", 0))
        if (
            width <= 0
            or width != height
            or x < 0
            or y < 0
            or x + width > atlas_size
            or y + height > atlas_size
        ):
            raise error_type(
                f"Object '{name}' has an invalid Atlas pixel allocation."
            )
        owner_uuid = str(getattr(allocation, "allocation_id", "") or "").strip()
        if not owner_uuid:
            raise error_type(
                f"Object '{name}' has no stable allocation owner UUID."
            )
        allocations.append((name, x, y, width))

        try:
            image, record = _channel_source_for_object(
                obj,
                definition,
                None if material_analyses is None else material_analyses.get(id(obj)),
            )
        except error_type as error:
            fallback_value, fallback_source = _orm_fallback_for_object(
                obj, definition.channel
            )
            missing_sources.append(MissingTextureSource(
                object_name=name,
                reason=_source_issue_reason(name, error, definition),
                channel=definition.channel,
                channel_label=definition.label,
                owner_uuid=owner_uuid,
                region_x=x,
                region_y=y,
                region_size=width,
                orm_fallback_value=fallback_value,
                orm_fallback_source=fallback_source,
            ))
            continue

        # Missing-source objects are deliberately skipped and therefore do not
        # need transfer UVs. Every object that contributes pixels still must
        # match the current canonical allocation exactly.
        object_identity = id(obj)
        if validated_uv_objects is None or object_identity not in validated_uv_objects:
            _validate_adaptive_atlas_uv(obj, atlas_size, definition)
            if validated_uv_objects is not None:
                validated_uv_objects.add(object_identity)
        source_width, source_height = record.image_size
        plans.append(TextureTransferPlan(
            object_name=name,
            owner_uuid=owner_uuid,
            source_image=image,
            source_image_name=str(record.image_name or "<unnamed>"),
            source_width=int(source_width),
            source_height=int(source_height),
            region_x=x,
            region_y=y,
            region_size=width,
            channel=definition.channel,
            channel_label=definition.label,
            source_output=str(record.source_output or "Color"),
            normal_convention=(
                str(record.normal_convention or "OPENGL").upper()
                if definition.channel == "NORMAL"
                else None
            ),
            normal_path=(
                str(record.normal_path or "") or None
                if definition.channel == "NORMAL"
                else None
            ),
            value_inverted=bool(getattr(record, "value_inverted", False)),
        ))

    if not allocations:
        raise error_type(
            "No participating allocated mesh objects are available for "
            f"{definition.label} transfer."
        )

    allocations.sort(key=lambda item: (item[2], item[1], item[3], item[0]))
    allocation_scope = tuple(allocations)
    if (
        validated_allocation_scopes is None
        or allocation_scope not in validated_allocation_scopes
    ):
        for index, first in enumerate(allocations):
            first_name, first_x, first_y, first_size = first
            for second in allocations[index + 1:]:
                second_name, second_x, second_y, second_size = second
                # The list is y-sorted, so no later rectangle can overlap once
                # its lower edge reaches this rectangle's upper edge.
                if second_y >= first_y + first_size:
                    break
                separated = (
                    first_x + first_size <= second_x
                    or second_x + second_size <= first_x
                )
                if not separated:
                    raise error_type(
                        f"{definition.label} regions overlap for '{first_name}' and '{second_name}'."
                    )
        if validated_allocation_scopes is not None:
            validated_allocation_scopes.add(allocation_scope)

    plans.sort(
        key=lambda plan: (
            plan.region_y,
            plan.region_x,
            plan.region_size,
            plan.owner_uuid,
        )
    )
    missing_sources.sort(key=lambda issue: (issue.object_name, issue.reason))
    return TextureTransferPreflight(
        tuple(plans),
        tuple(missing_sources),
        tuple(item[0] for item in allocations),
    )


def inspect_base_color_transfer(
    project,
    objects: Iterable[object],
) -> BaseColorTransferPreflight:
    return inspect_texture_transfer(project, objects, "BASE_COLOR")


def inspect_roughness_transfer(
    project,
    objects: Iterable[object],
) -> RoughnessTransferPreflight:
    return inspect_texture_transfer(project, objects, "ROUGHNESS")


def inspect_metallic_transfer(
    project,
    objects: Iterable[object],
) -> MetallicTransferPreflight:
    return inspect_texture_transfer(project, objects, "METALLIC")


def inspect_normal_transfer(
    project,
    objects: Iterable[object],
) -> NormalTransferPreflight:
    return inspect_texture_transfer(project, objects, "NORMAL")


def inspect_ao_transfer(project, objects: Iterable[object]) -> AOTransferPreflight:
    return inspect_texture_transfer(project, objects, "AO")


def inspect_emission_transfer(
    project, objects: Iterable[object]
) -> EmissionTransferPreflight:
    return inspect_texture_transfer(project, objects, "EMISSION")


def inspect_alpha_transfer(project, objects: Iterable[object]) -> AlphaTransferPreflight:
    return inspect_texture_transfer(project, objects, "ALPHA")


def inspect_selected_texture_transfers(
    project,
    objects: Iterable[object],
    channels: Iterable[str],
    *,
    material_analyses: dict[int, object] | None = None,
) -> tuple[TextureTransferPreflight, ...]:
    objects = tuple(objects)
    if material_analyses is None:
        material_analyses = {
            id(obj): cached_analyze_object_materials(obj) for obj in objects
        }
    validated_uv_objects: set[int] = set()
    validated_allocation_scopes: set[tuple] = set()
    return tuple(
        inspect_texture_transfer(
            project,
            objects,
            channel,
            material_analyses=material_analyses,
            validated_uv_objects=validated_uv_objects,
            validated_allocation_scopes=validated_allocation_scopes,
        )
        for channel in channels
    )


def build_texture_transfer_plans(
    project,
    objects: Iterable[object],
    channel: str,
) -> tuple[TextureTransferPlan, ...]:
    definition = _transfer_channel(channel)
    preflight = inspect_texture_transfer(project, objects, channel)
    if preflight.missing_sources:
        raise definition.error_type(
            format_missing_texture_sources(preflight.missing_sources)
        )
    return preflight.plans


def build_base_color_transfer_plans(
    project,
    objects: Iterable[object],
) -> tuple[BaseColorTransferPlan, ...]:
    """Strict compatibility wrapper retained for callers requiring all sources."""
    return build_texture_transfer_plans(project, objects, "BASE_COLOR")


def build_roughness_transfer_plans(
    project,
    objects: Iterable[object],
) -> tuple[RoughnessTransferPlan, ...]:
    return build_texture_transfer_plans(project, objects, "ROUGHNESS")


def build_metallic_transfer_plans(
    project,
    objects: Iterable[object],
) -> tuple[MetallicTransferPlan, ...]:
    return build_texture_transfer_plans(project, objects, "METALLIC")


def build_normal_transfer_plans(
    project,
    objects: Iterable[object],
) -> tuple[NormalTransferPlan, ...]:
    return build_texture_transfer_plans(project, objects, "NORMAL")


def build_ao_transfer_plans(project, objects: Iterable[object]) -> tuple[AOTransferPlan, ...]:
    return build_texture_transfer_plans(project, objects, "AO")


def build_emission_transfer_plans(
    project, objects: Iterable[object]
) -> tuple[EmissionTransferPlan, ...]:
    return build_texture_transfer_plans(project, objects, "EMISSION")


def build_alpha_transfer_plans(
    project, objects: Iterable[object]
) -> tuple[AlphaTransferPlan, ...]:
    return build_texture_transfer_plans(project, objects, "ALPHA")


def _prepared_channel_pixels(
    plan: TextureTransferPlan,
    source: Sequence[float],
) -> array:
    if plan.channel == "NORMAL":
        return resample_tangent_normal_rgba(
            source,
            plan.source_width,
            plan.source_height,
            plan.region_size,
            plan.region_size,
            source_convention=plan.normal_convention or "OPENGL",
        )
    pixels = resample_rgba_bilinear(
        source,
        plan.source_width,
        plan.source_height,
        plan.region_size,
        plan.region_size,
        force_opaque=False,
    )
    if plan.channel in {"ROUGHNESS", "METALLIC", "AO", "ALPHA"} and plan.source_output == "Alpha":
        for index in range(0, len(pixels), 4):
            value = pixels[index + 3]
            if plan.value_inverted:
                value = 1.0 - value
            pixels[index:index + 4] = array("f", (value, value, value, 1.0))
    else:
        if plan.value_inverted:
            for index in range(0, len(pixels), 4):
                pixels[index] = 1.0 - pixels[index]
                pixels[index + 1] = 1.0 - pixels[index + 1]
                pixels[index + 2] = 1.0 - pixels[index + 2]
        for index in range(3, len(pixels), 4):
            pixels[index] = 1.0
    return pixels


def prepare_texture_regions(
    plans: Iterable[TextureTransferPlan],
    *,
    source_pixel_cache: dict | None = None,
    resample_cache: dict | None = None,
    progress_callback=None,
) -> tuple[PreparedTextureRegion, ...]:
    """Read and resample every source before any destination is changed."""
    source_pixel_cache = {} if source_pixel_cache is None else source_pixel_cache
    resample_cache = {} if resample_cache is None else resample_cache
    plans = tuple(plans)
    prepared = []
    for index, plan in enumerate(plans):
        source_key = (
            _image_identity(plan.source_image),
            plan.source_width,
            plan.source_height,
        )
        source = source_pixel_cache.get(source_key)
        if source is None:
            source = _read_rgba_pixels(
                plan.source_image,
                plan.source_width,
                plan.source_height,
            )
            source_pixel_cache[source_key] = source
        resample_key = (
            source_key,
            plan.region_size,
            plan.channel,
            plan.source_output,
            plan.normal_convention,
            plan.normal_path,
            plan.value_inverted,
        )
        pixels = resample_cache.get(resample_key)
        if pixels is None:
            pixels = _prepared_channel_pixels(plan, source)
            resample_cache[resample_key] = pixels
        prepared.append(PreparedTextureRegion(
            plan,
            pixels,
        ))
        if progress_callback is not None:
            progress_callback(index + 1, len(plans), plan.object_name)
    return tuple(prepared)


def prepare_base_color_regions(
    plans: Iterable[BaseColorTransferPlan],
) -> tuple[PreparedBaseColorRegion, ...]:
    return prepare_texture_regions(plans)


def prepare_roughness_regions(
    plans: Iterable[RoughnessTransferPlan],
) -> tuple[PreparedRoughnessRegion, ...]:
    return prepare_texture_regions(plans)


def prepare_metallic_regions(
    plans: Iterable[MetallicTransferPlan],
) -> tuple[PreparedMetallicRegion, ...]:
    return prepare_texture_regions(plans)


def prepare_normal_regions(
    plans: Iterable[NormalTransferPlan],
) -> tuple[PreparedNormalRegion, ...]:
    return prepare_texture_regions(plans)


def prepare_ao_regions(plans: Iterable[AOTransferPlan]) -> tuple[PreparedAORegion, ...]:
    return prepare_texture_regions(plans)


def prepare_emission_regions(
    plans: Iterable[EmissionTransferPlan],
) -> tuple[PreparedEmissionRegion, ...]:
    return prepare_texture_regions(plans)


def prepare_alpha_regions(
    plans: Iterable[AlphaTransferPlan],
) -> tuple[PreparedAlphaRegion, ...]:
    return prepare_texture_regions(plans)


def compose_texture_atlas(
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedTextureRegion],
    channel: str,
) -> array:
    """Compose one channel in memory; writes remain inside owned regions."""
    definition = _transfer_channel(channel)
    error_type = definition.error_type
    atlas_size = int(atlas_size)
    if atlas_size <= 0 or len(default_fill) != 4:
        raise error_type(
            f"Invalid {definition.label} destination configuration."
        )
    output = array("f", default_fill) * (atlas_size * atlas_size)
    prepared_regions = tuple(prepared_regions)
    for index, prepared in enumerate(prepared_regions):
        plan = prepared.plan
        if plan.channel != definition.channel:
            raise error_type(
                f"Prepared {plan.channel} data cannot be written to the "
                f"{definition.label} destination."
            )
        if (
            plan.region_size <= 0
            or plan.region_x < 0
            or plan.region_y < 0
            or plan.region_x + plan.region_size > atlas_size
            or plan.region_y + plan.region_size > atlas_size
        ):
            raise error_type(
                f"Prepared {definition.label} region for '{plan.object_name}' "
                "is outside Atlas bounds."
            )
        for other in prepared_regions[index + 1:]:
            second = other.plan
            separated = (
                plan.region_x + plan.region_size <= second.region_x
                or second.region_x + second.region_size <= plan.region_x
                or plan.region_y + plan.region_size <= second.region_y
                or second.region_y + second.region_size <= plan.region_y
            )
            if not separated:
                raise error_type(
                    f"Prepared {definition.label} regions overlap for "
                    f"'{plan.object_name}' and '{second.object_name}'."
                )
        expected = plan.region_size * plan.region_size * 4
        if len(prepared.pixels) != expected:
            raise error_type(
                f"Prepared {definition.label} data for '{plan.object_name}' "
                "has the wrong size."
            )
        for local_y in range(plan.region_size):
            source_start = local_y * plan.region_size * 4
            source_end = source_start + plan.region_size * 4
            target_start = (
                (plan.region_y + local_y) * atlas_size + plan.region_x
            ) * 4
            output[target_start:target_start + plan.region_size * 4] = (
                prepared.pixels[source_start:source_end]
            )
    return output


def compose_base_color_atlas(
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedBaseColorRegion],
) -> array:
    return compose_texture_atlas(
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="BASE_COLOR",
    )


def compose_roughness_atlas(
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedRoughnessRegion],
) -> array:
    return compose_texture_atlas(
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="ROUGHNESS",
    )


def compose_metallic_atlas(
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedMetallicRegion],
) -> array:
    return compose_texture_atlas(
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="METALLIC",
    )


def compose_normal_atlas(
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedNormalRegion],
) -> array:
    return compose_texture_atlas(
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="NORMAL",
    )


def compose_orm_atlas(channel_pixels: dict[str, Sequence[float]]) -> array:
    """Pack aligned grayscale AO/Roughness/Metallic buffers into RGB ORM."""
    ordered = tuple(channel_pixels.get(channel) for channel in ORM_SOURCE_CHANNELS)
    if any(pixels is None for pixels in ordered):
        raise ORMPackingError(
            "ORM requires compatible Ambient Occlusion, Roughness, and Metallic source data."
        )
    lengths = {len(pixels) for pixels in ordered}
    if len(lengths) != 1 or next(iter(lengths), 0) % 4:
        raise ORMPackingError("ORM source channel buffers do not share one Atlas layout.")

    output = array("f", (0.0, 0.0, 0.0, 1.0)) * (next(iter(lengths)) // 4)
    for pixel_index in range(0, next(iter(lengths)), 4):
        packed = []
        for channel, pixels in zip(ORM_SOURCE_CHANNELS, ordered):
            red, green, blue = (
                float(pixels[pixel_index]),
                float(pixels[pixel_index + 1]),
                float(pixels[pixel_index + 2]),
            )
            if not (
                isclose(red, green, rel_tol=0.0, abs_tol=1.0e-5)
                and isclose(red, blue, rel_tol=0.0, abs_tol=1.0e-5)
            ):
                raise ORMPackingError(
                    f"ORM {channel.replace('_', ' ').title()} source data is not a compatible grayscale mask."
                )
            packed.append(red)
        output[pixel_index:pixel_index + 4] = array(
            "f", (packed[0], packed[1], packed[2], 1.0)
        )
    return output


def _prepared_orm_default_regions(
    issues: Iterable[MissingTextureSource],
    channel: str,
) -> tuple[PreparedTextureRegion, ...]:
    prepared = []
    for issue in issues:
        if issue.channel != channel or issue.orm_fallback_value is None:
            continue
        value = float(issue.orm_fallback_value)
        plan = TextureTransferPlan(
            object_name=issue.object_name,
            owner_uuid=issue.owner_uuid,
            source_image=None,
            source_image_name=f"<{issue.orm_fallback_source or 'default'}>",
            source_width=1,
            source_height=1,
            region_x=issue.region_x,
            region_y=issue.region_y,
            region_size=issue.region_size,
            channel=issue.channel,
            channel_label=issue.channel_label,
        )
        prepared.append(PreparedTextureRegion(
            plan,
            array("f", (value, value, value, 1.0))
            * (issue.region_size * issue.region_size),
        ))
    return tuple(prepared)


def preflight_orm_sources(
    project,
    preflights: Iterable[TextureTransferPreflight],
    *,
    validate_only: bool = False,
    source_pixel_cache: dict | None = None,
    resample_cache: dict | None = None,
) -> dict[str, array]:
    """Read and validate every ORM source without touching destinations."""
    preflights = tuple(preflights)
    by_channel = {
        preflight.plans[0].channel: preflight
        for preflight in preflights
        if preflight.plans
    }
    for preflight in preflights:
        for issue in preflight.missing_sources:
            by_channel.setdefault(issue.channel, preflight)

    missing_preflight = next(
        (channel for channel in ORM_SOURCE_CHANNELS if channel not in by_channel),
        None,
    )
    if missing_preflight is not None:
        raise ORMPackingError(
            f"ORM {missing_preflight.replace('_', ' ').title()} preflight is unavailable."
        )

    all_missing = tuple(
        issue
        for channel in ORM_SOURCE_CHANNELS
        for issue in by_channel[channel].missing_sources
        if issue.channel == channel
    )
    incompatible = next(
        (issue for issue in all_missing if issue.orm_fallback_value is None),
        None,
    )
    if incompatible is not None:
        raise ORMPackingError(
            "ORM source is incompatible: " + incompatible.display_message
        )

    image_plan = build_atlas_image_plan(project)
    metadata_by_channel = {
        metadata.channel: metadata for metadata in image_plan.channels
    }
    source_pixel_cache = {} if source_pixel_cache is None else source_pixel_cache
    resample_cache = {} if resample_cache is None else resample_cache
    composed = {}
    for channel in ORM_SOURCE_CHANNELS:
        preflight = by_channel[channel]
        prepared = prepare_texture_regions(
            preflight.plans,
            source_pixel_cache=source_pixel_cache,
            resample_cache=resample_cache,
        )
        for region in prepared:
            pixels = region.pixels
            for index in range(0, len(pixels), 4):
                red, green, blue = (
                    float(pixels[index]),
                    float(pixels[index + 1]),
                    float(pixels[index + 2]),
                )
                if not (
                    isclose(red, green, rel_tol=0.0, abs_tol=1.0e-5)
                    and isclose(red, blue, rel_tol=0.0, abs_tol=1.0e-5)
                ):
                    raise ORMPackingError(
                        f"ORM {region.plan.channel_label} source for object "
                        f"'{region.plan.object_name}' is not a compatible grayscale mask."
                    )
        if validate_only:
            continue
        composed[channel] = compose_texture_atlas(
            atlas_size=image_plan.atlas_size,
            default_fill=metadata_by_channel[channel].default_fill,
            prepared_regions=(
                prepared + _prepared_orm_default_regions(all_missing, channel)
            ),
            channel=channel,
        )
    if validate_only:
        return {}
    compose_orm_atlas(composed)
    return composed


def apply_texture_atlas(
    destination_image,
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedTextureRegion],
    channel: str,
) -> None:
    """Commit one channel buffer write and restore it on runtime failure."""
    definition = _transfer_channel(channel)
    error_type = definition.error_type
    size = tuple(int(value) for value in getattr(destination_image, "size", ())[:2])
    if size != (int(atlas_size), int(atlas_size)):
        raise error_type(
            f"{definition.label} destination does not match the master Atlas Size."
        )
    original = _read_rgba_pixels(destination_image, atlas_size, atlas_size)
    composed = compose_texture_atlas(
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel=definition.channel,
    )
    try:
        _write_rgba_pixels(
            destination_image,
            composed,
            channel_label=definition.label,
            error_type=error_type,
        )
    except Exception as error:
        try:
            _write_rgba_pixels(
                destination_image,
                original,
                channel_label=definition.label,
                error_type=error_type,
            )
        except Exception as rollback_error:
            raise error_type(
                f"{definition.label} transfer failed: {error}. Destination "
                f"rollback also reported: {rollback_error}"
            ) from error
        raise error_type(
            f"{definition.label} transfer failed safely: {error}"
        ) from error


def apply_base_color_atlas(
    destination_image,
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedBaseColorRegion],
) -> None:
    return apply_texture_atlas(
        destination_image,
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="BASE_COLOR",
    )


def apply_roughness_atlas(
    destination_image,
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedRoughnessRegion],
) -> None:
    return apply_texture_atlas(
        destination_image,
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="ROUGHNESS",
    )


def apply_metallic_atlas(
    destination_image,
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedMetallicRegion],
) -> None:
    return apply_texture_atlas(
        destination_image,
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="METALLIC",
    )


def apply_normal_atlas(
    destination_image,
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedNormalRegion],
) -> None:
    return apply_texture_atlas(
        destination_image,
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
        channel="NORMAL",
    )


def _enabled_transfer_channels(image_plan, channels: Iterable[str]) -> tuple[str, ...]:
    requested = tuple(dict.fromkeys(str(channel) for channel in channels))
    for channel in requested:
        _transfer_channel(channel)
    generated = {
        metadata.channel for metadata in image_plan.channels if metadata.generated
    }
    return tuple(channel for channel in requested if channel in generated)


def _generation_destinations(image_plan, transfer_channels: Iterable[str]):
    selected = set(transfer_channels)
    return tuple(
        destination
        for destination in image_plan.destinations
        if (
            (not destination.packed and destination.output_id in selected)
            or (destination.packed and set(destination.source_channels) <= selected)
        )
    )


def generate_atlas_textures(
    project,
    objects,
    images,
    *,
    channels: Iterable[str] | None = None,
    allow_missing_sources: bool = False,
    preflights: Iterable[TextureTransferPreflight] | None = None,
    progress_callback=None,
) -> AtlasTextureGenerationResult:
    """Generate enabled supported channels as one rollback-safe transaction."""
    objects = tuple(objects)
    try:
        image_plan = build_atlas_image_plan(project)
        if channels is None:
            channels = tuple(
                metadata.channel
                for metadata in image_plan.channels
                if metadata.generated
            )
        transfer_channels = _enabled_transfer_channels(image_plan, channels)
        destinations = _generation_destinations(image_plan, transfer_channels)
    except Exception as error:
        return AtlasTextureGenerationResult(
            False,
            f"Could not plan Atlas texture destinations safely: {error}",
        )
    if not destinations:
        return AtlasTextureGenerationResult(
            False,
            "Enable the Base Color or another supported Output Map, or enable the ORM Packed Map, before generating Atlas textures.",
        )

    destination_channels = tuple(item.output_id for item in destinations)
    try:
        preflights = (
            inspect_selected_texture_transfers(
                project,
                objects,
                transfer_channels,
            )
            if preflights is None else tuple(preflights)
        )
        preflight_channels = tuple(
            (
                preflight.plans[0].channel
                if preflight.plans else next(
                    (issue.channel for issue in preflight.missing_sources if issue.channel),
                    "",
                )
            )
            for preflight in preflights
        )
        if preflight_channels != tuple(transfer_channels):
            raise TextureTransferError(
                "Cached texture preflight channels no longer match the requested outputs."
            )
        missing_sources = tuple(
            issue
            for preflight in preflights
            for issue in preflight.missing_sources
        )
        missing_sources = tuple(sorted(
            missing_sources,
            key=lambda issue: (issue.channel, issue.object_name, issue.reason),
        ))
        orm_requested = any(destination.output_id == "ORM" for destination in destinations)
        orm_sources_without_images = tuple(
            issue for issue in missing_sources
            if issue.channel in ORM_SOURCE_CHANNELS
        ) if orm_requested else ()
        source_pixel_cache = {}
        resample_cache = {}
        orm_channels = (
            preflight_orm_sources(
                project,
                preflights,
                source_pixel_cache=source_pixel_cache,
                resample_cache=resample_cache,
            )
            if orm_requested else {}
        )
        standalone_channels = {
            destination.output_id
            for destination in destinations
            if not destination.packed
        }
        confirmation_missing = tuple(
            issue for issue in missing_sources
            if issue.channel in standalone_channels
        )
        if confirmation_missing and not allow_missing_sources:
            return AtlasTextureGenerationResult(
                False,
                format_missing_texture_sources(confirmation_missing),
                missing_sources=confirmation_missing,
                confirmation_required=True,
            )
        progress_total = max(
            1,
            sum(len(preflight.plans) for preflight in preflights)
            + len(transfer_channels)
            + len(destinations),
        )
        progress_done = 0

        def advance(label):
            nonlocal progress_done
            progress_done += 1
            if progress_callback is not None:
                progress_callback(progress_done, progress_total, label)

        prepared_by_channel = {}
        for channel, preflight in zip(transfer_channels, preflights):
            prepared_by_channel[channel] = prepare_texture_regions(
                preflight.plans,
                source_pixel_cache=source_pixel_cache,
                resample_cache=resample_cache,
                progress_callback=lambda _done, _total, label: advance(label),
            )
        metadata_by_channel = {
            metadata.channel: metadata for metadata in image_plan.channels
        }
        composed_channels = {}
        for channel in transfer_channels:
            composed_channels[channel] = (
                orm_channels[channel]
                if channel in orm_channels
                else compose_texture_atlas(
                    atlas_size=image_plan.atlas_size,
                    default_fill=metadata_by_channel[channel].default_fill,
                    prepared_regions=prepared_by_channel[channel],
                    channel=channel,
                )
            )
            advance(channel)
        composed_by_destination = {
            destination.output_id: (
                compose_orm_atlas(orm_channels)
                if destination.output_id == "ORM"
                else composed_channels[destination.output_id]
            )
            for destination in destinations
        }
    except Exception as error:
        message = str(error) if isinstance(error, TextureTransferError) else (
            f"Could not prepare Atlas texture transfer safely: {error}"
        )
        return AtlasTextureGenerationResult(False, message)

    all_plans = tuple(
        plan for preflight in preflights for plan in preflight.plans
    )
    existing_by_channel = {}
    snapshots = {}
    was_current = {}
    try:
        for destination in destinations:
            existing = images.get(destination.image_name)
            if existing is not None and any(
                _image_identity(plan.source_image) == _image_identity(existing)
                for plan in all_plans
            ):
                return AtlasTextureGenerationResult(
                    False,
                    f"The managed {destination.output_id.replace('_', ' ').title()} "
                    "destination cannot also be a source image.",
                )
            if existing is not None:
                was_current[destination.output_id] = is_current_generated_destination(
                    existing,
                    image_plan,
                    destination,
                )
                existing_by_channel[destination.output_id] = existing
                snapshots[destination.output_id] = (
                    _snapshot_image_configuration(existing),
                    _read_rgba_pixels(
                        existing,
                        image_plan.atlas_size,
                        image_plan.atlas_size,
                    ),
                )
        creation = create_destination_images(
            project,
            images,
            destination_ids=destination_channels,
        )
    except Exception as error:
        return AtlasTextureGenerationResult(
            False,
            f"Could not prepare Atlas texture destinations safely: {error}",
        )
    if not creation.success:
        return AtlasTextureGenerationResult(False, creation.message)

    unchanged_channels = set()
    try:
        for destination in destinations:
            definition = (
                _transfer_channel(destination.output_id)
                if not destination.packed
                else TransferChannelDefinition("ORM", "ORM", ORMPackingError)
            )
            destination_image = images.get(destination.image_name)
            settings = getattr(destination_image, "colorspace_settings", None)
            if destination.is_data and (
                settings is None or not bool(getattr(settings, "is_data", False))
            ):
                raise definition.error_type(
                    f"{definition.label} destination is not configured as Non-Color data."
                )
            previous = snapshots.get(destination.output_id)
            composed = composed_by_destination[destination.output_id]
            if previous is not None and previous[1] == composed:
                unchanged_channels.add(destination.output_id)
            else:
                _write_rgba_pixels(
                    destination_image,
                    composed,
                    channel_label=definition.label,
                    error_type=definition.error_type,
                )
            advance(destination.output_id)
        for destination in destinations:
            if not (
                destination.output_id in unchanged_channels
                and was_current.get(destination.output_id, False)
            ):
                mark_destination_generated(images.get(destination.image_name))
    except Exception as error:
        rollback_errors = []
        for name in creation.created_names:
            try:
                image = images.get(name)
                if image is not None:
                    images.remove(image)
            except Exception as rollback_error:
                rollback_errors.append(
                    f"could not remove new image '{name}': {rollback_error}"
                )
        for channel, existing in existing_by_channel.items():
            configuration, pixels = snapshots[channel]
            try:
                _restore_image_configuration(existing, configuration)
                definition = (
                    _transfer_channel(channel)
                    if channel != "ORM"
                    else TransferChannelDefinition("ORM", "ORM", ORMPackingError)
                )
                _write_rgba_pixels(
                    existing,
                    pixels,
                    channel_label=definition.label,
                    error_type=definition.error_type,
                )
            except Exception as rollback_error:
                rollback_errors.append(
                    f"could not restore {channel} destination: {rollback_error}"
                )
        message = str(error) if isinstance(error, TextureTransferError) else (
            f"Atlas texture transfer failed safely: {error}"
        )
        if rollback_errors:
            message += " Cleanup also reported: " + "; ".join(rollback_errors)
        return AtlasTextureGenerationResult(False, message)

    transferred_names = tuple(sorted(
        {plan.object_name for plan in all_plans}
        | {
            issue.object_name
            for issue in orm_sources_without_images
            if issue.orm_fallback_value is not None
        }
    ))
    channel_labels = tuple(
        (
            _transfer_channel(channel).label
            if channel != "ORM" else "ORM"
        )
        for channel in destination_channels
    )
    message_suffixes = []
    if confirmation_missing:
        message_suffixes.append(
            f"{len(confirmation_missing)} missing standalone object/channel "
            "combination(s) used defined channel backgrounds."
        )
    orm_defaulted = tuple(
        issue for issue in orm_sources_without_images
        if issue.orm_fallback_value is not None
    )
    if orm_defaulted:
        message_suffixes.append(
            f"{len(orm_defaulted)} missing ORM object/channel combination(s) "
            "used safe channel defaults or unlinked material values."
        )
    if unchanged_channels:
        message_suffixes.append(
            f"Skipped {len(unchanged_channels)} unchanged map write"
            f"{'s' if len(unchanged_channels) != 1 else ''}."
        )
    skipped_suffix = (
        " " + " ".join(message_suffixes) if message_suffixes else ""
    )
    return AtlasTextureGenerationResult(
        True,
        f"Generated {' and '.join(channel_labels)} Atlas textures for "
        f"{len(transferred_names)} object{'s' if len(transferred_names) != 1 else ''}."
        f"{skipped_suffix}",
        transferred_names,
        creation.created_names,
        creation.reused_names,
        missing_sources,
        False,
        destination_channels,
        tuple(
            channel for channel in destination_channels if channel in unchanged_channels
        ),
    )


def generate_base_color_atlas(
    project,
    objects,
    images,
    *,
    allow_missing_sources: bool = False,
) -> BaseColorGenerationResult:
    return generate_atlas_textures(
        project,
        objects,
        images,
        channels=("BASE_COLOR",),
        allow_missing_sources=allow_missing_sources,
    )


def generate_roughness_atlas(
    project,
    objects,
    images,
    *,
    allow_missing_sources: bool = False,
) -> RoughnessGenerationResult:
    return generate_atlas_textures(
        project,
        objects,
        images,
        channels=("ROUGHNESS",),
        allow_missing_sources=allow_missing_sources,
    )


def generate_metallic_atlas(
    project,
    objects,
    images,
    *,
    allow_missing_sources: bool = False,
) -> MetallicGenerationResult:
    return generate_atlas_textures(
        project,
        objects,
        images,
        channels=("METALLIC",),
        allow_missing_sources=allow_missing_sources,
    )


def generate_normal_atlas(
    project,
    objects,
    images,
    *,
    allow_missing_sources: bool = False,
) -> NormalGenerationResult:
    return generate_atlas_textures(
        project,
        objects,
        images,
        channels=("NORMAL",),
        allow_missing_sources=allow_missing_sources,
    )


def generate_ao_atlas(
    project, objects, images, *, allow_missing_sources: bool = False,
) -> AOGenerationResult:
    return generate_atlas_textures(
        project, objects, images,
        channels=("AO",),
        allow_missing_sources=allow_missing_sources,
    )


def generate_emission_atlas(
    project, objects, images, *, allow_missing_sources: bool = False,
) -> EmissionGenerationResult:
    return generate_atlas_textures(
        project, objects, images,
        channels=("EMISSION",),
        allow_missing_sources=allow_missing_sources,
    )


def generate_alpha_atlas(
    project, objects, images, *, allow_missing_sources: bool = False,
) -> AlphaGenerationResult:
    return generate_atlas_textures(
        project, objects, images,
        channels=("ALPHA",),
        allow_missing_sources=allow_missing_sources,
    )


def _resolved_path(path: object, resolver) -> str:
    value = str(path or "").strip()
    if not value:
        return ""
    resolved = resolver(value) if callable(resolver) else value
    return os.path.abspath(str(resolved))


def _iter_images(images) -> tuple:
    try:
        return tuple(images)
    except TypeError:
        items = getattr(images, "items", None)
        if isinstance(items, dict):
            return tuple(items.values())
        return ()


def _channel_label(plan, output_id: str) -> str:
    if str(output_id) == "ORM":
        return "ORM"
    return next(
        (channel.label for channel in plan.channels if channel.channel == output_id),
        str(output_id).replace("_", " ").title(),
    )


def _generated_map_candidate(
    project,
    images,
    output_id: str,
    *,
    resolve_path=None,
) -> tuple:
    plan = build_atlas_image_plan(project)
    output_id = str(output_id)
    label = _channel_label(plan, output_id)
    destination = next(
        (item for item in plan.destinations if item.output_id == output_id),
        None,
    )
    if destination is None:
        raise TextureTransferError(
            f"{label} is not enabled in the current Atlas output set."
        )
    image = images.get(destination.image_name)
    issue = current_generated_destination_issue(image, plan, destination)
    if issue is not None:
        raise TextureTransferError(
            f"The latest generated {label} map {issue}."
        )
    filepath = _resolved_path(destination.save_path, resolve_path)
    if not filepath:
        raise TextureTransferError("Choose a valid Output Directory first.")
    return plan, destination, image, filepath, label


def _path_collides_with_other_image(
    image,
    filepath: str,
    images,
    resolve_path,
    path_owners=None,
) -> bool:
    normalized_output = os.path.normcase(filepath)
    if path_owners is not None:
        identity = _image_identity(image)
        return any(
            owner != identity
            for owner in path_owners.get(normalized_output, ())
        )
    for other in _iter_images(images):
        if other is image:
            continue
        for attribute in ("filepath_raw", "filepath"):
            candidate = getattr(other, attribute, "")
            if not candidate:
                continue
            try:
                normalized_candidate = os.path.normcase(
                    _resolved_path(candidate, resolve_path)
                )
            except Exception:
                continue
            if normalized_candidate == normalized_output:
                return True
    return False


def _image_path_owners(images, resolve_path) -> dict[str, set[int]]:
    """Resolve every Blender image path once for multi-output validation/save."""
    owners: dict[str, set[int]] = {}
    for image in _iter_images(images):
        identity = _image_identity(image)
        for attribute in ("filepath_raw", "filepath"):
            candidate = getattr(image, attribute, "")
            if not candidate:
                continue
            try:
                normalized = os.path.normcase(
                    _resolved_path(candidate, resolve_path)
                )
            except Exception:
                continue
            owners.setdefault(normalized, set()).add(identity)
    return owners


def _save_managed_image(
    image,
    destination,
    filepath: str,
    make_directories,
) -> None:
    """Save a managed destination, restoring its settings on failure."""
    directory = os.path.dirname(filepath)
    if directory:
        make_directories(directory, exist_ok=True)
    save = getattr(image, "save", None)
    if not callable(save):
        raise TextureTransferError("Blender image save API is unavailable.")
    old_format = getattr(image, "file_format", None)
    old_filepath = getattr(image, "filepath_raw", None)
    try:
        if old_format is not None:
            image.file_format = destination.file_format
        if old_filepath is not None:
            image.filepath_raw = filepath
        # This is an Adaptive Atlas-managed destination, not a source image.
        # Saving it normally clears Blender's dirty flag and makes subsequent
        # unsaved-image checks meaningful.
        save(filepath=filepath, quality=0, save_copy=False)
    except Exception:
        if old_format is not None:
            image.file_format = old_format
        if old_filepath is not None:
            image.filepath_raw = old_filepath
        raise


def validate_texture_output(
    project,
    images,
    *,
    output_ids: tuple[str, ...] | None = None,
    require_generated: bool = False,
    resolve_path=None,
    path_exists=os.path.exists,
    path_is_dir=os.path.isdir,
    path_access=os.access,
) -> TextureOutputValidationResult:
    """Validate selected standalone texture output without writing anything."""
    issues = []
    existing = []
    unsaved = []
    saveable = []
    try:
        plan = build_atlas_image_plan(project)
    except Exception as error:
        issue = TextureOutputValidationIssue("ERROR", str(error))
        return TextureOutputValidationResult(False, str(error), (issue,))

    destinations = tuple(
        destination
        for destination in plan.destinations
        if output_ids is None or destination.output_id in output_ids
    )
    if not destinations:
        message = "Select at least one Output Map or Packed Map first."
        return TextureOutputValidationResult(
            False,
            message,
            (TextureOutputValidationIssue("ERROR", message),),
        )
    configured_directory = str(
        getattr(project, "output_directory", "") or ""
    ).strip()
    if not configured_directory:
        message = "Choose a valid Output Directory first."
        return TextureOutputValidationResult(
            False,
            message,
            (TextureOutputValidationIssue("ERROR", message),),
        )
    try:
        resolved_directory = _resolved_path(configured_directory, resolve_path)
    except Exception as error:
        message = f"Could not resolve the Output Directory: {error}"
        return TextureOutputValidationResult(
            False,
            message,
            (TextureOutputValidationIssue("ERROR", message),),
        )
    if path_exists(resolved_directory) and not path_is_dir(resolved_directory):
        issues.append(TextureOutputValidationIssue(
            "ERROR",
            f"Output Directory is an existing file: {resolved_directory}",
        ))
    else:
        writable_parent = resolved_directory
        while writable_parent and not path_exists(writable_parent):
            parent = os.path.dirname(writable_parent)
            if parent == writable_parent:
                break
            writable_parent = parent
        if (
            not writable_parent
            or not path_exists(writable_parent)
            or not path_is_dir(writable_parent)
            or not path_access(writable_parent, os.W_OK)
        ):
            issues.append(TextureOutputValidationIssue(
                "ERROR",
                f"Output Directory is not writable: {resolved_directory}",
            ))

    overwrite_policy = str(
        getattr(project, "output_overwrite_policy", "CONFIRM") or "CONFIRM"
    )
    if overwrite_policy not in {"NEVER", "CONFIRM", "OVERWRITE"}:
        issues.append(TextureOutputValidationIssue(
            "ERROR",
            f"Unknown texture overwrite policy: {overwrite_policy}",
        ))

    resolved_paths = []
    path_owners = _image_path_owners(images, resolve_path)
    for destination in destinations:
        label = _channel_label(plan, destination.output_id)
        try:
            filepath = _resolved_path(destination.save_path, resolve_path)
        except Exception as error:
            issues.append(TextureOutputValidationIssue(
                "ERROR",
                f"Could not resolve the {label} output path: {error}",
                destination.output_id,
            ))
            continue
        if not filepath:
            issues.append(TextureOutputValidationIssue(
                "ERROR",
                f"{label} has no output path.",
                destination.output_id,
            ))
            continue
        resolved_paths.append((destination, filepath, label))
        if path_is_dir(filepath):
            issues.append(TextureOutputValidationIssue(
                "ERROR",
                f"{label} output path is a directory, not a file: {filepath}",
                destination.output_id,
            ))
            continue
        image = images.get(destination.image_name)
        current_issue = current_generated_destination_issue(
            image,
            plan,
            destination,
        )
        if current_issue is not None:
            issues.append(TextureOutputValidationIssue(
                "ERROR" if require_generated else "WARNING",
                f"The latest generated {label} map {current_issue}.",
                destination.output_id,
            ))
        else:
            saveable.append(label)
            unsaved_issue = current_destination_unsaved_issue(
                image,
                plan,
                destination,
                filepath=filepath,
                path_exists=path_exists,
            )
            if unsaved_issue is not None:
                unsaved.append(label)
        if _path_collides_with_other_image(
            image,
            filepath,
            images,
            resolve_path,
            path_owners,
        ):
            issues.append(TextureOutputValidationIssue(
                "ERROR",
                f"Refusing to overwrite a source or unrelated image file: {filepath}",
                destination.output_id,
            ))
        if path_exists(filepath):
            existing.append(filepath)
            severity = "ERROR" if overwrite_policy == "NEVER" else "WARNING"
            issues.append(TextureOutputValidationIssue(
                severity,
                f"Output file already exists: {filepath}",
                destination.output_id,
            ))

    normalized = tuple(os.path.normcase(path) for _destination, path, _label in resolved_paths)
    if len(set(normalized)) != len(normalized):
        issues.append(TextureOutputValidationIssue(
            "ERROR",
            "Generated output maps resolve to duplicate file paths.",
        ))

    errors = tuple(issue for issue in issues if issue.severity == "ERROR")
    valid = not errors
    if valid:
        message = (
            f"Texture output is valid for {len(destinations)} selected map"
            f"{'s' if len(destinations) != 1 else ''}."
        )
    else:
        message = errors[0].message
    return TextureOutputValidationResult(
        valid,
        message,
        tuple(issues),
        tuple(existing),
        tuple(unsaved),
        tuple(saveable),
    )


def unsaved_generated_channels(
    project,
    images,
    *,
    resolve_path=None,
    path_exists=os.path.exists,
) -> tuple[str, ...]:
    """Return current generated standalone maps with pixels not safely saved."""
    try:
        plan = build_atlas_image_plan(project)
    except Exception:
        return ()
    unsaved = []
    for destination in plan.destinations:
        image = images.get(destination.image_name)
        if not is_current_generated_destination(image, plan, destination):
            continue
        try:
            filepath = _resolved_path(destination.save_path, resolve_path)
        except Exception:
            filepath = ""
        if current_destination_unsaved_issue(
            image,
            plan,
            destination,
            filepath=filepath,
            path_exists=path_exists,
        ) is not None:
            unsaved.append(_channel_label(plan, destination.output_id))
    return tuple(unsaved)


def save_generated_map(
    project,
    images,
    output_id: str,
    *,
    resolve_path=None,
    path_exists=os.path.exists,
    make_directories=os.makedirs,
    overwrite: bool = False,
) -> GeneratedMapSaveResult:
    """Save exactly one latest current-Atlas generated output map."""
    try:
        _plan, _destination, image, filepath, label = _generated_map_candidate(
            project,
            images,
            output_id,
            resolve_path=resolve_path,
        )
    except Exception as error:
        return GeneratedMapSaveResult(
            False,
            f"{error}",
            output_id=str(output_id),
        )

    if _path_collides_with_other_image(image, filepath, images, resolve_path):
        return GeneratedMapSaveResult(
            False,
            f"Refusing to overwrite a source or unrelated image file: {filepath}",
            output_id=str(output_id),
        )
    if path_exists(filepath) and not overwrite:
        return GeneratedMapSaveResult(
            False,
            f"Output file already exists; no file was overwritten: {filepath}",
            output_id=str(output_id),
        )

    try:
        _save_managed_image(image, _destination, filepath, make_directories)
        mark_destination_saved(image, _destination, filepath)
    except Exception as error:
        return GeneratedMapSaveResult(
            False,
            f"Could not save the {label} Atlas texture safely: {error}",
            output_id=str(output_id),
        )
    return GeneratedMapSaveResult(
        True,
        f"Saved {label} Atlas texture: {filepath}",
        filepath,
        str(output_id),
    )


def save_generated_maps(
    project,
    images,
    *,
    resolve_path=None,
    path_exists=os.path.exists,
    make_directories=os.makedirs,
    overwrite: bool = False,
    progress_callback=None,
) -> GeneratedMapsSaveResult:
    """Save current generated standalone maps; missing channels are skipped."""
    try:
        plan = build_atlas_image_plan(project)
    except Exception as error:
        return GeneratedMapsSaveResult(
            False,
            f"Could not plan generated map output safely: {error}",
        )

    candidates = []
    skipped = []
    path_owners = _image_path_owners(images, resolve_path)
    for destination in plan.destinations:
        label = _channel_label(plan, destination.output_id)
        image = images.get(destination.image_name)
        if not is_current_generated_destination(image, plan, destination):
            skipped.append(label)
            continue
        try:
            filepath = _resolved_path(destination.save_path, resolve_path)
        except Exception as error:
            return GeneratedMapsSaveResult(
                False,
                f"Could not resolve the {label} output path: {error}",
                skipped_channels=tuple(skipped),
            )
        if not filepath:
            return GeneratedMapsSaveResult(
                False,
                "Choose a valid Output Directory first.",
                skipped_channels=tuple(skipped),
            )
        if _path_collides_with_other_image(
            image,
            filepath,
            images,
            resolve_path,
            path_owners,
        ):
            return GeneratedMapsSaveResult(
                False,
                f"Refusing to overwrite a source or unrelated image file: {filepath}",
                skipped_channels=tuple(skipped),
            )
        candidates.append((destination, image, filepath, label))

    if not candidates:
        return GeneratedMapsSaveResult(
            True,
            "No current generated output maps are available; missing maps were skipped.",
            skipped_channels=tuple(skipped),
        )

    normalized_paths = tuple(
        os.path.normcase(item[2]) for item in candidates
    )
    if len(set(normalized_paths)) != len(normalized_paths):
        return GeneratedMapsSaveResult(
            False,
            "Generated output maps resolve to duplicate file paths; nothing was saved.",
            skipped_channels=tuple(skipped),
        )
    for _destination, _image, filepath, _label in candidates:
        if path_exists(filepath) and not overwrite:
            return GeneratedMapsSaveResult(
                False,
                f"Output file already exists; nothing was saved: {filepath}",
                skipped_channels=tuple(skipped),
            )

    saved = []
    try:
        total = len(candidates)
        for index, (destination, image, filepath, label) in enumerate(candidates):
            if progress_callback is not None:
                try:
                    progress_callback(index, total, f"Saving {label}")
                except Exception:
                    pass
            _save_managed_image(image, destination, filepath, make_directories)
            mark_destination_saved(image, destination, filepath)
            saved.append(filepath)
            if progress_callback is not None:
                try:
                    progress_callback(index + 1, total, f"Saved {label}")
                except Exception:
                    pass
    except Exception as error:
        return GeneratedMapsSaveResult(
            False,
            f"Could not save all generated Atlas maps safely: {error}",
            tuple(saved),
            tuple(skipped),
        )

    skipped_suffix = (
        f" Skipped unavailable: {', '.join(skipped)}."
        if skipped else ""
    )
    return GeneratedMapsSaveResult(
        True,
        f"Saved {len(saved)} generated Atlas map{'s' if len(saved) != 1 else ''}."
        f"{skipped_suffix}",
        tuple(saved),
        tuple(skipped),
    )


def save_base_color_atlas(
    project,
    images,
    *,
    resolve_path=None,
    path_exists=os.path.exists,
    make_directories=os.makedirs,
    overwrite: bool = False,
) -> BaseColorSaveResult:
    """Compatibility wrapper for the Base Color save API."""
    return save_generated_map(
        project,
        images,
        "BASE_COLOR",
        resolve_path=resolve_path,
        path_exists=path_exists,
        make_directories=make_directories,
        overwrite=overwrite,
    )
