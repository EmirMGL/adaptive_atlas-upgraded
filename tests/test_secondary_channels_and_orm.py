"""Secondary-channel transfer and ORM packing regressions for 0.7.2."""

from array import array
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from adaptive_atlas.core.baking import (
    MissingTextureSource,
    TextureTransferPlan,
    format_missing_texture_sources,
    generate_atlas_textures,
    prepare_alpha_regions,
    save_generated_map,
)
from adaptive_atlas.core.images import OUTPUT_IMAGE_KEY
from adaptive_atlas.core.uv_generation import map_uv_coordinates_to_region


class _Pixels(list):
    def foreach_get(self, target):
        target[:] = array("f", self)

    def foreach_set(self, values):
        self[:] = values


class _Image(dict):
    def __init__(self, name, rgba, *, data):
        super().__init__()
        self.name = name
        self.size = (1, 1)
        self.source = "FILE"
        self.filepath = f"//{name}.png"
        self.filepath_raw = ""
        self.file_format = "PNG"
        self.use_fake_user = False
        self.generated_type = "BLANK"
        self.generated_color = (0.0, 0.0, 0.0, 1.0)
        self.colorspace_settings = SimpleNamespace(
            name="Non-Color" if data else "sRGB", is_data=data,
        )
        self.pixels = _Pixels(rgba)

    def update(self):
        pass

    def save(self, *, filepath, quality, save_copy):
        del quality, save_copy
        Path(filepath).write_bytes(b"ORM")


class _Images:
    def __init__(self, *images):
        self.items = {image.name: image for image in images}

    def get(self, name):
        return self.items.get(name)

    def __iter__(self):
        return iter(self.items.values())

    def new(self, name, width, height, *, alpha, float_buffer, is_data, tiled):
        del alpha, float_buffer, tiled
        image = _Image(name, (0.0, 0.0, 0.0, 0.0), data=is_data)
        image.size = (width, height)
        image.source = "GENERATED"
        image.pixels = _Pixels((0.0, 0.0, 0.0, 0.0) * (width * height))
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


def _socket(name, default_value=None):
    return SimpleNamespace(name=name, links=[], default_value=default_value)


def _node(node_type, name, *, inputs=(), outputs=(), **values):
    return SimpleNamespace(
        type=node_type, name=name, inputs=_Sockets(inputs),
        outputs=_Sockets(outputs), mute=False, **values,
    )


def _connect(source, output_name, target, input_name):
    source_socket = source.outputs.get(output_name)
    target_socket = target.inputs.get(input_name)
    link = SimpleNamespace(
        from_node=source, from_socket=source_socket,
        to_node=target, to_socket=target_socket,
        is_valid=True, is_muted=False,
    )
    source_socket.links.append(link)
    target_socket.links.append(link)


def _texture(name, image):
    return _node(
        "TEX_IMAGE", name,
        inputs=(_socket("Vector"),),
        outputs=(_socket("Color"), _socket("Alpha")),
        image=image, projection="FLAT",
    )


def _material(sources):
    principled = _node(
        "BSDF_PRINCIPLED", "Principled BSDF",
        inputs=tuple(
            _socket(name, {"Roughness": 0.5, "Metallic": 0.0}.get(name))
            for name in (
                "Base Color", "Roughness", "Metallic", "Normal",
                "Emission Color", "Alpha",
            )
        ),
        outputs=(_socket("BSDF"),),
    )
    output = _node(
        "OUTPUT_MATERIAL", "Material Output",
        inputs=(_socket("Surface"),), is_active_output=True,
    )
    _connect(principled, "BSDF", output, "Surface")
    nodes = [principled, output]
    socket_names = {
        "BASE_COLOR": "Base Color",
        "ROUGHNESS": "Roughness",
        "METALLIC": "Metallic",
        "EMISSION": "Emission Color",
        "ALPHA": "Alpha",
    }
    for channel, (image, output_name) in sources.items():
        texture = _texture(f"{channel} Image", image)
        nodes.append(texture)
        if channel == "AO":
            ao = _node(
                "AMBIENT_OCCLUSION", "Ambient Occlusion",
                inputs=(_socket("Color"), _socket("Distance"), _socket("Normal")),
                outputs=(_socket("Color"), _socket("AO")),
            )
            nodes.append(ao)
            _connect(texture, output_name, ao, "Color")
        else:
            _connect(texture, output_name, principled, socket_names[channel])
    return SimpleNamespace(
        name="Material", use_nodes=True,
        node_tree=SimpleNamespace(nodes=nodes),
    )


