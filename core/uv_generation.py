"""Deterministic, transactional AdaptiveAtlasUV regeneration for 0.3.4."""

from __future__ import annotations

from dataclasses import dataclass
from math import isclose, isfinite
from typing import Iterable, Sequence

from .uv import (
    analyze_source_uv,
    find_uv_layer,
    uv_layer_coordinates,
)


ADAPTIVE_ATLAS_UV_NAME = "AdaptiveAtlasUV"


class UVGenerationError(RuntimeError):
    """A clean, artist-facing UV generation failure."""


@dataclass(frozen=True, slots=True)
class UVRegionRect:
    """Normalized boundaries derived from one canonical pixel allocation."""

    min_u: float
    min_v: float
    max_u: float
    max_v: float

    @property
    def width(self) -> float:
        return self.max_u - self.min_u

    @property
    def height(self) -> float:
        return self.max_v - self.min_v


@dataclass(frozen=True, slots=True)
class ObjectUVGenerationPlan:
    object_name: str
    mesh: object
    source_layer_name: str
    coordinates: tuple[tuple[float, float], ...]


@dataclass(frozen=True, slots=True)
class UVGenerationResult:
    object_names: tuple[str, ...]

    @property
    def generated_count(self) -> int:
        return len(self.object_names)


@dataclass(slots=True)
class _TargetSnapshot:
    mesh: object
    existed: bool
    coordinates: tuple[tuple[float, float], ...]
    active_name: str | None
    active_index: int | None
    render_index: int | None
    render_name: str | None


def is_adaptive_atlas_uv_layer_name(name: str) -> bool:
    """Return whether *name* belongs to Blender's generated-layer namespace.

    Blender resolves a repeated ``new(name="AdaptiveAtlasUV")`` request by
    appending a numeric suffix such as ``.001``. Those names are reserved as
    generated Atlas UV output too; accepting one as Source UV would make a
    later regeneration cumulative instead of canonical.
    """
    name = str(name).strip()
    if name == ADAPTIVE_ATLAS_UV_NAME:
        return True
    prefix = f"{ADAPTIVE_ATLAS_UV_NAME}."
    suffix = name[len(prefix):] if name.startswith(prefix) else ""
    return len(suffix) == 3 and suffix.isdigit()


def _validate_target_layer_namespace(mesh, object_name: str) -> None:
    conflicts = tuple(
        str(getattr(layer, "name", ""))
        for layer in getattr(mesh, "uv_layers", ())
        if is_adaptive_atlas_uv_layer_name(getattr(layer, "name", ""))
        and str(getattr(layer, "name", "")) != ADAPTIVE_ATLAS_UV_NAME
    )
    if conflicts:
        raise UVGenerationError(
            f"Object '{object_name}' has conflicting generated UV layer(s): "
            + ", ".join(conflicts)
            + f". Rename or remove them before regenerating {ADAPTIVE_ATLAS_UV_NAME}."
        )


def pixel_region_to_uv_rect(
    *,
    atlas_size: int,
    region_x: int,
    region_y: int,
    region_size: int,
) -> UVRegionRect:
    """Convert an integer pixel allocation to its complete normalized rectangle.

    Each boundary is calculated from its authoritative pixel coordinate. This
    means a region's maximum boundary is numerically identical to the minimum
    boundary of an adjacent region. No padding, inset, or gutter is involved.
    """
    atlas_size = int(atlas_size)
    region_x = int(region_x)
    region_y = int(region_y)
    region_size = int(region_size)
    if atlas_size <= 0:
        raise UVGenerationError("Atlas Size must be positive.")
    if (
        region_size <= 0
        or region_x < 0
        or region_y < 0
        or region_x + region_size > atlas_size
        or region_y + region_size > atlas_size
    ):
        raise UVGenerationError("Assigned Atlas region is outside Atlas bounds.")

    return UVRegionRect(
        min_u=region_x / atlas_size,
        min_v=region_y / atlas_size,
        max_u=(region_x + region_size) / atlas_size,
        max_v=(region_y + region_size) / atlas_size,
    )


def _map_unit_coordinate(value: float, minimum: float, maximum: float) -> float:
    """Map one validated 0-1 coordinate without crossing exact boundaries."""
    if value == 0.0:
        return minimum
    if value == 1.0:
        return maximum
    mapped = minimum + value * (maximum - minimum)
    if mapped < minimum or mapped > maximum:
        raise UVGenerationError(
            "UV conversion exceeded its assigned Atlas region boundary."
        )
    return mapped


