"""Pure Metallic texture-transfer regressions retained in Adaptive Atlas 0.5.3."""

from pathlib import Path
import tempfile
import unittest

from adaptive_atlas.core.baking import (
    MetallicTransferError,
    build_metallic_transfer_plans,
    generate_atlas_textures,
    generate_metallic_atlas,
    inspect_metallic_transfer,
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
from adaptive_atlas.tests.test_roughness_transfer import _add_roughness_source


def _add_metallic_source(obj, image, *, output="Color"):
    material = obj.material_slots[0].material
    principled = next(
        node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
    )
    texture = _node(
        "TEX_IMAGE",
        "Metallic Image",
        inputs=(_socket("Vector"),),
        outputs=(_socket("Color"), _socket("Alpha")),
        image=image,
        projection="FLAT",
    )
    material.node_tree.nodes.append(texture)
    _connect(texture, output, principled, "Metallic")
    return obj


def _metal_object(name, metallic_image, *, x, y, size, **kwargs):
    base = _Image(f"{name} Base", 1, 1, (0.1, 0.2, 0.3, 1.0))
    obj = _object(name, base, x=x, y=y, size=size, **kwargs)
    return _add_metallic_source(obj, metallic_image), base


def _remove_metallic_source(obj):
    material = obj.material_slots[0].material
    principled = next(
        node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
    )
    principled.inputs.get("Metallic").links.clear()


def _pbr_object(name, roughness, metallic, *, x, y, size, **kwargs):
    obj, base = _metal_object(name, metallic, x=x, y=y, size=size, **kwargs)
    _add_roughness_source(obj, roughness)
    return obj, base


class MetallicTransferTests(unittest.TestCase):
    def assertPixelAlmostEqual(self, actual, expected):
        for actual_value, expected_value in zip(actual, expected):
            self.assertAlmostEqual(actual_value, expected_value, places=6)

    def test_complete_images_resample_to_exact_mixed_resolution_regions(self):
        small = _Image(
            "Small Metallic", 1, 1,
            _solid(1, 1, (0.2, 0.2, 0.2, 0.3)),
            is_data=True,
        )
        equal = _Image(
            "Equal Metallic", 2, 2,
            _solid(2, 2, (0.5, 0.5, 0.5, 0.4)),
            is_data=True,
        )
        large = _Image(
            "Large Metallic", 4, 4,
            _solid(4, 4, (0.8, 0.8, 0.8, 0.5)),
            is_data=True,
        )
        first, first_base = _metal_object("Small", small, x=0, y=0, size=2)
        second, second_base = _metal_object("Equal", equal, x=2, y=0, size=2)
        third, third_base = _metal_object("Large", large, x=0, y=2, size=2)
        images = _Images(small, equal, large, first_base, second_base, third_base)
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=True,
            output_normal=False,
        )
        layout_before = project.region_state_json

        result = generate_metallic_atlas(project, (first, second, third), images)

        self.assertTrue(result.success, result.message)
        self.assertEqual(("METALLIC",), result.generated_channels)
        self.assertEqual(3, result.transferred_count)
        self.assertEqual(("TransferAtlas_Metallic",), result.created_names)
        self.assertNotIn("TransferAtlas_BaseColor", images.items)
        self.assertNotIn("TransferAtlas_Roughness", images.items)
        self.assertNotIn("TransferAtlas_Normal", images.items)
        destination = images.get("TransferAtlas_Metallic")
        self.assertEqual("METALLIC", destination[OUTPUT_IMAGE_KEY])
        self.assertTrue(destination.colorspace_settings.is_data)
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (0.2, 0.2, 0.2, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (0.5, 0.5, 0.5, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 1, 3), (0.8, 0.8, 0.8, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 3), (0.0, 0.0, 0.0, 1.0))
        self.assertEqual(layout_before, project.region_state_json)

    def test_off_center_uvs_do_not_crop_or_reframe_complete_metallic_image(self):
        pixels = (
            0.1, 0.1, 0.1, 1.0,
            0.3, 0.3, 0.3, 1.0,
            0.6, 0.6, 0.6, 1.0,
            0.9, 0.9, 0.9, 1.0,
        )
        metallic = _Image("Full Metallic", 2, 2, pixels, is_data=True)
        obj, base = _metal_object(
            "OffCenter",
            metallic,
            x=0,
            y=0,
            size=2,
            source_uvs=((0.1, 0.2), (0.3, 0.2), (0.3, 0.4), (0.1, 0.4)),
        )
        images = _Images(metallic, base)

        result = generate_metallic_atlas(
            _project(
                output_base_color=False,
                output_roughness=False,
                output_metallic=True,
            ),
            (obj,),
            images,
        )

        self.assertTrue(result.success, result.message)
        destination = images.get("TransferAtlas_Metallic")
        for y in range(2):
            for x in range(2):
                offset = (y * 2 + x) * 4
                self.assertPixelAlmostEqual(
                    _pixel(destination, x, y),
                    pixels[offset:offset + 4],
                )

    def test_alpha_output_becomes_opaque_grayscale_metallic_data(self):
        source = _Image(
            "Alpha Metallic",
            2,
            1,
            (
                0.9, 0.2, 0.1, 0.25,
                0.1, 0.8, 0.3, 0.75,
            ),
            is_data=False,
        )
        obj, base = _metal_object("Alpha", source, x=0, y=0, size=2)
        _remove_metallic_source(obj)
        _add_metallic_source(obj, source, output="Alpha")
        images = _Images(source, base)

        result = generate_metallic_atlas(
            _project(
                output_base_color=False,
                output_roughness=False,
                output_metallic=True,
            ),
            (obj,),
            images,
        )

        self.assertTrue(result.success, result.message)
        destination = images.get("TransferAtlas_Metallic")
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (0.25, 0.25, 0.25, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 1, 0), (0.75, 0.75, 0.75, 1.0))

    def test_color_output_requires_non_color_source_interpretation(self):
        source = _Image("sRGB Metallic", 1, 1, (0.4, 0.4, 0.4, 1.0))
        obj, base = _metal_object("WrongSpace", source, x=0, y=0, size=2)
        images = _Images(source, base)
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=True,
        )

        preflight = inspect_metallic_transfer(project, (obj,))
        self.assertEqual(1, len(preflight.missing_sources))
        self.assertIn("Non-Color", preflight.missing_sources[0].reason)

        result = generate_metallic_atlas(project, (obj,), images)
        self.assertFalse(result.success)
        self.assertTrue(result.confirmation_required)
        self.assertIsNone(images.get("TransferAtlas_Metallic"))

    def test_missing_metallic_requires_confirmation_and_resets_region_to_black(self):
        valid_source = _Image(
            "Valid Metallic", 1, 1, (0.85, 0.85, 0.85, 1.0), is_data=True,
        )
        missing_source = _Image(
            "Missing Metallic", 1, 1, (0.3, 0.3, 0.3, 1.0), is_data=True,
        )
        valid, valid_base = _metal_object("Valid", valid_source, x=0, y=0, size=2)
        missing, missing_base = _metal_object("Missing", missing_source, x=2, y=0, size=2)
        _remove_metallic_source(missing)
        images = _Images(valid_source, missing_source, valid_base, missing_base)
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=True,
        )

        with self.assertRaisesRegex(MetallicTransferError, "Missing"):
            build_metallic_transfer_plans(project, (valid, missing))

        cancelled = generate_metallic_atlas(project, (valid, missing), images)
        self.assertFalse(cancelled.success)
        self.assertTrue(cancelled.confirmation_required)
        self.assertIn("Metallic", cancelled.message)

        continued = generate_metallic_atlas(
            project,
            (valid, missing),
            images,
            allow_missing_sources=True,
        )
        self.assertTrue(continued.success, continued.message)
        destination = images.get("TransferAtlas_Metallic")
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (0.85, 0.85, 0.85, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (0.0, 0.0, 0.0, 1.0))

    def test_all_three_channels_share_exact_object_region_coordinates(self):
        roughness = _Image(
            "Aligned Roughness", 1, 1, (0.65, 0.65, 0.65, 1.0), is_data=True,
        )
        metallic = _Image(
            "Aligned Metallic", 1, 1, (0.9, 0.9, 0.9, 1.0), is_data=True,
        )
        obj, base = _pbr_object(
            "Aligned", roughness, metallic, x=2, y=0, size=2,
        )
        images = _Images(roughness, metallic, base)
        project = _project(output_metallic=True, output_normal=False)

        result = generate_atlas_textures(project, (obj,), images)

        self.assertTrue(result.success, result.message)
        self.assertEqual(
            ("BASE_COLOR", "ROUGHNESS", "METALLIC"),
            result.generated_channels,
        )
        atlases = tuple(
            images.get(name)
            for name in (
                "TransferAtlas_BaseColor",
                "TransferAtlas_Roughness",
                "TransferAtlas_Metallic",
            )
        )
        defaults = (
            (0.0, 0.0, 0.0),
            (1.0, 1.0, 1.0),
            (0.0, 0.0, 0.0),
        )
        for y in range(4):
            for x in range(4):
                inside = 2 <= x < 4 and 0 <= y < 2
                for atlas, default in zip(atlases, defaults):
                    self.assertEqual(inside, _pixel(atlas, x, y)[:3] != default)

    def test_three_channel_write_failure_rolls_back_all_existing_destinations(self):
        roughness = _Image(
            "Rollback Roughness", 1, 1, (0.4, 0.4, 0.4, 1.0), is_data=True,
        )
        metallic = _Image(
            "Rollback Metallic", 1, 1, (0.7, 0.7, 0.7, 1.0), is_data=True,
        )
        obj, base = _pbr_object(
            "Rollback", roughness, metallic, x=0, y=0, size=2,
        )
        images = _Images(roughness, metallic, base)
        project = _project(output_metallic=True, output_normal=False)
        initial = generate_atlas_textures(project, (obj,), images)
        self.assertTrue(initial.success, initial.message)
        destinations = tuple(
            images.get(name)
            for name in (
                "TransferAtlas_BaseColor",
                "TransferAtlas_Roughness",
                "TransferAtlas_Metallic",
            )
        )
        before = tuple(tuple(image.pixels) for image in destinations)

        base.pixels[:] = (0.9, 0.1, 0.2, 1.0)
        roughness.pixels[:] = (0.8, 0.8, 0.8, 1.0)
        metallic.pixels[:] = (0.2, 0.2, 0.2, 1.0)
        destinations[-1].pixels.fail_sets = 1
        failed = generate_atlas_textures(project, (obj,), images)

        self.assertFalse(failed.success)
        self.assertIn("failed", failed.message)
        for image, expected in zip(destinations, before):
            self.assertEqual(expected, tuple(image.pixels))

    def test_individual_save_writes_only_current_metallic_without_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            metallic = _Image(
                "Saved Metallic", 1, 1, (0.6, 0.6, 0.6, 1.0), is_data=True,
            )
            obj, base = _metal_object("Saved", metallic, x=0, y=0, size=2)
            images = _Images(metallic, base)
            project = _project(
                output_directory=directory,
                output_base_color=False,
                output_roughness=False,
                output_metallic=True,
                output_normal=False,
            )
            generated = generate_metallic_atlas(project, (obj,), images)
            self.assertTrue(generated.success, generated.message)
            unrelated = _Image("Active Editor Image", 1, 1)
            unrelated.filepath_raw = str(Path(directory) / "unrelated.png")
            images.items[unrelated.name] = unrelated
            names_before = tuple(images.items)

            saved = save_generated_map(project, images, "METALLIC")

            self.assertTrue(saved.success, saved.message)
            self.assertTrue(saved.filepath.endswith("TransferAtlas_Metallic.png"))
            self.assertTrue(Path(saved.filepath).is_file())
            self.assertEqual(names_before, tuple(images.items))
            self.assertEqual([], base.saved_calls)
            self.assertEqual([], unrelated.saved_calls)
            self.assertEqual(
                1,
                len(images.get("TransferAtlas_Metallic").saved_calls),
            )


if __name__ == "__main__":
    unittest.main()
