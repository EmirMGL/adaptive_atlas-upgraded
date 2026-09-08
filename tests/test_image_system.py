"""Pure destination-image planning regressions for Adaptive Atlas 0.4.2."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.images import (
    CHANNEL_DEFINITIONS,
    LAYOUT_IMAGE_KEY,
    MANAGED_IMAGE_KEY,
    OUTPUT_IMAGE_KEY,
    build_atlas_image_plan,
    create_destination_images,
)


def _project(**overrides):
    values = dict(
        atlas_name="MyAtlas",
        atlas_size=2048,
        output_directory="//textures",
        region_state_version=1,
        region_state_json='{"version":1,"root":"authoritative"}',
        output_base_color=True,
        output_roughness=True,
        output_metallic=False,
        output_normal=False,
        output_ao=False,
        output_emission=False,
        output_alpha=False,
        packed_orm=False,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class _FakeImage(dict):
    def __init__(self, name, width, height, is_data):
        super().__init__()
        self.name = name
        self.size = (width, height)
        self.use_fake_user = False
        self.generated_type = "UV_GRID"
        self.generated_color = (0.0, 0.0, 0.0, 0.0)
        self.filepath_raw = ""
        self.colorspace_settings = SimpleNamespace(is_data=is_data)


class _FakeImages:
    def __init__(self):
        self.items = {}
        self.fail_on = ""

    def get(self, name):
        return self.items.get(name)

    def new(
        self,
        name,
        width,
        height,
        *,
        alpha,
        float_buffer,
        is_data,
        tiled,
    ):
        del alpha, float_buffer, tiled
        if name == self.fail_on:
            raise RuntimeError("injected image creation failure")
        image = _FakeImage(name, width, height, is_data)
        self.items[name] = image
        return image

    def remove(self, image):
        self.items.pop(image.name, None)


class AtlasImageSystemTests(unittest.TestCase):
    def test_only_selected_standalone_destinations_are_planned(self):
        plan = build_atlas_image_plan(_project())
        self.assertEqual(
            ("BASE_COLOR", "ROUGHNESS"),
            tuple(item.output_id for item in plan.destinations),
        )
        self.assertTrue(all(item.width == item.height == 2048 for item in plan.destinations))
        self.assertTrue(plan.layout_identity.startswith("region-v1:sha256:"))
        self.assertEqual(81, len(plan.layout_identity))
        metadata = {item.channel: item for item in plan.channels}
        self.assertTrue(metadata["BASE_COLOR"].enabled)
        self.assertFalse(metadata["BASE_COLOR"].is_data)
        self.assertEqual("MyAtlas_BaseColor.png", metadata["BASE_COLOR"].filename)
        self.assertEqual(
            "//textures/MyAtlas_BaseColor.png",
            metadata["BASE_COLOR"].save_path,
        )
        self.assertTrue(metadata["ROUGHNESS"].is_data)
        self.assertFalse(metadata["METALLIC"].generated)

    def test_orm_resolves_hidden_internal_dependencies_without_standalone_images(self):
        plan = build_atlas_image_plan(
            _project(
                output_base_color=False,
                output_roughness=False,
                packed_orm=True,
            )
        )
        self.assertEqual(("ORM",), tuple(item.output_id for item in plan.destinations))
        orm = plan.destinations[0]
        self.assertEqual(("AO", "ROUGHNESS", "METALLIC"), orm.source_channels)
        self.assertTrue(orm.packed)
        self.assertFalse(orm.standalone_export)
        metadata = {item.channel: item for item in plan.channels}
        for channel in orm.source_channels:
            self.assertTrue(metadata[channel].generated)
            self.assertFalse(metadata[channel].standalone_export)
            self.assertEqual(("ORM",), metadata[channel].packed_maps)

    def test_channel_defaults_and_interpretations_are_explicit(self):
        definitions = {item.channel: item for item in CHANNEL_DEFINITIONS}
        self.assertEqual((0.5, 0.5, 1.0, 1.0), definitions["NORMAL"].default_fill)
        self.assertEqual((0.0, 0.0, 0.0, 1.0), definitions["METALLIC"].default_fill)
        self.assertEqual((1.0, 1.0, 1.0, 1.0), definitions["AO"].default_fill)
        self.assertFalse(definitions["BASE_COLOR"].is_data)
        self.assertFalse(definitions["EMISSION"].is_data)
        self.assertTrue(definitions["ALPHA"].is_data)

    def test_creation_sets_master_size_metadata_and_reuses_without_duplicates(self):
        project = _project()
        images = _FakeImages()
        first = create_destination_images(project, images)
        self.assertTrue(first.success, first.message)
        self.assertEqual(("MyAtlas_BaseColor", "MyAtlas_Roughness"), first.created_names)
        self.assertTrue(all(image.use_fake_user for image in images.items.values()))
        self.assertEqual(2, len(images.items))
        for output_id, image in zip(("BASE_COLOR", "ROUGHNESS"), images.items.values()):
            self.assertEqual((2048, 2048), image.size)
            self.assertTrue(image[MANAGED_IMAGE_KEY])
            self.assertEqual(output_id, image[OUTPUT_IMAGE_KEY])
            self.assertEqual(first.plan.layout_identity, image[LAYOUT_IMAGE_KEY])
            self.assertEqual("BLANK", image.generated_type)

        second = create_destination_images(project, images)
        self.assertTrue(second.success, second.message)
        self.assertEqual((), second.created_names)
        self.assertEqual(("MyAtlas_BaseColor", "MyAtlas_Roughness"), second.reused_names)
        self.assertEqual(2, len(images.items))

    def test_foreign_collision_and_runtime_failure_do_not_overwrite_or_partially_create(self):
        project = _project()
        images = _FakeImages()
        foreign = _FakeImage("MyAtlas_BaseColor", 2048, 2048, False)
        images.items[foreign.name] = foreign
        collision = create_destination_images(project, images)
        self.assertFalse(collision.success)
        self.assertIs(foreign, images.items[foreign.name])
        self.assertNotIn(MANAGED_IMAGE_KEY, foreign)
        self.assertEqual(1, len(images.items))

        images = _FakeImages()
        images.fail_on = "MyAtlas_Roughness"
        failed = create_destination_images(project, images)
        self.assertFalse(failed.success)
        self.assertEqual({}, images.items)

    def test_empty_selection_creates_nothing(self):
        disabled = {
            definition.property_name: False for definition in CHANNEL_DEFINITIONS
        }
        images = _FakeImages()
        result = create_destination_images(_project(**disabled), images)
        self.assertFalse(result.success)
        self.assertEqual({}, images.items)


if __name__ == "__main__":
    unittest.main()
