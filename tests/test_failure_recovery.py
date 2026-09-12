"""Failure-recovery coverage for Adaptive Atlas 0.9.3."""

from pathlib import Path
from types import SimpleNamespace
import unittest

from adaptive_atlas.utils.failure_recovery import preserve_blender_state


ROOT = Path(__file__).resolve().parents[1]


class _NamedList(list):
    def get(self, name):
        return next((item for item in self if item.name == name), None)


class _UVLayers(_NamedList):
    def __init__(self, values):
        super().__init__(values)
        self.active_index = 0
        self.active_render_index = 0

    @property
    def active(self):
        return self[self.active_index]

    @property
    def active_render(self):
        return self[self.active_render_index]

    def get(self, name):
        # Blender RNA lookups need not return the same Python wrapper object as
        # collection iteration. Recovery must resolve roles by stable name.
        found = super().get(name)
        return None if found is None else SimpleNamespace(name=found.name)


class _Nodes(_NamedList):
    def __init__(self, values):
        super().__init__(values)
        self.active = self[0]


class _ViewObjects(list):
    def __init__(self, values):
        super().__init__(values)
        self.active = self[0]


class _Object:
    def __init__(self, name, mesh, material):
        self.name = name
        self.data = mesh
        self.material_slots = (SimpleNamespace(material=material),)
        self.active_material_index = 0
        self._selected = False
        self.mode = "OBJECT"

    def select_get(self, *, view_layer=None):
        del view_layer
        return self._selected

    def select_set(self, value, *, view_layer=None):
        del view_layer
        self._selected = bool(value)

    def mode_set(self, mode):
        self.mode = mode


def _fixture():
    uv_a = SimpleNamespace(
        name="SourceUV",
        active_render=True,
        data=[SimpleNamespace(select=True, select_edge=False, pin_uv=True)],
    )
    uv_b = SimpleNamespace(
        name="Lightmap",
        active_render=False,
        data=[SimpleNamespace(select=False, select_edge=True, pin_uv=False)],
    )
    layers = _UVLayers((uv_a, uv_b))
    mesh = SimpleNamespace(uv_layers=layers)
    image_node = SimpleNamespace(name="Image Texture", select=True)
    principled = SimpleNamespace(name="Principled BSDF", select=False)
    nodes = _Nodes((image_node, principled))
    material = SimpleNamespace(node_tree=SimpleNamespace(nodes=nodes))
    first = _Object("First", mesh, material)
    second = _Object("Second", mesh, material)
    first._selected = True
    objects = _ViewObjects((first, second))
    scene = SimpleNamespace(
        objects=objects,
        render=SimpleNamespace(engine="BLENDER_EEVEE_NEXT"),
    )
    view_layer = SimpleNamespace(objects=objects)
    window = SimpleNamespace(scene=scene, view_layer=view_layer)
    area = SimpleNamespace(type="NODE_EDITOR", ui_type="ShaderNodeTree")
    context = SimpleNamespace(
        scene=scene,
        view_layer=view_layer,
        window=window,
        area=area,
        space_data=SimpleNamespace(edit_tree=material.node_tree),
    )
    return context, first, second, layers, nodes


