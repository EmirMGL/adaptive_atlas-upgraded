"""Pure material-source discovery tests for Adaptive Atlas 0.4.1."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.materials import (
    MATERIAL_CHANNELS,
    NORMAL_SOURCE_PRIORITY,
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


def _socket(name, default_value=None):
    return SimpleNamespace(name=name, links=[], default_value=default_value)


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


def _connect_socket(from_node, output_name, to_node, target):
    output = from_node.outputs.get(output_name)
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


def _normal_map_node(name="Normal Map"):
    return _node(
        "NORMAL_MAP",
        name,
        inputs=(_socket("Strength"), _socket("Color")),
        outputs=(_socket("Normal"),),
        space="TANGENT",
        convention="OPENGL",
        uv_map="UVMap",
    )


def _bump_node(name="Bump"):
    return _node(
        "BUMP",
        name,
        inputs=tuple(_socket(socket_name) for socket_name in (
            "Strength", "Distance", "Height", "Normal",
        )),
        outputs=(_socket("Normal"),),
        invert=False,
    )


def _disconnect_input(node, input_name):
    target = node.inputs.get(input_name)
    for link in tuple(target.links):
        link.from_socket.links.remove(link)
    target.links.clear()


def _principled_graph():
    principled = _node(
        "BSDF_PRINCIPLED",
        "Principled BSDF",
        inputs=tuple(
            _socket(name, {"Roughness": 0.42, "Metallic": 0.15}.get(name))
            for name in (
                "Base Color", "Roughness", "Metallic", "Normal",
                "Emission Color", "Alpha",
            )
        ),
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
        "AO": _image("AO", data=True),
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
    normal_map = _normal_map_node()
    nodes.extend((image_node, normal_map))
    _connect(image_node, "Color", normal_map, "Color")
    _connect(normal_map, "Normal", principled, "Normal")
    ao_image = _image_node("AO", images["AO"])
    ao_node = _node(
        "AMBIENT_OCCLUSION",
        "Ambient Occlusion",
        inputs=(_socket("Color"), _socket("Distance"), _socket("Normal")),
        outputs=(_socket("Color"), _socket("AO")),
    )
    nodes.extend((ao_image, ao_node))
    _connect(ao_image, "Color", ao_node, "Color")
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
    def test_floating_image_to_normal_map_is_supported(self):
        material = _complete_material()
        principled = next(
            node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
        )
        _disconnect_input(principled, "Normal")

        record = analyze_object_materials(_object(material)).records_for_channel("NORMAL")[0]

        self.assertTrue(record.supported)
        self.assertEqual("FLOATING_NORMAL_MAP", record.normal_path)
        self.assertEqual(("NORMAL.Color -> Normal Map.Color",), record.connection_path[-1:])

    def test_floating_image_to_bump_normal_is_supported(self):
        principled, _output, nodes = _principled_graph()
        image_node = _image_node("Floating Normal", _image("FloatingNormal", data=True))
        bump = _bump_node("Floating Bump")
        nodes.extend((image_node, bump))
        _connect(image_node, "Color", bump, "Normal")
        material = SimpleNamespace(
            name="Floating Bump Material",
            use_nodes=True,
            node_tree=SimpleNamespace(nodes=nodes),
        )

        record = analyze_object_materials(_object(material)).records_for_channel("NORMAL")[0]

        self.assertTrue(record.supported)
        self.assertEqual("FLOATING_IMAGE_VIA_BUMP", record.normal_path)
        self.assertIn("Floating Normal.Color -> Floating Bump.Normal", record.connection_path)

    def test_floating_normal_map_priority_is_deterministic_and_ambiguous_peers_fail(self):
        principled, _output, nodes = _principled_graph()
        bump_image = _image_node("Bump Image", _image("BumpImage", data=True))
        bump = _bump_node("Floating Bump")
        normal_image = _image_node("Preferred Image", _image("Preferred", data=True))
        normal_map = _normal_map_node("Preferred Normal Map")
        nodes.extend((bump_image, bump, normal_image, normal_map))
        _connect(bump_image, "Color", bump, "Normal")
        _connect(normal_image, "Color", normal_map, "Color")
        material = SimpleNamespace(
            name="Floating Priority",
            use_nodes=True,
            node_tree=SimpleNamespace(nodes=nodes),
        )
        obj = _object(material)

        preferred = analyze_object_materials(obj).records_for_channel("NORMAL")[0]
        self.assertTrue(preferred.supported)
        self.assertEqual("Preferred", preferred.image_name)
        self.assertEqual("FLOATING_NORMAL_MAP", preferred.normal_path)

        second_image = _image_node("Second Image", _image("Second", data=True))
        second_map = _normal_map_node("Second Normal Map")
        nodes.extend((second_image, second_map))
        _connect(second_image, "Color", second_map, "Color")

        ambiguous = analyze_object_materials(obj).records_for_channel("NORMAL")[0]
        self.assertFalse(ambiguous.supported)
        self.assertEqual("FLOATING_NORMAL_SOURCE_AMBIGUOUS", ambiguous.status)

    def test_ao_requires_deliberate_image_to_ambient_occlusion_connection(self):
        material = _complete_material()
        obj = _object(material)
        ao_node = next(
            node for node in material.node_tree.nodes
            if node.type == "AMBIENT_OCCLUSION"
        )
        supported = analyze_object_materials(obj).records_for_channel("AO")[0]
        self.assertTrue(supported.supported)
        self.assertIn("Ambient Occlusion.Color", supported.connection_path[-1])

        _disconnect_input(ao_node, "Color")
        unrelated = _image_node("Unrelated AO Name", _image("GuessedAO", data=True))
        material.node_tree.nodes.append(unrelated)
        missing = analyze_object_materials(obj).records_for_channel("AO")[0]
        self.assertFalse(missing.supported)
        self.assertEqual("AO_SOURCE_MISSING", missing.status)
        self.assertEqual(1.0, missing.constant_value)

    def test_unlinked_orm_scalars_retain_representable_material_values(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(
            node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
        )
        _disconnect_input(principled, "Roughness")
        _disconnect_input(principled, "Metallic")

        report = analyze_object_materials(obj)

        roughness = report.records_for_channel("ROUGHNESS")[0]
        metallic = report.records_for_channel("METALLIC")[0]
        self.assertEqual("CONSTANT_INPUT_UNSUPPORTED", roughness.status)
        self.assertEqual(0.42, roughness.constant_value)
        self.assertEqual("CONSTANT_INPUT_UNSUPPORTED", metallic.status)
        self.assertEqual(0.15, metallic.constant_value)

    def test_alpha_color_to_principled_is_supported_after_alpha_output_priority(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(
            node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
        )
        _disconnect_input(principled, "Alpha")
        image_node = _image_node("Alpha Color", _image("AlphaColor", data=True))
        material.node_tree.nodes.append(image_node)
        _connect(image_node, "Color", principled, "Alpha")

        record = analyze_object_materials(obj).records_for_channel("ALPHA")[0]
        self.assertTrue(record.supported)
        self.assertEqual("Color", record.source_output)
        self.assertFalse(record.value_inverted)

    def test_simple_transparent_mix_alpha_chain_tracks_factor_orientation(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(
            node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
        )
        output = next(
            node for node in material.node_tree.nodes if node.type == "OUTPUT_MATERIAL"
        )
        alpha_image = next(node for node in material.node_tree.nodes if node.name == "ALPHA")
        _disconnect_input(principled, "Alpha")
        _disconnect_input(output, "Surface")
        transparent = _node(
            "BSDF_TRANSPARENT", "Transparent BSDF",
            inputs=(_socket("Color"),), outputs=(_socket("BSDF"),),
        )
        mix = _node(
            "MIX_SHADER", "Mix Shader",
            inputs=(_socket("Factor"), _socket("Shader"), _socket("Shader")),
            outputs=(_socket("Shader"),),
        )
        material.node_tree.nodes.extend((transparent, mix))
        _connect(alpha_image, "Alpha", mix, "Factor")
        _connect_socket(transparent, "BSDF", mix, mix.inputs[1])
        _connect_socket(principled, "BSDF", mix, mix.inputs[2])
        _connect(mix, "Shader", output, "Surface")

        record = analyze_object_materials(obj).records_for_channel("ALPHA")[0]
        self.assertTrue(record.supported)
        self.assertEqual("Alpha", record.source_output)
        self.assertFalse(record.value_inverted)

        for socket in mix.inputs[1:]:
            for link in tuple(socket.links):
                link.from_socket.links.remove(link)
            socket.links.clear()
        _connect_socket(principled, "BSDF", mix, mix.inputs[1])
        _connect_socket(transparent, "BSDF", mix, mix.inputs[2])
        inverted = analyze_object_materials(obj).records_for_channel("ALPHA")[0]
        self.assertTrue(inverted.supported)
        self.assertTrue(inverted.value_inverted)

    def test_normal_source_priority_is_explicit(self):
        self.assertEqual(
            (
                "NORMAL_MAP",
                "DIRECT_IMAGE",
                "DIRECT_IMAGE_VIA_BUMP",
                "NORMAL_MAP_VIA_BUMP",
            ),
            NORMAL_SOURCE_PRIORITY,
        )

    def test_all_intended_channels_are_discovered_independently(self):
        material = _complete_material()
        obj = _object(material)
        before_nodes = tuple(material.node_tree.nodes)

        report = analyze_object_materials(obj)

        self.assertEqual(MATERIAL_CHANNELS, report.supported_channels)
        self.assertEqual(7, len(report.channels))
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
        self.assertEqual("NORMAL_MAP", normal.normal_path)
        self.assertEqual("TANGENT_NORMAL_DATA", normal.data_interpretation)

    def test_direct_image_to_principled_normal_is_supported_second_priority(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        direct = _image_node("Direct Normal", _image("DirectNormal", data=True))
        material.node_tree.nodes.append(direct)
        _connect(direct, "Color", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertTrue(record.supported)
        self.assertEqual("DIRECT_IMAGE", record.normal_path)
        self.assertEqual("DirectNormal", record.image_name)
        self.assertIsNone(record.normal_space)
        self.assertIsNone(record.normal_convention)

    def test_image_to_pass_through_bump_normal_is_supported_third_priority(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        image_node = _image_node("Bump Normal Image", _image("BumpNormal", data=True))
        bump = _bump_node()
        material.node_tree.nodes.extend((image_node, bump))
        _connect(image_node, "Color", bump, "Normal")
        _connect(bump, "Normal", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertTrue(record.supported)
        self.assertEqual("DIRECT_IMAGE_VIA_BUMP", record.normal_path)
        self.assertEqual("BumpNormal", record.image_name)

    def test_image_normal_map_pass_through_bump_is_supported_fourth_priority(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        image_node = _image_node("Combined Normal Image", _image("CombinedNormal", data=True))
        normal_map = _normal_map_node("Combined Normal Map")
        bump = _bump_node()
        material.node_tree.nodes.extend((image_node, normal_map, bump))
        _connect(image_node, "Color", normal_map, "Color")
        _connect(normal_map, "Normal", bump, "Normal")
        _connect(bump, "Normal", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertTrue(record.supported)
        self.assertEqual("NORMAL_MAP_VIA_BUMP", record.normal_path)
        self.assertEqual("CombinedNormal", record.image_name)
        self.assertEqual("TANGENT", record.normal_space)
        self.assertIn("Combined Normal Map.Normal -> Bump.Normal", record.connection_path)

    def test_connected_path_wins_over_unrelated_normal_nodes(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        direct = _image_node("Chosen Direct", _image("ChosenDirect", data=True))
        unrelated_image = _image_node("Unrelated", _image("Unrelated", data=True))
        unrelated_map = _normal_map_node("Unrelated Normal Map")
        unrelated_bump = _bump_node("Unrelated Bump")
        material.node_tree.nodes.extend((
            direct, unrelated_image, unrelated_map, unrelated_bump,
        ))
        _connect(unrelated_image, "Color", unrelated_map, "Color")
        _connect(unrelated_map, "Normal", unrelated_bump, "Normal")
        _connect(direct, "Color", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertTrue(record.supported)
        self.assertEqual("DIRECT_IMAGE", record.normal_path)
        self.assertEqual("ChosenDirect", record.image_name)

    def test_bump_height_processing_is_rejected_without_selecting_height_image(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        height_image = _image_node("Height Image", _image("Height", data=True))
        bump = _bump_node()
        material.node_tree.nodes.extend((height_image, bump))
        _connect(height_image, "Color", bump, "Height")
        _connect(bump, "Normal", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertFalse(record.supported)
        self.assertEqual("BUMP_HEIGHT_PROCESSING_UNSUPPORTED", record.status)
        self.assertIsNone(record.image)

    def test_combined_bump_height_and_normal_processing_is_rejected(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        normal_image = _image_node("Normal Image", _image("NormalForBump", data=True))
        normal_map = _normal_map_node("Upstream Normal Map")
        height_image = _image_node("Height Image", _image("HeightForBump", data=True))
        bump = _bump_node()
        material.node_tree.nodes.extend((normal_image, normal_map, height_image, bump))
        _connect(normal_image, "Color", normal_map, "Color")
        _connect(normal_map, "Normal", bump, "Normal")
        _connect(height_image, "Color", bump, "Height")
        _connect(bump, "Normal", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertFalse(record.supported)
        self.assertEqual("BUMP_HEIGHT_PROCESSING_UNSUPPORTED", record.status)
        self.assertIsNone(record.image)

    def test_ambiguous_bump_inputs_are_rejected(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        first = _image_node("First Normal", _image("FirstNormal", data=True))
        second = _image_node("Second Normal", _image("SecondNormal", data=True))
        bump = _bump_node()
        material.node_tree.nodes.extend((first, second, bump))
        _connect(first, "Color", bump, "Normal")
        _connect(second, "Color", bump, "Normal")
        _connect(bump, "Normal", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertFalse(record.supported)
        self.assertEqual("AMBIGUOUS_BUMP_PATH", record.status)
        self.assertIsNone(record.image)

    def test_bump_ignores_unrelated_non_height_inputs(self):
        material = _complete_material()
        obj = _object(material)
        principled = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        _disconnect_input(principled, "Normal")
        actual = _image_node("Actual Normal", _image("ActualNormal", data=True))
        unrelated = _image_node("Unrelated Strength", _image("WrongImage", data=True))
        bump = _bump_node()
        material.node_tree.nodes.extend((actual, unrelated, bump))
        _connect(actual, "Color", bump, "Normal")
        _connect(unrelated, "Color", bump, "Strength")
        _connect(bump, "Normal", principled, "Normal")

        record = analyze_object_materials(obj).records_for_channel("NORMAL")[0]

        self.assertTrue(record.supported)
        self.assertEqual("ActualNormal", record.image_name)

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
        self.assertEqual(7, len(report.channels))
        self.assertTrue(all(record.status == "MATERIAL_MISSING" for record in report.channels))


if __name__ == "__main__":
    unittest.main()
