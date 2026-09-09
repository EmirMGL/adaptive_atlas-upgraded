"""Pure transactional tests for 0.6.2 non-destructive output copies."""

from copy import deepcopy
from types import SimpleNamespace
import unittest

from adaptive_atlas.core.final_material import (
    LAYOUT_MATERIAL_KEY,
    MANAGED_MATERIAL_KEY,
    PROJECT_MATERIAL_KEY,
    UV_MATERIAL_KEY,
    final_material_name,
)
from adaptive_atlas.core.images import build_atlas_image_plan
from adaptive_atlas.core.output_objects import (
    LAYOUT_OUTPUT_KEY,
    MANAGED_OUTPUT_KEY,
    PROJECT_OUTPUT_KEY,
    SOURCE_OWNER_OUTPUT_KEY,
    build_output_object_plan,
    create_output_objects,
    output_collection_name,
)


class _NamedList(list):
    def get(self, name):
        return next((item for item in self if item.name == name), None)


class _LinkList(_NamedList):
    def __init__(self, values=(), *, on_link=None):
        super().__init__(values)
        self.on_link = on_link

    def link(self, item):
        if item not in self:
            self.append(item)
            if self.on_link is not None:
                self.on_link(item)


class _Matrix:
    def __init__(self, values):
        self.values = tuple(values)

    def copy(self):
        return _Matrix(self.values)


class _Mesh:
    def __init__(self, name, *, has_atlas_uv=True):
        self.name = name
        self.uv_layers = _NamedList([SimpleNamespace(name="SourceUV")])
        if has_atlas_uv:
            self.uv_layers.append(SimpleNamespace(name="AdaptiveAtlasUV"))
        self.materials = [SimpleNamespace(name="Source Material")]
        self.polygons = [SimpleNamespace(material_index=2)]
        self.users = 1
        self.animation_cleared = False

    def copy(self):
        result = _Mesh(self.name, has_atlas_uv=False)
        result.uv_layers = _NamedList(
            SimpleNamespace(name=layer.name) for layer in self.uv_layers
        )
        result.materials = list(self.materials)
        result.polygons = [
            SimpleNamespace(material_index=polygon.material_index)
            for polygon in self.polygons
        ]
        result.users = 1
        return result

    def animation_data_clear(self):
        self.animation_cleared = True

    def validate_material_indices(self):
        return False


class _MaterialSlot:
    def __init__(self, material, *, link="OBJECT"):
        self.link = link
        self.material = material


def _allocation(owner="owner-a", enabled=True, state="ALLOCATED"):
    return SimpleNamespace(
        enabled=enabled,
        allocation_id=owner,
        requested_resolution=64,
        allocation_mode="AUTO",
        locked=False,
        assigned_x=0,
        assigned_y=0,
        assigned_width=64,
        assigned_height=64,
        assigned_region_id="region:r.0",
        allocation_state=state,
        allocation_message="Allocated",
        source_uv_layer="SourceUV",
    )


class _Object(dict):
    def __init__(self, name, mesh, registry=None, *, owner="owner-a"):
        super().__init__()
        self.name = name
        self.type = "MESH"
        self.data = mesh
        self.adaptive_atlas = _allocation(owner)
        self.parent = SimpleNamespace(name="Source Parent")
        self.matrix_world = _Matrix((1, 2, 3, 4))
        self.registry = registry
        self.animation_cleared = False
        self.fail_copy = False
        self._material_slots = [
            _MaterialSlot(material, link="OBJECT") for material in mesh.materials
        ]

    @property
    def material_slots(self):
        while len(self._material_slots) < len(self.data.materials):
            material = self.data.materials[len(self._material_slots)]
            self._material_slots.append(_MaterialSlot(material, link="DATA"))
        del self._material_slots[len(self.data.materials):]
        return self._material_slots

    def copy(self):
        if self.fail_copy:
            raise RuntimeError("injected copy failure")
        result = _Object(self.name, self.data, self.registry)
        result.adaptive_atlas = deepcopy(self.adaptive_atlas)
        result.parent = self.parent
        result.matrix_world = self.matrix_world
        result._material_slots = [
            _MaterialSlot(slot.material, link=slot.link)
            for slot in self._material_slots
        ]
        if self.registry is not None:
            self.registry.append(result)
        return result

    def animation_data_clear(self):
        self.animation_cleared = True


class _ObjectRegistry(_NamedList):
    def remove(self, item, **_kwargs):
        mesh = getattr(item, "data", None)
        super().remove(item)
        if mesh is not None:
            mesh.users = 0


class _MeshRegistry(_NamedList):
    pass


