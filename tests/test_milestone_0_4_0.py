"""Checkpoint B regressions for Adaptive Atlas 0.4.0."""

import ast
from pathlib import Path
import tomllib
import unittest

from adaptive_atlas.core.uv_generation import map_uv_coordinates_to_region


REPOSITORY = Path(__file__).resolve().parents[1]


class StableUVAtlasCheckpointTests(unittest.TestCase):
    def test_checkpoint_version_does_not_change_persistent_schema(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.4.0", manifest["version"])

        properties_tree = ast.parse(
            (REPOSITORY / "properties.py").read_text(encoding="utf-8")
        )
        schema_value = next(
            node.value.value
            for node in properties_tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "PROJECT_DATA_SCHEMA_VERSION"
                for target in node.targets
            )
            and isinstance(node.value, ast.Constant)
        )
        self.assertEqual(4, schema_value)

    def test_complete_source_tile_maps_exactly_at_every_checkpoint_size(self):
        source = ((0.0, 0.0), (0.5, 0.5), (1.0, 1.0))
        for size, x, y in (
            (512, 0, 512),
            (256, 512, 512),
            (128, 768, 512),
            (64, 896, 512),
            (32, 960, 512),
        ):
            with self.subTest(size=size, x=x, y=y):
                minimum = (x / 1024.0, y / 1024.0)
                maximum = ((x + size) / 1024.0, (y + size) / 1024.0)
                center = (
                    (minimum[0] + maximum[0]) / 2.0,
                    (minimum[1] + maximum[1]) / 2.0,
                )
                self.assertEqual(
                    (minimum, center, maximum),
                    map_uv_coordinates_to_region(
                        source,
                        atlas_size=1024,
                        region_x=x,
                        region_y=y,
                        region_size=size,
                    ),
                )

    def test_blender_helper_is_checkpoint_scoped_and_machine_readable(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_4_0.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("bpy.data.images", helper)
        self.assertIn("bpy.data.materials", helper)
        self.assertNotIn("images.new", helper)
        self.assertNotIn("materials.new", helper)
        self.assertIn("get_rna_type()", helper)
        self.assertNotIn('hasattr(bpy.types, "ADAPTIVEATLAS_OT_', helper)
        self.assertIn("invalid_source_before_generation", helper)

    def test_future_material_image_and_baking_boundaries_remain_empty(self):
        expected_markers = {
            "materials.py": "implementation begins in Setup 9",
            "images.py": "implementation begins in Setup 10",
            "baking.py": "implementation begins in Setup 11",
        }
        for filename, marker in expected_markers.items():
            with self.subTest(filename=filename):
                module = (REPOSITORY / "core" / filename).read_text(encoding="utf-8")
                tree = ast.parse(module)
                self.assertIn(marker, ast.get_docstring(tree))
                self.assertEqual(1, len(tree.body))
                self.assertIsInstance(tree.body[0], ast.Expr)


if __name__ == "__main__":
    unittest.main()
