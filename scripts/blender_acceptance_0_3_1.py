"""Self-contained Blender acceptance helper for Adaptive Atlas 0.3.1.

Run from Blender's Text Editor with Adaptive Atlas enabled. The helper does
not open or control Blender UI. It verifies read-only source UV analysis with
temporary data-block fixtures, removes those fixtures, then prints the short
manual UI checklist separately.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
import tomllib

import bpy


PASSED = 0
FAILED = 0


def check(label, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))


def layer_coordinates(layer):
    values = getattr(layer, "uv", None)
    if values is not None:
        return tuple(tuple(float(value) for value in item.vector) for item in values)
    return tuple(tuple(float(value) for value in item.uv) for item in layer.data)


def set_layer_coordinates(layer, coordinates):
    values = getattr(layer, "uv", None)
    if values is not None:
        for item, coordinate in zip(values, coordinates):
            item.vector = coordinate
        return
    for item, coordinate in zip(layer.data, coordinates):
        item.uv = coordinate


def mesh_snapshot(obj):
    layers = obj.data.uv_layers
    active_render = getattr(layers, "active_render", None)
    return (
        obj.adaptive_atlas.source_uv_layer,
        tuple(layer.name for layer in layers),
        getattr(layers, "active_index", -1),
        None if active_render is None else active_render.name,
        tuple((layer.name, layer_coordinates(layer)) for layer in layers),
    )


def live_snapshot(scene):
    return tuple(
        (obj.name, mesh_snapshot(obj))
        for obj in scene.objects
        if obj.type == "MESH"
        and hasattr(obj, "adaptive_atlas")
        and obj.adaptive_atlas.enabled
    )


def source_uv_property_is_registered():
    """Inspect the PropertyGroup RNA actually registered on Object."""
    object_rna = getattr(bpy.types.Object, "bl_rna", None)
    object_properties = getattr(object_rna, "properties", None)
    object_property_getter = getattr(object_properties, "get", None)
    if not callable(object_property_getter):
        return False

    allocation_pointer = object_property_getter("adaptive_atlas")
    allocation_rna = getattr(allocation_pointer, "fixed_type", None)
    allocation_properties = getattr(allocation_rna, "properties", None)
    allocation_property_getter = getattr(allocation_properties, "get", None)
    return (
        callable(allocation_property_getter)
        and allocation_property_getter("source_uv_layer") is not None
    )


def main():
    print("[AUTOMATED BLENDER CHECKS]")
    scene = bpy.context.scene
    if not hasattr(scene, "adaptive_atlas"):
        check("Adaptive Atlas is enabled", False)
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    try:
        package_name = type(scene.adaptive_atlas).__module__.rsplit(".properties", 1)[0]
        package = importlib.import_module(package_name)
        uv = importlib.import_module(f"{package_name}.core.uv")
        properties = importlib.import_module(f"{package_name}.properties")
        preferences = importlib.import_module(f"{package_name}.preferences")
        layout_module = importlib.import_module(f"{package_name}.editor.layout")
        manifest = tomllib.loads(
            Path(package.__file__).with_name("blender_manifest.toml").read_text(encoding="utf-8")
        )
    except Exception as error:
        check("Adaptive Atlas 0.3.1 modules load", False, str(error))
        print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
        return

    check("Adaptive Atlas 0.3.1 modules load", True)
    check("Extension version is 0.3.1", manifest.get("version") == "0.3.1")
    schema_state = (
        properties.PROJECT_DATA_SCHEMA_VERSION,
        scene.adaptive_atlas.project_data_schema_version,
        scene.adaptive_atlas.region_state_version,
    )
    check(
        "Project-data schema is version 4 and allocator schema remains version 1",
        schema_state == (4, 4, 1),
        f"code/project/allocator={schema_state}",
    )
    check(
        "Per-object explicit Source UV property is registered",
        source_uv_property_is_registered(),
        "source_uv_layer is missing from registered PropertyGroup RNA",
    )

    default_geometry = layout_module.default_editor_geometry(1600, 900)
    check(
        "Fresh Atlas Editor geometry starts at the bottom-left safe margin",
        default_geometry.x == layout_module.VIEWPORT_MARGIN
        and default_geometry.y == layout_module.VIEWPORT_MARGIN,
    )
    preference_values = preferences.get_addon_preferences()
    check(
        "Messages Side user preference defaults to RIGHT",
        preference_values is not None
        and preference_values.message_panel_side == "RIGHT",
    )
    layout_regions = (SimpleNamespace(region_id="r", x=0, y=0, size=512),)
    right_messages = layout_module.compute_editor_layout(
        1200,
        800,
        512,
        layout_regions,
        geometry=layout_module.EditorGeometry(440, 16, 220, 700),
        message_panel_expanded=True,
    )
    left_messages = layout_module.compute_editor_layout(
        1200,
        800,
        512,
        layout_regions,
        geometry=layout_module.EditorGeometry(440, 16, 220, 700),
        message_panel_expanded=True,
        message_panel_side="LEFT",
    )
    check(
        "Messages attach RIGHT by default and obey LEFT preference",
        right_messages.message_panel_rect.x >= right_messages.editor_rect.right
        and left_messages.message_panel_rect.right <= left_messages.editor_rect.x
        and right_messages.editor_rect == left_messages.editor_rect,
    )

    live_before = live_snapshot(scene)
    try:
        live_reports = uv.analyze_participating_objects(scene)
        live_after = live_snapshot(scene)
        check(
            "Analyzing all live participating meshes is non-mutating",
            live_before == live_after,
        )
        check(
            "Live analysis returns one record per participating mesh",
            len(live_reports) == len(live_before),
        )
    except Exception as error:
        check("Live participating-mesh analysis completes safely", False, str(error))

    fixture_mesh = None
    fixture_object = None
    try:
        fixture_mesh = bpy.data.meshes.new("AA_031_UV_Analysis_Fixture")
        fixture_mesh.from_pydata(
            ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
             (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
            (),
            ((0, 1, 2), (0, 2, 3)),
        )
        no_layer_choice = uv.preferred_source_uv_layer_name(fixture_mesh)
        source = fixture_mesh.uv_layers.new(name="PaintUV", do_init=False)
        one_layer_choice = uv.preferred_source_uv_layer_name(fixture_mesh)
        active = fixture_mesh.uv_layers.new(name="Lightmap", do_init=False)
        collapsed = fixture_mesh.uv_layers.new(name="Collapsed", do_init=False)
        fixture_mesh.uv_layers.active_index = 1
        if hasattr(fixture_mesh.uv_layers, "active_render_index"):
            fixture_mesh.uv_layers.active_render_index = 0
        else:
            source.active_render = True
        multiple_layer_choice = uv.preferred_source_uv_layer_name(fixture_mesh)

        coordinates = (
            (-0.25, 0.0), (1.5, 0.0), (1.5, 1.0),
            (-0.25, 0.0), (1.5, 1.0), (-0.25, 1.0),
        )
        set_layer_coordinates(source, coordinates)
        set_layer_coordinates(active, ((0.0, 0.0),) * 6)
        set_layer_coordinates(collapsed, ((0.5, 0.5),) * 6)

        fixture_object = bpy.data.objects.new("AA_031_UV_Analysis_Fixture", fixture_mesh)
        fixture_object.adaptive_atlas.enabled = True
        fixture_object.adaptive_atlas.source_uv_layer = "PaintUV"
        before = mesh_snapshot(fixture_object)
        report = uv.analyze_source_uv(fixture_object)
        after = mesh_snapshot(fixture_object)

        check("Analysis does not change source layers, active UV, or coordinates", before == after)
        check(
            "Automatic Source UV selection uses empty, sole, then active priority",
            no_layer_choice == ""
            and one_layer_choice == "PaintUV"
            and multiple_layer_choice == "Lightmap",
        )
        check(
            "Available, source, active, and render UV layers are distinguished",
            report.available_layers == ("PaintUV", "Lightmap", "Collapsed")
            and report.source_layer == "PaintUV"
            and report.active_layer == "Lightmap"
            and report.render_layer == "PaintUV",
        )
        check(
            "UV bounds, width, height, and aspect are correct",
            report.bounds is not None
            and tuple(round(value, 6) for value in (
                report.bounds.min_u,
                report.bounds.min_v,
                report.bounds.max_u,
                report.bounds.max_v,
                report.width,
                report.height,
                report.aspect_ratio,
            )) == (-0.25, 0.0, 1.5, 1.0, 1.75, 1.0, 1.75),
        )
        check("Outside-0-1 UV coordinates are reported", report.outside_01_count == 6)
        check("Connected UV faces are counted as one island", report.island_count == 1)
        check("Analysis creates no AdaptiveAtlasUV layer", "AdaptiveAtlasUV" not in report.available_layers)

        fixture_object.adaptive_atlas.source_uv_layer = "Collapsed"
        degenerate = uv.analyze_source_uv(fixture_object)
        check(
            "Degenerate UV bounds and polygons are reported",
            degenerate.has_degenerate_uvs
            and degenerate.degenerate_polygon_count == 2
            and not degenerate.source_is_usable,
        )
        fixture_object.adaptive_atlas.source_uv_layer = "RemovedUV"
        stale = uv.analyze_source_uv(fixture_object)
        check(
            "A stale explicit source reports failure instead of silently falling back",
            "SOURCE_LAYER_MISSING" in {issue.code for issue in stale.issues}
            and stale.bounds is None,
        )
    except Exception as error:
        check("Isolated Blender UV fixture completes", False, str(error))
    finally:
        if fixture_object is not None:
            bpy.data.objects.remove(fixture_object, do_unlink=True)
        if fixture_mesh is not None and fixture_mesh.name in bpy.data.meshes:
            bpy.data.meshes.remove(fixture_mesh)

    check(
        "Temporary UV acceptance data-blocks were removed",
        "AA_031_UV_Analysis_Fixture" not in bpy.data.objects
        and "AA_031_UV_Analysis_Fixture" not in bpy.data.meshes,
    )

    print(f"[SUMMARY] {PASSED} passed, {FAILED} failed")
    print("[MANUAL UI CHECKS - automated checks above do not prove these]")
    print("[MANUAL] Enable meshes with zero, one, and multiple UV layers; verify Source stays empty, chooses the sole layer, or chooses Active respectively, and remains manually changeable.")
    print("[MANUAL] Verify bounds/size/aspect, outside-0-1 count, island count, and degenerate warnings match known test UVs.")
    print("[MANUAL] Rename/remove the designated layer and verify a clear missing-source warning; restore/reselect it without traceback.")
    print("[MANUAL] Confirm inspection never changes UV coordinates, active/render UV, or creates AdaptiveAtlasUV.")
    print("[MANUAL] Save/reopen and verify the explicit Source UV designation persists.")
    print("[MANUAL] Open a 0.3.0 .blend, verify hierarchy/ownership/locks are unchanged, the source designation migrates, then save/reopen.")
    print("[MANUAL] Reset Atlas Editor geometry preferences and verify first open is bottom-left; move/resize and verify later opens preserve it.")
    print("[MANUAL] Open Messages and verify default RIGHT attachment; switch Messages Side to LEFT/RIGHT and verify attachment follows while closed geometry stays compact.")


if __name__ == "__main__":
    main()
