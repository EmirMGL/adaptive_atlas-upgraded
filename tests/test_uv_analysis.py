"""Pure regression tests for milestone 0.3.1 source UV analysis."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.uv import (
    analyze_participating_objects,
    analyze_source_uv,
    count_uv_islands,
    preferred_source_uv_layer_name,
)


class _Layers(list):
    def __init__(self, values, *, active=None, active_render=None):
        super().__init__(values)
        self.active = active
        self.active_render = active_render

    def get(self, name):
        return next((layer for layer in self if layer.name == name), None)


def _layer(name, coordinates, *, active_render=False):
    return SimpleNamespace(
        name=name,
        uv=[SimpleNamespace(vector=coordinate) for coordinate in coordinates],
        active_render=active_render,
    )


def _mesh(layers):
    return SimpleNamespace(
        uv_layers=layers,
        loops=[
            SimpleNamespace(vertex_index=value)
            for value in (0, 1, 2, 0, 2, 3)
        ],
        polygons=[
            SimpleNamespace(loop_indices=(0, 1, 2)),
            SimpleNamespace(loop_indices=(3, 4, 5)),
        ],
    )


def _object(mesh, *, source="", enabled=True, name="Fixture"):
    return SimpleNamespace(
        name=name,
        type="MESH",
        data=mesh,
        adaptive_atlas=SimpleNamespace(
            enabled=enabled,
            source_uv_layer=source,
        ),
    )


class SourceUVAnalysisTests(unittest.TestCase):
    def test_analysis_reports_layers_bounds_aspect_outside_and_islands(self):
        source = _layer(
            "PaintUV",
            ((-0.25, 0.0), (1.5, 0.0), (1.5, 1.0),
             (-0.25, 0.0), (1.5, 1.0), (-0.25, 1.0)),
        )
        lightmap = _layer("Lightmap", ((0.0, 0.0),) * 6)
        layers = _Layers((source, lightmap), active=lightmap, active_render=source)
        obj = _object(_mesh(layers), source="PaintUV")

        before = tuple(tuple(item.vector) for item in source.uv)
        report = analyze_source_uv(obj)

        self.assertEqual(("PaintUV", "Lightmap"), report.available_layers)
        self.assertEqual("PaintUV", report.source_layer)
        self.assertEqual("Lightmap", report.active_layer)
        self.assertEqual("PaintUV", report.render_layer)
        self.assertEqual((-0.25, 0.0, 1.5, 1.0), (
            report.bounds.min_u,
            report.bounds.min_v,
            report.bounds.max_u,
            report.bounds.max_v,
        ))
        self.assertAlmostEqual(1.75, report.width)
        self.assertAlmostEqual(1.0, report.height)
        self.assertAlmostEqual(1.75, report.aspect_ratio)
        self.assertEqual(6, report.outside_01_count)
        self.assertEqual(1, report.island_count)
        self.assertTrue(report.source_is_usable)
        self.assertEqual(("OUTSIDE_01",), tuple(issue.code for issue in report.issues))
        self.assertEqual(before, tuple(tuple(item.vector) for item in source.uv))
        self.assertIs(layers.active, lightmap)

    def test_island_count_splits_matching_topology_at_uv_seam(self):
        polygons = ((0, 1, 2), (3, 4, 5))
        vertices = (0, 1, 2, 0, 2, 3)
        joined = (
            (0.0, 0.0), (1.0, 0.0), (1.0, 1.0),
            (0.0, 0.0), (1.0, 1.0), (0.0, 1.0),
        )
        seamed = joined[:3] + (
            (0.2, 0.0), (0.8, 1.0), (0.0, 1.0),
        )
        self.assertEqual(1, count_uv_islands(polygons, vertices, joined))
        self.assertEqual(2, count_uv_islands(polygons, vertices, seamed))

    def test_missing_or_stale_explicit_source_is_reported_without_fallback(self):
        uv_map = _layer("UVMap", ((0.0, 0.0),) * 6)
        layers = _Layers((uv_map,), active=uv_map, active_render=uv_map)
        mesh = _mesh(layers)

        missing = analyze_source_uv(_object(mesh))
        stale = analyze_source_uv(_object(mesh, source="RemovedUV"))

        self.assertEqual("UVMap", preferred_source_uv_layer_name(mesh))
        self.assertIsNone(missing.source_layer)
        self.assertIn("SOURCE_NOT_DESIGNATED", {issue.code for issue in missing.issues})
        self.assertEqual("RemovedUV", stale.source_layer)
        self.assertIn("SOURCE_LAYER_MISSING", {issue.code for issue in stale.issues})
        self.assertIsNone(stale.bounds)

    def test_automatic_source_choice_is_sole_then_active_then_first(self):
        first = _layer("First", ((0.0, 0.0),) * 6)
        second = _layer("Second", ((0.0, 0.0),) * 6)

        self.assertEqual("", preferred_source_uv_layer_name(_mesh(_Layers(()))))
        self.assertEqual(
            "First",
            preferred_source_uv_layer_name(
                _mesh(_Layers((first,), active=None, active_render=None))
            ),
        )
        multiple = _Layers((first, second), active=second, active_render=first)
        self.assertEqual("Second", preferred_source_uv_layer_name(_mesh(multiple)))
        self.assertIs(second, multiple.active)
        self.assertIs(first, multiple.active_render)

        invalid_active = _Layers(
            (first, second),
            active=SimpleNamespace(name="Removed"),
            active_render=second,
        )
        self.assertEqual(
            "First",
            preferred_source_uv_layer_name(_mesh(invalid_active)),
        )

    def test_degenerate_and_missing_uv_data_are_explicit_errors(self):
        collapsed = _layer("Collapsed", ((0.5, 0.5),) * 6)
        report = analyze_source_uv(
            _object(
                _mesh(_Layers((collapsed,), active=collapsed)),
                source="Collapsed",
            )
        )
        self.assertTrue(report.has_degenerate_uvs)
        self.assertEqual(2, report.degenerate_polygon_count)
        self.assertFalse(report.source_is_usable)
        self.assertIn("DEGENERATE_BOUNDS", {issue.code for issue in report.issues})

        no_layers = analyze_source_uv(
            _object(_mesh(_Layers(())), source="UVMap")
        )
        self.assertIn("NO_UV_LAYERS", {issue.code for issue in no_layers.issues})
        self.assertIn("SOURCE_LAYER_MISSING", {issue.code for issue in no_layers.issues})

    def test_scene_analysis_includes_only_participating_meshes_in_scene_order(self):
        layer = _layer(
            "UVMap",
            ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0),
             (0.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
        )
        mesh = _mesh(_Layers((layer,), active=layer, active_render=layer))
        included = _object(mesh, source="UVMap", name="Included")
        disabled = _object(mesh, source="UVMap", enabled=False, name="Disabled")
        light = SimpleNamespace(type="LIGHT", name="Light")
        scene = SimpleNamespace(objects=(included, disabled, light))

        reports = analyze_participating_objects(scene)

        self.assertEqual(("Included",), tuple(report.object_name for report in reports))


if __name__ == "__main__":
    unittest.main()
