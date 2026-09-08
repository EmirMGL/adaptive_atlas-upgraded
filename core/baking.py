"""Deterministic Base Color image transfer for Adaptive Atlas 0.4.3.

This module transfers compatible Image Texture pixels directly; it never calls
Blender's render/bake operators and therefore cannot include scene lighting or
rendered shading. The complete source image maps to the complete canonical
owned region, matching the already-generated ``AdaptiveAtlasUV`` transform.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from math import floor, isclose
from typing import Iterable, Sequence

from .images import (
    _restore_image_configuration,
    _snapshot_image_configuration,
    build_atlas_image_plan,
    create_destination_images,
)
from .materials import analyze_object_materials
from .uv import find_uv_layer, uv_layer_coordinates
from .uv_generation import (
    ADAPTIVE_ATLAS_UV_NAME,
    UVGenerationError,
    map_uv_coordinates_to_region,
)


SUPPORTED_SOURCE_TYPES = frozenset({"FILE", "GENERATED"})


class BaseColorTransferError(RuntimeError):
    """A clean, artist-facing Base Color transfer failure."""


@dataclass(frozen=True, slots=True)
class BaseColorTransferPlan:
    object_name: str
    owner_uuid: str
    source_image: object
    source_image_name: str
    source_width: int
    source_height: int
    region_x: int
    region_y: int
    region_size: int


@dataclass(frozen=True, slots=True)
class PreparedBaseColorRegion:
    plan: BaseColorTransferPlan
    pixels: array


@dataclass(frozen=True, slots=True)
class BaseColorGenerationResult:
    success: bool
    message: str
    object_names: tuple[str, ...] = ()
    created_names: tuple[str, ...] = ()
    reused_names: tuple[str, ...] = ()

    @property
    def transferred_count(self) -> int:
        return len(self.object_names)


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


def _write_rgba_pixels(image, values: Sequence[float]) -> None:
    pixels = getattr(image, "pixels", None)
    if pixels is None or len(pixels) != len(values):
        raise BaseColorTransferError("Base Color destination pixel buffer is unavailable.")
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


def _validate_adaptive_atlas_uv(obj, atlas_size: int) -> None:
    name = str(getattr(obj, "name", "<unnamed>"))
    mesh = getattr(obj, "data", None)
    allocation = obj.adaptive_atlas
    source_name = str(getattr(allocation, "source_uv_layer", "") or "").strip()
    source = find_uv_layer(mesh, source_name)
    target = find_uv_layer(mesh, ADAPTIVE_ATLAS_UV_NAME)
    if source is None:
        raise BaseColorTransferError(
            f"Object '{name}' Source UV layer '{source_name}' is missing."
        )
    if target is None:
        raise BaseColorTransferError(
            f"Object '{name}' has no {ADAPTIVE_ATLAS_UV_NAME}; generate it first."
        )
    try:
        expected = map_uv_coordinates_to_region(
            uv_layer_coordinates(source),
            atlas_size=atlas_size,
            region_x=int(allocation.assigned_x),
            region_y=int(allocation.assigned_y),
            region_size=int(allocation.assigned_width),
        )
        actual = uv_layer_coordinates(target)
    except UVGenerationError as error:
        raise BaseColorTransferError(f"Object '{name}': {error}") from error
    if len(actual) != len(expected) or any(
        not isclose(actual_axis, expected_axis, rel_tol=0.0, abs_tol=1.0e-6)
        for actual_pair, expected_pair in zip(actual, expected)
        for actual_axis, expected_axis in zip(actual_pair, expected_pair)
    ):
        raise BaseColorTransferError(
            f"Object '{name}' {ADAPTIVE_ATLAS_UV_NAME} does not match its current "
            "Source UV and Atlas allocation; regenerate Atlas UVs first."
        )


def _base_color_source_for_object(obj):
    name = str(getattr(obj, "name", "<unnamed>"))
    records = analyze_object_materials(obj).records_for_channel("BASE_COLOR")
    if not records:
        raise BaseColorTransferError(
            f"Object '{name}' has no Base Color material analysis record."
        )
    unsupported = next((record for record in records if not record.supported), None)
    if unsupported is not None:
        reason = (
            unsupported.issues[0].message
            if unsupported.issues
            else "unsupported Base Color source"
        )
        material = unsupported.material_name or "<No Material>"
        raise BaseColorTransferError(
            f"Object '{name}', material '{material}', Base Color: {reason}"
        )
    images = {_image_identity(record.image): record.image for record in records}
    if len(images) != 1:
        raise BaseColorTransferError(
            f"Object '{name}' uses multiple Base Color source images across its "
            "material slots; one object-owned region requires one complete source image."
        )
    record = records[0]
    source_type = str(record.image_source or "").upper()
    if source_type not in SUPPORTED_SOURCE_TYPES:
        raise BaseColorTransferError(
            f"Object '{name}', Base Color image '{record.image_name}': source type "
            f"'{source_type or '<unknown>'}' is unsupported for deterministic transfer."
        )
    return record.image, record


def build_base_color_transfer_plans(
    project,
    objects: Iterable[object],
) -> tuple[BaseColorTransferPlan, ...]:
    """Preflight compatible participants without changing Blender data."""
    atlas_size = int(getattr(project, "atlas_size", 0))
    if atlas_size <= 0:
        raise BaseColorTransferError("Atlas Size must be positive.")
    plans = []
    for obj in objects:
        name = str(getattr(obj, "name", "<unnamed>"))
        if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
            raise BaseColorTransferError(f"Object '{name}' is not a mesh.")
        allocation = getattr(obj, "adaptive_atlas", None)
        if allocation is None or not bool(getattr(allocation, "enabled", False)):
            raise BaseColorTransferError(
                f"Object '{name}' is not enabled for Adaptive Atlas."
            )
        if str(getattr(allocation, "allocation_state", "")) != "ALLOCATED":
            raise BaseColorTransferError(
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
            raise BaseColorTransferError(
                f"Object '{name}' has an invalid Atlas pixel allocation."
            )
        owner_uuid = str(getattr(allocation, "allocation_id", "") or "").strip()
        if not owner_uuid:
            raise BaseColorTransferError(
                f"Object '{name}' has no stable allocation owner UUID."
            )
        _validate_adaptive_atlas_uv(obj, atlas_size)
        image, record = _base_color_source_for_object(obj)
        source_width, source_height = record.image_size
        plans.append(BaseColorTransferPlan(
            object_name=name,
            owner_uuid=owner_uuid,
            source_image=image,
            source_image_name=str(record.image_name or "<unnamed>"),
            source_width=int(source_width),
            source_height=int(source_height),
            region_x=x,
            region_y=y,
            region_size=width,
        ))

    if not plans:
        raise BaseColorTransferError(
            "No participating mesh objects are available for Base Color transfer."
        )
    plans.sort(
        key=lambda plan: (
            plan.region_y,
            plan.region_x,
            plan.region_size,
            plan.owner_uuid,
        )
    )
    for index, first in enumerate(plans):
        for second in plans[index + 1:]:
            separated = (
                first.region_x + first.region_size <= second.region_x
                or second.region_x + second.region_size <= first.region_x
                or first.region_y + first.region_size <= second.region_y
                or second.region_y + second.region_size <= first.region_y
            )
            if not separated:
                raise BaseColorTransferError(
                    f"Base Color regions overlap for '{first.object_name}' and "
                    f"'{second.object_name}'."
                )
    return tuple(plans)


def prepare_base_color_regions(
    plans: Iterable[BaseColorTransferPlan],
) -> tuple[PreparedBaseColorRegion, ...]:
    """Read and resample every source before any destination is changed."""
    prepared = []
    for plan in plans:
        source = _read_rgba_pixels(
            plan.source_image,
            plan.source_width,
            plan.source_height,
        )
        prepared.append(PreparedBaseColorRegion(
            plan,
            resample_rgba_bilinear(
                source,
                plan.source_width,
                plan.source_height,
                plan.region_size,
                plan.region_size,
                force_opaque=True,
            ),
        ))
    return tuple(prepared)


def compose_base_color_atlas(
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedBaseColorRegion],
) -> array:
    """Compose Base Color in memory; each object writes only its owned region."""
    atlas_size = int(atlas_size)
    if atlas_size <= 0 or len(default_fill) != 4:
        raise BaseColorTransferError("Invalid Base Color destination configuration.")
    output = array("f", default_fill) * (atlas_size * atlas_size)
    prepared_regions = tuple(prepared_regions)
    for index, prepared in enumerate(prepared_regions):
        plan = prepared.plan
        if (
            plan.region_size <= 0
            or plan.region_x < 0
            or plan.region_y < 0
            or plan.region_x + plan.region_size > atlas_size
            or plan.region_y + plan.region_size > atlas_size
        ):
            raise BaseColorTransferError(
                f"Prepared Base Color region for '{plan.object_name}' is outside Atlas bounds."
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
                raise BaseColorTransferError(
                    f"Prepared Base Color regions overlap for '{plan.object_name}' "
                    f"and '{second.object_name}'."
                )
        expected = plan.region_size * plan.region_size * 4
        if len(prepared.pixels) != expected:
            raise BaseColorTransferError(
                f"Prepared Base Color data for '{plan.object_name}' has the wrong size."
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


def apply_base_color_atlas(
    destination_image,
    *,
    atlas_size: int,
    default_fill: Sequence[float],
    prepared_regions: Iterable[PreparedBaseColorRegion],
) -> None:
    """Commit one destination buffer write and restore it on runtime failure."""
    size = tuple(int(value) for value in getattr(destination_image, "size", ())[:2])
    if size != (int(atlas_size), int(atlas_size)):
        raise BaseColorTransferError(
            "Base Color destination does not match the master Atlas Size."
        )
    original = _read_rgba_pixels(destination_image, atlas_size, atlas_size)
    composed = compose_base_color_atlas(
        atlas_size=atlas_size,
        default_fill=default_fill,
        prepared_regions=prepared_regions,
    )
    try:
        _write_rgba_pixels(destination_image, composed)
    except Exception as error:
        try:
            _write_rgba_pixels(destination_image, original)
        except Exception as rollback_error:
            raise BaseColorTransferError(
                f"Base Color transfer failed: {error}. Destination rollback also "
                f"reported: {rollback_error}"
            ) from error
        raise BaseColorTransferError(
            f"Base Color transfer failed safely: {error}"
        ) from error


def generate_base_color_atlas(project, objects, images) -> BaseColorGenerationResult:
    """Preflight, create/reuse, and transactionally generate Base Color only."""
    try:
        image_plan = build_atlas_image_plan(project)
    except Exception as error:
        return BaseColorGenerationResult(
            False,
            f"Could not plan the Base Color destination safely: {error}",
        )
    destination = next(
        (item for item in image_plan.destinations if item.output_id == "BASE_COLOR"),
        None,
    )
    if destination is None:
        return BaseColorGenerationResult(
            False,
            "Enable the Base Color Output Map before generating Atlas textures.",
        )
    try:
        plans = build_base_color_transfer_plans(project, objects)
        prepared = prepare_base_color_regions(plans)
    except Exception as error:
        message = (
            str(error)
            if isinstance(error, BaseColorTransferError)
            else f"Could not prepare Base Color transfer safely: {error}"
        )
        return BaseColorGenerationResult(False, message)

    try:
        existing = images.get(destination.image_name)
    except Exception as error:
        return BaseColorGenerationResult(
            False,
            f"Could not inspect the Base Color destination safely: {error}",
        )
    if existing is not None and any(
        _image_identity(plan.source_image) == _image_identity(existing)
        for plan in plans
    ):
        return BaseColorGenerationResult(
            False,
            "The managed Base Color destination cannot also be a source image.",
        )
    try:
        existing_snapshot = (
            None if existing is None else _snapshot_image_configuration(existing)
        )
        creation = create_destination_images(
            project,
            images,
            destination_ids=("BASE_COLOR",),
        )
    except Exception as error:
        return BaseColorGenerationResult(
            False,
            f"Could not prepare the Base Color destination safely: {error}",
        )
    if not creation.success:
        return BaseColorGenerationResult(False, creation.message)
    destination_image = images.get(destination.image_name)
    try:
        apply_base_color_atlas(
            destination_image,
            atlas_size=image_plan.atlas_size,
            default_fill=destination.default_fill,
            prepared_regions=prepared,
        )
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
        if existing is not None and existing_snapshot is not None:
            try:
                _restore_image_configuration(existing, existing_snapshot)
            except Exception as rollback_error:
                rollback_errors.append(
                    f"could not restore destination metadata: {rollback_error}"
                )
        message = str(error) if isinstance(error, BaseColorTransferError) else (
            f"Base Color transfer failed safely: {error}"
        )
        if rollback_errors:
            message += " Cleanup also reported: " + "; ".join(rollback_errors)
        return BaseColorGenerationResult(False, message)

    names = tuple(plan.object_name for plan in plans)
    noun = "object" if len(names) == 1 else "objects"
    return BaseColorGenerationResult(
        True,
        f"Generated Base Color Atlas texture for {len(names)} {noun}.",
        names,
        creation.created_names,
        creation.reused_names,
    )
