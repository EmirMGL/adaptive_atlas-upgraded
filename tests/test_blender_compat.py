"""Compatibility tests for Blender's material-node API transition."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adaptive_atlas.utils.blender_compat import (
    ensure_material_node_tree,
    material_has_node_tree,
)


class _RemovedUseNodesMaterial:
    def __init__(self, tree):
        self.node_tree = tree

    @property
    def use_nodes(self):
        raise AssertionError("Blender 5+ compatibility must not read use_nodes")

    @use_nodes.setter
    def use_nodes(self, _value):
        raise AssertionError("Blender 5+ compatibility must not write use_nodes")


class BlenderMaterialCompatibilityTests(unittest.TestCase):
    @patch("adaptive_atlas.utils.blender_compat._blender_version", return_value=(4, 2, 0))
    def test_blender_4_enables_material_nodes(self, _version):
        tree = object()
        material = SimpleNamespace(use_nodes=False, node_tree=tree)

        self.assertIs(ensure_material_node_tree(material), tree)
        self.assertTrue(material.use_nodes)
        self.assertTrue(material_has_node_tree(material))

    @patch("adaptive_atlas.utils.blender_compat._blender_version", return_value=(5, 0, 0))
    def test_blender_5_avoids_deprecated_use_nodes(self, _version):
        tree = object()
        material = _RemovedUseNodesMaterial(tree)

        self.assertIs(ensure_material_node_tree(material), tree)
        self.assertTrue(material_has_node_tree(material))

    @patch("adaptive_atlas.utils.blender_compat._blender_version", return_value=(6, 0, 0))
    def test_blender_6_supports_removed_use_nodes(self, _version):
        material = SimpleNamespace(node_tree=object())

        self.assertIsNotNone(ensure_material_node_tree(material))
        self.assertTrue(material_has_node_tree(material))

    @patch("adaptive_atlas.utils.blender_compat._blender_version", return_value=(6, 0, 0))
    def test_missing_node_tree_remains_invalid(self, _version):
        material = SimpleNamespace(node_tree=None)

        self.assertIsNone(ensure_material_node_tree(material))
        self.assertFalse(material_has_node_tree(material))


if __name__ == "__main__":
    unittest.main()
