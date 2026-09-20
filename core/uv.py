"""Read-only source UV inspection for Adaptive Atlas.

This module deliberately contains no UV creation or transformation code. It
reads Blender mesh data through a small duck-typed adapter so the analysis
math can also be regression-tested outside Blender.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from math import isfinite
from typing import Iterable, Sequence

from .runtime_cache import runtime_identity, runtime_revision


UV_EPSILON = 1.0e-7
_SOURCE_UV_ANALYSIS_CACHE_LIMIT = 256
_SOURCE_UV_ANALYSIS_CACHE = OrderedDict()


@dataclass(frozen=True, slots=True)
class UVBounds:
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

    @property
    def aspect_ratio(self) -> float | None:
        if self.height <= UV_EPSILON:
            return None
        return self.width / self.height


@dataclass(frozen=True, slots=True)
class UVAnalysisIssue:
    severity: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class SourceUVAnalysis:
    object_name: str
    available_layers: tuple[str, ...]
    source_layer: str | None
    active_layer: str | None
    render_layer: str | None
    bounds: UVBounds | None
    coordinate_count: int
    outside_01_count: int
    invalid_coordinate_count: int
    missing_coordinate_count: int
    island_count: int | None
    degenerate_polygon_count: int
    issues: tuple[UVAnalysisIssue, ...]

    @property
    def width(self) -> float | None:
        return None if self.bounds is None else self.bounds.width

    @property
    def height(self) -> float | None:
        return None if self.bounds is None else self.bounds.height

    @property
    def aspect_ratio(self) -> float | None:
        return None if self.bounds is None else self.bounds.aspect_ratio

    @property
    def has_uvs_outside_01(self) -> bool:
        return self.outside_01_count > 0

    @property
    def has_degenerate_uvs(self) -> bool:
        if self.bounds is None:
            return False
        return (
            self.bounds.width <= UV_EPSILON
            or self.bounds.height <= UV_EPSILON
            or self.degenerate_polygon_count > 0
        )

    @property
    def source_is_usable(self) -> bool:
        return not any(issue.severity == "ERROR" for issue in self.issues)


def _layer_name(layer) -> str | None:
    if layer is None:
        return None
    name = str(getattr(layer, "name", "")).strip()
    return name or None


def available_uv_layer_names(mesh) -> tuple[str, ...]:
    """Return UV layer names in Blender's stable collection order."""
    return tuple(
        name
        for name in (_layer_name(layer) for layer in getattr(mesh, "uv_layers", ()))
        if name is not None
    )


def active_uv_layer_name(mesh) -> str | None:
    return _layer_name(getattr(getattr(mesh, "uv_layers", None), "active", None))


def render_uv_layer_name(mesh) -> str | None:
    """Return Blender 5.2's render UV, with a 4.2-compatible fallback."""
    uv_layers = getattr(mesh, "uv_layers", None)
    active_render = getattr(uv_layers, "active_render", None)
    name = _layer_name(active_render)
    if name is not None:
        return name
    for layer in uv_layers or ():
        if bool(getattr(layer, "active_render", False)):
            return _layer_name(layer)
    return None


def preferred_source_uv_layer_name(mesh) -> str:
    """Choose a deterministic initial source without changing Blender state.

    A sole layer is unambiguous. With multiple layers, Blender's current
    active/editing UV wins when it still belongs to the collection; otherwise
    collection order provides the stable first-layer fallback.
    """
    names = available_uv_layer_names(mesh)
    if len(names) == 1:
        return names[0]
    if not names:
        return ""
    active = active_uv_layer_name(mesh)
    return active if active in names else names[0]


def _find_layer(mesh, name: str):
    uv_layers = getattr(mesh, "uv_layers", None)
    getter = getattr(uv_layers, "get", None)
    if callable(getter):
        layer = getter(name)
        if layer is not None:
            return layer
    for layer in uv_layers or ():
        if _layer_name(layer) == name:
            return layer
    return None


def find_uv_layer(mesh, name: str):
    """Return a UV layer by exact name without changing collection state."""
    return _find_layer(mesh, name)


def _coordinate(item) -> tuple[float, float]:
    value = getattr(item, "vector", None)
    if value is None:
        value = getattr(item, "uv", item)
    return float(value[0]), float(value[1])


def _layer_coordinates(layer) -> tuple[tuple[float, float], ...]:
    # Blender 5.2 exposes Float2AttributeValue.vector through ``layer.uv``.
    # ``data[].uv`` remains a compatibility fallback for Blender 4.2.
    values = getattr(layer, "uv", None)
    if values is None:
        values = getattr(layer, "data", ())
    return tuple(_coordinate(item) for item in values)


def uv_layer_coordinates(layer) -> tuple[tuple[float, float], ...]:
    """Return a stable coordinate snapshot for one UV layer."""
    return _layer_coordinates(layer)


