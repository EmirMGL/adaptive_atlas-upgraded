"""Milestone boundary regressions for Adaptive Atlas 0.4.1."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class MaterialAnalysisMilestoneTests(unittest.TestCase):
    def test_version_changes_without_persistent_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.4.1", manifest["version"])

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

    def test_material_scope_is_analysis_only(self):
        source = (REPOSITORY / "core" / "materials.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        self.assertIn("Read-only Principled material analysis", ast.get_docstring(tree))
        self.assertIn("analyze_object_materials", source)
        self.assertIn("analyze_participating_materials", source)
        self.assertNotIn("bpy.data.images.new", source)
        self.assertNotIn("bpy.data.materials.new", source)
        self.assertNotIn("bpy.ops.object.bake", source)

        for filename, marker in {
            "images.py": "implementation begins in Setup 10",
            "baking.py": "implementation begins in Setup 11",
        }.items():
            module = (REPOSITORY / "core" / filename).read_text(encoding="utf-8")
            module_tree = ast.parse(module)
            self.assertIn(marker, ast.get_docstring(module_tree))
            self.assertEqual(1, len(module_tree.body))

    def test_ui_exposes_read_only_material_diagnostics(self):
        source = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("analyze_object_materials", source)
        self.assertIn('text="Material Analysis"', source)
        self.assertNotIn("Generate Atlas Textures", source)
        self.assertNotIn("Generate Selected Maps", source)

    def test_blender_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_4_1.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("analyze_object_materials", helper)
        self.assertNotIn("bpy.ops.object.bake", helper)


if __name__ == "__main__":
    unittest.main()
