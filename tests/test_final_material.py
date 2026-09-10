"""Pure node-graph and image-selection tests for the 0.6.1 final material."""

from types import SimpleNamespace
import unittest

from adaptive_atlas.core.final_material import (
    CHANNELS_MATERIAL_KEY,
    FINAL_MATERIAL_NAME,
    LAYOUT_MATERIAL_KEY,
    MANAGED_MATERIAL_KEY,
    PROJECT_MATERIAL_KEY,
    UV_MATERIAL_KEY,
    build_final_material_plan,
    create_final_atlas_material,
    final_material_name,
)
from adaptive_atlas.core.images import (
    create_destination_images,
    mark_destination_generated,
)


def _project(**overrides):
    values = dict(
        atlas_name="FinalAtlas",
        atlas_size=256,
        output_directory="//",
        region_state_version=1,
        region_state_json='{"version":1,"master":"layout"}',
        output_base_color=True,
        output_roughness=True,
        output_metallic=True,
        output_normal=True,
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
        self.generated_type = "BLANK"
        self.generated_color = (0.0, 0.0, 0.0, 1.0)
        self.filepath_raw = ""
        self.file_format = "PNG"
        self.colorspace_settings = SimpleNamespace(is_data=is_data)


class _FakeImages:
    def __init__(self):
        self.items = {}

    def get(self, name):
        return self.items.get(name)

    def new(self, name, width, height, *, alpha, float_buffer, is_data, tiled):
        del alpha, float_buffer, tiled
        image = _FakeImage(name, width, height, is_data)
        self.items[name] = image
        return image

    def remove(self, image):
        self.items.pop(image.name, None)


class _FakeSocket:
    def __init__(self, name, default_value=None):
        self.name = name
        self.default_value = default_value
        self.links = []


class _FakeSockets(list):
    def get(self, name):
        return next((item for item in self if item.name == name), None)


_NODE_SOCKETS = {
    "ShaderNodeUVMap": ((), ("UV",)),
    "ShaderNodeTexImage": (("Vector",), ("Color", "Alpha")),
    "ShaderNodeNormalMap": (("Strength", "Color"), ("Normal",)),
    "ShaderNodeAmbientOcclusion": (("Color", "Distance", "Normal"), ("Color", "AO")),
    "ShaderNodeBsdfPrincipled": (
        ("Base Color", "Roughness", "Metallic", "Normal", "Emission Color", "Alpha"),
        ("BSDF",),
    ),
    "ShaderNodeOutputMaterial": (("Surface",), ()),
}

_NODE_TYPES = {
    "ShaderNodeUVMap": "UVMAP",
    "ShaderNodeTexImage": "TEX_IMAGE",
    "ShaderNodeNormalMap": "NORMAL_MAP",
    "ShaderNodeAmbientOcclusion": "AMBIENT_OCCLUSION",
    "ShaderNodeBsdfPrincipled": "BSDF_PRINCIPLED",
    "ShaderNodeOutputMaterial": "OUTPUT_MATERIAL",
}


class _FakeNode:
    def __init__(self, identifier):
        inputs, outputs = _NODE_SOCKETS[identifier]
        self.bl_idname = identifier
        self.type = _NODE_TYPES[identifier]
        self.name = identifier
        self.label = ""
        self.location = (0.0, 0.0)
        self.inputs = _FakeSockets(_FakeSocket(name) for name in inputs)
        self.outputs = _FakeSockets(_FakeSocket(name) for name in outputs)
        self.image = None
        self.projection = ""
        self.extension = ""
        self.interpolation = ""
        self.space = ""
        self.uv_map = ""
        self.convention = ""


class _FakeNodes(list):
    def new(self, identifier):
        node = _FakeNode(identifier)
        self.append(node)
        return node


class _FakeLinks(list):
    def new(self, from_socket, to_socket):
        link = SimpleNamespace(
            from_socket=from_socket,
            to_socket=to_socket,
            from_node=next(
                node for node in self.nodes
                if from_socket in node.outputs
            ),
            to_node=next(
                node for node in self.nodes
                if to_socket in node.inputs
            ),
        )
        from_socket.links.append(link)
        to_socket.links.append(link)
        self.append(link)
        return link


class _FakeNodeTree:
    def __init__(self):
        self.nodes = _FakeNodes()
        self.links = _FakeLinks()
        self.links.nodes = self.nodes


class _FakeMaterial(dict):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.use_nodes = False
        self.use_fake_user = False
        self.surface_render_method = "DITHERED"
        self.node_tree = _FakeNodeTree()
        self.remapped_to = None

    def user_remap(self, target):
        self.remapped_to = target


class _FakeMaterials:
    def __init__(self):
        self.items = []

    def get(self, name):
        return next((item for item in self.items if item.name == name), None)

    def new(self, name):
        existing_names = {item.name for item in self.items}
        resolved = name
        suffix = 1
        while resolved in existing_names:
            resolved = f"{name}.{suffix:03d}"
            suffix += 1
        material = _FakeMaterial(resolved)
        self.items.append(material)
        return material

    def remove(self, material, **_kwargs):
        self.items.remove(material)


def _generated_images(project, *generated_channels):
    images = _FakeImages()
    creation = create_destination_images(project, images)
    if not creation.success:
        raise AssertionError(creation.message)
    by_id = {item.output_id: item for item in creation.plan.destinations}
    for channel in generated_channels:
        mark_destination_generated(images.get(by_id[channel].image_name))
    return images, creation.plan


def _node(material, node_type):
    return next(item for item in material.node_tree.nodes if item.type == node_type)


class FinalAtlasMaterialTests(unittest.TestCase):
    def test_texture_nodes_are_arranged_in_requested_vertical_order(self):
        project = _project(
            output_ao=True,
            output_emission=True,
            output_alpha=True,
        )
        channels = (
            "BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL",
            "AO", "EMISSION", "ALPHA",
        )
        images, _plan = _generated_images(project, *channels)

        result = create_final_atlas_material(project, images, _FakeMaterials())

        self.assertTrue(result.success, result.message)
        textures = {
            node.name: node.location[1]
            for node in result.material.node_tree.nodes
            if node.type == "TEX_IMAGE"
        }
        self.assertEqual(
            (
                "Atlas AO Image",
                "Adaptive Atlas Base Color",
                "Adaptive Atlas Metallic",
                "Adaptive Atlas Roughness",
                "Adaptive Atlas Alpha",
                "Atlas Normal Image",
                "Adaptive Atlas Emission",
            ),
            tuple(
                name for name, _y in sorted(
                    textures.items(), key=lambda item: item[1], reverse=True
                )
            ),
        )

    def test_normal_and_ao_use_the_required_final_material_nodes(self):
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=False,
            output_normal=True,
            output_ao=True,
        )
        images, _plan = _generated_images(project, "NORMAL", "AO")
        materials = _FakeMaterials()

        result = create_final_atlas_material(project, images, materials)

        self.assertTrue(result.success, result.message)
        self.assertEqual(("NORMAL", "AO"), result.connected_channels)
        principled = _node(result.material, "BSDF_PRINCIPLED")
        normal_map = _node(result.material, "NORMAL_MAP")
        ao_node = _node(result.material, "AMBIENT_OCCLUSION")
        self.assertEqual("Normal Map", normal_map.name)
        self.assertEqual("Normal Map", normal_map.label)
        self.assertEqual(
            "Atlas Normal Image",
            normal_map.inputs.get("Color").links[0].from_node.name,
        )
        self.assertIs(
            normal_map,
            principled.inputs.get("Normal").links[0].from_node,
        )
        self.assertEqual(
            "Atlas AO Image",
            ao_node.inputs.get("Color").links[0].from_node.name,
        )
        self.assertFalse(ao_node.outputs.get("Color").links)
        self.assertFalse(ao_node.outputs.get("AO").links)

    def test_emission_and_alpha_connect_and_use_dithered_transparency(self):
        project = _project(
            output_base_color=False,
            output_roughness=False,
            output_metallic=False,
            output_normal=False,
            output_emission=True,
            output_alpha=True,
        )
        images, _plan = _generated_images(project, "EMISSION", "ALPHA")
        materials = _FakeMaterials()

        result = create_final_atlas_material(project, images, materials)

        self.assertTrue(result.success, result.message)
        self.assertEqual(("EMISSION", "ALPHA"), result.connected_channels)
        self.assertEqual("DITHERED", result.material.surface_render_method)
        principled = _node(result.material, "BSDF_PRINCIPLED")
        self.assertEqual(
            "Adaptive Atlas Emission",
            principled.inputs.get("Emission Color").links[0].from_node.name,
        )
        self.assertEqual(
            "Adaptive Atlas Alpha",
            principled.inputs.get("Alpha").links[0].from_node.name,
        )

    def test_plan_uses_only_exact_current_generated_channel_destinations(self):
        project = _project()
        images, _plan = _generated_images(project, "BASE_COLOR", "NORMAL")
        images.items["FinalAtlas_Roughness_Lookalike"] = _FakeImage(
            "FinalAtlas_Roughness_Lookalike", 256, 256, True
        )

        material_plan = build_final_material_plan(project, images)

        self.assertEqual(("BASE_COLOR", "NORMAL"), material_plan.connected_channels)
        self.assertEqual(
            ("ROUGHNESS", "METALLIC"),
            tuple(item.channel for item in material_plan.unavailable),
        )
        self.assertEqual(
            ("FinalAtlas_BaseColor", "FinalAtlas_Normal"),
            tuple(item.image_name for item in material_plan.bindings),
        )

    def test_all_four_channels_share_one_uv_node_and_connect_correctly(self):
        project = _project()
        images, image_plan = _generated_images(
            project,
            "BASE_COLOR",
            "ROUGHNESS",
            "METALLIC",
            "NORMAL",
        )
        materials = _FakeMaterials()

        result = create_final_atlas_material(project, images, materials)

        self.assertTrue(result.success, result.message)
        self.assertTrue(result.created)
        self.assertEqual(
            ("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL"),
            result.connected_channels,
        )
        material = result.material
        self.assertEqual(final_material_name(project.atlas_name), material.name)
        self.assertTrue(material[MANAGED_MATERIAL_KEY])
        self.assertEqual("FinalAtlas", material[PROJECT_MATERIAL_KEY])
        self.assertEqual(image_plan.layout_identity, material[LAYOUT_MATERIAL_KEY])
        self.assertEqual("AdaptiveAtlasUV", material[UV_MATERIAL_KEY])
        self.assertIn("NORMAL", material[CHANNELS_MATERIAL_KEY])

        uv_nodes = [item for item in material.node_tree.nodes if item.type == "UVMAP"]
        texture_nodes = [item for item in material.node_tree.nodes if item.type == "TEX_IMAGE"]
        self.assertEqual(1, len(uv_nodes))
        self.assertEqual("AdaptiveAtlasUV", uv_nodes[0].uv_map)
        self.assertEqual(4, len(texture_nodes))
        for texture in texture_nodes:
            vector_link = texture.inputs.get("Vector").links[0]
            self.assertIs(uv_nodes[0], vector_link.from_node)
            self.assertEqual("UV", vector_link.from_socket.name)

        principled = _node(material, "BSDF_PRINCIPLED")
        expected_sources = {
            "Base Color": "Adaptive Atlas Base Color",
            "Roughness": "Adaptive Atlas Roughness",
            "Metallic": "Adaptive Atlas Metallic",
        }
        for socket_name, node_name in expected_sources.items():
            self.assertEqual(
                node_name,
                principled.inputs.get(socket_name).links[0].from_node.name,
            )
        normal_map = _node(material, "NORMAL_MAP")
        self.assertEqual("TANGENT", normal_map.space)
        self.assertEqual("OPENGL", normal_map.convention)
        self.assertEqual("AdaptiveAtlasUV", normal_map.uv_map)
        self.assertEqual(1.0, normal_map.inputs.get("Strength").default_value)
        self.assertIs(
            normal_map,
            principled.inputs.get("Normal").links[0].from_node,
        )
        self.assertEqual(
            "Atlas Normal Image",
            normal_map.inputs.get("Color").links[0].from_node.name,
        )

    def test_rebuild_adapts_to_subset_and_leaves_missing_inputs_at_defaults(self):
        project = _project()
        images, _plan = _generated_images(
            project,
            "BASE_COLOR",
            "ROUGHNESS",
            "METALLIC",
            "NORMAL",
        )
        materials = _FakeMaterials()
        first = create_final_atlas_material(project, images, materials)
        old_material = first.material
        project.output_base_color = False
        project.output_metallic = False
        project.output_normal = False

        second = create_final_atlas_material(project, images, materials)

        self.assertTrue(second.success, second.message)
        self.assertTrue(second.reused)
        self.assertIs(old_material.remapped_to, second.material)
        self.assertEqual(("ROUGHNESS",), second.connected_channels)
        texture_nodes = [
            item for item in second.material.node_tree.nodes
            if item.type == "TEX_IMAGE"
        ]
        self.assertEqual(("Adaptive Atlas Roughness",), tuple(item.name for item in texture_nodes))
        self.assertFalse(any(item.type == "NORMAL_MAP" for item in second.material.node_tree.nodes))
        principled = _node(second.material, "BSDF_PRINCIPLED")
        self.assertEqual([], principled.inputs.get("Base Color").links)
        self.assertEqual([], principled.inputs.get("Metallic").links)
        self.assertEqual([], principled.inputs.get("Normal").links)
        self.assertEqual((0.8, 0.8, 0.8, 1.0), principled.inputs.get("Base Color").default_value)
        self.assertEqual(0.0, principled.inputs.get("Metallic").default_value)

    def test_enabled_but_unavailable_map_never_uses_another_channel(self):
        project = _project(output_base_color=False, output_metallic=False, output_normal=False)
        images, _plan = _generated_images(project)
        materials = _FakeMaterials()

        result = create_final_atlas_material(project, images, materials)

        self.assertTrue(result.success, result.message)
        self.assertEqual((), result.connected_channels)
        self.assertEqual(("ROUGHNESS",), result.unavailable_channels)
        self.assertFalse(any(node.type == "TEX_IMAGE" for node in result.material.node_tree.nodes))

    def test_foreign_material_collision_and_wrong_data_are_safe_failures(self):
        project = _project()
        images, _plan = _generated_images(project, "BASE_COLOR")
        materials = _FakeMaterials()
        target_name = final_material_name(project.atlas_name)
        foreign = materials.new(target_name)

        collision = create_final_atlas_material(project, images, materials)

        self.assertFalse(collision.success)
        self.assertIs(foreign, materials.get(target_name))
        self.assertFalse(foreign.use_nodes)

        materials.remove(foreign)
        images.get("FinalAtlas_BaseColor").colorspace_settings.is_data = True
        wrong_data = create_final_atlas_material(project, images, materials)
        self.assertFalse(wrong_data.success)
        self.assertIn("color data", wrong_data.message)
        self.assertIsNone(materials.get(target_name))

    def test_two_atlases_create_and_rebuild_only_their_own_materials(self):
        environment = _project(atlas_name="Environment")
        characters = _project(atlas_name="Characters")
        environment_images, _plan = _generated_images(environment, "BASE_COLOR")
        character_images, _plan = _generated_images(characters, "NORMAL")
        materials = _FakeMaterials()

        environment_result = create_final_atlas_material(
            environment, environment_images, materials
        )
        characters_result = create_final_atlas_material(
            characters, character_images, materials
        )

        self.assertTrue(environment_result.success, environment_result.message)
        self.assertTrue(characters_result.success, characters_result.message)
        self.assertEqual("MAT_AdaptiveAtlas_Environment", environment_result.material.name)
        self.assertEqual("MAT_AdaptiveAtlas_Characters", characters_result.material.name)
        self.assertIsNot(environment_result.material, characters_result.material)

        character_material = characters_result.material
        environment.output_base_color = False
        rebuilt = create_final_atlas_material(
            environment, environment_images, materials
        )
        self.assertTrue(rebuilt.success, rebuilt.message)
        self.assertIs(character_material, materials.get("MAT_AdaptiveAtlas_Characters"))
        self.assertIsNone(character_material.remapped_to)
        self.assertEqual("Characters", character_material[PROJECT_MATERIAL_KEY])

    def test_foreign_legacy_material_does_not_block_scoped_material(self):
        project = _project(atlas_name="Characters")
        images, _plan = _generated_images(project, "BASE_COLOR")
        materials = _FakeMaterials()
        legacy = materials.new(FINAL_MATERIAL_NAME)
        legacy[MANAGED_MATERIAL_KEY] = True
        legacy[PROJECT_MATERIAL_KEY] = "Environment"

        result = create_final_atlas_material(project, images, materials)

        self.assertTrue(result.success, result.message)
        self.assertIs(legacy, materials.get(FINAL_MATERIAL_NAME))
        self.assertEqual("MAT_AdaptiveAtlas_Characters", result.material.name)
        self.assertIsNone(legacy.remapped_to)

    def test_current_project_legacy_material_migrates_to_scoped_name(self):
        project = _project(atlas_name="Environment")
        images, _plan = _generated_images(project, "BASE_COLOR")
        materials = _FakeMaterials()
        legacy = materials.new(FINAL_MATERIAL_NAME)
        legacy[MANAGED_MATERIAL_KEY] = True
        legacy[PROJECT_MATERIAL_KEY] = "Environment"

        result = create_final_atlas_material(project, images, materials)

        self.assertTrue(result.success, result.message)
        self.assertTrue(result.reused)
        self.assertIs(legacy.remapped_to, result.material)
        self.assertIsNone(materials.get(FINAL_MATERIAL_NAME))
        self.assertIs(
            result.material,
            materials.get("MAT_AdaptiveAtlas_Environment"),
        )


if __name__ == "__main__":
    unittest.main()
