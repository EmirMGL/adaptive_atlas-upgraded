"""Pure tangent-space Normal transfer regressions for Adaptive Atlas 0.5.3."""

from math import sqrt
from pathlib import Path
import tempfile
import unittest

from adaptive_atlas.core.baking import (
    NormalTransferError,
    build_normal_transfer_plans,
    generate_atlas_textures,
    generate_normal_atlas,
    inspect_normal_transfer,
    resample_tangent_normal_rgba,
    save_generated_map,
)
from adaptive_atlas.core.images import OUTPUT_IMAGE_KEY
from adaptive_atlas.tests.test_base_color_transfer import (
    _Image,
    _Images,
    _connect,
    _node,
    _object,
    _pixel,
    _project,
    _socket,
    _solid,
)
from adaptive_atlas.tests.test_metallic_transfer import _pbr_object


NEUTRAL = (0.5, 0.5, 1.0, 1.0)


def _add_normal_source(
    obj,
    image,
    *,
    convention="OPENGL",
    space="TANGENT",
    strength=1.0,
):
    material = obj.material_slots[0].material
    principled = next(
        node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
    )
    texture = _node(
        "TEX_IMAGE",
        "Normal Image",
        inputs=(_socket("Vector"),),
        outputs=(_socket("Color"), _socket("Alpha")),
        image=image,
        projection="FLAT",
    )
    strength_socket = _socket("Strength")
    strength_socket.default_value = strength
    normal_map = _node(
        "NORMAL_MAP",
        "Normal Map",
        inputs=(strength_socket, _socket("Color")),
        outputs=(_socket("Normal"),),
        space=space,
        convention=convention,
        uv_map="SourceUV",
    )
    material.node_tree.nodes.extend((texture, normal_map))
    _connect(texture, "Color", normal_map, "Color")
    _connect(normal_map, "Normal", principled, "Normal")
    return obj


def _normal_object(name, normal_image, *, x, y, size, **kwargs):
    base = _Image(f"{name} Base", 1, 1, (0.1, 0.2, 0.3, 1.0))
    obj = _object(name, base, x=x, y=y, size=size, **kwargs)
    return _add_normal_source(obj, normal_image), base


def _remove_normal_source(obj):
    material = obj.material_slots[0].material
    principled = next(
        node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
    )
    principled.inputs.get("Normal").links.clear()
    normal_map = next(
        node for node in material.node_tree.nodes if node.type == "NORMAL_MAP"
    )
    normal_map.inputs.get("Color").links.clear()


def _decoded_length(pixel):
    x, y, z = (component * 2.0 - 1.0 for component in pixel[:3])
    return sqrt(x * x + y * y + z * z)


def _signed_area(points):
    first, second, third = points[:3]
    return (
        (second[0] - first[0]) * (third[1] - first[1])
        - (second[1] - first[1]) * (third[0] - first[0])
    )


