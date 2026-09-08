"""Pure Base Color texture-transfer regressions through Checkpoint C."""

from array import array
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from adaptive_atlas.core.baking import (
    BaseColorTransferError,
    BaseColorTransferPlan,
    PreparedBaseColorRegion,
    apply_base_color_atlas,
    build_base_color_transfer_plans,
    generate_base_color_atlas,
    inspect_base_color_transfer,
    resample_rgba_bilinear,
    save_base_color_atlas,
)
from adaptive_atlas.core.images import LAYOUT_IMAGE_KEY, OUTPUT_IMAGE_KEY
from adaptive_atlas.core.uv_generation import map_uv_coordinates_to_region


class _Pixels(list):
    def __init__(self, values, *, fail_sets=0):
        super().__init__(values)
        self.fail_sets = fail_sets

    def foreach_get(self, target):
        target[:] = array("f", self)

    def foreach_set(self, values):
        if self.fail_sets:
            self.fail_sets -= 1
            raise RuntimeError("injected destination write failure")
        self[:] = values


class _Image(dict):
    def __init__(self, name, width, height, values=None, *, source="FILE", is_data=False):
        super().__init__()
        self.name = name
        self.size = (width, height)
        self.use_fake_user = False
        self.source = source
        self.filepath = f"//{name}.png"
        self.filepath_raw = ""
        self.file_format = "TARGA"
        self.generated_type = "BLANK"
        self.generated_color = (0.0, 0.0, 0.0, 1.0)
        self.colorspace_settings = SimpleNamespace(name="Non-Color" if is_data else "sRGB", is_data=is_data)
        if values is None:
            values = (0.0, 0.0, 0.0, 0.0) * (width * height)
        self.pixels = _Pixels(values)
        self.update_count = 0
        self.saved_calls = []

    def update(self):
        self.update_count += 1

    def save(self, *, filepath, quality, save_copy):
        self.saved_calls.append((filepath, quality, save_copy))
        Path(filepath).write_bytes(b"\x89PNG\r\n\x1a\ncheckpoint-c")


class _Images:
    def __init__(self, *images):
        self.items = {image.name: image for image in images}

    def get(self, name):
        return self.items.get(name)

    def __iter__(self):
        return iter(self.items.values())

    def new(self, name, width, height, *, alpha, float_buffer, is_data, tiled):
        del alpha, float_buffer, tiled
        image = _Image(name, width, height, source="GENERATED", is_data=is_data)
        self.items[name] = image
        return image

    def remove(self, image):
        self.items.pop(image.name, None)


class _Sockets(list):
    def get(self, name):
        return next((socket for socket in self if socket.name == name), None)


class _Layers(list):
    def __init__(self, layers):
        super().__init__(layers)
        self.active = layers[0]
        self.active_render = layers[0]

    def get(self, name):
        return next((layer for layer in self if layer.name == name), None)


def _socket(name):
    return SimpleNamespace(name=name, links=[])


def _node(node_type, name, *, inputs=(), outputs=(), **values):
    return SimpleNamespace(
        type=node_type,
        name=name,
        inputs=_Sockets(inputs),
        outputs=_Sockets(outputs),
        mute=False,
        **values,
    )


def _connect(from_node, output_name, to_node, input_name):
    output = from_node.outputs.get(output_name)
    target = to_node.inputs.get(input_name)
    link = SimpleNamespace(
        from_node=from_node,
        from_socket=output,
        to_node=to_node,
        to_socket=target,
        is_valid=True,
        is_muted=False,
    )
    output.links.append(link)
    target.links.append(link)


def _material(image):
    principled = _node(
        "BSDF_PRINCIPLED",
        "Principled BSDF",
        inputs=tuple(_socket(name) for name in (
            "Base Color", "Roughness", "Metallic", "Normal", "Emission Color", "Alpha",
        )),
        outputs=(_socket("BSDF"),),
    )
    output = _node(
        "OUTPUT_MATERIAL",
        "Material Output",
        inputs=(_socket("Surface"),),
        is_active_output=True,
    )
    texture = _node(
        "TEX_IMAGE",
        "Base Color Image",
        inputs=(_socket("Vector"),),
        outputs=(_socket("Color"), _socket("Alpha")),
        image=image,
        projection="FLAT",
    )
    _connect(texture, "Color", principled, "Base Color")
    _connect(principled, "BSDF", output, "Surface")
    return SimpleNamespace(
        name=f"Material_{image.name}",
        use_nodes=True,
        node_tree=SimpleNamespace(nodes=[principled, output, texture]),
    )


