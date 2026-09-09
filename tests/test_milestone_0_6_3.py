"""Milestone-boundary regressions for Adaptive Atlas 0.6.3."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class TextureOutputMilestoneTests(unittest.TestCase):
    def test_version_changes_to_063_without_project_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.6.3", manifest["version"])
        tree = ast.parse((REPOSITORY / "properties.py").read_text(encoding="utf-8"))
        schema_value = next(
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "PROJECT_DATA_SCHEMA_VERSION"
                for target in node.targets
            )
            and isinstance(node.value, ast.Constant)
        )
        self.assertEqual(5, schema_value)

    def test_scope_contains_output_management_but_not_later_channels(self):
        properties = (REPOSITORY / "properties.py").read_text(encoding="utf-8")
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        baking = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        self.assertIn("output_overwrite_policy", properties)
        self.assertIn("output_base_color_filename", properties)
        self.assertIn("output_normal_format", properties)
        self.assertIn("validate_texture_output", baking)
        self.assertIn("unsaved_generated_channels", baking)
        self.assertIn("confirmed_overwrite", operators)
        self.assertIn("Unsaved generated Atlas images", operators)
        self.assertNotIn("def generate_orm", baking)
        self.assertNotIn("def generate_emission", baking)
        self.assertNotIn("def generate_alpha", baking)

    def test_acceptance_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_6_3.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("0.6.3 — Texture Output Management", helper)
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertNotIn("import adaptive_atlas", helper)
        self.assertIn('type(live_scene.adaptive_atlas).__module__', helper)
        self.assertIn('importlib.import_module(f"{package_name}.core.baking")', helper)
        self.assertIn("validate_texture_output", helper)
        self.assertIn("overwrite=True", helper)
        self.assertIn("source or unrelated", helper)


if __name__ == "__main__":
    unittest.main()
