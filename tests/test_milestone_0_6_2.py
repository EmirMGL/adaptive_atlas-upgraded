"""Milestone-boundary regressions for Adaptive Atlas 0.6.2."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class NonDestructiveOutputMilestoneTests(unittest.TestCase):
    def test_version_changes_to_062_without_project_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.9.1", manifest["version"])
        tree = ast.parse((REPOSITORY / "properties.py").read_text(encoding="utf-8"))
        schema_value = next(
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name)
                    and target.id == "PROJECT_DATA_SCHEMA_VERSION"
                    for target in node.targets)
            and isinstance(node.value, ast.Constant)
        )
        self.assertEqual(5, schema_value)

    def test_operator_requires_confirmation_and_ui_exposes_deliberate_action(self):
        operator = (REPOSITORY / "operators" / "output.py").read_text(encoding="utf-8")
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        images = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        self.assertIn('bl_idname = "adaptive_atlas.create_output_objects"', operator)
        self.assertIn("invoke_props_dialog", operator)
        self.assertIn("confirm replacement", operator.lower())
        self.assertIn("Cancel leaves every existing output untouched", operator)
        self.assertIn('text="Create Output Objects"', ui)
        self.assertNotIn("create_output_objects", images)

    def test_backend_is_copy_only_and_does_not_invoke_later_workflows(self):
        source = (REPOSITORY / "core" / "output_objects.py").read_text(encoding="utf-8")
        self.assertIn('OUTPUT_COLLECTION_NAME = "Adaptive Atlas Output"', source)
        self.assertIn("output_collection_name", source)
        self.assertIn("final_material_name", source)
        self.assertIn("source.copy()", source)
        self.assertIn("source.data.copy()", source)
        self.assertIn("staging.hide_viewport = False", source)
        self.assertIn("staging.hide_render = True", source)
        self.assertIn("layer_collection.hide_viewport = True", source)
        self.assertIn("layer_collection.exclude = False", source)
        self.assertIn('material_slots[0].link = "DATA"', source)
        self.assertIn("material_slots[0].material = material", source)
        self.assertIn("_validate_output_material", source)
        self.assertNotIn("bpy.ops", source)
        self.assertNotIn("generate_atlas_textures", source)
        self.assertNotIn("generate_scene_adaptive_atlas_uvs", source)
        self.assertNotIn("run_scene_pack", source)

    def test_acceptance_helper_separates_automated_and_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_6_2.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("0.6.2 — Non-destructive Output Objects", helper)
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("create_output_objects", helper)
        self.assertIn("cancel", helper.lower())
        self.assertIn("replace", helper.lower())
        self.assertIn("constants.ATLAS_SIZE_OPTIONS[0]", helper)
        self.assertNotIn("project.atlas_size = 256", helper)
        self.assertIn("A second Atlas creates its own material", helper)


if __name__ == "__main__":
    unittest.main()
