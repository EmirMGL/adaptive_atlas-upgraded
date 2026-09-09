"""Metallic milestone regressions retained through Adaptive Atlas 0.5.3."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class MetallicMilestoneTests(unittest.TestCase):
    def test_version_changes_without_persistent_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.5.3", manifest["version"])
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

    def test_transfer_backend_supports_metallic_but_no_later_channels(self):
        source = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        self.assertIn(
            "Base Color, Roughness, Metallic, and tangent-space Normal",
            ast.get_docstring(tree),
        )
        self.assertIn('"METALLIC": TransferChannelDefinition', source)
        self.assertIn("inspect_metallic_transfer", source)
        self.assertIn("build_metallic_transfer_plans", source)
        self.assertIn("generate_metallic_atlas", source)
        self.assertIn('"NORMAL": TransferChannelDefinition', source)
        self.assertNotIn('"AO": TransferChannelDefinition', source)
        self.assertNotIn("bpy.ops.object.bake", source)

    def test_operator_and_compact_save_ui_include_metallic(self):
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('(\"METALLIC\", \"output_metallic\")', operators)
        self.assertIn("Base Color, Roughness, Metallic, and tangent-space Normal", operators)
        self.assertIn("project.output_metallic", ui)
        self.assertIn("row.split(factor=0.85", ui)
        self.assertIn("split(factor=1.0 / 3.0", ui)
        self.assertIn('text=""', ui)
        self.assertIn('icon="FILE_TICK"', ui)
        self.assertNotIn('text="Save",\n            icon="FILE_TICK"', ui)
        self.assertIn('text="Save Generated Maps"', ui)
        self.assertNotIn('text="PACKED MAPS"', ui)
        self.assertNotIn('text="ORM"', ui)

    def test_blender_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_5_2.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("generate_atlas_textures", helper)
        self.assertIn('(\"BASE_COLOR\", \"ROUGHNESS\", \"METALLIC\")', helper)
        self.assertIn("colorspace_settings.is_data", helper)
        self.assertIn("allow_missing_sources=True", helper)
        self.assertIn("representation_matched_pixels", helper)
        self.assertIn("Save Generated Maps saves current Base Color/Roughness/Metallic", helper)
        self.assertNotIn("bpy.ops.object.bake", helper)


if __name__ == "__main__":
    unittest.main()