def _remove_base_color_source(obj):
    material = obj.material_slots[0].material
    principled = next(
        node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
    )
    principled.inputs.get("Base Color").links.clear()


def _uv_layer(name, coordinates, *, active_render=False):
    return SimpleNamespace(
        name=name,
        uv=[SimpleNamespace(vector=coordinate) for coordinate in coordinates],
        active_render=active_render,
    )


SOURCE_UVS = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))


def _object(
    name,
    image,
    *,
    x,
    y,
    size,
    atlas_size=4,
    stale_uv=False,
    source_uvs=SOURCE_UVS,
):
    source = _uv_layer("SourceUV", source_uvs, active_render=True)
    mapped = map_uv_coordinates_to_region(
        source_uvs,
        atlas_size=atlas_size,
        region_x=x,
        region_y=y,
        region_size=size,
    )
    if stale_uv:
        mapped = tuple((u + 0.01, v) for u, v in mapped)
    target = _uv_layer("AdaptiveAtlasUV", mapped)
    material = _material(image)
    mesh = SimpleNamespace(
        uv_layers=_Layers([source, target]),
        loops=tuple(SimpleNamespace(vertex_index=index) for index in range(4)),
        polygons=(SimpleNamespace(loop_indices=(0, 1, 2, 3), material_index=0),),
        materials=[material],
    )
    allocation = SimpleNamespace(
        enabled=True,
        allocation_id=f"owner-{name}",
        source_uv_layer="SourceUV",
        allocation_state="ALLOCATED",
        assigned_x=x,
        assigned_y=y,
        assigned_width=size,
        assigned_height=size,
        assigned_region_id=f"region-{name}",
    )
    return SimpleNamespace(
        name=name,
        type="MESH",
        data=mesh,
        material_slots=[SimpleNamespace(material=material)],
        adaptive_atlas=allocation,
    )


