"""Focused Blender acceptance helper for Adaptive Atlas 0.9.4 Performance.

Run from Blender's Scripting workspace after installing and enabling the
extension. Automated checks are intentionally small and non-destructive;
scalability and perceived responsiveness remain explicit manual checks.
"""

from array import array
import importlib
import inspect
from pathlib import Path
import tomllib
import uuid

import bpy


PREFIX = "AA_ACCEPT_094"
PASSED = 0
FAILED = 0


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        suffix = f" — {detail}" if detail else ""
        print(f"[FAIL] {label}{suffix}")


def main():
    live_scene = bpy.context.scene
    package_name = type(live_scene.adaptive_atlas).__module__.rsplit(".", 1)[0]
    package = importlib.import_module(package_name)
    baking = importlib.import_module(f"{package_name}.core.baking")
    allocator_api = importlib.import_module(f"{package_name}.core.allocator")
    materials = importlib.import_module(f"{package_name}.core.materials")
    runtime_cache = importlib.import_module(f"{package_name}.core.runtime_cache")
    bridge_api = importlib.import_module(f"{package_name}.editor.bridge")
    canvas_ops = importlib.import_module(f"{package_name}.operators.canvas")
    image_ops = importlib.import_module(f"{package_name}.operators.images")
    ui_api = importlib.import_module(f"{package_name}.ui")
    properties = importlib.import_module(f"{package_name}.properties")

    manifest_path = Path(package.__file__).resolve().with_name("blender_manifest.toml")
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    temporary = []
    token = uuid.uuid4().hex[:8]

    print("\n=== 0.9.4 — PERFORMANCE ===")
    check("Extension version is 1.0.0", manifest.get("version") == "1.0.0")
    check("Persistent project schema remains 5", properties.PROJECT_DATA_SCHEMA_VERSION == 5)

    cache_source = inspect.getsource(runtime_cache)
    check("Dependency-graph cache invalidation is registered", "depsgraph_update_post" in cache_source)
    check("Undo/load/redo invalidate runtime caches", all(name in cache_source for name in ("load_post", "undo_post", "redo_post")))

    bridge = inspect.getsource(bridge_api.BlenderRegionBridge)
    check("Region hierarchy JSON has a bridge-local decode cache", "_cached_serialized" in bridge and "_cached_allocator" in bridge)
    check("Owner UUID resolution has a bridge-local lookup", "_owners_by_uuid" in bridge)

    canvas = inspect.getsource(canvas_ops.ADAPTIVEATLAS_OT_canvas_modal)
    check("Atlas Editor snapshots have an invalidation key", "_snapshot_key" in canvas and "_invalidate_snapshot" in canvas)
    check("Atlas Editor timer skips unchanged snapshot rebuilds", 'event.type == "TIMER"' in canvas and 'return {"RUNNING_MODAL"}' in canvas)

    preflight_operator = inspect.getsource(image_ops.ADAPTIVEATLAS_OT_complete_preflight.execute)
    check("Closing completed preflight does not rerun inspection", "_inspect" not in preflight_operator)
    generation_operator = inspect.getsource(image_ops.ADAPTIVEATLAS_OT_generate_atlas_textures)
    check("Continue reuses unchanged completed preflight", "reuse_cached=True" in generation_operator)
    check("Long generation exposes Blender progress", "progress_begin" in generation_operator and "progress_end" in generation_operator)
    preflight_ui = inspect.getsource(image_ops.ADAPTIVEATLAS_UL_preflight_results)
    preflight_draw = inspect.getsource(image_ops._draw_scrollable_results)
    check("Preflight results use a bounded scrolling list", "template_list" in preflight_draw and "maxrows=12" in preflight_draw)
    check("Preflight result rows preserve error/pass status", "ERROR" in preflight_ui and "CHECKMARK" in preflight_ui)

    canvas_action = inspect.getsource(canvas_ops.ADAPTIVEATLAS_OT_canvas_action.execute)
    edit_pie = inspect.getsource(ui_api.ADAPTIVEATLAS_MT_edit_pie.draw)
    check("Atlas Editor Lock uses the selected object batch", "set_objects_locked" in canvas_action and "_selected_context_objects" in canvas_action)
    check("Quick Pie Lock uses the selected batch operator", "adaptive_atlas.lock_selected" in edit_pie)

    save_operator = inspect.getsource(image_ops.ADAPTIVEATLAS_OT_save_generated_maps)
    save_backend = inspect.getsource(baking.save_generated_maps)
    check("Save Generated Maps exposes progress and status", "progress_begin" in save_operator and "status_text_set" in save_operator)
    check("Save reports per-map progress without regenerating", "progress_callback" in save_backend and "generate_atlas_textures" not in save_backend)

    pack_backend = inspect.getsource(allocator_api.pack_with_fixed_allocations)
    check("Batch packing avoids per-item allocator transactions", "_allocate_in_place" in pack_backend and "allocator.allocate(" not in pack_backend)
    check("Packing retains final invariant and overlap validation", "validate_invariants" in pack_backend and "validate_non_overlapping" in pack_backend)

    try:
        source = bpy.data.images.new(
            f"{PREFIX}_Source_{token}", width=2, height=2, alpha=True,
            float_buffer=False, is_data=False, tiled=False,
        )
        temporary.append(source)
        source.pixels.foreach_set(array("f", (0.2, 0.4, 0.6, 1.0)) * 4)
        source.update()
        plan_a = baking.TextureTransferPlan(
            "A", "owner-a", source, source.name, 2, 2, 0, 0, 2,
        )
        plan_b = baking.TextureTransferPlan(
            "B", "owner-b", source, source.name, 2, 2, 2, 0, 2,
        )
        source_cache = {}
        resample_cache = {}
        prepared = baking.prepare_texture_regions(
            (plan_a, plan_b),
            source_pixel_cache=source_cache,
            resample_cache=resample_cache,
        )
        check(
            "Shared sources are read once per generation batch",
            len(prepared) == 2 and len(source_cache) == 1,
        )
        check(
            "Identical resampling work is reused",
            len(resample_cache) == 1 and prepared[0].pixels is prepared[1].pixels,
        )
    except Exception as error:
        check("Source/read resample cache fixture completes", False, str(error))
    finally:
        materials.clear_material_analysis_cache()
        runtime_cache.clear_runtime_caches()
        for image in temporary:
            try:
                bpy.data.images.remove(image)
            except Exception:
                pass

    print(f"\n[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL BLENDER CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Open Atlas Editor on a production-scale atlas with many small allocations. Compare viewport FPS before/after opening, then pan, zoom, drill, select, move, lock, and close; confirm layout, hit-testing, hierarchy, and selection synchronization remain exact.")
    print("[MANUAL] Run Complete Preflight on the same file repeatedly. Confirm completion and Close are responsive; repeat a Generate flow that shows a warning and confirm Continue does not add a second long validation stall.")
    print("[MANUAL] Regenerate unchanged Base Color, Roughness, Metallic, Normal, AO, Emission, Alpha, and ORM outputs. Confirm the info report identifies skipped unchanged writes and every destination remains pixel-identical to the accepted 0.9.3 result.")
    print("[MANUAL] Change one source or allocation and regenerate. Confirm only affected content changes, cleared/missing regions use defined defaults, locked content is preserved, Source UV is untouched, and AdaptiveAtlasUV is neither duplicated nor unnecessarily rebuilt.")
    print("[MANUAL] During a large texture generation, confirm Blender shows progress and remains operational after success, cancellation, or a deliberate failure.")
    print("[MANUAL] Select several participating allocated objects. Confirm Atlas Editor Lock and Quick Pie Lock each lock the entire selected set, preserve every rectangle, and create one Atlas history transaction; repeat Unlock and single-selection behavior.")
    print("[MANUAL] Produce enough preflight issues to exceed the dialog height. Confirm only the result list scrolls and Close/Continue remains permanently visible at the bottom.")
    print("[MANUAL] Save all generated maps at production resolution. Confirm status/progress advances per map, existing-map/overwrite/source-collision protections remain unchanged, and no generation, UV, allocation, or atlas mutation occurs.")
    print("[MANUAL] Pack a nearly full and a highly fragmented atlas with locked regions. Confirm progress/status appears when noticeable, output remains deterministic and non-overlapping, locks stay exact, and failed packs roll back completely.")


if __name__ == "__main__":
    main()
