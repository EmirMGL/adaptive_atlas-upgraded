"""Checkpoint C regressions retained through Adaptive Atlas 0.5.3."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class FirstRealTextureAtlasCheckpointTests(unittest.TestCase):
    def test_version_changes_without_persistent_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.9.2", manifest["version"])
        source = (REPOSITORY / "properties.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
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

    def test_partial_generation_requires_explicit_confirmation(self):
        baking = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        self.assertIn("MissingBaseColorSource", baking)
        self.assertIn("inspect_base_color_transfer", baking)
        self.assertIn("allow_missing_sources", baking)
        self.assertIn("confirmation_required=True", baking)
        self.assertIn("invoke_props_dialog", operators)
        self.assertIn("Continue with available sources?", operators)
        self.assertIn('confirm_text="Continue"', operators)
        self.assertIn("cancel_default=True", operators)
        self.assertIn("issue.display_message", operators)

    def test_base_color_checkpoint_remains_supported_alongside_later_outputs(self):
        baking = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("save_base_color_atlas", baking)
        self.assertIn('text="Save Generated Maps"', ui)
        self.assertIn('text="PACKED MAPS"', ui)
        self.assertIn('orm_control.output_id = "ORM"', ui)
        self.assertIn("generate_roughness_atlas", baking)
        self.assertIn("MetallicTransfer", baking)
        self.assertIn("NormalTransfer", baking)
        self.assertNotIn("bpy.ops.object.bake", baking)

    def test_blender_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_5_0.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("allow_missing_sources=True", helper)
        self.assertIn("confirmation_required", helper)
        self.assertIn("save_base_color_atlas", helper)
        self.assertIn("Path(saved.filepath).is_file()", helper)
        self.assertNotIn("bpy.ops.object.bake", helper)


if __name__ == "__main__":
    unittest.main()
