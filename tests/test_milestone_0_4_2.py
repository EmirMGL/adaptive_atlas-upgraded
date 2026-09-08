"""Milestone boundary regressions for Adaptive Atlas 0.4.2."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class AtlasImageMilestoneTests(unittest.TestCase):
    def test_version_and_persisted_output_schema(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.4.2", manifest["version"])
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
        for field in (
            "output_base_color",
            "output_roughness",
            "output_metallic",
            "output_normal",
            "output_ao",
            "output_emission",
            "output_alpha",
            "packed_orm",
        ):
            self.assertIn(field, source)

    def test_image_scope_stops_before_texture_transfer(self):
        source = (REPOSITORY / "core" / "images.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        self.assertIn("destination-image planning and creation", ast.get_docstring(tree).lower())
        self.assertIn("create_destination_images", source)
        self.assertIn("build_atlas_image_plan", source)
        self.assertNotIn("bpy.ops.object.bake", source)
        self.assertNotIn("pixels.foreach_set", source)
        self.assertNotIn("image.pixels", source)
        baking = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        self.assertIn("implementation begins in Setup 11", baking)

    def test_ui_uses_lit_channel_buttons(self):
        source = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('text="OUTPUT MAPS"', source)
        self.assertIn('text="PACKED MAPS"', source)
        self.assertIn("depress=active", source)
        self.assertIn("depress=orm_active", source)
        self.assertIn('text="Create Destination Images"', source)
        self.assertNotIn("Generate Atlas Textures", source)
        self.assertNotIn("Generate Selected Maps", source)

    def test_blender_helper_is_self_contained_and_separates_manual_checks(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_4_2.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("create_destination_images", helper)
        self.assertNotIn("bpy.ops.object.bake", helper)


if __name__ == "__main__":
    unittest.main()