def _project(**overrides):
    values = dict(
        atlas_name="TransferAtlas",
        atlas_size=4,
        output_directory="//",
        region_state_version=1,
        region_state_json='{"version":1,"layout":"unchanged"}',
        output_base_color=True,
        output_roughness=True,
        output_metallic=False,
        output_normal=True,
        output_ao=False,
        output_emission=False,
        output_alpha=False,
        packed_orm=False,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _solid(width, height, rgba):
    return tuple(rgba) * (width * height)


def _pixel(image, x, y):
    start = (y * image.size[0] + x) * 4
    return tuple(image.pixels[start:start + 4])


class BaseColorTransferTests(unittest.TestCase):
    def assertPixelAlmostEqual(self, actual, expected):
        for actual_value, expected_value in zip(actual, expected):
            self.assertAlmostEqual(actual_value, expected_value, places=6)

    def test_resampling_supports_larger_equal_and_smaller_complete_images(self):
        corners = (
            1.0, 0.0, 0.0, 0.1,
            0.0, 1.0, 0.0, 0.2,
            0.0, 0.0, 1.0, 0.3,
            1.0, 1.0, 1.0, 0.4,
        )
        downsampled = resample_rgba_bilinear(corners, 2, 2, 1, 1, force_opaque=True)
        self.assertPixelAlmostEqual(downsampled, (0.5, 0.5, 0.5, 1.0))

        equal = resample_rgba_bilinear(corners, 2, 2, 2, 2, force_opaque=True)
        self.assertEqual(tuple(corners[0:3]), tuple(equal[0:3]))
        self.assertEqual((1.0, 1.0, 1.0, 1.0), tuple(equal[-4:]))

        upsampled = resample_rgba_bilinear((0.25, 0.5, 0.75, 0.2), 1, 1, 3, 3, force_opaque=True)
        self.assertEqual(36, len(upsampled))
        for index in range(0, len(upsampled), 4):
            self.assertPixelAlmostEqual(upsampled[index:index + 4], (0.25, 0.5, 0.75, 1.0))

    def test_generation_maps_complete_sources_to_exact_regions_only(self):
        small = _Image("Small", 1, 1, _solid(1, 1, (1.0, 0.0, 0.0, 0.2)))
        equal = _Image("Equal", 2, 2, _solid(2, 2, (0.0, 1.0, 0.0, 0.3)))
        large = _Image("Large", 4, 4, _solid(4, 4, (0.0, 0.0, 1.0, 0.4)))
        images = _Images(small, equal, large)
        objects = (
            _object("SmallSource", small, x=0, y=0, size=2),
            _object("EqualSource", equal, x=2, y=0, size=2),
            _object("LargeSource", large, x=0, y=2, size=2),
        )
        project = _project()
        layout_before = project.region_state_json

        result = generate_base_color_atlas(project, objects, images)

        self.assertTrue(result.success, result.message)
        self.assertEqual(3, result.transferred_count)
        self.assertEqual(("TransferAtlas_BaseColor",), result.created_names)
        self.assertNotIn("TransferAtlas_Roughness", images.items)
        self.assertNotIn("TransferAtlas_Normal", images.items)
        destination = images.get("TransferAtlas_BaseColor")
        self.assertEqual("BASE_COLOR", destination[OUTPUT_IMAGE_KEY])
        self.assertTrue(destination.use_fake_user)
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (1.0, 0.0, 0.0, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (0.0, 1.0, 0.0, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 1, 3), (0.0, 0.0, 1.0, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 3), (0.0, 0.0, 0.0, 1.0))
        self.assertEqual(layout_before, project.region_state_json)

    def test_stale_adaptive_atlas_uv_rejects_before_destination_creation(self):
        image = _Image("Source", 2, 2, _solid(2, 2, (1.0, 0.0, 0.0, 1.0)))
        obj = _object("Stale", image, x=0, y=0, size=2, stale_uv=True)
        images = _Images(image)

        result = generate_base_color_atlas(_project(), (obj,), images)

        self.assertFalse(result.success)
        self.assertIn("does not match", result.message)
        self.assertIsNone(images.get("TransferAtlas_BaseColor"))

    def test_off_center_uv_bounds_do_not_crop_or_reframe_source_image(self):
        pixels = (
            1.0, 0.0, 0.0, 1.0,
            0.0, 1.0, 0.0, 1.0,
            0.0, 0.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0,
        )
        image = _Image("FullImage", 2, 2, pixels)
        obj = _object(
            "OffCenterUV",
            image,
            x=0,
            y=0,
            size=2,
            source_uvs=((0.1, 0.2), (0.3, 0.2), (0.3, 0.4), (0.1, 0.4)),
        )
        images = _Images(image)

        result = generate_base_color_atlas(_project(), (obj,), images)

        self.assertTrue(result.success, result.message)
        destination = images.get("TransferAtlas_BaseColor")
        self.assertEqual(tuple(pixels[0:4]), _pixel(destination, 0, 0))
        self.assertEqual(tuple(pixels[4:8]), _pixel(destination, 1, 0))
        self.assertEqual(tuple(pixels[8:12]), _pixel(destination, 0, 1))
        self.assertEqual(tuple(pixels[12:16]), _pixel(destination, 1, 1))

    def test_unsupported_source_type_is_reported_without_mutation(self):
        image = _Image("Movie", 2, 2, _solid(2, 2, (1.0, 0.0, 0.0, 1.0)), source="MOVIE")
        obj = _object("MovieObject", image, x=0, y=0, size=2)
        with self.assertRaisesRegex(BaseColorTransferError, "source type 'MOVIE'"):
            build_base_color_transfer_plans(_project(), (obj,))

    def test_destination_write_failure_restores_existing_pixels(self):
        plan = BaseColorTransferPlan(
            "Object", "owner", object(), "Source", 1, 1, 0, 0, 1,
        )
        prepared = PreparedBaseColorRegion(plan, array("f", (1.0, 0.0, 0.0, 1.0)))
        destination = _Image("Destination", 2, 2, _solid(2, 2, (0.2, 0.3, 0.4, 1.0)))
        before = tuple(destination.pixels)
        destination.pixels.fail_sets = 1

        with self.assertRaisesRegex(BaseColorTransferError, "failed safely"):
            apply_base_color_atlas(
                destination,
                atlas_size=2,
                default_fill=(0.0, 0.0, 0.0, 1.0),
                prepared_regions=(prepared,),
            )

        for actual, expected in zip(destination.pixels, before):
            self.assertAlmostEqual(actual, expected, places=6)

    def test_disabled_base_color_creates_and_changes_nothing(self):
        image = _Image("Source", 1, 1, (1.0, 0.0, 0.0, 1.0))
        images = _Images(image)
        result = generate_base_color_atlas(
            _project(output_base_color=False),
            (_object("Object", image, x=0, y=0, size=2),),
            images,
        )
        self.assertFalse(result.success)
        self.assertIn("Enable the Base Color", result.message)
        self.assertEqual(("Source",), tuple(images.items))

    def test_partial_sources_require_confirmation_then_generate_valid_regions(self):
        valid_image = _Image("Valid", 1, 1, (0.8, 0.2, 0.1, 0.4))
        missing_image = _Image("Missing", 1, 1, (0.1, 0.8, 0.2, 0.4))
        valid = _object("ValidObject", valid_image, x=0, y=0, size=2)
        missing = _object("MissingObject", missing_image, x=2, y=0, size=2)
        _remove_base_color_source(missing)
        missing.data.uv_layers.pop()
        images = _Images(valid_image, missing_image)

        preflight = inspect_base_color_transfer(_project(), (valid, missing))
        self.assertEqual(("ValidObject",), tuple(plan.object_name for plan in preflight.plans))
        self.assertEqual(("MissingObject",), tuple(issue.object_name for issue in preflight.missing_sources))
        self.assertIn("Base Color", preflight.missing_sources[0].display_message)

        cancelled = generate_base_color_atlas(_project(), (valid, missing), images)
        self.assertFalse(cancelled.success)
        self.assertTrue(cancelled.confirmation_required)
        self.assertIn("MissingObject", cancelled.message)
        self.assertIsNone(images.get("TransferAtlas_BaseColor"))

        continued = generate_base_color_atlas(
            _project(),
            (valid, missing),
            images,
            allow_missing_sources=True,
        )
        self.assertTrue(continued.success, continued.message)
        self.assertEqual(("ValidObject",), continued.object_names)
        self.assertEqual(("MissingObject",), tuple(issue.object_name for issue in continued.missing_sources))
        destination = images.get("TransferAtlas_BaseColor")
        self.assertPixelAlmostEqual(_pixel(destination, 0, 0), (0.8, 0.2, 0.1, 1.0))
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (0.0, 0.0, 0.0, 1.0))

    def test_missing_source_regeneration_clears_old_region_instead_of_inventing_data(self):
        first_image = _Image("First", 1, 1, (1.0, 0.0, 0.0, 1.0))
        second_image = _Image("Second", 1, 1, (0.0, 1.0, 0.0, 1.0))
        first = _object("FirstObject", first_image, x=0, y=0, size=2)
        second = _object("SecondObject", second_image, x=2, y=0, size=2)
        images = _Images(first_image, second_image)
        initial = generate_base_color_atlas(_project(), (first, second), images)
        self.assertTrue(initial.success, initial.message)
        destination = images.get("TransferAtlas_BaseColor")
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (0.0, 1.0, 0.0, 1.0))

        _remove_base_color_source(second)
        regenerated = generate_base_color_atlas(
            _project(),
            (first, second),
            images,
            allow_missing_sources=True,
        )
        self.assertTrue(regenerated.success, regenerated.message)
        self.assertPixelAlmostEqual(_pixel(destination, 3, 0), (0.0, 0.0, 0.0, 1.0))

    def test_base_color_save_writes_png_and_refuses_overwrite_or_stale_layout(self):
        source = _Image("Source", 1, 1, (0.2, 0.4, 0.6, 1.0))
        images = _Images(source)
        project = _project()
        generated = generate_base_color_atlas(
            project,
            (_object("Object", source, x=0, y=0, size=2),),
            images,
        )
        self.assertTrue(generated.success, generated.message)
        destination = images.get("TransferAtlas_BaseColor")
        self.assertEqual("PNG", destination.file_format)

        with tempfile.TemporaryDirectory() as directory:
            project.output_directory = directory
            # Regeneration refreshes managed output-path and layout metadata.
            regenerated = generate_base_color_atlas(
                project,
                (_object("Object2", source, x=0, y=0, size=2),),
                images,
            )
            self.assertTrue(regenerated.success, regenerated.message)
            saved = save_base_color_atlas(project, images)
            self.assertTrue(saved.success, saved.message)
            self.assertTrue(Path(saved.filepath).is_file())
            self.assertEqual(b"\x89PNG\r\n\x1a\n", Path(saved.filepath).read_bytes()[:8])

            refused = save_base_color_atlas(project, images)
            self.assertFalse(refused.success)
            self.assertIn("no file was overwritten", refused.message)

            destination[LAYOUT_IMAGE_KEY] = "stale-layout"
            stale = save_base_color_atlas(project, images)
            self.assertFalse(stale.success)
            self.assertIn("stale", stale.message)

    def test_base_color_save_refuses_source_file_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            project = _project(output_directory=directory)
            source = _Image("Source", 1, 1, (0.2, 0.4, 0.6, 1.0))
            source.filepath = str(Path(directory) / "TransferAtlas_BaseColor.png")
            images = _Images(source)
            generated = generate_base_color_atlas(
                project,
                (_object("Object", source, x=0, y=0, size=2),),
                images,
            )
            self.assertTrue(generated.success, generated.message)
            refused = save_base_color_atlas(project, images)
            self.assertFalse(refused.success)
            self.assertIn("Refusing to overwrite", refused.message)


if __name__ == "__main__":
    unittest.main()
