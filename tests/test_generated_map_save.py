"""Safe current-Atlas generated-map save regressions for 0.5.1."""

from pathlib import Path
import tempfile
import unittest

from adaptive_atlas.core.baking import (
    generate_atlas_textures,
    save_generated_map,
    save_generated_maps,
)
from adaptive_atlas.core.images import (
    GENERATED_IMAGE_KEY,
    LAYOUT_IMAGE_KEY,
    PROJECT_IMAGE_KEY,
    create_destination_images,
)
from adaptive_atlas.tests.test_base_color_transfer import (
    _Image,
    _Images,
    _project,
)
from adaptive_atlas.tests.test_roughness_transfer import _rough_object


def _fixture(directory):
    roughness = _Image(
        "Roughness Source",
        1,
        1,
        (0.45, 0.45, 0.45, 1.0),
        is_data=True,
    )
    obj, base = _rough_object("Object", roughness, x=0, y=0, size=2)
    images = _Images(roughness, base)
    project = _project(
        output_directory=directory,
        output_normal=False,
    )
    return project, obj, images


class GeneratedMapSaveTests(unittest.TestCase):
    def test_generation_marks_only_completed_current_destinations(self):
        project, obj, images = _fixture("//")
        empty = create_destination_images(
            project,
            images,
            destination_ids=("BASE_COLOR", "ROUGHNESS"),
        )
        self.assertTrue(empty.success, empty.message)
        self.assertFalse(images.get("TransferAtlas_BaseColor")[GENERATED_IMAGE_KEY])
        self.assertFalse(images.get("TransferAtlas_Roughness")[GENERATED_IMAGE_KEY])

        generated = generate_atlas_textures(project, (obj,), images)

        self.assertTrue(generated.success, generated.message)
        self.assertTrue(images.get("TransferAtlas_BaseColor")[GENERATED_IMAGE_KEY])
        self.assertTrue(images.get("TransferAtlas_Roughness")[GENERATED_IMAGE_KEY])

    def test_individual_save_uses_exact_channel_and_never_creates_or_falls_back(self):
        with tempfile.TemporaryDirectory() as directory:
            project, obj, images = _fixture(directory)
            generated = generate_atlas_textures(project, (obj,), images)
            self.assertTrue(generated.success, generated.message)
            unrelated = _Image("Active Editor Image", 1, 1)
            unrelated.filepath_raw = str(Path(directory) / "unrelated.png")
            images.items[unrelated.name] = unrelated
            before_names = tuple(images.items)

            unavailable = save_generated_map(project, images, "NORMAL")

            self.assertFalse(unavailable.success)
            self.assertIn("not enabled", unavailable.message)
            self.assertEqual(before_names, tuple(images.items))
            self.assertEqual([], unrelated.saved_calls)

            saved = save_generated_map(project, images, "ROUGHNESS")
            self.assertTrue(saved.success, saved.message)
            self.assertTrue(saved.filepath.endswith("TransferAtlas_Roughness.png"))
            self.assertEqual(
                [],
                images.get("TransferAtlas_BaseColor").saved_calls,
            )
            self.assertEqual(1, len(images.get("TransferAtlas_Roughness").saved_calls))
            self.assertEqual([], unrelated.saved_calls)

    def test_global_save_saves_current_generated_maps_and_skips_missing_channels(self):
        with tempfile.TemporaryDirectory() as directory:
            project, obj, images = _fixture(directory)
            generated = generate_atlas_textures(project, (obj,), images)
            self.assertTrue(generated.success, generated.message)
            project.output_normal = True
            before_names = tuple(images.items)

            saved = save_generated_maps(project, images)

            self.assertTrue(saved.success, saved.message)
            self.assertEqual(2, len(saved.filepaths))
            self.assertEqual(("Normal",), saved.skipped_channels)
            self.assertEqual(before_names, tuple(images.items))
            self.assertIsNone(images.get("TransferAtlas_Normal"))
            self.assertTrue(all(Path(path).is_file() for path in saved.filepaths))

    def test_stale_foreign_and_similarly_named_images_are_never_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            project, obj, images = _fixture(directory)
            generated = generate_atlas_textures(project, (obj,), images)
            self.assertTrue(generated.success, generated.message)
            destination = images.get("TransferAtlas_Roughness")
            similarly_named = _Image("TransferAtlas_Roughness.001", 4, 4)
            images.items[similarly_named.name] = similarly_named
            project.output_base_color = False

            destination[LAYOUT_IMAGE_KEY] = "previous-layout"
            stale = save_generated_map(project, images, "ROUGHNESS")
            self.assertFalse(stale.success)
            self.assertIn("stale", stale.message)
            stale_global = save_generated_maps(project, images)
            self.assertTrue(stale_global.success, stale_global.message)
            self.assertEqual((), stale_global.filepaths)
            self.assertEqual(("Roughness",), stale_global.skipped_channels)
            self.assertEqual([], destination.saved_calls)
            self.assertEqual([], similarly_named.saved_calls)

            destination[LAYOUT_IMAGE_KEY] = "still-not-current"
            destination[PROJECT_IMAGE_KEY] = "AnotherAtlas"
            foreign = save_generated_map(project, images, "ROUGHNESS")
            self.assertFalse(foreign.success)
            self.assertIn("does not belong", foreign.message)
            self.assertEqual([], destination.saved_calls)
            self.assertEqual([], similarly_named.saved_calls)

    def test_global_save_skips_all_unavailable_maps_without_error(self):
        with tempfile.TemporaryDirectory() as directory:
            project, _obj, images = _fixture(directory)
            creation = create_destination_images(
                project,
                images,
                destination_ids=("BASE_COLOR", "ROUGHNESS"),
            )
            self.assertTrue(creation.success, creation.message)
            before_names = tuple(images.items)

            result = save_generated_maps(project, images)

            self.assertTrue(result.success, result.message)
            self.assertEqual((), result.filepaths)
            self.assertEqual(("Base Color", "Roughness"), result.skipped_channels)
            self.assertEqual(before_names, tuple(images.items))
            self.assertEqual([], images.get("TransferAtlas_BaseColor").saved_calls)
            self.assertEqual([], images.get("TransferAtlas_Roughness").saved_calls)


if __name__ == "__main__":
    unittest.main()
