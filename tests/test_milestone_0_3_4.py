"""Milestone-level checks for Adaptive Atlas 0.3.4 regeneration safety."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class UVRegenerationMilestoneTests(unittest.TestCase):
    def test_software_version_changes_without_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("1.0.0", manifest["version"])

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
        self.assertEqual(5, schema_value)

    def test_blender_acceptance_helper_has_machine_readable_results(self):
        helper = (
            REPOSITORY / "scripts" / "blender_acceptance_0_3_4.py"
        ).read_text(encoding="utf-8")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)


if __name__ == "__main__":
    unittest.main()
