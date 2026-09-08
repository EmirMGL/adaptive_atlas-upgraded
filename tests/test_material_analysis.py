"""Pure material-source discovery tests for Adaptive Atlas 0.4.1."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.materials import (
    MATERIAL_CHANNELS,
    analyze_object_materials,
    analyze_participating_materials,
)


class _Sockets(list):
    def get(self, name):
        return next((socket for socket in self if socket.name == name), None)


class _Layers(list):
    def __init__(self, names, *, active="UVMap", render="UVMap"):
        super().__init__(SimpleNamespace(name=name) for name in names)
        self.active = next((item for item in self if item.name == active), None)
        self.active_render = next((item for item in self if item.name == render), None)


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
    return link


def _image(name, *, data=False, size=(256, 128)):
    return SimpleNamespace(
        name=name,
        source="FILE",
        filepath=f"//{name}.png",
        size=size,
        colorspace_settings=SimpleNamespace(
            name="Non-Color" if data else "sRGB",
            is_data=data,
        ),
    )


def _image_node(name, image):
    return _node(
        "TEX_IMAGE",
        name,
        inputs=(_socket("Vector"),),
        outputs=(_socket("Color"), _socket("Alpha")),
        image=image,
        projection="FLAT",
    )


def _principled_graph():
    principled = _node(
        "BSDF_PRINCIPLED",
        "Principled BSDF",
        inputs=tuple(_socket(name) for name in (
            "Base Color", "Roughness", "Metallic", "Normal",
            "Emission Color", "Alpha",
        )),
        outputs=(_socket("BSDF"),),
    )
    output = _node(
        "OUTPUT_MATERIAL",
        "Material Output",
        inputs=(_socket("Surface"),),
        is_active_output=True,
    )
    _connect(principled, "BSDF", output, "Surface")
    nodes = [principled, output]
    return principled, output, nodes


def _complete_material(name="Supported"):
    principled, _output, nodes = _principled_graph()
    images = {
        "BASE_COLOR": _image("Base"),
        "ROUGHNESS": _image("Rough", data=True),
        "METALLIC": _image("Metal", data=True),
        "NORMAL": _image("Normal", data=True),
        "EMISSION": _image("Emission"),
        "ALPHA": _image("Alpha"),
    }
    socket_names = {
        "BASE_COLOR": "Base Color",
        "ROUGHNESS": "Roughness",
        "METALLIC": "Metallic",
        "EMISSION": "Emission Color",
        "ALPHA": "Alpha",
    }
    for channel, socket_name in socket_names.items():
        image_node = _image_node(channel, images[channel])
        nodes.append(image_node)
        output_name = "Alpha" if channel == "ALPHA" else "Color"
        _connect(image_node, output_name, principled, socket_name)
    image_node = _image_node("NORMAL", images["NORMAL"])
    normal_map = _node(
        "NORMAL_MAP",
        "Normal Map",
        inputs=(_socket("Strength"), _socket("Color")),
        outputs=(_socket("Normal"),),
        space="TANGENT",
        convention="OPENGL",
        uv_map="UVMap",
    )
    nodes.extend((image_node, normal_map))
    _connect(image_node, "Color", normal_map, "Color")
    _connect(normal_map, "Normal", principled, "Normal")
    return SimpleNamespace(
        name=name,
        use_nodes=True,
        node_tree=SimpleNamespace(nodes=nodes),
    )


def _object(material, *, name="Object", source_uv="UVMap", enabled=True, layers=("UVMap",)):
    mesh = SimpleNamespace(
        uv_layers=_Layers(layers),
        polygons=(SimpleNamespace(material_index=0),),
        materials=[material] if material is not None else [],
    )
    return SimpleNamespace(
        name=name,
        type="MESH",
        data=mesh,
        material_slots=[SimpleNamespace(material=material)] if material is not None else [],
        adaptive_atlas=SimpleNamespace(enabled=enabled, source_uv_layer=source_uv),
    )


class MaterialAnalysisTests(unittest.TestCase):
    def test_all_intended_channels_are_discovered_independently(self):
        material = _complete_material()
        obj = _object(material)
        before_nodes = tuple(material.node_tree.nodes)

        report = analyze_object_materials(obj)

        self.assertEqual(MATERIAL_CHANNELS, report.supported_channels)
        self.assertEqual(6, len(report.channels))
        self.assertEqual(before_nodes, tuple(material.node_tree.nodes))
        for record in report.channels:
            with self.subTest(channel=record.channel):
                self.assertTrue(record.supported)
                self.assertEqual("SUPPORTED", record.status)
                self.assertIsNotNone(record.image)
                self.assertEqual("UVMap", record.source_uv_layer)
                self.assertEqual("ACTIVE_RENDER_UV", record.uv_source)
                self.assertEqual((256, 128), record.image_size)
                self.assertTrue(record.connection_path)
        normal = report.records_for_channel("NORMAL")[0]
        self.assertEqual("TANGENT", normal.normal_space)
        self.assertEqual("OPENGL", normal.normal_convention)
        self.assertEqual("TANGENT_NORMAL_DATA", normal.data_interpretation)

    def test_direct_uv_map_node_is_recorded_and_must_match_source_uv(self):
        material = _complete_material()
        obj = _object(material, layers=("UVMap", "DetailUV"))
        base = next(node for node in material.node_tree.nodes if node.name == "BASE_COLOR")
        uv_map = _node(
            "UVMAP",
            "UV Map",
            outputs=(_socket("UV"),),
            uv_map="DetailUV",
            from_instancer=False,
        )
        material.node_tree.nodes.append(uv_map)
        _connect(uv_map, "UV", base, "Vector")

        mismatch = analyze_object_materials(obj).records_for_channel("BASE_COLOR")[0]
        self.assertFalse(mismatch.supported)
        self.assertEqual("DetailUV", mismatch.source_uv_layer)
        self.assertEqual("UV_MAP_NODE", mismatch.uv_source)
        self.assertIn("SOURCE_UV_MISMATCH", {issue.code for issue in mismatch.issues})

        obj.adaptive_atlas.source_uv_layer = "DetailUV"
        supported = analyze_object_materials(obj).records_for_channel("BASE_COLOR")[0]
        self.assertTrue(supported.supported)

    def test_constants_procedural_paths_and_missing_images_are_explicit(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")

        principled.inputs.get("Roughness").links.clear()
        metallic_socket = principled.inputs.get("Metallic")
        metallic_socket.links.clear()
        noise = _node("TEX_NOISE", "Noise", outputs=(_socket("Fac"),))
        material.node_tree.nodes.append(noise)
        _connect(noise, "Fac", principled, "Metallic")
        alpha_node = next(node for node in material.node_tree.nodes if node.name == "ALPHA")
        alpha_node.image = None

        report = analyze_object_materials(obj)
        self.assertEqual(
            "CONSTANT_INPUT_UNSUPPORTED",
            report.records_for_channel("ROUGHNESS")[0].status,
        )
        self.assertEqual(
            "PROCEDURAL_PATH_UNSUPPORTED",
            report.records_for_channel("METALLIC")[0].status,
        )
        self.assertEqual("MISSING_IMAGE", report.records_for_channel("ALPHA")[0].status)

    def test_color_data_and_normal_space_mismatches_are_rejected(self):
        material = _complete_material()
        obj = _object(material)
        rough = next(node for node in material.node_tree.nodes if node.name == "ROUGHNESS")
        rough.image.colorspace_settings.is_data = False
        rough.image.colorspace_settings.name = "sRGB"
        normal_map = next(node for node in material.node_tree.nodes if node.type == "NORMAL_MAP")
        normal_map.space = "OBJECT"

        report = analyze_object_materials(obj)
        roughness = report.records_for_channel("ROUGHNESS")[0]
        normal = report.records_for_channel("NORMAL")[0]
        self.assertIn("COLOR_SPACE_MISMATCH", {issue.code for issue in roughness.issues})
        self.assertIn("NORMAL_SPACE_UNSUPPORTED", {issue.code for issue in normal.issues})
        self.assertFalse(roughness.supported)
        self.assertFalse(normal.supported)

    def test_only_participating_meshes_are_analyzed(self):
        included = _object(_complete_material(), name="Included")
        disabled = _object(_complete_material(), name="Disabled", enabled=False)
        light = SimpleNamespace(name="Light", type="LIGHT")
        scene = SimpleNamespace(objects=(included, disabled, light))
        reports = analyze_participating_materials(scene)
        self.assertEqual(("Included",), tuple(report.object_name for report in reports))

    def test_missing_material_produces_one_record_per_channel(self):
        obj = _object(None)
        report = analyze_object_materials(obj)
        self.assertEqual(6, len(report.channels))
        self.assertTrue(all(record.status == "MATERIAL_MISSING" for record in report.channels))


if __name__ == "__main__":
    unittest.main()
