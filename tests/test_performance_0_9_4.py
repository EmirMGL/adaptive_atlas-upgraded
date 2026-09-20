"""Performance milestone regressions for Adaptive Atlas 0.9.4."""

from pathlib import Path
from types import SimpleNamespace
import tomllib
import unittest
from unittest import mock

from adaptive_atlas.core import baking, materials
from adaptive_atlas.core.allocation_models import AllocationRequest
from adaptive_atlas.core.allocator import (
    HierarchicalAtlasAllocator,
    pack_with_fixed_allocations,
    validate_non_overlapping,
)
from adaptive_atlas.core.runtime_cache import (
    clear_runtime_caches,
    mark_runtime_data_changed,
)
from adaptive_atlas.editor.bridge import BlenderRegionBridge
from adaptive_atlas.editor.preflight import run_complete_preflight
from adaptive_atlas.tests.test_base_color_transfer import (
    _Image,
    _Images,
    _object,
    _project,
    _solid,
)
from adaptive_atlas.tests.test_complete_preflight import _fixture
from adaptive_atlas.tests.test_material_analysis import (
    _complete_material,
    _object as _material_object,
)
from adaptive_atlas.tests.test_region_bridge import _project as _bridge_project


REPOSITORY = Path(__file__).resolve().parents[1]


def _add_pointer(value):
    identity = id(value)
    value.as_pointer = lambda: identity


class RuntimeAnalysisCacheTests(unittest.TestCase):
    def tearDown(self):
        clear_runtime_caches()

    def test_material_analysis_reuses_clean_result_and_invalidates_dependency(self):
        material = _complete_material()
        obj = _material_object(material)
        for value in (obj, obj.data, material, material.node_tree):
            _add_pointer(value)
        clear_runtime_caches()
        original = materials.analyze_object_materials

        with mock.patch.object(
            materials,
            "analyze_object_materials",
            wraps=original,
        ) as analyze:
            first = materials.cached_analyze_object_materials(obj)
            second = materials.cached_analyze_object_materials(obj)
            self.assertIs(first, second)
            self.assertEqual(1, analyze.call_count)

            mark_runtime_data_changed(material)
            third = materials.cached_analyze_object_materials(obj)
            self.assertIsNot(first, third)
            self.assertEqual(2, analyze.call_count)

    def test_complete_preflight_analyzes_each_object_once_across_channels(self):
        import tempfile
        import adaptive_atlas.editor.preflight as preflight_api

        with tempfile.TemporaryDirectory() as directory:
            scene, _obj, images = _fixture(directory)
            scene.adaptive_atlas.output_roughness = True
            scene.adaptive_atlas.output_normal = True
            with mock.patch.object(
                preflight_api,
                "cached_analyze_object_materials",
                wraps=preflight_api.cached_analyze_object_materials,
            ) as analyze:
                report = run_complete_preflight(scene, images)

            self.assertEqual(1, analyze.call_count)
            self.assertEqual(3, len(report.transfer_preflights))


class DerivedEditorCacheTests(unittest.TestCase):
    def test_bridge_decodes_unchanged_hierarchy_once(self):
        allocator = HierarchicalAtlasAllocator(512, 32, 128)
        allocated = allocator.allocate(AllocationRequest("owner", 128)).allocation
        owner = SimpleNamespace(
            name="Owner",
            type="MESH",
            adaptive_atlas=SimpleNamespace(
                enabled=True,
                allocation_id="owner",
                assigned_region_id=allocated.region_id,
            ),
        )
        scene = SimpleNamespace(
            adaptive_atlas=_bridge_project(allocator),
            objects=[owner],
        )
        original = HierarchicalAtlasAllocator.from_json
        with mock.patch.object(
            HierarchicalAtlasAllocator,
            "from_json",
            wraps=original,
        ) as decode:
            bridge = BlenderRegionBridge(scene)
            bridge.get_atlas_overview_regions()
            bridge.find_region(allocated.region_id)
            bridge.get_children(allocator.root.region_id)
            bridge.resolve_uuid_to_object("owner")
            bridge.resolve_uuid_to_object("owner")
            self.assertEqual(1, decode.call_count)

            scene.adaptive_atlas.region_state_json = allocator.clone().to_json()
            bridge.get_atlas_overview_regions()
            self.assertEqual(1, decode.call_count)

            changed = allocator.clone()
            changed.free_region(allocated.region_id)
            scene.adaptive_atlas.region_state_json = changed.to_json()
            bridge.get_atlas_overview_regions()
            self.assertEqual(2, decode.call_count)


class PackingPerformanceTests(unittest.TestCase):
    def test_batch_pack_uses_private_candidate_without_per_request_clone(self):
        requests = tuple(
            AllocationRequest(f"owner-{index:03}", 32)
            for index in range(200)
        )
        progress = []
        with mock.patch.object(
            HierarchicalAtlasAllocator,
            "clone",
            side_effect=AssertionError("batch pack cloned per request"),
        ):
            result = pack_with_fixed_allocations(
                512,
                16,
                requests,
                (),
                default_cell_size=128,
                progress_callback=lambda done, total, label: progress.append(
                    (done, total, label)
                ),
            )

        self.assertTrue(result.success)
        self.assertEqual(200, len(result.allocations))
        self.assertEqual((), validate_non_overlapping(result.allocations))
        self.assertEqual((200, 200), progress[-1][:2])


