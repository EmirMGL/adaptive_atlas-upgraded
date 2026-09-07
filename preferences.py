"""Adaptive Atlas personal editor preferences (never .blend project data)."""

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    StringProperty,
)

from . import __package__ as base_package


DEFAULT_EDITOR_COLORS = {
    "free_color": (0.16, 0.18, 0.21, 0.90),
    "split_color": (0.12, 0.28, 0.48, 0.92),
    "split_occupied_color": (0.07, 0.40, 0.39, 0.92),
    "split_locked_color": (0.52, 0.12, 0.25, 0.92),
    "occupied_color": (0.12, 0.40, 0.25, 0.92),
    "locked_color": (0.55, 0.06, 0.08, 0.94),
    "error_color": (0.58, 0.22, 0.06, 0.94),
    "active_highlight_color": (0.18, 0.90, 0.95, 1.0),
    "secondary_highlight_color": (0.30, 0.78, 0.88, 0.72),
    "selection_highlight_color": (1.0, 0.72, 0.16, 1.0),
    "hover_color": (0.80, 0.84, 0.90, 0.35),
    "editor_background_color": (0.035, 0.04, 0.05, 0.94),
    "editor_border_color": (0.35, 0.38, 0.43, 1.0),
}


def _color_property(name: str, default):
    return FloatVectorProperty(
        name=name,
        subtype="COLOR",
        size=4,
        min=0.0,
        max=1.0,
        default=default,
    )


class ADAPTIVEATLAS_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = base_package

    editor_geometry_initialized: BoolProperty(default=False, options={"HIDDEN"})
    editor_x: FloatProperty(default=0.0, options={"HIDDEN"})
    editor_y: FloatProperty(default=0.0, options={"HIDDEN"})
    editor_width: FloatProperty(default=0.0, min=1.0, options={"HIDDEN"})
    editor_height: FloatProperty(default=0.0, min=1.0, options={"HIDDEN"})
    compact_x: FloatProperty(default=0.0, options={"HIDDEN"})
    compact_y: FloatProperty(default=0.0, options={"HIDDEN"})
    compact_width: FloatProperty(default=0.0, min=1.0, options={"HIDDEN"})
    compact_height: FloatProperty(default=0.0, min=1.0, options={"HIDDEN"})
    editor_expanded: BoolProperty(name="Reopen Expanded", default=False)
    message_panel_side: EnumProperty(
        name="Messages Side",
        description="Side of the Atlas Editor used by the expanded Messages panel",
        items=(
            ("LEFT", "Left", "Attach Messages to the left side"),
            ("RIGHT", "Right", "Attach Messages to the right side"),
        ),
        default="RIGHT",
    )

    confirm_batch_resolution_changes: BoolProperty(
        name="Confirm Batch Resolution Changes",
        default=True,
    )
    confirm_removing_objects: BoolProperty(
        name="Confirm Removing Allocated Objects",
        default=True,
    )

    free_color: _color_property("Free", DEFAULT_EDITOR_COLORS["free_color"])
    split_color: _color_property("Split", DEFAULT_EDITOR_COLORS["split_color"])
    split_occupied_color: _color_property(
        "Split + Occupied",
        DEFAULT_EDITOR_COLORS["split_occupied_color"],
    )
    split_locked_color: _color_property(
        "Split + Locked",
        DEFAULT_EDITOR_COLORS["split_locked_color"],
    )
    occupied_color: _color_property(
        "Occupied",
        DEFAULT_EDITOR_COLORS["occupied_color"],
    )
    locked_color: _color_property("Locked", DEFAULT_EDITOR_COLORS["locked_color"])
    error_color: _color_property("Error / Conflict", DEFAULT_EDITOR_COLORS["error_color"])
    active_highlight_color: _color_property(
        "Active Object",
        DEFAULT_EDITOR_COLORS["active_highlight_color"],
    )
    secondary_highlight_color: _color_property(
        "Selected Objects",
        DEFAULT_EDITOR_COLORS["secondary_highlight_color"],
    )
    selection_highlight_color: _color_property(
        "Atlas Selection",
        DEFAULT_EDITOR_COLORS["selection_highlight_color"],
    )
    hover_color: _color_property("Hover", DEFAULT_EDITOR_COLORS["hover_color"])
    editor_background_color: _color_property(
        "Editor Background",
        DEFAULT_EDITOR_COLORS["editor_background_color"],
    )
    editor_border_color: _color_property(
        "Editor Border",
        DEFAULT_EDITOR_COLORS["editor_border_color"],
    )

    def draw(self, _context):
        layout = self.layout
        layout.label(text="Atlas Editor")
        layout.prop(self, "editor_expanded")
        layout.prop(self, "message_panel_side")
        layout.prop(self, "confirm_batch_resolution_changes")
        layout.prop(self, "confirm_removing_objects")
        colors = layout.box()
        colors.label(text="Colors and Opacity")
        for field in DEFAULT_EDITOR_COLORS:
            row = colors.row(align=True)
            row.prop(self, field)
            reset = row.operator(
                "adaptive_atlas.reset_editor_color",
                text="",
                icon="LOOP_BACK",
            )
            reset.field = field
        colors.operator(
            "adaptive_atlas.reset_editor_colors",
            text="Reset Atlas Editor Colors to Defaults",
        )