def compute_uv_bounds(
    coordinates: Iterable[Sequence[float]],
) -> UVBounds | None:
    finite = tuple(
        (float(value[0]), float(value[1]))
        for value in coordinates
        if isfinite(float(value[0])) and isfinite(float(value[1]))
    )
    if not finite:
        return None
    u_values = tuple(value[0] for value in finite)
    v_values = tuple(value[1] for value in finite)
    return UVBounds(min(u_values), min(v_values), max(u_values), max(v_values))


def _uv_equal(left, right, epsilon: float) -> bool:
    return (
        abs(left[0] - right[0]) <= epsilon
        and abs(left[1] - right[1]) <= epsilon
    )


def count_uv_islands(
    polygon_loop_indices: Iterable[Sequence[int]],
    loop_vertex_indices: Sequence[int],
    coordinates: Sequence[Sequence[float]],
    *,
    epsilon: float = UV_EPSILON,
) -> int:
    """Count islands from topology plus matching shared-edge UV values."""
    polygons = tuple(tuple(int(index) for index in polygon) for polygon in polygon_loop_indices)
    if not polygons:
        return 0

    parent = list(range(len(polygons)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    seen_edges: dict[
        tuple[int, int],
        list[tuple[int, dict[int, tuple[float, float]]]],
    ] = {}
    coordinate_limit = len(coordinates)
    vertex_limit = len(loop_vertex_indices)
    for polygon_index, loop_indices in enumerate(polygons):
        if len(loop_indices) < 2:
            continue
        for offset, first_loop in enumerate(loop_indices):
            second_loop = loop_indices[(offset + 1) % len(loop_indices)]
            if not (
                0 <= first_loop < coordinate_limit
                and 0 <= second_loop < coordinate_limit
                and 0 <= first_loop < vertex_limit
                and 0 <= second_loop < vertex_limit
            ):
                continue
            first_vertex = int(loop_vertex_indices[first_loop])
            second_vertex = int(loop_vertex_indices[second_loop])
            if first_vertex == second_vertex:
                continue
            edge_key = tuple(sorted((first_vertex, second_vertex)))
            endpoint_uvs = {
                first_vertex: (
                    float(coordinates[first_loop][0]),
                    float(coordinates[first_loop][1]),
                ),
                second_vertex: (
                    float(coordinates[second_loop][0]),
                    float(coordinates[second_loop][1]),
                ),
            }
            for other_polygon, other_uvs in seen_edges.get(edge_key, ()):
                if all(
                    _uv_equal(endpoint_uvs[vertex], other_uvs[vertex], epsilon)
                    for vertex in edge_key
                ):
                    union(polygon_index, other_polygon)
            seen_edges.setdefault(edge_key, []).append((polygon_index, endpoint_uvs))
    return len({find(index) for index in range(len(polygons))})


def _polygon_uv_area(
    loop_indices: Sequence[int],
    coordinates: Sequence[Sequence[float]],
) -> float | None:
    if len(loop_indices) < 3 or any(
        index < 0 or index >= len(coordinates) for index in loop_indices
    ):
        return None
    area_twice = 0.0
    for offset, first in enumerate(loop_indices):
        second = loop_indices[(offset + 1) % len(loop_indices)]
        u1, v1 = coordinates[first]
        u2, v2 = coordinates[second]
        if not all(isfinite(value) for value in (u1, v1, u2, v2)):
            return None
        area_twice += (u1 * v2) - (u2 * v1)
    return abs(area_twice) * 0.5


def analyze_source_uv(obj) -> SourceUVAnalysis:
    """Inspect one object's explicitly designated source UV without mutation."""
    object_name = str(getattr(obj, "name", "<unnamed>"))
    mesh = getattr(obj, "data", None)
    layers = available_uv_layer_names(mesh) if mesh is not None else ()
    active = active_uv_layer_name(mesh) if mesh is not None else None
    render = render_uv_layer_name(mesh) if mesh is not None else None
    allocation = getattr(obj, "adaptive_atlas", None)
    designated = str(getattr(allocation, "source_uv_layer", "")).strip() or None
    issues: list[UVAnalysisIssue] = []

    if getattr(obj, "type", None) != "MESH" or mesh is None:
        issues.append(UVAnalysisIssue("ERROR", "NOT_MESH", "Object is not a mesh."))
    elif not layers:
        issues.append(UVAnalysisIssue("ERROR", "NO_UV_LAYERS", "Mesh has no UV layers."))
    if designated is None:
        issues.append(
            UVAnalysisIssue(
                "ERROR",
                "SOURCE_NOT_DESIGNATED",
                "Choose an explicit Source UV layer.",
            )
        )

    layer = None if mesh is None or designated is None else _find_layer(mesh, designated)
    if designated is not None and layer is None:
        issues.append(
            UVAnalysisIssue(
                "ERROR",
                "SOURCE_LAYER_MISSING",
                f"Designated Source UV layer '{designated}' no longer exists.",
            )
        )

    if layer is None:
        return SourceUVAnalysis(
            object_name, layers, designated, active, render, None, 0, 0, 0, 0,
            None, 0, tuple(issues),
        )

    coordinates = _layer_coordinates(layer)
    mesh_loops = tuple(getattr(mesh, "loops", ()))
    expected_count = len(mesh_loops)
    missing_count = max(0, expected_count - len(coordinates))
    invalid_count = sum(
        1 for u, v in coordinates if not isfinite(u) or not isfinite(v)
    )
    finite_coordinates = tuple(
        (u, v) for u, v in coordinates if isfinite(u) and isfinite(v)
    )
    bounds = compute_uv_bounds(finite_coordinates)
    outside_count = sum(
        1
        for u, v in finite_coordinates
        if u < -UV_EPSILON
        or u > 1.0 + UV_EPSILON
        or v < -UV_EPSILON
        or v > 1.0 + UV_EPSILON
    )

    polygons = tuple(
        tuple(int(index) for index in getattr(polygon, "loop_indices", ()))
        for polygon in getattr(mesh, "polygons", ())
    )
    loop_vertices = tuple(
        int(getattr(loop, "vertex_index", -1)) for loop in mesh_loops
    )
    island_count = count_uv_islands(polygons, loop_vertices, coordinates)
    degenerate_count = sum(
        1
        for polygon in polygons
        if (area := _polygon_uv_area(polygon, coordinates)) is not None
        and area <= UV_EPSILON
    )

    if not coordinates:
        issues.append(UVAnalysisIssue("ERROR", "NO_UV_COORDINATES", "Source UV layer has no coordinates."))
    if missing_count:
        issues.append(
            UVAnalysisIssue(
                "ERROR", "INCOMPLETE_UV_DATA",
                f"Source UV layer is missing {missing_count} face-corner coordinates.",
            )
        )
    if invalid_count:
        issues.append(
            UVAnalysisIssue(
                "ERROR", "NON_FINITE_UV",
                f"Source UV layer has {invalid_count} non-finite coordinates.",
            )
        )
    if bounds is not None and (
        bounds.width <= UV_EPSILON or bounds.height <= UV_EPSILON
    ):
        issues.append(
            UVAnalysisIssue(
                "ERROR", "DEGENERATE_BOUNDS",
                "Source UV bounds have zero width or height.",
            )
        )
    if degenerate_count:
        issues.append(
            UVAnalysisIssue(
                "WARNING", "DEGENERATE_FACES",
                f"Source UV layer has {degenerate_count} zero-area UV polygon(s).",
            )
        )
    if outside_count:
        issues.append(
            UVAnalysisIssue(
                "WARNING", "OUTSIDE_01",
                f"Source UV layer has {outside_count} coordinates outside 0-1.",
            )
        )

    return SourceUVAnalysis(
        object_name, layers, designated, active, render, bounds,
        len(coordinates), outside_count, invalid_count, missing_count,
        island_count, degenerate_count, tuple(issues),
    )


def _source_uv_cache_signature(obj) -> tuple:
    mesh = getattr(obj, "data", None)
    allocation = getattr(obj, "adaptive_atlas", None)
    return (
        str(getattr(obj, "name", "")),
        str(getattr(allocation, "source_uv_layer", "") or ""),
        runtime_revision(obj),
        runtime_revision(mesh),
        available_uv_layer_names(mesh) if mesh is not None else (),
        active_uv_layer_name(mesh) if mesh is not None else None,
        render_uv_layer_name(mesh) if mesh is not None else None,
    )


def cached_analyze_source_uv(obj) -> SourceUVAnalysis:
    """Return depsgraph-invalidated Source UV analysis for Blender objects."""
    identity = runtime_identity(obj)
    if not identity:
        return analyze_source_uv(obj)
    try:
        signature = _source_uv_cache_signature(obj)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        return analyze_source_uv(obj)
    cached = _SOURCE_UV_ANALYSIS_CACHE.get(identity)
    if cached is not None and cached[0] == signature:
        _SOURCE_UV_ANALYSIS_CACHE.move_to_end(identity)
        return cached[1]
    analysis = analyze_source_uv(obj)
    _SOURCE_UV_ANALYSIS_CACHE[identity] = (signature, analysis)
    _SOURCE_UV_ANALYSIS_CACHE.move_to_end(identity)
    while len(_SOURCE_UV_ANALYSIS_CACHE) > _SOURCE_UV_ANALYSIS_CACHE_LIMIT:
        _SOURCE_UV_ANALYSIS_CACHE.popitem(last=False)
    return analysis


def clear_source_uv_analysis_cache() -> None:
    """Release all non-persistent Source UV analysis cache entries."""
    _SOURCE_UV_ANALYSIS_CACHE.clear()


def analyze_participating_objects(scene) -> tuple[SourceUVAnalysis, ...]:
    """Analyze every participating mesh in scene order without changing it."""
    return tuple(
        cached_analyze_source_uv(obj)
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
    )
