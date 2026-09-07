"""Pure and Blender-light tests for milestone 0.3.2 UV generation."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.uv_generation import (
    ADAPTIVE_ATLAS_UV_NAME,
    UVGenerationError,
    apply_uv_generation_plans,
    build_object_uv_generation_plan,
    map_uv_coordinates_to_region,
)


SOURCE_COORDINATES = (
    (0.0, 0.0),
    (1.0, 0.0),
    (1.0, 1.0),
    (0.0, 0.0),
    (1.0, 1.0),
    (0.0, 1.0),
)


class _UVItem:
    def __init__(self, coordinate=(0.0, 0.0), *, fail_on_write=False):
        self._vector = tuple(coordinate)
        self.fail_on_write = fail_on_write

    @property
    def vector(self):
        return self._vector

    @vector.setter
    def vector(self, value):
        if self.fail_on_write:
            raise RuntimeError("simulated target write failure")
        self._vector = tuple(value)


class _UVLayer:
    def __init__(self, name, coordinates, *, active_render=False, fail=False):
        self.name = name
        self.uv = tuple(
            _UVItem(coordinate, fail_on_write=fail)
            for coordinate in coordinates
        )
        self.active_render = active_render


class _UVLayers(list):
    def __init__(self, mesh, layers, *, fail_new_target=False):
        super().__init__(layers)
        self.mesh = mesh
        self.active_index = 0
        self.active_render_index = 0
        self.fail_new_target = fail_new_target

    @property
    def active(self):
        return self[self.active_index] if self else None

    @property
    def active_render(self):
        return self[self.active_render_index] if self else None

    def get(self, name):
        return next((layer for layer in self if layer.name == name), None)

    def new(self, *, name, do_init=False):
        del do_init
        layer = _UVLayer(
            name,
            ((0.0, 0.0),) * len(self.mesh.loops),
            fail=self.fail_new_target and name == ADAPTIVE_ATLAS_UV_NAME,
        )
        self.append(layer)
        self.active_index = len(self) - 1
        return layer

    def remove(self, layer):
        super().remove(layer)
        if self:
            self.active_index = min(self.active_index, len(self) - 1)
            self.active_render_index = min(self.active_render_index, len(self) - 1)


class _Mesh:
    def __init__(self, coordinates=SOURCE_COORDINATES, *, fail_new_target=False):
        self.users = 1
        self.loops = tuple(
            SimpleNamespace(vertex_index=value)
            for value in (0, 1, 2, 0, 2, 3)
        )
        self.polygons = (
            SimpleNamespace(loop_indices=(0, 1, 2)),
            SimpleNamespace(loop_indices=(3, 4, 5)),
        )
        source = _UVLayer("SourceUV", coordinates, active_render=True)
        self.uv_layers = _UVLayers(
            self,
            (source,),
            fail_new_target=fail_new_target,
        )
        self.update_count = 0

    def update(self):
        self.update_count += 1


def _object(name="Fixture", *, mesh=None, source="SourceUV", allocated=True):
    mesh = _Mesh() if mesh is None else mesh
    return SimpleNamespace(
        name=name,
        type="MESH",
        mode="OBJECT",
        data=mesh,
        adaptive_atlas=SimpleNamespace(
            enabled=True,
            source_uv_layer=source,
            allocation_state="ALLOCATED" if allocated else "UNALLOCATED",
            assigned_x=256,
            assigned_y=128,
            assigned_width=128,
            assigned_height=128,
        ),
    )


def _coordinates(layer):
    return tuple(tuple(item.vector) for item in layer.uv)


class AdaptiveAtlasUVGenerationTests(unittest.TestCase):
    def assertCoordinatesAlmostEqual(self, actual, expected):
        self.assertEqual(len(expected), len(actual))
        for actual_pair, expected_pair in zip(actual, expected):
            self.assertAlmostEqual(expected_pair[0], actual_pair[0])
            self.assertAlmostEqual(expected_pair[1], actual_pair[1])

    def test_small_lower_left_layout_stays_small_and_is_not_centered(self):
        source = (
            (0.0, 0.0),
            (0.25, 0.0),
            (0.25, 0.25),
            (0.0, 0.25),
        )
        mapped = map_uv_coordinates_to_region(
            source,
            atlas_size=512,
            region_x=256,
            region_y=128,
            region_size=128,
        )
        self.assertCoordinatesAlmostEqual(
            mapped,
            (
                (0.5, 0.25),
                (0.5625, 0.25),
                (0.5625, 0.3125),
                (0.5, 0.3125),
            ),
        )

    def test_offset_layout_preserves_exact_relative_position(self):
        source = (
            (0.2, 0.35),
            (0.5, 0.35),
            (0.5, 0.65),
            (0.2, 0.65),
        )
        mapped = map_uv_coordinates_to_region(
            source,
            atlas_size=512,
            region_x=256,
            region_y=128,
            region_size=128,
        )
        self.assertCoordinatesAlmostEqual(
            mapped,
            (
                (0.55, 0.3375),
                (0.625, 0.3375),
                (0.625, 0.4125),
                (0.55, 0.4125),
            ),
        )

    def test_full_tile_and_corners_touch_exact_region_boundaries_without_padding(self):
        mapped = map_uv_coordinates_to_region(
            ((0.0, 0.0), (1.0, 1.0), (0.5, 0.5)),
            atlas_size=512,
            region_x=256,
            region_y=128,
            region_size=128,
        )
        self.assertCoordinatesAlmostEqual(
            mapped,
            ((0.5, 0.25), (0.75, 0.5), (0.625, 0.375)),
        )

    def test_outside_01_source_is_rejected_without_mutating_valid_object(self):
        valid = _object("Valid")
        valid_plan = build_object_uv_generation_plan(valid, 512)
        apply_uv_generation_plans((valid_plan,))
        valid_target = valid.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME)
        valid_before = _coordinates(valid_target)

        outside_coordinates = (
            (-0.01, 0.0),
            (1.0, 0.0),
            (1.0, 1.0),
            (-0.01, 0.0),
            (1.0, 1.0),
            (0.0, 1.0),
        )
        invalid = _object("Outside", mesh=_Mesh(outside_coordinates))
        invalid_source_before = _coordinates(invalid.data.uv_layers[0])

        with self.assertRaisesRegex(UVGenerationError, "outside 0-1"):
            plans = tuple(
                build_object_uv_generation_plan(obj, 512)
                for obj in (valid, invalid)
            )
            apply_uv_generation_plans(plans)

        self.assertEqual(valid_before, _coordinates(valid_target))
        self.assertEqual(invalid_source_before, _coordinates(invalid.data.uv_layers[0]))
        self.assertIsNone(invalid.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))

    def test_generation_creates_exact_layer_without_changing_source_or_roles(self):
        obj = _object()
        source = obj.data.uv_layers.get("SourceUV")
        source_before = _coordinates(source)
        plan = build_object_uv_generation_plan(obj, 512)

        result = apply_uv_generation_plans((plan,))

        target = obj.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME)
        self.assertEqual(("Fixture",), result.object_names)
        self.assertIsNotNone(target)
        self.assertEqual(source_before, _coordinates(source))
        self.assertEqual(0, obj.data.uv_layers.active_index)
        self.assertEqual(0, obj.data.uv_layers.active_render_index)
        self.assertIs(source, obj.data.uv_layers.active)
        self.assertIs(source, obj.data.uv_layers.active_render)

    def test_existing_target_is_rebuilt_from_source_not_from_target(self):
        obj = _object()
        first_plan = build_object_uv_generation_plan(obj, 512)
        apply_uv_generation_plans((first_plan,))
        target = obj.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME)
        expected = _coordinates(target)
        for item in target.uv:
            item.vector = (99.0, 99.0)

        second_plan = build_object_uv_generation_plan(obj, 512)
        apply_uv_generation_plans((second_plan,))

        self.assertEqual(expected, _coordinates(target))
        self.assertEqual(SOURCE_COORDINATES, _coordinates(obj.data.uv_layers[0]))

    def test_invalid_source_and_allocation_fail_before_mesh_mutation(self):
        target_source = _object(source=ADAPTIVE_ATLAS_UV_NAME)
        unallocated = _object(allocated=False)

        with self.assertRaisesRegex(UVGenerationError, "cannot use AdaptiveAtlasUV"):
            build_object_uv_generation_plan(target_source, 512)
        with self.assertRaisesRegex(UVGenerationError, "no assigned Atlas region"):
            build_object_uv_generation_plan(unallocated, 512)

        self.assertIsNone(target_source.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))
        self.assertIsNone(unallocated.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))

    def test_shared_mesh_is_rejected_without_creating_output(self):
        mesh = _Mesh()
        first = _object("First", mesh=mesh)
        second = _object("Second", mesh=mesh)
        plans = tuple(
            build_object_uv_generation_plan(obj, 512)
            for obj in (first, second)
        )

        with self.assertRaisesRegex(UVGenerationError, "share one mesh"):
            apply_uv_generation_plans(plans)

        self.assertIsNone(mesh.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))

    def test_blender_multi_user_mesh_is_rejected_before_planning(self):
        obj = _object()
        obj.data.users = 2

        with self.assertRaisesRegex(UVGenerationError, "single-user"):
            build_object_uv_generation_plan(obj, 512)

        self.assertIsNone(obj.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))

    def test_write_failure_rolls_back_every_new_target_layer(self):
        first = _object("First")
        second = _object("Second", mesh=_Mesh(fail_new_target=True))
        plans = tuple(
            build_object_uv_generation_plan(obj, 512)
            for obj in (first, second)
        )

        with self.assertRaisesRegex(UVGenerationError, "failed"):
            apply_uv_generation_plans(plans)

        self.assertIsNone(first.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))
        self.assertIsNone(second.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))

    def test_write_failure_restores_an_existing_target_layer(self):
        first = _object("First")
        target = first.data.uv_layers.new(
            name=ADAPTIVE_ATLAS_UV_NAME,
            do_init=False,
        )
        previous = tuple((0.2, 0.3) for _item in target.uv)
        for item, coordinate in zip(target.uv, previous):
            item.vector = coordinate
        first.data.uv_layers.active_index = 0
        second = _object("Second", mesh=_Mesh(fail_new_target=True))
        plans = tuple(
            build_object_uv_generation_plan(obj, 512)
            for obj in (first, second)
        )

        with self.assertRaisesRegex(UVGenerationError, "failed"):
            apply_uv_generation_plans(plans)

        self.assertEqual(previous, _coordinates(target))
        self.assertIsNone(second.data.uv_layers.get(ADAPTIVE_ATLAS_UV_NAME))


if __name__ == "__main__":
    unittest.main()