class BlenderStateRecoveryTests(unittest.TestCase):
    def _mutate_every_transient_state(self, context, first, second, layers, nodes):
        context.scene.render.engine = "CYCLES"
        first.select_set(False)
        second.select_set(True)
        context.view_layer.objects.active = second
        second.mode = "EDIT"
        first.active_material_index = 4
        second.active_material_index = 3
        layers.active_index = 1
        layers.active_render_index = 1
        layers[0].data[0].select = False
        layers[0].data[0].select_edge = True
        layers[0].data[0].pin_uv = False
        nodes[0].select = False
        nodes[1].select = True
        nodes.active = nodes[1]
        context.window.scene = SimpleNamespace(name="Wrong Scene")
        context.window.view_layer = SimpleNamespace(name="Wrong View Layer")
        context.area.type = "IMAGE_EDITOR"
        context.area.ui_type = "IMAGE_EDITOR"

    def _assert_original_state(self, context, first, second, layers, nodes):
        self.assertEqual("BLENDER_EEVEE_NEXT", context.scene.render.engine)
        self.assertTrue(first.select_get())
        self.assertFalse(second.select_get())
        self.assertIs(first, context.view_layer.objects.active)
        self.assertEqual("OBJECT", first.mode)
        self.assertEqual("OBJECT", second.mode)
        self.assertEqual(0, first.active_material_index)
        self.assertEqual(0, second.active_material_index)
        self.assertEqual(0, layers.active_index)
        self.assertEqual(0, layers.active_render_index)
        self.assertTrue(layers[0].data[0].select)
        self.assertFalse(layers[0].data[0].select_edge)
        self.assertTrue(layers[0].data[0].pin_uv)
        self.assertTrue(nodes[0].select)
        self.assertFalse(nodes[1].select)
        self.assertIs(nodes[0], nodes.active)
        self.assertIs(context.scene, context.window.scene)
        self.assertIs(context.view_layer, context.window.view_layer)
        self.assertEqual("NODE_EDITOR", context.area.type)
        self.assertEqual("ShaderNodeTree", context.area.ui_type)

    def test_success_restores_artist_context(self):
        context, first, second, layers, nodes = _fixture()
        with preserve_blender_state(context):
            self._mutate_every_transient_state(
                context, first, second, layers, nodes
            )
        self._assert_original_state(context, first, second, layers, nodes)

    def test_failure_restores_artist_context_and_preserves_original_error(self):
        context, first, second, layers, nodes = _fixture()
        with self.assertRaisesRegex(RuntimeError, "injected generation failure"):
            with preserve_blender_state(context):
                self._mutate_every_transient_state(
                    context, first, second, layers, nodes
                )
                raise RuntimeError("injected generation failure")
        self._assert_original_state(context, first, second, layers, nodes)

    def test_newly_selected_object_is_deselected_during_restore(self):
        context, first, second, layers, nodes = _fixture()
        temporary = _Object("Temporary", first.data, first.material_slots[0].material)
        with preserve_blender_state(context):
            context.view_layer.objects.append(temporary)
            temporary.select_set(True)
            context.view_layer.objects.active = temporary
        self.assertFalse(temporary.select_get())
        self._assert_original_state(context, first, second, layers, nodes)


class Milestone093BoundaryTests(unittest.TestCase):
    def test_version_schema_and_acceptance_helper(self):
        manifest = (ROOT / "blender_manifest.toml").read_text(encoding="utf-8")
        properties = (ROOT / "properties.py").read_text(encoding="utf-8")
        helper = ROOT / "scripts" / "blender_acceptance_0_9_3.py"
        self.assertIn('version = "0.9.3"', manifest)
        self.assertIn("PROJECT_DATA_SCHEMA_VERSION = 5", properties)
        self.assertTrue(helper.is_file())
        source = helper.read_text(encoding="utf-8")
        self.assertIn("[PASS]", source)
        self.assertIn("[FAIL]", source)
        self.assertIn("[SUMMARY]", source)
        self.assertIn("[MANUAL BLENDER CHECKS", source)
        self.assertIn("except RuntimeError as error", source)
        self.assertIn("expected_failure", source)
        self.assertIn("injected texture-generation failure", source)
        self.assertIn("leaves no partial generated image or Blender data", source)
        self.assertIn("loaded {installed_version!r} from {manifest_path}", source)

    def test_production_operators_use_one_recovery_boundary(self):
        for relative in (
            "operators/images.py",
            "operators/output.py",
            "operators/uv.py",
        ):
            source = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIn("preserve_blender_state", source, relative)
        helper = (ROOT / "utils" / "failure_recovery.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("finally:", helper)


if __name__ == "__main__":
    unittest.main()