class NormalTransferTests(unittest.TestCase):
    def assertPixelAlmostEqual(self, actual, expected):
        for actual_value, expected_value in zip(actual, expected):
            self.assertAlmostEqual(actual_value, expected_value, places=6)

    def test_common_normal_map_path_is_discovered_and_transferred(self):
        source = _Image(
            "Common Normal",
            2,
            2,
            (
                0.5, 0.5, 1.0, 0.2,
                0.8, 0.5, 0.9, 0.3,
                0.5, 0.8, 0.9, 0.4,
                0.2, 0.5, 0.9, 0.5,
            ),
            is_data=True,
        )
        obj, base = _normal_object("Common", source, x=0, y=0, size=2)
        images = _Images(source, base)
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=False,
            output_normal=True,
        )

        preflight = inspect_normal_transfer(project, (obj,))
        self.assertFalse(preflight.missing_sources)
        self.assertEqual(1, len(preflight.plans))
        self.assertEqual("OPENGL", preflight.plans[0].normal_convention)

        result = generate_normal_atlas(project, (obj,), images)

        self.assertTrue(result.success, result.message)
        self.assertEqual(("NORMAL",), result.generated_channels)
        destination = images.get("TransferAtlas_Normal")
        self.assertEqual("NORMAL", destination[OUTPUT_IMAGE_KEY])
        self.assertTrue(destination.colorspace_settings.is_data)
        expected = resample_tangent_normal_rgba(source.pixels, 2, 2, 2, 2)
        actual = tuple(
            component
            for y in range(2)
            for x in range(2)
            for component in _pixel(destination, x, y)
        )
        self.assertEqual(tuple(expected), actual)
        self.assertPixelAlmostEqual(_pixel(destination, 3, 3), NEUTRAL)

    def test_complete_larger_equal_and_smaller_sources_fill_exact_regions(self):
        source_specs = (
            ("Small", 1, 1, (0.8, 0.5, 0.9, 1.0), 0, 0),
            ("Equal", 2, 2, (0.5, 0.8, 0.9, 1.0), 2, 0),
            ("Large", 4, 4, (0.2, 0.5, 0.9, 1.0), 0, 2),
        )
        objects = []
        sources = []
        bases = []
        for name, width, height, color, x, y in source_specs:
            source = _Image(
                f"{name} Normal",
                width,
                height,
                _solid(width, height, color),
                is_data=True,
            )
            obj, base = _normal_object(name, source, x=x, y=y, size=2)
            objects.append(obj)
            sources.append(source)
            bases.append(base)
        images = _Images(*sources, *bases)
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=False,
            output_normal=True,
        )
        layout_before = project.region_state_json

        result = generate_normal_atlas(project, objects, images)

        self.assertTrue(result.success, result.message)
        destination = images.get("TransferAtlas_Normal")
        for source, (_name, width, height, _color, x, y) in zip(sources, source_specs):
            expected = resample_tangent_normal_rgba(
                source.pixels, width, height, 2, 2
            )
            self.assertPixelAlmostEqual(_pixel(destination, x, y), expected[:4])
        self.assertPixelAlmostEqual(_pixel(destination, 3, 3), NEUTRAL)
        self.assertEqual(layout_before, project.region_state_json)

    def test_normal_resampling_renormalizes_vectors_and_converts_directx(self):
        filtered = resample_tangent_normal_rgba(
            (
                1.0, 0.5, 1.0, 0.2,
                0.5, 1.0, 1.0, 0.8,
            ),
            2,
            1,
            1,
            1,
        )
        self.assertAlmostEqual(1.0, _decoded_length(filtered[:4]), places=6)
        self.assertEqual(1.0, filtered[3])

        directx = resample_tangent_normal_rgba(
            (0.5, 0.25, 0.9330127, 1.0),
            1,
            1,
            1,
            1,
            source_convention="DIRECTX",
        )
        self.assertGreater(directx[1], 0.5)
        self.assertAlmostEqual(1.0, _decoded_length(directx), places=6)

    def test_directx_normal_map_node_is_canonicalized_to_opengl(self):
        source = _Image(
            "DirectX Normal",
            1,
            1,
            (0.5, 0.25, 0.9330127, 1.0),
            is_data=True,
        )
        obj, base = _normal_object("DirectX", source, x=0, y=0, size=2)
        normal_map = next(
            node
            for node in obj.material_slots[0].material.node_tree.nodes
            if node.type == "NORMAL_MAP"
        )
        normal_map.convention = "DIRECTX"
        images = _Images(source, base)
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=False,
            output_normal=True,
        )

        preflight = inspect_normal_transfer(project, (obj,))
        result = generate_normal_atlas(project, (obj,), images)

        self.assertEqual("DIRECTX", preflight.plans[0].normal_convention)
        self.assertTrue(result.success, result.message)
        output = _pixel(images.get("TransferAtlas_Normal"), 0, 0)
        self.assertGreater(output[1], 0.5)
        self.assertAlmostEqual(1.0, _decoded_length(output), places=6)

    def test_missing_or_incompatible_normal_requires_confirmation_and_neutral_fill(self):
        normal = _Image("Removed Normal", 1, 1, (0.8, 0.5, 0.9, 1.0), is_data=True)
        obj, base = _normal_object("Missing", normal, x=0, y=0, size=2)
        _remove_normal_source(obj)
        images = _Images(normal, base)
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=False,
            output_normal=True,
        )

        with self.assertRaisesRegex(NormalTransferError, "Missing"):
            build_normal_transfer_plans(project, (obj,))
        cancelled = generate_normal_atlas(project, (obj,), images)
        self.assertFalse(cancelled.success)
        self.assertTrue(cancelled.confirmation_required)
        self.assertIn("Normal", cancelled.message)
        self.assertIsNone(images.get("TransferAtlas_Normal"))

        continued = generate_normal_atlas(
            project, (obj,), images, allow_missing_sources=True
        )
        self.assertTrue(continued.success, continued.message)
        destination = images.get("TransferAtlas_Normal")
        for y in range(4):
            for x in range(4):
                self.assertPixelAlmostEqual(_pixel(destination, x, y), NEUTRAL)

    def test_non_color_tangent_path_and_default_strength_are_required(self):
        srgb = _Image("sRGB Normal", 1, 1, NEUTRAL, is_data=False)
        wrong_color, wrong_base = _normal_object("WrongColor", srgb, x=0, y=0, size=2)
        preflight = inspect_normal_transfer(_project(), (wrong_color,))
        self.assertIn("Non-Color", preflight.missing_sources[0].reason)

        strength_image = _Image("Strength Normal", 1, 1, NEUTRAL, is_data=True)
        strength_obj, strength_base = _normal_object(
            "Strength", strength_image, x=0, y=0, size=2
        )
        normal_map = next(
            node
            for node in strength_obj.material_slots[0].material.node_tree.nodes
            if node.type == "NORMAL_MAP"
        )
        normal_map.inputs.get("Strength").default_value = 0.5
        strength_preflight = inspect_normal_transfer(_project(), (strength_obj,))
        self.assertIn("Strength must be 1.0", strength_preflight.missing_sources[0].reason)

        images = _Images(srgb, wrong_base, strength_image, strength_base)
        self.assertIsNone(images.get("TransferAtlas_Normal"))

    def test_direct_image_to_principled_normal_uses_opengl_transfer(self):
        source = _Image("Direct Normal", 1, 1, NEUTRAL, is_data=True)
        base = _Image("Direct Base", 1, 1, (0.1, 0.2, 0.3, 1.0))
        obj = _object("Direct", base, x=0, y=0, size=2)
        material = obj.material_slots[0].material
        principled = next(
            node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
        )
        texture = _node(
            "TEX_IMAGE",
            "Direct Normal Image",
            inputs=(_socket("Vector"),),
            outputs=(_socket("Color"),),
            image=source,
            projection="FLAT",
        )
        material.node_tree.nodes.append(texture)
        _connect(texture, "Color", principled, "Normal")

        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=False,
            output_normal=True,
        )
        preflight = inspect_normal_transfer(project, (obj,))
        result = generate_normal_atlas(project, (obj,), _Images(source, base))

        self.assertFalse(preflight.missing_sources)
        self.assertEqual("DIRECT_IMAGE", preflight.plans[0].normal_path)
        self.assertEqual("OPENGL", preflight.plans[0].normal_convention)
        self.assertTrue(result.success, result.message)

    def test_transforms_and_mirrored_uv_handedness_are_preserved(self):
        mirrored = ((0.8, 0.2), (0.2, 0.2), (0.2, 0.8), (0.8, 0.8))
        source = _Image("Mirrored Normal", 1, 1, (0.8, 0.5, 0.9, 1.0), is_data=True)
        obj, base = _normal_object(
            "TransformedMirrored",
            source,
            x=2,
            y=0,
            size=2,
            source_uvs=mirrored,
        )
        obj.matrix_world = (
            (0.0, -2.0, 0.0, 3.0),
            (1.5, 0.0, 0.0, -4.0),
            (0.0, 0.0, 0.5, 2.0),
            (0.0, 0.0, 0.0, 1.0),
        )
        transform_before = obj.matrix_world
        source_before = tuple(item.vector for item in obj.data.uv_layers[0].uv)
        target_before = tuple(item.vector for item in obj.data.uv_layers[1].uv)

        result = generate_normal_atlas(
            _project(
                output_base_color=False,
                output_roughness=False,
                output_metallic=False,
                output_normal=True,
            ),
            (obj,),
            _Images(source, base),
        )

        self.assertTrue(result.success, result.message)
        self.assertEqual(transform_before, obj.matrix_world)
        self.assertEqual(source_before, tuple(item.vector for item in obj.data.uv_layers[0].uv))
        self.assertEqual(target_before, tuple(item.vector for item in obj.data.uv_layers[1].uv))
        self.assertLess(_signed_area(source_before), 0.0)
        self.assertLess(_signed_area(target_before), 0.0)

    def test_all_four_channels_share_one_exact_region_and_rollback_together(self):
        roughness = _Image("Rough", 1, 1, (0.4, 0.4, 0.4, 1.0), is_data=True)
        metallic = _Image("Metal", 1, 1, (0.7, 0.7, 0.7, 1.0), is_data=True)
        normal = _Image("Normal", 1, 1, (0.8, 0.5, 0.9, 1.0), is_data=True)
        obj, base = _pbr_object("Aligned", roughness, metallic, x=2, y=0, size=2)
        _add_normal_source(obj, normal)
        images = _Images(roughness, metallic, normal, base)
        project = _project(output_metallic=True, output_normal=True)

        first = generate_atlas_textures(project, (obj,), images)
        self.assertTrue(first.success, first.message)
        self.assertEqual(
            ("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL"),
            first.generated_channels,
        )
        destinations = tuple(
            images.get(name)
            for name in (
                "TransferAtlas_BaseColor",
                "TransferAtlas_Roughness",
                "TransferAtlas_Metallic",
                "TransferAtlas_Normal",
            )
        )
        defaults = (
            (0.0, 0.0, 0.0),
            (1.0, 1.0, 1.0),
            (0.0, 0.0, 0.0),
            NEUTRAL[:3],
        )
        for y in range(4):
            for x in range(4):
                inside = 2 <= x < 4 and 0 <= y < 2
                for destination, default in zip(destinations, defaults):
                    self.assertEqual(inside, _pixel(destination, x, y)[:3] != default)

        before = tuple(tuple(image.pixels) for image in destinations)
        base.pixels[:] = (0.9, 0.1, 0.2, 1.0)
        roughness.pixels[:] = (0.8, 0.8, 0.8, 1.0)
        metallic.pixels[:] = (0.2, 0.2, 0.2, 1.0)
        normal.pixels[:] = (0.5, 0.8, 0.9, 1.0)
        destinations[-1].pixels.fail_sets = 1

        failed = generate_atlas_textures(project, (obj,), images)

        self.assertFalse(failed.success)
        for destination, expected in zip(destinations, before):
            self.assertEqual(expected, tuple(destination.pixels))

    def test_invalid_normal_rgb_fails_before_destination_creation(self):
        source = _Image("Invalid Normal", 1, 1, (1.2, 0.5, 1.0, 1.0), is_data=True)
        obj, base = _normal_object("Invalid", source, x=0, y=0, size=2)
        images = _Images(source, base)
        result = generate_normal_atlas(
            _project(
                output_base_color=False,
                output_roughness=False,
                output_metallic=False,
                output_normal=True,
            ),
            (obj,),
            images,
        )
        self.assertFalse(result.success)
        self.assertIn("0-1 range", result.message)
        self.assertIsNone(images.get("TransferAtlas_Normal"))

    def test_individual_save_writes_only_current_normal_map(self):
        with tempfile.TemporaryDirectory() as directory:
            source = _Image(
                "Saved Normal", 1, 1, (0.8, 0.5, 0.9, 1.0), is_data=True
            )
            obj, base = _normal_object("Saved", source, x=0, y=0, size=2)
            images = _Images(source, base)
            project = _project(
                output_directory=directory,
                output_base_color=False,
                output_roughness=False,
                output_metallic=False,
                output_normal=True,
            )
            generated = generate_normal_atlas(project, (obj,), images)
            self.assertTrue(generated.success, generated.message)

            saved = save_generated_map(project, images, "NORMAL")

            self.assertTrue(saved.success, saved.message)
            self.assertTrue(saved.filepath.endswith("TransferAtlas_Normal.png"))
            self.assertTrue(Path(saved.filepath).is_file())
            self.assertEqual(1, len(images.get("TransferAtlas_Normal").saved_calls))


if __name__ == "__main__":
    unittest.main()