def map_uv_coordinates_to_region(
    coordinates: Iterable[Sequence[float]],
    *,
    atlas_size: int,
    region_x: int,
    region_y: int,
    region_size: int,
) -> tuple[tuple[float, float], ...]:
    """Map the complete source 0-1 tile directly into one allocation.

    Occupied source bounds are deliberately irrelevant to placement. Legacy
    Padding data is deliberately ignored: the complete allocation is the
    destination rectangle.
    """
    rectangle = pixel_region_to_uv_rect(
        atlas_size=atlas_size,
        region_x=region_x,
        region_y=region_y,
        region_size=region_size,
    )

    source = tuple((float(value[0]), float(value[1])) for value in coordinates)
    if not source or any(not all(isfinite(axis) for axis in value) for value in source):
        raise UVGenerationError("Source UV coordinates must be finite and non-empty.")
    if any(u < 0.0 or u > 1.0 or v < 0.0 or v > 1.0 for u, v in source):
        raise UVGenerationError(
            "Source UV coordinates outside 0-1 are unsupported."
        )

    return tuple(
        (
            _map_unit_coordinate(u, rectangle.min_u, rectangle.max_u),
            _map_unit_coordinate(v, rectangle.min_v, rectangle.max_v),
        )
        for u, v in source
    )


def build_object_uv_generation_plan(obj, atlas_size: int) -> ObjectUVGenerationPlan:
    """Validate one participating object and build coordinates without mutation."""
    name = str(getattr(obj, "name", "<unnamed>"))
    if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
        raise UVGenerationError(f"Object '{name}' is not a mesh.")
    allocation = getattr(obj, "adaptive_atlas", None)
    if allocation is None or not bool(getattr(allocation, "enabled", False)):
        raise UVGenerationError(f"Object '{name}' is not enabled for Adaptive Atlas.")
    mode = getattr(obj, "mode", "OBJECT")
    if mode != "OBJECT":
        raise UVGenerationError(
            f"Object '{name}' must be in Object Mode before generating Atlas UVs."
        )

    mesh = obj.data
    if getattr(mesh, "is_editable", True) is False:
        raise UVGenerationError(f"Mesh for object '{name}' is not editable.")
    mesh_users = getattr(mesh, "users", 1)
    if int(mesh_users) > 1:
        raise UVGenerationError(
            f"Object '{name}' shares its mesh data-block. Make the mesh "
            "single-user before generating Atlas UVs."
        )

    analysis = analyze_source_uv(obj)
    if analysis.source_layer is not None and is_adaptive_atlas_uv_layer_name(
        analysis.source_layer
    ):
        raise UVGenerationError(
            f"Object '{name}' cannot use {ADAPTIVE_ATLAS_UV_NAME} generated "
            f"layer '{analysis.source_layer}' as its Source UV."
        )
    errors = tuple(issue.message for issue in analysis.issues if issue.severity == "ERROR")
    if errors:
        raise UVGenerationError(f"Object '{name}': {errors[0]}")
    if analysis.bounds is None or analysis.source_layer is None:
        raise UVGenerationError(f"Object '{name}' has no usable Source UV bounds.")

    if getattr(allocation, "allocation_state", "") != "ALLOCATED":
        raise UVGenerationError(f"Object '{name}' has no assigned Atlas region.")
    width = int(getattr(allocation, "assigned_width", 0))
    height = int(getattr(allocation, "assigned_height", 0))
    if width <= 0 or width != height:
        raise UVGenerationError(f"Object '{name}' has no valid square Atlas allocation.")

    source_layer = find_uv_layer(mesh, analysis.source_layer)
    if source_layer is None:
        raise UVGenerationError(
            f"Object '{name}' Source UV layer '{analysis.source_layer}' is missing."
        )
    source_coordinates = uv_layer_coordinates(source_layer)
    expected_count = len(tuple(getattr(mesh, "loops", ())))
    if len(source_coordinates) != expected_count:
        raise UVGenerationError(
            f"Object '{name}' Source UV data does not match its mesh loops."
        )

    _validate_target_layer_namespace(mesh, name)

    mapped = map_uv_coordinates_to_region(
        source_coordinates,
        atlas_size=int(atlas_size),
        region_x=int(getattr(allocation, "assigned_x", -1)),
        region_y=int(getattr(allocation, "assigned_y", -1)),
        region_size=width,
    )
    return ObjectUVGenerationPlan(
        object_name=name,
        mesh=mesh,
        source_layer_name=analysis.source_layer,
        coordinates=mapped,
    )


