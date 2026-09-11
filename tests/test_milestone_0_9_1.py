"""Shortcut-only production workflow regressions for Adaptive Atlas 0.9.1."""

import ast
from pathlib import Path
import tomllib
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]


class Milestone091BoundaryTests(unittest.TestCase):
    def test_version_schema_and_acceptance_helper(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.9.1", manifest["version"])
        tree = ast.parse((REPOSITORY / "properties.py").read_text(encoding="utf-8"))
        schema = next(
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "PROJECT_DATA_SCHEMA_VERSION"
                for target in node.targets
            )
        )
        self.assertEqual(5, schema)
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_9_1.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn('"ADAPTIVE_ATLAS_OT_lock_all_existing"', helper)
        self.assertIn('"ADAPTIVE_ATLAS_OT_pack_new_only"', helper)
        self.assertIn('"ADAPTIVE_ATLAS_OT_repack_unlocked"', helper)
        self.assertIn('"ADAPTIVE_ATLAS_OT_quick_pie"', helper)
        self.assertIn("constants.ATLAS_SIZE_OPTIONS[0]", helper)
        self.assertNotIn("project.atlas_size = 256", helper)
        self.assertNotIn("Regenerate Selected", helper)
        self.assertNotIn("Regenerate Changed", helper)

    def test_quick_pie_is_shortcut_only(self):
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        layout = (REPOSITORY / "editor" / "layout.py").read_text(encoding="utf-8")
        canvas = (REPOSITORY / "operators" / "canvas.py").read_text(encoding="utf-8")

        self.assertIn("class ADAPTIVEATLAS_OT_quick_pie", ui)
        self.assertIn('bl_idname = "adaptive_atlas.quick_pie"', ui)
        self.assertIn("class ADAPTIVEATLAS_MT_quick_pie", ui)
        self.assertNotIn("Quick Pie [Alt+D]", ui)
        self.assertNotIn("QUICK_PIE", layout)
        self.assertNotIn("QUICK_PIE", canvas)
        self.assertNotIn("Quick Pie [Alt+D]", canvas)

    def test_quick_pie_uses_existing_atlas_actions(self):
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        for class_name in (
            "ADAPTIVEATLAS_MT_quick_pie",
            "ADAPTIVEATLAS_MT_edit_pie",
            "ADAPTIVEATLAS_MT_layout_pie",
            "ADAPTIVEATLAS_MT_production_pie",
        ):
            self.assertIn(f"class {class_name}", ui)
        for operator in (
            '"adaptive_atlas.canvas_action"',
            '"adaptive_atlas.validate"',
            '"adaptive_atlas.lock_all_existing"',
            '"adaptive_atlas.pack_new_only"',
            '"adaptive_atlas.repack_unlocked"',
            '"adaptive_atlas.atlas_history"',
        ):
            self.assertIn(operator, ui)
        self.assertIn('text="Atlas Undo [Alt+E]"', ui)
        self.assertIn('text="Atlas Redo [Alt+R]"', ui)
        self.assertNotIn("COMPLETE PREFLIGHT", ui)

    def test_shortcuts_use_conflict_winning_object_mode_addon_keymap(self):
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('name="Object Mode"', ui)
        self.assertIn('space_type="EMPTY"', ui)
        self.assertIn('"adaptive_atlas.quick_pie"', ui)
        self.assertIn('type="D"', ui)
        self.assertIn('type="E"', ui)
        self.assertIn('type="R"', ui)
        self.assertGreaterEqual(ui.count("head=True"), 3)
        self.assertIn("register_keymaps()", ui)
        self.assertIn("unregister_keymaps()", ui)
        self.assertIn("_remove_stale_addon_shortcuts", ui)

    def test_unwanted_regeneration_controls_and_backend_are_absent(self):
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        baking = (REPOSITORY / "core" / "baking.py").read_text(encoding="utf-8")
        images = (REPOSITORY / "core" / "images.py").read_text(encoding="utf-8")
        image_operators = (
            REPOSITORY / "operators" / "images.py"
        ).read_text(encoding="utf-8")
        for source in (ui, baking, images, image_operators):
            self.assertNotIn("Regenerate Selected", source)
            self.assertNotIn("Regenerate Changed", source)
        self.assertNotIn("generation_scope", baking)
        self.assertNotIn("generation_scope", image_operators)
        self.assertNotIn("TRANSFER_RECORDS_IMAGE_KEY", images)
        self.assertEqual(1, ui.count('text="Generate Atlas Textures"'))

    def test_production_workflow_is_not_a_permanent_n_panel_section(self):
        ui = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        tree = ast.parse(ui)
        panel = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name == "ADAPTIVEATLAS_PT_main"
        )
        panel_draw = next(
            node for node in panel.body
            if isinstance(node, ast.FunctionDef) and node.name == "draw"
        )
        panel_source = ast.get_source_segment(ui, panel_draw)
        self.assertNotIn("Production Workflow", panel_source)
        self.assertNotIn("Lock All Existing", panel_source)
        self.assertNotIn("Pack New Only", panel_source)
        self.assertNotIn("Repack Unlocked", panel_source)


if __name__ == "__main__":
    unittest.main()