class _Collection(dict):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.objects = _LinkList()
        self.children = _LinkList()
        self.hide_viewport = False
        self.hide_render = False


class _LayerCollection:
    def __init__(self, collection):
        self.collection = collection
        self.children = _LinkList()
        self.hide_viewport = False
        self.exclude = False


class _Collections(_NamedList):
    def new(self, name):
        collection = _Collection(name)
        self.append(collection)
        return collection

    def remove(self, collection, **_kwargs):
        super().remove(collection)


class _Material(dict):
    def __init__(self, atlas_name, layout_identity):
        super().__init__()
        self.name = final_material_name(atlas_name)
        self.use_nodes = True
        self.node_tree = SimpleNamespace(nodes=(
            SimpleNamespace(bl_idname="ShaderNodeUVMap", uv_map="AdaptiveAtlasUV"),
            SimpleNamespace(bl_idname="ShaderNodeBsdfPrincipled"),
            SimpleNamespace(bl_idname="ShaderNodeOutputMaterial"),
        ))
        self[MANAGED_MATERIAL_KEY] = True
        self[PROJECT_MATERIAL_KEY] = atlas_name
        self[LAYOUT_MATERIAL_KEY] = layout_identity
        self[UV_MATERIAL_KEY] = "AdaptiveAtlasUV"


def _project():
    return SimpleNamespace(
        initialized=True,
        atlas_name="OutputAtlas",
        atlas_size=256,
        default_cell_size=64,
        minimum_region_size=32,
        region_state_version=1,
        region_state_json='{"version":1,"layout":"accepted"}',
        output_directory="//",
        output_base_color=True,
        output_roughness=True,
        output_metallic=True,
        output_normal=True,
        output_ao=False,
        output_emission=False,
        output_alpha=False,
        packed_orm=False,
    )


def _scene(project, sources, name="Scene Root"):
    root = _Collection(name)
    root_layer = _LayerCollection(root)
    root.children = _LinkList(
        on_link=lambda collection: root_layer.children.link(
            _LayerCollection(collection)
        )
    )
    return SimpleNamespace(
        adaptive_atlas=project,
        objects=_NamedList(sources),
        collection=root,
        view_layers=_NamedList(
            [SimpleNamespace(name="ViewLayer", layer_collection=root_layer)]
        ),
    )


def _layer_collection(scene, collection):
    return next(
        child
        for child in scene.view_layers[0].layer_collection.children
        if child.collection is collection
    )


def _fixture(*, count=2):
    project = _project()
    layout = build_atlas_image_plan(project).layout_identity
    objects = _ObjectRegistry()
    meshes = _MeshRegistry()
    sources = []
    for index in range(count):
        mesh = _Mesh(f"SourceMesh{index}")
        meshes.append(mesh)
        source = _Object(
            f"Source{index}", mesh, objects, owner=f"owner-{index}"
        )
        objects.append(source)
        sources.append(source)
    scene = _scene(project, sources)
    materials = _NamedList([_Material("OutputAtlas", layout)])
    collections = _Collections()
    return scene, materials, collections, objects, meshes, tuple(sources)