def validate_object_adaptive_atlas_uv(obj, atlas_size: int) -> None:
    """Verify an existing generated UV layer against canonical source data."""
    name = str(getattr(obj, "name", "<unnamed>"))
    mesh = getattr(obj, "data", None)
    allocation = getattr(obj, "adaptive_atlas", None)
    if getattr(obj, "type", None) != "MESH" or mesh is None or allocation is None:
        raise UVGenerationError(f"Object '{name}' is not a participating mesh.")
    source_name = str(getattr(allocation, "source_uv_layer", "") or "").strip()
    source = find_uv_layer(mesh, source_name)
    if source is None:
        raise UVGenerationError(
            f"Object '{name}' Source UV layer '{source_name}' is missing."
        )
    _validate_target_layer_namespace(mesh, name)
    target = find_uv_layer(mesh, ADAPTIVE_ATLAS_UV_NAME)
    if target is None:
        raise UVGenerationError(
            f"Object '{name}' has no {ADAPTIVE_ATLAS_UV_NAME}; "
            "generate it first."
        )
    expected = map_uv_coordinates_to_region(
        uv_layer_coordinates(source),
        atlas_size=int(atlas_size),
        region_x=int(getattr(allocation, "assigned_x", -1)),
        region_y=int(getattr(allocation, "assigned_y", -1)),
        region_size=int(getattr(allocation, "assigned_width", 0)),
    )
    actual = uv_layer_coordinates(target)
    if len(actual) != len(expected) or any(
        not isclose(actual_axis, expected_axis, rel_tol=0.0, abs_tol=1.0e-6)
        for actual_pair, expected_pair in zip(actual, expected)
        for actual_axis, expected_axis in zip(actual_pair, expected_pair)
    ):
        raise UVGenerationError(
            f"Object '{name}' {ADAPTIVE_ATLAS_UV_NAME} does not match "
            "its current Source UV and Atlas allocation; regenerate Atlas UVs first."
        )


def _mesh_identity(mesh) -> int:
    pointer = getattr(mesh, "as_pointer", None)
    if callable(pointer):
        try:
            return int(pointer())
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    return id(mesh)


def validate_unique_target_meshes(plans: Sequence[ObjectUVGenerationPlan]) -> None:
    """Reject ambiguous per-object output on shared mesh data-blocks."""
    owners_by_mesh: dict[int, list[str]] = {}
    for plan in plans:
        owners_by_mesh.setdefault(_mesh_identity(plan.mesh), []).append(plan.object_name)
    shared = next((names for names in owners_by_mesh.values() if len(names) > 1), None)
    if shared is not None:
        raise UVGenerationError(
            "Participating objects share one mesh data-block: "
            + ", ".join(shared)
            + ". Make their mesh data single-user before generating Atlas UVs."
        )


def _active_render_name(layers) -> str | None:
    active_render = getattr(layers, "active_render", None)
    name = str(getattr(active_render, "name", "")).strip()
    if name:
        return name
    for layer in layers:
        if bool(getattr(layer, "active_render", False)):
            return str(getattr(layer, "name", "")) or None
    return None


def _active_name(layers) -> str | None:
    name = str(getattr(getattr(layers, "active", None), "name", "")).strip()
    return name or None


def _capture_target(mesh) -> _TargetSnapshot:
    layers = mesh.uv_layers
    target = find_uv_layer(mesh, ADAPTIVE_ATLAS_UV_NAME)
    active_index = getattr(layers, "active_index", None)
    render_index = getattr(layers, "active_render_index", None)
    return _TargetSnapshot(
        mesh=mesh,
        existed=target is not None,
        coordinates=() if target is None else uv_layer_coordinates(target),
        active_name=_active_name(layers),
        active_index=None if active_index is None else int(active_index),
        render_index=None if render_index is None else int(render_index),
        render_name=_active_render_name(layers),
    )


def _coordinate_items(layer):
    values = getattr(layer, "uv", None)
    return getattr(layer, "data", ()) if values is None else values


def _set_coordinate(item, coordinate: tuple[float, float]) -> None:
    if hasattr(item, "vector"):
        item.vector = coordinate
        return
    if hasattr(item, "uv"):
        item.uv = coordinate
        return
    raise UVGenerationError("UV coordinate storage is unavailable.")


