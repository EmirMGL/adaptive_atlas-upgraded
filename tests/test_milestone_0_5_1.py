"""Milestone-boundary regressions for Adaptive Atlas 0.5.1 Roughness."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class RoughnessMilestoneTests(unittest.TestCase):
    def test_version_changes_without_persistent_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.5.1", manifest["version"])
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

    def test_transfer_backend_supports_exactly_base_color_and_roughness(self):
        source = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        self.assertIn("Base Color and Roughness share this one transfer backend", ast.get_docstring(tree))
        self.assertIn('"ROUGHNESS": TransferChannelDefinition', source)
        self.assertIn("inspect_roughness_transfer", source)
        self.assertIn("build_roughness_transfer_plans", source)
        self.assertIn("generate_roughness_atlas", source)
        self.assertIn("generate_atlas_textures", source)
        self.assertNotIn('"METALLIC": TransferChannelDefinition', source)
        self.assertNotIn('"NORMAL": TransferChannelDefinition', source)
        self.assertNotIn('"AO": TransferChannelDefinition', source)
        self.assertNotIn("bpy.ops.object.bake", source)

    def test_operator_generates_enabled_supported_maps_and_keeps_later_outputs_absent(self):
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("generate_atlas_textures", operators)
        self.assertIn("inspect_selected_texture_transfers", operators)
        self.assertIn("output_roughness", operators)
        self.assertIn("Missing Texture Sources", operators)
        self.assertIn("project.output_base_color or project.output_roughness", ui)
        self.assertIn('text="Save Generated Maps"', ui)
        self.assertIn('"adaptive_atlas.save_generated_map"', ui)
        self.assertIn("save_generated_maps", operators)
        self.assertIn("save_generated_map", operators)
        self.assertNotIn('text="PACKED MAPS"', ui)
        self.assertNotIn('text="ORM"', ui)
        self.assertNotIn("save_roughness_atlas", operators)

    def test_blender_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_5_1.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("generate_atlas_textures", helper)
        self.assertIn('(\"BASE_COLOR\", \"ROUGHNESS\")', helper)
        self.assertIn("colorspace_settings.is_data", helper)
        self.assertIn("allow_missing_sources=True", helper)
        self.assertIn("representation_matched_pixels", helper)
        self.assertIn("Save Generated Maps saves current Base Color/Roughness", helper)
        self.assertNotIn("bpy.ops.object.bake", helper)


if __name__ == "__main__":
    unittest.main()
