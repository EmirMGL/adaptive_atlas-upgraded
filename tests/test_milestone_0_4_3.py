"""Base Color milestone regressions retained through Adaptive Atlas 0.5.1."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class BaseColorTransferMilestoneTests(unittest.TestCase):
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

    def test_direct_base_color_transfer_remains_available(self):
        source = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        self.assertIn("Base Color image transfer", ast.get_docstring(tree))
        self.assertIn("resample_rgba_bilinear", source)
        self.assertIn("build_base_color_transfer_plans", source)
        self.assertIn("AdaptiveAtlasUV", source)
        self.assertIn("generate_base_color_atlas", source)
        self.assertNotIn("bpy.ops.object.bake", source)
        self.assertIn("generate_roughness_atlas", source)
        self.assertNotIn("MetallicTransfer", source)
        self.assertNotIn("NormalTransfer", source)
        self.assertNotIn("save_render", source)
        self.assertNotIn(".save(", source)

    def test_ui_and_operator_use_generation_terminology(self):
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        self.assertIn('text="Generate Atlas Textures"', ui)
        self.assertIn('bl_idname = "adaptive_atlas.generate_atlas_textures"', operators)
        self.assertIn("generate_atlas_textures", operators)

    def test_blender_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_4_3.py"
        helper = helper_path.read_text(encoding="utf-8")
        constants_source = (REPOSITORY / "core" / "constants.py").read_text(
            encoding="utf-8"
        )
        constants_tree = ast.parse(constants_source)
        atlas_sizes = next(
            tuple(element.value for element in node.value.elts)
            for node in constants_tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "ATLAS_SIZE_OPTIONS"
                for target in node.targets
            )
            and isinstance(node.value, ast.Tuple)
        )
        compile(helper, str(helper_path), "exec")
        self.assertEqual(512, min(atlas_sizes))
        self.assertNotIn(256, atlas_sizes)
        self.assertIn(
            "project.atlas_size = constants.ATLAS_SIZE_OPTIONS[0]",
            helper,
        )
        self.assertIn("atlas_size = int(project.atlas_size)", helper)
        self.assertNotIn("project.atlas_size = 256", helper)
        self.assertIn("stored_reference_pixels", helper)
        self.assertIn('float_buffer=bool(getattr(template, "is_float", False))', helper)
        self.assertIn("all(difference <= 1.0e-6", helper)
        self.assertIn("max delta=", helper)
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("generate_base_color_atlas", helper)
        self.assertIn("smaller", helper)
        self.assertIn("equal", helper)
        self.assertIn("larger", helper)
        self.assertNotIn("bpy.ops.object.bake", helper)


if __name__ == "__main__":
    unittest.main()