def _restore_layer_roles(snapshot: _TargetSnapshot) -> None:
    layers = snapshot.mesh.uv_layers
    active = (
        None
        if snapshot.active_name is None
        else find_uv_layer(snapshot.mesh, snapshot.active_name)
    )
    if active is not None:
        active_index = next(
            (
                index
                for index, layer in enumerate(layers)
                if str(getattr(layer, "name", "")) == snapshot.active_name
            ),
            None,
        )
        if active_index is not None:
            layers.active_index = active_index
    elif snapshot.active_index is not None and len(layers):
        layers.active_index = min(snapshot.active_index, len(layers) - 1)

    if snapshot.render_name is not None:
        layer = find_uv_layer(snapshot.mesh, snapshot.render_name)
        if layer is not None:
            render_index = next(
                (
                    index
                    for index, candidate in enumerate(layers)
                    if str(getattr(candidate, "name", ""))
                    == snapshot.render_name
                ),
                None,
            )
            if render_index is not None and hasattr(layers, "active_render_index"):
                layers.active_render_index = render_index
                return
            if hasattr(layer, "active_render"):
                layer.active_render = True
                return
    if snapshot.render_index is not None and len(layers):
        layers.active_render_index = min(snapshot.render_index, len(layers) - 1)


def _validate_plan_target(plan: ObjectUVGenerationPlan) -> None:
    """Preflight existing output storage before any project mesh is changed."""
    _validate_target_layer_namespace(plan.mesh, plan.object_name)
    target = find_uv_layer(plan.mesh, ADAPTIVE_ATLAS_UV_NAME)
    if target is not None and len(_coordinate_items(target)) != len(plan.coordinates):
        raise UVGenerationError(
            f"Object '{plan.object_name}' target UV data does not match its mesh loops."
        )


def _write_plan(plan: ObjectUVGenerationPlan, snapshot: _TargetSnapshot) -> None:
    layers = plan.mesh.uv_layers
    target = find_uv_layer(plan.mesh, ADAPTIVE_ATLAS_UV_NAME)
    if target is None:
        target = layers.new(name=ADAPTIVE_ATLAS_UV_NAME, do_init=False)
        if str(getattr(target, "name", "")) != ADAPTIVE_ATLAS_UV_NAME:
            layers.remove(target)
            raise UVGenerationError(
                f"Could not create exact UV layer '{ADAPTIVE_ATLAS_UV_NAME}'."
            )
    items = _coordinate_items(target)
    if len(items) != len(plan.coordinates):
        raise UVGenerationError(
            f"Object '{plan.object_name}' target UV data does not match its mesh loops."
        )
    for item, coordinate in zip(items, plan.coordinates):
        _set_coordinate(item, coordinate)
    _restore_layer_roles(snapshot)
    update = getattr(plan.mesh, "update", None)
    if callable(update):
        update()


def _restore_target(snapshot: _TargetSnapshot) -> None:
    layers = snapshot.mesh.uv_layers
    target = find_uv_layer(snapshot.mesh, ADAPTIVE_ATLAS_UV_NAME)
    if not snapshot.existed:
        if target is not None:
            layers.remove(target)
        _restore_layer_roles(snapshot)
        return
    if target is None:
        target = layers.new(name=ADAPTIVE_ATLAS_UV_NAME, do_init=False)
    items = _coordinate_items(target)
    if len(items) != len(snapshot.coordinates):
        raise UVGenerationError("Could not restore previous AdaptiveAtlasUV data.")
    for item, coordinate in zip(items, snapshot.coordinates):
        _set_coordinate(item, coordinate)
    _restore_layer_roles(snapshot)
    update = getattr(snapshot.mesh, "update", None)
    if callable(update):
        update()


def apply_uv_generation_plans(
    plans: Sequence[ObjectUVGenerationPlan],
) -> UVGenerationResult:
    """Write every planned layer atomically, restoring prior targets on error."""
    plans = tuple(plans)
    validate_unique_target_meshes(plans)
    for plan in plans:
        _validate_plan_target(plan)
    snapshots = tuple(_capture_target(plan.mesh) for plan in plans)
    try:
        for plan, snapshot in zip(plans, snapshots):
            _write_plan(plan, snapshot)
    except Exception as error:
        rollback_errors = []
        for snapshot in reversed(snapshots):
            try:
                _restore_target(snapshot)
            except Exception as rollback_error:
                rollback_errors.append(str(rollback_error))
        detail = f"AdaptiveAtlasUV generation failed: {error}"
        if rollback_errors:
            detail += " Rollback also reported: " + "; ".join(rollback_errors)
        raise UVGenerationError(detail) from error
    return UVGenerationResult(tuple(plan.object_name for plan in plans))