class ImageWorkReuseTests(unittest.TestCase):
    def test_shared_source_and_identical_resample_are_computed_once(self):
        source = _Image("Shared", 2, 2, _solid(2, 2, (0.2, 0.4, 0.6, 1.0)))
        plans = (
            baking.TextureTransferPlan(
                "A", "a", source, source.name, 2, 2, 0, 0, 2,
            ),
            baking.TextureTransferPlan(
                "B", "b", source, source.name, 2, 2, 2, 0, 2,
            ),
        )
        original_read = baking._read_rgba_pixels
        original_prepare = baking._prepared_channel_pixels
        with mock.patch.object(
            baking, "_read_rgba_pixels", wraps=original_read,
        ) as read, mock.patch.object(
            baking, "_prepared_channel_pixels", wraps=original_prepare,
        ) as prepare:
            regions = baking.prepare_texture_regions(plans)

        self.assertEqual(2, len(regions))
        self.assertEqual(1, read.call_count)
        self.assertEqual(1, prepare.call_count)
        self.assertIs(regions[0].pixels, regions[1].pixels)

    def test_identical_regeneration_skips_destination_pixel_write(self):
        source = _Image("Source", 1, 1, (0.3, 0.5, 0.7, 1.0))
        images = _Images(source)
        project = _project()
        obj = _object("Object", source, x=0, y=0, size=2)

        first = baking.generate_atlas_textures(
            project, (obj,), images, channels=("BASE_COLOR",),
        )
        self.assertTrue(first.success, first.message)
        destination = images.get("TransferAtlas_BaseColor")
        updates_after_first = destination.update_count
        pixels_after_first = tuple(destination.pixels)

        second = baking.generate_atlas_textures(
            project, (obj,), images, channels=("BASE_COLOR",),
        )

        self.assertTrue(second.success, second.message)
        self.assertEqual(("BASE_COLOR",), second.unchanged_channels)
        self.assertEqual(updates_after_first, destination.update_count)
        self.assertEqual(pixels_after_first, tuple(destination.pixels))


class Milestone094BoundaryTests(unittest.TestCase):
    def test_version_schema_and_blender_helper(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("1.0.0", manifest["version"])
        properties_source = (REPOSITORY / "properties.py").read_text(encoding="utf-8")
        self.assertIn("PROJECT_DATA_SCHEMA_VERSION = 5", properties_source)
        helper_path = REPOSITORY / "scripts" / "blender_acceptance_0_9_4.py"
        helper = helper_path.read_text(encoding="utf-8")
        compile(helper, str(helper_path), "exec")
        self.assertIn("[PASS]", helper)
        self.assertIn("[FAIL]", helper)
        self.assertIn("[SUMMARY]", helper)
        self.assertIn("[MANUAL BLENDER CHECKS", helper)

    def test_preflight_close_and_generation_continue_avoid_repeat_work(self):
        operators = (REPOSITORY / "operators" / "images.py").read_text(encoding="utf-8")
        generation_source = operators.split(
            "class ADAPTIVEATLAS_OT_generate_atlas_textures", 1
        )[1].split("class ADAPTIVEATLAS_OT_create_final_material", 1)[0]
        close_source = operators.split(
            "class ADAPTIVEATLAS_OT_complete_preflight", 1
        )[1].split("IMAGE_OPERATOR_CLASSES", 1)[0].split("def execute", 1)[1]
        self.assertNotIn("_inspect", close_source)
        self.assertIn("reuse_cached=True", generation_source)
        self.assertIn("complete_preflight.transfer_preflights", generation_source)
        self.assertIn("progress_begin", generation_source)
        self.assertIn("progress_end", generation_source)
        self.assertIn("template_list", operators)
        self.assertIn("ADAPTIVEATLAS_UL_preflight_results", operators)

    def test_quick_pie_routes_lock_to_batch_selection_operator(self):
        source = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        edit_pie = source.split("class ADAPTIVEATLAS_MT_edit_pie", 1)[1].split(
            "class ADAPTIVEATLAS_MT_layout_pie", 1
        )[0]
        self.assertIn('"adaptive_atlas.lock_selected"', edit_pie)
        self.assertIn('"adaptive_atlas.unlock_selected"', edit_pie)

    def test_canvas_timer_and_gpu_geometry_use_explicit_caches(self):
        source = (REPOSITORY / "operators" / "canvas.py").read_text(encoding="utf-8")
        self.assertIn("_snapshot_key", source)
        self.assertIn("_gpu_batch_cache", source)
        self.assertIn('_scene_owner_signature(context.scene)', source)
        refresh = source.split("def _refresh_snapshot", 1)[1].split("def _draw", 1)[0]
        self.assertNotIn("reconcile_scene_allocations", refresh)


if __name__ == "__main__":
    unittest.main()
