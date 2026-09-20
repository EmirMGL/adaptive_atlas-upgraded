"""Texture output management regressions for Adaptive Atlas 0.6.3."""

from pathlib import Path
import tempfile
import unittest

from adaptive_atlas.core.baking import (
    generate_atlas_textures,
    save_generated_map,
    save_generated_maps,
    unsaved_generated_channels,
    validate_texture_output,
)
from adaptive_atlas.core.images import (
    SAVED_IMAGE_KEY,
    SAVED_PATH_IMAGE_KEY,
    build_atlas_image_plan,
    create_destination_images,
)
from adaptive_atlas.tests.test_base_color_transfer import _Image, _Images, _project
from adaptive_atlas.tests.test_roughness_transfer import _rough_object


def _fixture(directory, **overrides):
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
        output_overwrite_policy="CONFIRM",
        **overrides,
    )
    return project, obj, images


class TextureOutputManagementTests(unittest.TestCase):
    def test_channel_specific_filename_and_lossless_format_are_planned(self):
        project, _obj, images = _fixture(
            "//textures",
            output_base_color_filename="HeroColor.tif",
            output_base_color_format="TIFF",
            output_roughness_filename="HeroData.png",
            output_roughness_format="PNG",
        )

        plan = build_atlas_image_plan(project)
        destinations = {item.output_id: item for item in plan.destinations}

        self.assertEqual("HeroColor.tif", destinations["BASE_COLOR"].filename)
        self.assertEqual("TIFF", destinations["BASE_COLOR"].file_format)
        self.assertEqual("//textures/HeroColor.tif", destinations["BASE_COLOR"].save_path)
        self.assertEqual("HeroData.png", destinations["ROUGHNESS"].filename)
        created = create_destination_images(project, images)
        self.assertTrue(created.success, created.message)
        self.assertEqual("TIFF", images.get("TransferAtlas_BaseColor").file_format)
        self.assertEqual("PNG", images.get("TransferAtlas_Roughness").file_format)

    def test_selected_format_appends_an_omitted_extension_without_duplication(self):
        project, _obj, _images = _fixture(
            "//textures",
            output_base_color_filename="My_Color",
            output_base_color_format="TIFF",
            output_roughness_filename="My_Roughness",
            output_roughness_format="PNG",
        )

        destinations = {
            item.output_id: item for item in build_atlas_image_plan(project).destinations
        }

        self.assertEqual("My_Color.tif", destinations["BASE_COLOR"].filename)
        self.assertEqual("My_Roughness.png", destinations["ROUGHNESS"].filename)

        project.output_base_color_filename = "My_Color.tif"
        project.output_roughness_filename = "My_Roughness.png"
        destinations = {
            item.output_id: item for item in build_atlas_image_plan(project).destinations
        }

        self.assertEqual("My_Color.tif", destinations["BASE_COLOR"].filename)
        self.assertEqual("My_Roughness.png", destinations["ROUGHNESS"].filename)

    def test_invalid_or_duplicate_filenames_fail_before_image_or_file_writes(self):
        project, _obj, images = _fixture(
            "//textures",
            output_base_color_filename="../source.png",
        )
        with self.assertRaisesRegex(ValueError, "not a path"):
            build_atlas_image_plan(project)
        self.assertEqual(2, len(images.items))

        project.output_base_color_filename = "wrong.png"
        project.output_base_color_format = "TIFF"
        with self.assertRaisesRegex(ValueError, "must end in .tif"):
            build_atlas_image_plan(project)

        project.output_base_color_format = "PNG"
        project.output_roughness_filename = "wrong.png"
        with self.assertRaisesRegex(ValueError, "unique filenames"):
            build_atlas_image_plan(project)

        project.output_roughness = False
        project.output_roughness_filename = "../dormant.png"
        plan = build_atlas_image_plan(project)
        self.assertEqual(("BASE_COLOR",), tuple(
            destination.output_id for destination in plan.destinations
        ))

    def test_save_state_tracks_output_path_and_blender_dirty_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            project, obj, images = _fixture(directory)
            generated = generate_atlas_textures(project, (obj,), images)
            self.assertTrue(generated.success, generated.message)
            self.assertEqual(
                ("Base Color", "Roughness"),
                unsaved_generated_channels(project, images),
            )

            progress = []
            saved = save_generated_maps(
                project,
                images,
                progress_callback=lambda done, total, label: progress.append(
                    (done, total, label)
                ),
            )

            self.assertTrue(saved.success, saved.message)
            self.assertEqual((0, 2, "Saving Base Color"), progress[0])
            self.assertEqual((2, 2, "Saved Roughness"), progress[-1])
            for output_id in ("BaseColor", "Roughness"):
                image = images.get(f"TransferAtlas_{output_id}")
                self.assertTrue(image[SAVED_IMAGE_KEY])
                self.assertTrue(image[SAVED_PATH_IMAGE_KEY])
                self.assertFalse(image.saved_calls[-1][2])
            self.assertEqual((), unsaved_generated_channels(project, images))

            project.output_directory = str(Path(directory) / "moved")
            self.assertEqual(
                ("Base Color", "Roughness"),
                unsaved_generated_channels(project, images),
            )
            project.output_directory = directory
            images.get("TransferAtlas_BaseColor").is_dirty = True
            self.assertEqual(
                ("Base Color",),
                unsaved_generated_channels(project, images),
            )

    def test_overwrite_requires_permission_and_never_bypasses_source_protection(self):
        with tempfile.TemporaryDirectory() as directory:
            project, obj, images = _fixture(directory)
            self.assertTrue(generate_atlas_textures(project, (obj,), images).success)
            first = save_generated_map(project, images, "BASE_COLOR")
            self.assertTrue(first.success, first.message)

            refused = save_generated_map(project, images, "BASE_COLOR")
            self.assertFalse(refused.success)
            self.assertIn("no file was overwritten", refused.message)
            replaced = save_generated_map(
                project,
                images,
                "BASE_COLOR",
                overwrite=True,
            )
            self.assertTrue(replaced.success, replaced.message)

            source = images.get("Object Base")
            source.filepath = replaced.filepath
            protected = save_generated_map(
                project,
                images,
                "BASE_COLOR",
                overwrite=True,
            )
            self.assertFalse(protected.success)
            self.assertIn("source or unrelated", protected.message)

    def test_validation_reports_policy_existing_files_and_unsaved_images(self):
        with tempfile.TemporaryDirectory() as directory:
            project, obj, images = _fixture(directory)
            self.assertTrue(generate_atlas_textures(project, (obj,), images).success)
            ready = validate_texture_output(
                project,
                images,
                require_generated=True,
            )
            self.assertTrue(ready.valid, ready.message)
            self.assertEqual(("Base Color", "Roughness"), ready.unsaved_channels)

            self.assertTrue(save_generated_maps(project, images).success)
            project.output_overwrite_policy = "NEVER"
            blocked = validate_texture_output(
                project,
                images,
                require_generated=True,
            )
            self.assertFalse(blocked.valid)
            self.assertEqual(2, len(blocked.existing_filepaths))

            project.output_overwrite_policy = "CONFIRM"
            confirmable = validate_texture_output(
                project,
                images,
                require_generated=True,
            )
            self.assertTrue(confirmable.valid, confirmable.message)
            self.assertEqual(2, len(confirmable.existing_filepaths))

            project.output_directory = ""
            invalid = validate_texture_output(project, images)
            self.assertFalse(invalid.valid)
            self.assertIn("Output Directory", invalid.message)

            directory_file = Path(directory) / "not-a-directory"
            directory_file.write_text("occupied", encoding="utf-8")
            project.output_directory = str(directory_file)
            invalid = validate_texture_output(project, images)
            self.assertFalse(invalid.valid)
            self.assertIn("existing file", invalid.message)


if __name__ == "__main__":
    unittest.main()
