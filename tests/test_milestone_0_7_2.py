"""Combined milestone-boundary checks for Adaptive Atlas 0.7.0–0.7.2."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class Combined072MilestoneTests(unittest.TestCase):
    def test_final_version_and_schema(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.9.3", manifest["version"])
        properties = ast.parse(
            (REPOSITORY / "properties.py").read_text(encoding="utf-8")
        )
        schema = next(
            node.value.value
            for node in properties.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "PROJECT_DATA_SCHEMA_VERSION"
                for target in node.targets
            )
        )
        self.assertEqual(5, schema)

    def test_secondary_channels_and_orm_are_in_the_shared_backend(self):
        baking = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        materials = (REPOSITORY / "core" / "materials.py").read_text(encoding="utf-8")
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        for channel in ("AO", "EMISSION", "ALPHA"):
            self.assertIn(f'"{channel}": TransferChannelDefinition', baking)
        self.assertIn("AMBIENT_OCCLUSION", materials)
        self.assertIn("AO_SOURCE_MISSING", materials)
        self.assertIn("BSDF_TRANSPARENT", materials)
        self.assertIn("MIX_SHADER", materials)
        self.assertIn("compose_orm_atlas", baking)
        self.assertIn("ORM_SOURCE_CHANNELS", baking)
        self.assertIn('text="PACKED MAPS"', ui)
        self.assertNotIn("bpy.ops.object.bake", baking)

    def test_combined_blender_helper_has_machine_readable_results(self):
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_7_2.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("0.7.0 — CHECKPOINT E", helper)
        self.assertIn("0.7.1 — SECONDARY CHANNELS", helper)
        self.assertIn("0.7.2 — OPTIONAL ORM PACKING", helper)
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)
        self.assertIn("save_generated_maps", helper)
        self.assertIn("create_output_objects", helper)
        self.assertIn("R=AO, G=Roughness, B=Metallic", helper)


if __name__ == "__main__":
    unittest.main()