def _uv_layer(name, coordinates):
    return SimpleNamespace(
        name=name,
        uv=[SimpleNamespace(vector=coordinate) for coordinate in coordinates],
    )


def _object(sources):
    source_uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    source = _uv_layer("SourceUV", source_uvs)
    target = _uv_layer(
        "AdaptiveAtlasUV",
        map_uv_coordinates_to_region(
            source_uvs, atlas_size=2, region_x=0, region_y=0, region_size=1,
        ),
    )
    material = _material(sources)
    mesh = SimpleNamespace(
        uv_layers=_Layers([source, target]),
        loops=tuple(SimpleNamespace(vertex_index=index) for index in range(4)),
        polygons=(SimpleNamespace(loop_indices=(0, 1, 2, 3), material_index=0),),
        materials=[material],
    )
    return SimpleNamespace(
        name="Object", type="MESH", data=mesh,
        material_slots=[SimpleNamespace(material=material)],
        adaptive_atlas=SimpleNamespace(
            enabled=True, allocation_id="owner", source_uv_layer="SourceUV",
            allocation_state="ALLOCATED", assigned_x=0, assigned_y=0,
            assigned_width=1, assigned_height=1, assigned_region_id="region:r.0",
        ),
    )


def _project(**overrides):
    values = dict(
        atlas_name="Atlas", atlas_size=2, output_directory="//",
        region_state_version=1, region_state_json='{"version":1,"layout":"master"}',
        output_base_color=False, output_roughness=False,
        output_metallic=False, output_normal=False, output_ao=False,
        output_emission=False, output_alpha=False, packed_orm=False,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _pixel(image, x=0, y=0):
    offset = (y * image.size[0] + x) * 4
    return tuple(image.pixels[offset:offset + 4])


class SecondaryChannelAndORMTests(unittest.TestCase):
    def assertPixel(self, actual, expected):
        for actual_value, expected_value in zip(actual, expected):
            self.assertAlmostEqual(actual_value, expected_value, places=6)

    def test_missing_source_summary_is_bounded(self):
        issues = tuple(
            MissingTextureSource(
                object_name=f"Object {index}",
                reason="No compatible source",
                channel="ROUGHNESS",
                channel_label="Roughness",
            )
            for index in range(20)
        )

        message = format_missing_texture_sources(issues)

        self.assertIn("20 allocated object/channel combinations", message)
        self.assertIn("8 additional combination(s) not shown", message)
        self.assertIn("Object 11", message)
        self.assertNotIn("Object 12", message)

    def test_ao_emission_and_alpha_transfer_complete_images_to_owned_region(self):
        ao = _Image("AO", (0.2, 0.2, 0.2, 1.0), data=True)
        emission = _Image("Emission", (0.4, 0.5, 0.6, 1.0), data=False)
        alpha = _Image("Alpha", (0.8, 0.7, 0.6, 0.25), data=False)
        obj = _object({
            "AO": (ao, "Color"),
            "EMISSION": (emission, "Color"),
            "ALPHA": (alpha, "Alpha"),
        })
        images = _Images(ao, emission, alpha)
        project = _project(
            output_ao=True, output_emission=True, output_alpha=True,
        )
        layout_before = project.region_state_json

        result = generate_atlas_textures(
            project, (obj,), images,
            channels=("AO", "EMISSION", "ALPHA"),
        )

        self.assertTrue(result.success, result.message)
        self.assertEqual(("AO", "EMISSION", "ALPHA"), result.generated_channels)
        self.assertPixel(_pixel(images.get("Atlas_AO")), (0.2, 0.2, 0.2, 1.0))
        self.assertPixel(_pixel(images.get("Atlas_Emission")), (0.4, 0.5, 0.6, 1.0))
        self.assertPixel(_pixel(images.get("Atlas_Alpha")), (0.25, 0.25, 0.25, 1.0))
        self.assertEqual(layout_before, project.region_state_json)

    def test_transparent_mix_orientation_is_converted_to_opacity(self):
        source = _Image("Transparency", (0.2, 0.2, 0.2, 0.2), data=True)
        plan = TextureTransferPlan(
            "Object", "owner", source, source.name, 1, 1, 0, 0, 1,
            channel="ALPHA", channel_label="Alpha", source_output="Alpha",
            value_inverted=True,
        )

        prepared = prepare_alpha_regions((plan,))[0]

        self.assertPixel(tuple(prepared.pixels), (0.8, 0.8, 0.8, 1.0))

    def test_orm_uses_internal_sources_without_standalone_destinations(self):
        ao = _Image("AO", (0.2, 0.2, 0.2, 1.0), data=True)
        roughness = _Image("Roughness", (0.4, 0.4, 0.4, 1.0), data=True)
        metallic = _Image("Metallic", (0.8, 0.8, 0.8, 1.0), data=True)
        obj = _object({
            "AO": (ao, "Color"),
            "ROUGHNESS": (roughness, "Color"),
            "METALLIC": (metallic, "Color"),
        })
        images = _Images(ao, roughness, metallic)

        result = generate_atlas_textures(
            _project(packed_orm=True), (obj,), images,
        )

        self.assertTrue(result.success, result.message)
        self.assertEqual(("ORM",), result.generated_channels)
        self.assertEqual("ORM", images.get("Atlas_ORM")[OUTPUT_IMAGE_KEY])
        self.assertPixel(_pixel(images.get("Atlas_ORM")), (0.2, 0.4, 0.8, 1.0))
        self.assertIsNone(images.get("Atlas_AO"))
        self.assertIsNone(images.get("Atlas_Roughness"))
        self.assertIsNone(images.get("Atlas_Metallic"))

    def test_orm_missing_ao_uses_safe_unoccluded_default(self):
        roughness = _Image("Roughness", (0.4, 0.4, 0.4, 1.0), data=True)
        metallic = _Image("Metallic", (0.8, 0.8, 0.8, 1.0), data=True)
        obj = _object({
            "ROUGHNESS": (roughness, "Color"),
            "METALLIC": (metallic, "Color"),
        })
        images = _Images(roughness, metallic)

        result = generate_atlas_textures(
            _project(packed_orm=True), (obj,), images,
            channels=("AO", "ROUGHNESS", "METALLIC"),
        )

        self.assertTrue(result.success, result.message)
        self.assertIn("safe channel defaults", result.message)
        self.assertPixel(_pixel(images.get("Atlas_ORM")), (1.0, 0.4, 0.8, 1.0))

    def test_orm_missing_roughness_and_metallic_use_principled_values(self):
        ao = _Image("AO", (0.2, 0.2, 0.2, 1.0), data=True)
        obj = _object({"AO": (ao, "Color")})
        images = _Images(ao)

        result = generate_atlas_textures(
            _project(packed_orm=True), (obj,), images,
        )

        self.assertTrue(result.success, result.message)
        self.assertPixel(_pixel(images.get("Atlas_ORM")), (0.2, 0.5, 0.0, 1.0))

    def test_orm_rejects_supplied_but_incompatible_data(self):
        ao = _Image("AO", (0.2, 0.2, 0.2, 1.0), data=False)
        roughness = _Image("Roughness", (0.4, 0.4, 0.4, 1.0), data=True)
        metallic = _Image("Metallic", (0.8, 0.8, 0.8, 1.0), data=True)
        obj = _object({
            "AO": (ao, "Color"),
            "ROUGHNESS": (roughness, "Color"),
            "METALLIC": (metallic, "Color"),
        })
        images = _Images(ao, roughness, metallic)

        result = generate_atlas_textures(
            _project(packed_orm=True), (obj,), images,
        )

        self.assertFalse(result.success)
        self.assertIn("Non-Color", result.message)
        self.assertIsNone(images.get("Atlas_ORM"))

    def test_orm_rejects_non_grayscale_scalar_data_without_partial_output(self):
        ao = _Image("AO", (0.2, 0.2, 0.2, 1.0), data=True)
        roughness = _Image("Roughness", (0.1, 0.4, 0.7, 1.0), data=True)
        metallic = _Image("Metallic", (0.8, 0.8, 0.8, 1.0), data=True)
        obj = _object({
            "AO": (ao, "Color"),
            "ROUGHNESS": (roughness, "Color"),
            "METALLIC": (metallic, "Color"),
        })
        images = _Images(ao, roughness, metallic)

        result = generate_atlas_textures(
            _project(packed_orm=True), (obj,), images,
            channels=("AO", "ROUGHNESS", "METALLIC"),
        )

        self.assertFalse(result.success)
        self.assertIn("compatible grayscale mask", result.message)
        self.assertIsNone(images.get("Atlas_ORM"))

    def test_failed_orm_regeneration_preserves_last_valid_packed_image(self):
        base_color = _Image("Base Color", (0.1, 0.2, 0.3, 1.0), data=False)
        ao = _Image("AO", (0.2, 0.2, 0.2, 1.0), data=True)
        roughness = _Image("Roughness", (0.4, 0.4, 0.4, 1.0), data=True)
        metallic = _Image("Metallic", (0.8, 0.8, 0.8, 1.0), data=True)
        obj = _object({
            "BASE_COLOR": (base_color, "Color"),
            "AO": (ao, "Color"),
            "ROUGHNESS": (roughness, "Color"),
            "METALLIC": (metallic, "Color"),
        })
        images = _Images(base_color, ao, roughness, metallic)
        project = _project(output_base_color=True, packed_orm=True)

        valid = generate_atlas_textures(project, (obj,), images)
        self.assertTrue(valid.success, valid.message)
        orm = images.get("Atlas_ORM")
        base_destination = images.get("Atlas_BaseColor")
        orm_pixels_before = tuple(orm.pixels)
        base_pixels_before = tuple(base_destination.pixels)

        base_color.pixels[:] = (0.9, 0.8, 0.7, 1.0)
        roughness.pixels[:] = (0.1, 0.4, 0.7, 1.0)
        rejected = generate_atlas_textures(project, (obj,), images)

        self.assertFalse(rejected.success)
        self.assertIn("compatible grayscale mask", rejected.message)
        self.assertIn("Roughness", rejected.message)
        self.assertIn("Object", rejected.message)
        self.assertIs(orm, images.get("Atlas_ORM"))
        self.assertEqual(orm_pixels_before, tuple(orm.pixels))
        self.assertEqual(base_pixels_before, tuple(base_destination.pixels))

    def test_packed_orm_saves_as_an_independent_selected_output(self):
        ao = _Image("AO", (0.2, 0.2, 0.2, 1.0), data=True)
        roughness = _Image("Roughness", (0.4, 0.4, 0.4, 1.0), data=True)
        metallic = _Image("Metallic", (0.8, 0.8, 0.8, 1.0), data=True)
        obj = _object({
            "AO": (ao, "Color"),
            "ROUGHNESS": (roughness, "Color"),
            "METALLIC": (metallic, "Color"),
        })
        images = _Images(ao, roughness, metallic)
        with tempfile.TemporaryDirectory() as directory:
            project = _project(packed_orm=True, output_directory=directory)
            generated = generate_atlas_textures(
                project, (obj,), images,
                channels=("AO", "ROUGHNESS", "METALLIC"),
            )
            self.assertTrue(generated.success, generated.message)

            saved = save_generated_map(
                project,
                images,
                "ORM",
                resolve_path=lambda path: path,
                path_exists=lambda path: Path(path).exists(),
            )

            self.assertTrue(saved.success, saved.message)
            self.assertEqual("ORM", saved.output_id)
            self.assertEqual("Atlas_ORM.png", Path(saved.filepath).name)
            self.assertTrue(Path(saved.filepath).is_file())


if __name__ == "__main__":
    unittest.main()
