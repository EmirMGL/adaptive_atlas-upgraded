"""Comprehensive preflight regressions for Adaptive Atlas 0.9.2."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from adaptive_atlas.core.allocation_models import AllocationRequest
from adaptive_atlas.core.allocator import HierarchicalAtlasAllocator
from adaptive_atlas.core.uv_generation import (
    UVGenerationError,
    validate_object_adaptive_atlas_uv,
)
from adaptive_atlas.editor.preflight import (
    PREFLIGHT_CATEGORIES,
    format_complete_preflight,
    run_complete_preflight,
)
from adaptive_atlas.tests.test_base_color_transfer import _Image, _Images, _object


def _project(directory, allocator):
    return SimpleNamespace(
        atlas_name="PreflightAtlas",
        atlas_size=512,
        default_cell_size=128,
        minimum_region_size=32,
        initialized=True,
        region_state_version=1,
        region_state_json=allocator.to_json(),
        output_directory=str(directory),
        output_overwrite_policy="CONFIRM",
        output_base_color=True,
        output_roughness=False,
        output_metallic=False,
        output_normal=False,
        output_ao=False,
        output_emission=False,
        output_alpha=False,
        output_base_color_filename="",
        output_base_color_format="PNG",
        packed_orm=False,
    )


def _fixture(directory, *, stale_uv=False, source_size=4):
    allocator = HierarchicalAtlasAllocator(512, 32, 128)
    allocation = allocator.allocate(AllocationRequest("owner-Crate", 128))
    rectangle = allocation.allocation
    image = _Image("Source", source_size, source_size)
    obj = _object(
        "Crate",
        image,
        x=rectangle.x,
        y=rectangle.y,
        size=rectangle.width,
        atlas_size=512,
        stale_uv=stale_uv,
    )
    data = obj.adaptive_atlas
    data.assigned_region_id = rectangle.region_id
    data.requested_resolution = 128
    data.allocation_mode = "AUTO"
    data.locked = False
    project = _project(directory, allocator)
    return SimpleNamespace(adaptive_atlas=project, objects=[obj]), obj, _Images(image)


class CompletePreflightTests(unittest.TestCase):
    def test_valid_generation_report_uses_all_existing_subsystems_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            scene, obj, images = _fixture(directory)
            hierarchy_before = scene.adaptive_atlas.region_state_json
            uv_before = tuple(tuple(item.vector) for item in obj.data.uv_layers[1].uv)
            image_names_before = tuple(images.items)

            report = run_complete_preflight(scene, images)

            self.assertTrue(report.valid, format_complete_preflight(report))
            self.assertEqual(1, report.participating_count)
            self.assertEqual(1, report.allocated_count)
            self.assertEqual(("BASE_COLOR",), report.required_channels)
            self.assertFalse(report.confirmation_required)
            self.assertEqual(hierarchy_before, scene.adaptive_atlas.region_state_json)
            self.assertEqual(
                uv_before,
                tuple(tuple(item.vector) for item in obj.data.uv_layers[1].uv),
            )
            self.assertEqual(image_names_before, tuple(images.items))

    def test_export_requires_current_generated_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            scene, _obj, images = _fixture(directory)
            generation = run_complete_preflight(scene, images, phase="GENERATION")
            export = run_complete_preflight(scene, images, phase="EXPORT")

            self.assertTrue(generation.valid)
            self.assertFalse(export.valid)
            self.assertTrue(any(
                issue.category == "IMAGE"
                and issue.code == "OUTPUT_STATUS"
                and issue.severity == "ERROR"
                for issue in export.issues
            ))

    def test_report_collects_project_object_material_image_and_uv_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            scene, obj, images = _fixture(directory, stale_uv=True, source_size=0)
            scene.adaptive_atlas.output_directory = ""
            obj.adaptive_atlas.allocation_id = ""
            texture = next(
                node
                for node in obj.material_slots[0].material.node_tree.nodes
                if node.type == "TEX_IMAGE"
            )
            texture.projection = "BOX"

            report = run_complete_preflight(scene, images)
            categories = {issue.category for issue in report.issues}

            self.assertFalse(report.valid)
            self.assertTrue({"PROJECT", "ALLOCATION", "OBJECT", "MATERIAL", "IMAGE", "UV"}.issubset(categories))
            self.assertGreaterEqual(len(report.errors), 4)
            self.assertTrue(report.confirmation_required)
            self.assertEqual(PREFLIGHT_CATEGORIES, tuple(PREFLIGHT_CATEGORIES))

    def test_outside_source_uv_is_a_blocking_complete_preflight_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            scene, obj, images = _fixture(directory)
            obj.data.uv_layers[0].uv[0].vector = (-0.1, 0.0)

            report = run_complete_preflight(scene, images)

            self.assertFalse(report.valid)
            self.assertTrue(any(
                issue.code == "OUTSIDE_01" and issue.severity == "ERROR"
                for issue in report.issues
            ))

    def test_generated_uv_validator_reports_stale_data_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            _scene, obj, _images = _fixture(directory, stale_uv=True)
            before = tuple(tuple(item.vector) for item in obj.data.uv_layers[1].uv)

            with self.assertRaisesRegex(UVGenerationError, "does not match"):
                validate_object_adaptive_atlas_uv(obj, 512)

            self.assertEqual(
                before,
                tuple(tuple(item.vector) for item in obj.data.uv_layers[1].uv),
            )

    def test_unreadable_source_pixels_fail_before_texture_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            scene, _obj, images = _fixture(directory)
            images.get("Source").pixels.clear()

            report = run_complete_preflight(scene, images)

            self.assertFalse(report.valid)
            self.assertTrue(any(
                issue.category == "IMAGE"
                and issue.code == "SOURCE_IMAGE_UNREADABLE"
                for issue in report.errors
            ))


class Milestone092BoundaryTests(unittest.TestCase):
    def test_version_schema_operator_and_acceptance_helper(self):
        import ast
        import tomllib

        repository = Path(__file__).resolve().parents[1]
        manifest = tomllib.loads(
            (repository / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.9.3", manifest["version"])
        tree = ast.parse((repository / "properties.py").read_text(encoding="utf-8"))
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
        operators = (repository / "operators" / "images.py").read_text(encoding="utf-8")
        self.assertIn('bl_idname = "adaptive_atlas.complete_preflight"', operators)
        helper_path = repository / "scripts" / "blender_acceptance_0_9_2.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn('"ADAPTIVE_ATLAS_OT_complete_preflight"', helper)
        self.assertNotIn('resolver("ADAPTIVEATLAS_OT_complete_preflight"', helper)


if __name__ == "__main__":
    unittest.main()