def get_addon_preferences(context=None):
    """Return the extension preferences or None in headless/fake contexts."""
    if context is None:
        context = getattr(bpy, "context", None)
    preferences = getattr(context, "preferences", None)
    addons = getattr(preferences, "addons", None)
    if addons is None:
        return None
    try:
        addon = addons.get(base_package)
    except AttributeError:
        try:
            addon = addons[base_package]
        except (KeyError, TypeError):
            addon = None
    return None if addon is None else getattr(addon, "preferences", None)


def reset_editor_color(preferences, field: str) -> bool:
    """Reset exactly one shipped theme field and no unrelated preference."""
    if field not in DEFAULT_EDITOR_COLORS:
        return False
    setattr(preferences, field, DEFAULT_EDITOR_COLORS[field])
    return True


class ADAPTIVEATLAS_OT_reset_editor_color(bpy.types.Operator):
    bl_idname = "adaptive_atlas.reset_editor_color"
    bl_label = "Reset Color to Default"
    bl_description = "Restore only this Atlas Editor color to its shipped default"
    bl_options = {"INTERNAL"}

    field: StringProperty(options={"HIDDEN"})

    def execute(self, context):
        preferences = get_addon_preferences(context)
        if preferences is None:
            self.report({"ERROR"}, "Adaptive Atlas preferences are unavailable")
            return {"CANCELLED"}
        if not reset_editor_color(preferences, str(self.field)):
            self.report({"ERROR"}, "Unknown Atlas Editor color")
            return {"CANCELLED"}
        self.report({"INFO"}, "Atlas Editor color reset to default")
        return {"FINISHED"}


class ADAPTIVEATLAS_OT_reset_editor_colors(bpy.types.Operator):
    bl_idname = "adaptive_atlas.reset_editor_colors"
    bl_label = "Reset Atlas Editor Colors to Defaults"
    bl_description = "Restore the shipped Adaptive Atlas editor theme"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        preferences = get_addon_preferences(context)
        if preferences is None:
            self.report({"ERROR"}, "Adaptive Atlas preferences are unavailable")
            return {"CANCELLED"}
        for field, value in DEFAULT_EDITOR_COLORS.items():
            setattr(preferences, field, value)
        self.report({"INFO"}, "Atlas Editor colors reset to defaults")
        return {"FINISHED"}


_CLASSES = (
    ADAPTIVEATLAS_AP_preferences,
    ADAPTIVEATLAS_OT_reset_editor_color,
    ADAPTIVEATLAS_OT_reset_editor_colors,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
