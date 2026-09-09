"""Milestone-boundary regressions for Adaptive Atlas 0.6.1."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class FinalMaterialMilestoneTests(unittest.TestCase):
    def test_version_changes_directly_to_061_without_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.6.1", manifest["version"])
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

    def test_final_material_backend_is_narrow_and_uses_existing_image_identity(self):
        source = (REPOSITORY / "core" / "final_material.py").read_text(encoding="utf-8")
        self.assertIn('FINAL_MATERIAL_NAME = "MAT_AdaptiveAtlas"', source)
        self.assertIn('CORE_MATERIAL_CHANNELS = (', source)
        self.assertIn('"BASE_COLOR"', source)
        self.assertIn('"ROUGHNESS"', source)
        self.assertIn('"METALLIC"', source)
        self.assertIn('"NORMAL"', source)
        self.assertIn("current_generated_destination_issue", source)
        self.assertIn('nodes.new("ShaderNodeUVMap")', source)
        self.assertIn('nodes.new("ShaderNodeBsdfPrincipled")', source)
        self.assertIn('nodes.new("ShaderNodeNormalMap")', source)
        self.assertIn("ADAPTIVE_ATLAS_UV_NAME", source)
        self.assertNotIn("AdaptiveAtlas_Output", source)
        self.assertNotIn('"ORM"', source)
        self.assertNotIn("bpy.ops", source)

    def test_operator_and_ui_expose_final_material_without_output_objects(self):
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("ADAPTIVEATLAS_OT_create_final_material", operators)
        self.assertIn('"adaptive_atlas.create_final_material"', operators)
        self.assertIn("create_final_atlas_material", operators)
        self.assertIn('text="Create Final Atlas Material"', ui)
        self.assertNotIn("AdaptiveAtlas_Output", operators)
        self.assertNotIn("AdaptiveAtlas_Output", ui)

    def test_blender_acceptance_helper_has_distinct_060_and_061_sections(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_6_1.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("CHECKPOINT D — Core PBR Atlas", helper)
        self.assertIn("0.6.1 — Final Atlas Material", helper)
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("generate_atlas_textures", helper)
        self.assertIn('channels=("BASE_COLOR", "ROUGHNESS", "METALLIC", "NORMAL")', helper)
        self.assertIn("create_final_atlas_material", helper)
        self.assertIn("ShaderNodeUVMap", helper)
        self.assertIn("ShaderNodeNormalMap", helper)
        self.assertIn("representation_matched_pixels", helper)
        self.assertIn("same_rna", helper)
        self.assertIn("preserved_final", helper)
        self.assertNotIn("AdaptiveAtlas_Output", helper)


if __name__ == "__main__":
    unittest.main()