class OutputObjectTests(unittest.TestCase):
    def test_outputs_are_hidden_independent_and_use_only_final_material(self):
        scene, materials, collections, objects, meshes, sources = _fixture()
        layout_before = scene.adaptive_atlas.region_state_json
        source_snapshots = tuple(
            (
                source.data,
                tuple(source.data.materials),
                source.parent,
                source.matrix_world,
                deepcopy(source.adaptive_atlas),
                tuple((slot.link, slot.material) for slot in source.material_slots),
            )
            for source in sources
        )

        result = create_output_objects(
            scene, materials, collections, objects, meshes
        )

        self.assertTrue(result.success, result.message)
        self.assertFalse(result.replaced)
        output_collection = result.collection
        self.assertEqual(
            output_collection_name(scene.adaptive_atlas.atlas_name),
            output_collection.name,
        )
        self.assertFalse(output_collection.hide_viewport)
        self.assertTrue(output_collection.hide_render)
        output_layer_collection = _layer_collection(scene, output_collection)
        self.assertTrue(output_layer_collection.hide_viewport)
        self.assertFalse(output_layer_collection.exclude)
        output_layer_collection.hide_viewport = False
        output_collection.hide_render = False
        self.assertFalse(output_layer_collection.hide_viewport)
        self.assertFalse(output_collection.hide_render)
        output_layer_collection.hide_viewport = True
        output_collection.hide_render = True
        self.assertIn(output_collection, scene.collection.children)
        self.assertTrue(output_collection[MANAGED_OUTPUT_KEY])
        self.assertEqual("OutputAtlas", output_collection[PROJECT_OUTPUT_KEY])
        self.assertEqual(2, len(output_collection.objects))

        final_material = materials.get(
            final_material_name(scene.adaptive_atlas.atlas_name)
        )
        for index, (source, output) in enumerate(zip(sources, output_collection.objects)):
            self.assertIsNot(source, output)
            self.assertIsNot(source.data, output.data)
            self.assertIsNot(source.matrix_world, output.matrix_world)
            self.assertIsNone(output.parent)
            self.assertIsNotNone(output.data.uv_layers.get("AdaptiveAtlasUV"))
            self.assertEqual([final_material], output.data.materials)
            self.assertEqual(1, len(output.material_slots))
            self.assertEqual("DATA", output.material_slots[0].link)
            self.assertIs(final_material, output.material_slots[0].material)
            self.assertTrue(all(p.material_index == 0 for p in output.data.polygons))
            self.assertFalse(output.adaptive_atlas.enabled)
            self.assertEqual("", output.adaptive_atlas.allocation_id)
            self.assertEqual("UNALLOCATED", output.adaptive_atlas.allocation_state)
            self.assertEqual(source_snapshots[index][4].allocation_id,
                             output[SOURCE_OWNER_OUTPUT_KEY])
            self.assertEqual(output_collection[LAYOUT_OUTPUT_KEY], output[LAYOUT_OUTPUT_KEY])

        self.assertEqual(layout_before, scene.adaptive_atlas.region_state_json)
        for source, snapshot in zip(sources, source_snapshots):
            mesh, source_materials, parent, matrix, allocation, material_slots = snapshot
            self.assertIs(mesh, source.data)
            self.assertEqual(source_materials, tuple(source.data.materials))
            self.assertIs(parent, source.parent)
            self.assertIs(matrix, source.matrix_world)
            self.assertEqual(allocation.__dict__, source.adaptive_atlas.__dict__)
            self.assertEqual(
                material_slots,
                tuple((slot.link, slot.material) for slot in source.material_slots),
            )

    def test_existing_set_requires_confirmation_and_replaces_only_managed_set(self):
        scene, materials, collections, objects, meshes, sources = _fixture(count=1)
        first = create_output_objects(scene, materials, collections, objects, meshes)
        self.assertTrue(first.success, first.message)
        first_output = first.collection.objects[0]
        unrelated_collection = collections.new("Artist Collection")
        unrelated_mesh = _Mesh("ArtistMesh")
        unrelated = _Object(
            "ArtistObject", unrelated_mesh, objects, owner="artist-owner"
        )
        unrelated.adaptive_atlas.enabled = False
        unrelated.adaptive_atlas.allocation_state = "UNALLOCATED"
        objects.append(unrelated)
        unrelated_collection.objects.link(unrelated)

        refused = create_output_objects(
            scene, materials, collections, objects, meshes
        )
        self.assertFalse(refused.success)
        self.assertIn("confirm replacement", refused.message)
        self.assertIn(first_output, objects)
        self.assertIn(first.collection, collections)

        stale_material = SimpleNamespace(name="MAT_AdaptiveAtlas_OutputAtlas_Old")
        first_output.data.materials[:] = [stale_material]
        first_output.material_slots[0].link = "OBJECT"
        first_output.material_slots[0].material = stale_material

        replaced = create_output_objects(
            scene,
            materials,
            collections,
            objects,
            meshes,
            replace_existing=True,
        )
        self.assertTrue(replaced.success, replaced.message)
        self.assertTrue(replaced.replaced)
        self.assertFalse(any(item is first_output for item in objects))
        self.assertFalse(any(item is first.collection for item in collections))
        self.assertTrue(any(item is unrelated for item in objects))
        self.assertTrue(any(item is unrelated_collection for item in collections))
        self.assertEqual(1, len(replaced.collection.objects))
        current_material = materials.get(final_material_name("OutputAtlas"))
        self.assertTrue(
            all(
                output.data.materials == [current_material]
                and output.material_slots[0].link == "DATA"
                and output.material_slots[0].material is current_material
                for output in replaced.collection.objects
            )
        )

    def test_preflight_rejects_missing_material_stale_material_uv_and_empty_scope(self):
        scene, materials, collections, objects, meshes, sources = _fixture(count=1)
        material = materials[0]
        materials.clear()
        with self.assertRaisesRegex(Exception, "Create MAT_AdaptiveAtlas"):
            build_output_object_plan(scene, materials, collections, objects)

        materials.append(material)
        material[LAYOUT_MATERIAL_KEY] = "stale"
        with self.assertRaisesRegex(Exception, "stale"):
            build_output_object_plan(scene, materials, collections, objects)

        material[LAYOUT_MATERIAL_KEY] = build_atlas_image_plan(
            scene.adaptive_atlas
        ).layout_identity
        sources[0].data.uv_layers.pop()
        with self.assertRaisesRegex(Exception, "missing AdaptiveAtlasUV"):
            build_output_object_plan(scene, materials, collections, objects)

        sources[0].data.uv_layers.append(SimpleNamespace(name="AdaptiveAtlasUV"))
        sources[0].adaptive_atlas.enabled = False
        with self.assertRaisesRegex(Exception, "No allocated participating"):
            build_output_object_plan(scene, materials, collections, objects)

        self.assertEqual([], collections)

    def test_partial_build_failure_removes_staging_and_keeps_existing_output(self):
        scene, materials, collections, objects, meshes, sources = _fixture(count=2)
        first = create_output_objects(scene, materials, collections, objects, meshes)
        self.assertTrue(first.success, first.message)
        old_collection = first.collection
        old_outputs = tuple(old_collection.objects)
        sources[1].fail_copy = True

        failed = create_output_objects(
            scene,
            materials,
            collections,
            objects,
            meshes,
            replace_existing=True,
        )

        self.assertFalse(failed.success)
        self.assertIn("injected copy failure", failed.message)
        self.assertIn(old_collection, collections)
        self.assertEqual(
            output_collection_name(scene.adaptive_atlas.atlas_name),
            old_collection.name,
        )
        self.assertTrue(all(output in objects for output in old_outputs))
        self.assertEqual(1, len(collections))

    def test_foreign_named_collection_is_never_reused_or_deleted(self):
        scene, materials, collections, objects, meshes, _sources = _fixture(count=1)
        foreign = collections.new(
            output_collection_name(scene.adaptive_atlas.atlas_name)
        )
        result = create_output_objects(
            scene, materials, collections, objects, meshes, replace_existing=True
        )
        self.assertFalse(result.success)
        self.assertIn("already in use", result.message)
        self.assertIn(foreign, collections)
        self.assertEqual(1, len(collections))

    def test_two_atlases_keep_materials_collections_and_replacement_separate(self):
        scene, materials, collections, objects, meshes, _sources = _fixture(count=1)
        scene.adaptive_atlas.atlas_name = "Environment"
        environment_layout = build_atlas_image_plan(scene.adaptive_atlas).layout_identity
        materials.clear()
        materials.append(_Material("Environment", environment_layout))

        characters_project = _project()
        characters_project.atlas_name = "Characters"
        characters_layout = build_atlas_image_plan(characters_project).layout_identity
        materials.append(_Material("Characters", characters_layout))
        character_mesh = _Mesh("CharacterMesh")
        meshes.append(character_mesh)
        character_source = _Object(
            "CharacterSource", character_mesh, objects, owner="character-owner"
        )
        objects.append(character_source)
        characters_scene = _scene(
            characters_project,
            [character_source],
            "Characters Scene Root",
        )

        environment_result = create_output_objects(
            scene, materials, collections, objects, meshes
        )
        characters_result = create_output_objects(
            characters_scene, materials, collections, objects, meshes
        )

        self.assertTrue(environment_result.success, environment_result.message)
        self.assertTrue(characters_result.success, characters_result.message)
        self.assertEqual(
            "Adaptive Atlas Output - Environment",
            environment_result.collection.name,
        )
        self.assertEqual(
            "Adaptive Atlas Output - Characters",
            characters_result.collection.name,
        )
        self.assertIsNot(environment_result.collection, characters_result.collection)
        self.assertIs(
            materials.get("MAT_AdaptiveAtlas_Environment"),
            environment_result.collection.objects[0].data.materials[0],
        )
        self.assertIs(
            materials.get("MAT_AdaptiveAtlas_Environment"),
            environment_result.collection.objects[0].material_slots[0].material,
        )
        character_material = materials.get("MAT_AdaptiveAtlas_Characters")
        character_collection = characters_result.collection
        character_output = character_collection.objects[0]

        replaced = create_output_objects(
            scene,
            materials,
            collections,
            objects,
            meshes,
            replace_existing=True,
        )

        self.assertTrue(replaced.success, replaced.message)
        self.assertTrue(any(item is character_collection for item in collections))
        self.assertTrue(any(item is character_output for item in objects))
        self.assertIs(character_material, materials.get("MAT_AdaptiveAtlas_Characters"))
        self.assertIs(
            character_material,
            character_collection.objects[0].data.materials[0],
        )
        self.assertEqual("DATA", character_output.material_slots[0].link)
        self.assertIs(character_material, character_output.material_slots[0].material)


if __name__ == "__main__":
    unittest.main()
