"""Pure Roughness texture-transfer regressions for Adaptive Atlas 0.5.1."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.baking import (
    RoughnessTransferError,
    build_roughness_transfer_plans,
    generate_atlas_textures,
    generate_roughness_atlas,
    inspect_roughness_transfer,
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


def _add_roughness_source(obj, image, *, output="Color"):
    material = obj.material_slots[0].material
    principled = next(
        node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
    )
    texture = _node(
        "TEX_IMAGE",
        "Roughness Image",
        inputs=(_socket("Vector"),),
        outputs=(_socket("Color"), _socket("Alpha")),
        image=image,
        projection="FLAT",
    )
    material.node_tree.nodes.append(texture)
    _connect(texture, output, principled, "Roughness")
    return obj


def _rough_object(name, roughness_image, *, x, y, size, **kwargs):
    base = _Image(
        f"{name} Base",
        1,
        1,
        (0.1, 0.2, 0.3, 1.0),
    )
    obj = _object(name, base, x=x, y=y, size=size, **kwargs)
    return _add_roughness_source(obj, roughness_image), base


def _remove_roughness_source(obj):
    material = obj.material_slots[0].material
    principled = next(
        node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
    )
    principled.inputs.get("Roughness").links.clear()


class RoughnessTransferTests(unittest.TestCase):
    def assertPixelAlmostEqual(self, actual, expected):
        for actual_value, expected_value in zip(actual, expected):
            self.assertAlmostEqual(actual_value, expected_value, places=6)

    def test_complete_images_resample_to_exact_mixed_resolution_regions(self):
        small = _Image(
            "Small Roughness", 1, 1,
            _solid(1, 1, (0.2, 0.2, 0.2, 0.3)),
            is_data=True,
        )
        equal = _Image(
            "Equal Roughness", 2, 2,
            _solid(2, 2, (0.5, 0.5, 0.5, 0.4)),
            is_data=True,
        )
        large = _Image(
            "Large Roughness", 4, 4,
            _solid(4, 4, (0.8, 0.8, 0.8, 0.5)),
            is_data=True,
        )
        first, first_base = _rough_object("Small", small, x=0, y=0, size=2)
        second, second_base = _rough_object("Equal", equal, x=2, y=0, size=2)
        third, third_base = _rough_object("Large", large, x=0, y=2, size=2)
        images = _Images(small, equal, large, first_base, second_base, third_base)
        project = _project(output_base_color=False, output_normal=False)
        layout_before = project.region_state_json

        result = generate_roughness_atlas(project, (first, second, third), images)

        self.assertTrue(result.success, result.message)
        self.assertEqual(("ROUGHNESS",), result.generated_channels)
        self.assertEqual(3, result.transferred_count)
        self.assertEqual(("TransferAtlas_Roughness",), result.created_names)
        self.assertNotIn("TransferAtlas_BaseColor", images.items)
        self.assertNotIn("TransferAtlas_Metallic", images.items)
        self.assertNotIn("TransferAtlas_Normal", images.items)
        destination = images.get("TransferAtlas_Roughness")
        self.assertEqual("ROUGHNESS", destination[OUTPUT_IMAGE_KEY])
        self.assertTrue(destination.colorspace_settings.is_data)
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (0.2, 0.2, 0.2, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (0.5, 0.5, 0.5, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 1, 3), (0.8, 0.8, 0.8, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 3), (1.0, 1.0, 1.0, 1.0))
        self.assertEqual(layout_before, project.region_state_json)

    def test_off_center_uvs_do_not_crop_or_reframe_complete_roughness_image(self):
        pixels = (
            0.1, 0.1, 0.1, 1.0,
            0.3, 0.3, 0.3, 1.0,
            0.6, 0.6, 0.6, 1.0,
            0.9, 0.9, 0.9, 1.0,
        )
        roughness = _Image("Full Roughness", 2, 2, pixels, is_data=True)
        obj, base = _rough_object(
            "OffCenter",
            roughness,
            x=0,
            y=0,
            size=2,
            source_uvs=((0.1, 0.2), (0.3, 0.2), (0.3, 0.4), (0.1, 0.4)),
        )
        images = _Images(roughness, base)

        result = generate_roughness_atlas(
            _project(output_base_color=False),
            (obj,),
            images,
        )

        self.assertTrue(result.success, result.message)
        destination = images.get("TransferAtlas_Roughness")
        for y in range(2):
            for x in range(2):
                offset = (y * 2 + x) * 4
                self.assertPixelAlmostEqual(
                    _pixel(destination, x, y),
                    pixels[offset:offset + 4],
                )

    def test_alpha_output_becomes_opaque_grayscale_roughness_data(self):
        source = _Image(
            "Alpha Roughness",
            2,
            1,
            (
                0.9, 0.2, 0.1, 0.25,
                0.1, 0.8, 0.3, 0.75,
            ),
            is_data=False,
        )
        obj, base = _rough_object("Alpha", source, x=0, y=0, size=2)
        _remove_roughness_source(obj)
        _add_roughness_source(obj, source, output="Alpha")
        images = _Images(source, base)

        result = generate_roughness_atlas(
            _project(output_base_color=False),
            (obj,),
            images,
        )

        self.assertTrue(result.success, result.message)
        destination = images.get("TransferAtlas_Roughness")
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (0.25, 0.25, 0.25, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 1, 0), (0.75, 0.75, 0.75, 1.0))

    def test_color_output_requires_non_color_source_interpretation(self):
        source = _Image("sRGB Roughness", 1, 1, (0.4, 0.4, 0.4, 1.0))
        obj, base = _rough_object("WrongSpace", source, x=0, y=0, size=2)
        images = _Images(source, base)

        preflight = inspect_roughness_transfer(
            _project(output_base_color=False),
            (obj,),
        )
        self.assertEqual(1, len(preflight.missing_sources))
        self.assertIn("Non-Color", preflight.missing_sources[0].reason)

        result = generate_roughness_atlas(
            _project(output_base_color=False),
            (obj,),
            images,
        )
        self.assertFalse(result.success)
        self.assertTrue(result.confirmation_required)
        self.assertIsNone(images.get("TransferAtlas_Roughness"))

    def test_missing_roughness_requires_confirmation_and_resets_region_to_white(self):
        valid_source = _Image(
            "Valid Roughness", 1, 1, (0.35, 0.35, 0.35, 1.0), is_data=True,
        )
        missing_source = _Image(
            "Missing Roughness", 1, 1, (0.7, 0.7, 0.7, 1.0), is_data=True,
        )
        valid, valid_base = _rough_object("Valid", valid_source, x=0, y=0, size=2)
        missing, missing_base = _rough_object("Missing", missing_source, x=2, y=0, size=2)
        _remove_roughness_source(missing)
        images = _Images(
            valid_source, missing_source, valid_base, missing_base,
        )

        with self.assertRaisesRegex(RoughnessTransferError, "Missing"):
            build_roughness_transfer_plans(
                _project(output_base_color=False),
                (valid, missing),
            )

        cancelled = generate_roughness_atlas(
            _project(output_base_color=False),
            (valid, missing),
            images,
        )
        self.assertFalse(cancelled.success)
        self.assertTrue(cancelled.confirmation_required)
        self.assertIn("Roughness", cancelled.message)

        continued = generate_roughness_atlas(
            _project(output_base_color=False),
            (valid, missing),
            images,
            allow_missing_sources=True,
        )
        self.assertTrue(continued.success, continued.message)
        destination = images.get("TransferAtlas_Roughness")
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (0.35, 0.35, 0.35, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (1.0, 1.0, 1.0, 1.0))

    def test_base_color_and_roughness_share_exact_object_region_coordinates(self):
        roughness = _Image(
            "Aligned Roughness", 1, 1, (0.65, 0.65, 0.65, 1.0), is_data=True,
        )
        obj, base = _rough_object("Aligned", roughness, x=2, y=0, size=2)
        base.pixels[:] = _solid(1, 1, (0.2, 0.4, 0.6, 1.0))
        images = _Images(roughness, base)

        result = generate_atlas_textures(
            _project(output_normal=False),
            (obj,),
            images,
        )

        self.assertTrue(result.success, result.message)
        self.assertEqual(("BASE_COLOR", "ROUGHNESS"), result.generated_channels)
        base_atlas = images.get("TransferAtlas_BaseColor")
        rough_atlas = images.get("TransferAtlas_Roughness")
        for y in range(4):
            for x in range(4):
                inside = 2 <= x < 4 and 0 <= y < 2
                self.assertEqual(
                    inside,
                    _pixel(base_atlas, x, y)[:3] != (0.0, 0.0, 0.0),
                )
                self.assertEqual(
                    inside,
                    _pixel(rough_atlas, x, y)[:3] != (1.0, 1.0, 1.0),
                )

    def test_two_channel_write_failure_rolls_back_both_existing_destinations(self):
        roughness = _Image(
            "Rollback Roughness", 1, 1, (0.4, 0.4, 0.4, 1.0), is_data=True,
        )
        obj, base = _rough_object("Rollback", roughness, x=0, y=0, size=2)
        images = _Images(roughness, base)
        project = _project(output_normal=False)
        initial = generate_atlas_textures(project, (obj,), images)
        self.assertTrue(initial.success, initial.message)
        base_atlas = images.get("TransferAtlas_BaseColor")
        rough_atlas = images.get("TransferAtlas_Roughness")
        base_before = tuple(base_atlas.pixels)
        rough_before = tuple(rough_atlas.pixels)

        base.pixels[:] = (0.9, 0.1, 0.2, 1.0)
        roughness.pixels[:] = (0.8, 0.8, 0.8, 1.0)
        rough_atlas.pixels.fail_sets = 1
        failed = generate_atlas_textures(project, (obj,), images)

        self.assertFalse(failed.success)
        self.assertIn("failed", failed.message)
        self.assertEqual(base_before, tuple(base_atlas.pixels))
        self.assertEqual(rough_before, tuple(rough_atlas.pixels))


if __name__ == "__main__":
    unittest.main()
