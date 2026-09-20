"""Milestone-boundary regressions for Adaptive Atlas 0.5.3 Normal."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class NormalMilestoneTests(unittest.TestCase):
    def test_version_changes_without_persistent_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("1.0.0", manifest["version"])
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

    def test_backend_supports_tangent_normal_but_no_later_channels(self):
        source = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        docstring = ast.get_docstring(tree)
        self.assertIn(
            "Base Color, Roughness, Metallic, and tangent-space Normal",
            docstring,
        )
        self.assertIn('"NORMAL": TransferChannelDefinition', source)
        self.assertIn("inspect_normal_transfer", source)
        self.assertIn("build_normal_transfer_plans", source)
        self.assertIn("resample_tangent_normal_rgba", source)
        self.assertIn("generate_normal_atlas", source)
        self.assertIn('"AO": TransferChannelDefinition', source)
        self.assertIn('"EMISSION": TransferChannelDefinition', source)
        self.assertIn('"ALPHA": TransferChannelDefinition', source)
        self.assertNotIn("bpy.ops.object.bake", source)

    def test_operator_and_ui_enable_normal_transfer(self):
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("CHANNEL_DEFINITIONS", operators)
        self.assertIn("enabled image-backed channels", operators)
        self.assertIn("definition.property_name", ui)
        self.assertIn("column.separator(factor=0.12)", ui)
        self.assertIn('text="PACKED MAPS"', ui)
        self.assertIn('orm_control.output_id = "ORM"', ui)

    def test_blender_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_5_3.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("ShaderNodeNormalMap", helper)
        self.assertIn("ShaderNodeBump", helper)
        self.assertIn("DIRECT_IMAGE", helper)
        self.assertIn("DIRECT_IMAGE_VIA_BUMP", helper)
        self.assertIn("NORMAL_MAP_VIA_BUMP", helper)
        self.assertIn("BUMP_HEIGHT_PROCESSING_UNSUPPORTED", helper)
        self.assertIn("generate_atlas_textures", helper)
        self.assertIn('("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL")', helper)
        self.assertIn("allow_missing_sources=True", helper)
        self.assertIn("colorspace_settings.is_data", helper)
        self.assertIn("mirrored", helper.casefold())
        self.assertNotIn("bpy.ops.object.bake", helper)


if __name__ == "__main__":
    unittest.main()
