"""Blender runtime for the compact, navigable Atlas canvas."""

from __future__ import annotations

from dataclasses import dataclass
import time
import textwrap

import bpy
from bpy.props import BoolProperty, EnumProperty

from ..core.allocation_models import NodeState
from ..core.runtime_cache import runtime_cache_epoch
from ..editor import (
    AtlasCanvasController,
    BlenderRegionBridge,
    EditorSelectionKind,
    ObjectHighlightKind,
    RegionBridgeError,
    ScreenRect,
    EditorGeometry,
    clamp_editor_geometry,
    default_editor_geometry,
    get_editor_state,
    resize_editor_geometry,
    region_display_label,
    region_info_lines,
    resolve_region_selection_presentations,
    begin_atlas_transaction,
    capture_atlas_snapshot,
    commit_atlas_transaction,
    get_atlas_history,
    redo_atlas,
    restore_atlas_snapshot,
    undo_atlas,
)
from ..preferences import DEFAULT_EDITOR_COLORS, get_addon_preferences
from ..properties import migrate_project_schema
from ..editor.messages import MESSAGE_PAGE_SIZE
from .allocation import (
    inspect_pack_scope,
    reconcile_scene_allocations,
    run_scene_pack_with_feedback,
    set_objects_free,
    set_objects_locked,
)


_ACTIVE_CANVASES = {}
_SUSPENDED_CANVASES = {}
_CANVAS_RESOURCES = {}
_CANVAS_HISTORY_SESSIONS = {}
_HISTORY_RESTORE_PENDING = {}
_HISTORY_TRANSITION_ACTIVE = False
_RESTORE_TIMER_REGISTERED = False
_BLENDER_HISTORY_ATLAS_SNAPSHOT = None
_BLENDER_HISTORY_OWNER_IDENTITIES = ()


@dataclass(slots=True)
class _CanvasRestoreState:
    """Primitive-only session identity safe across workspace/history changes."""

    key: tuple[int, int, int]
    screen_pointer: int
    scene_name: str


@dataclass(slots=True)
class _CanvasResources:
    """Cleanup handles stored independently of Blender operator StructRNA."""

    draw_handle: object
    timer: object
    window_manager: object
    area: object


_CanvasHistorySession = _CanvasRestoreState


def _persistent_handler(function):
    decorator = getattr(
        getattr(getattr(bpy, "app", None), "handlers", None),
        "persistent",
        None,
    )
    return function if decorator is None else decorator(function)


def _cleanup_canvas_resources(key) -> None:
    resources = _CANVAS_RESOURCES.pop(key, None)
    if resources is None:
        return
    if resources.timer is not None:
        try:
            resources.window_manager.event_timer_remove(resources.timer)
        except (AttributeError, ReferenceError, RuntimeError, ValueError):
            pass
    if resources.draw_handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(
                resources.draw_handle,
                "WINDOW",
            )
        except (AttributeError, ReferenceError, RuntimeError, ValueError):
            pass
    try:
        resources.area.tag_redraw()
    except (AttributeError, ReferenceError, RuntimeError):
        pass

_POINTER_EVENTS = {
    "LEFTMOUSE",
    "MIDDLEMOUSE",
    "RIGHTMOUSE",
    "BUTTON4MOUSE",
    "BUTTON5MOUSE",
    "MOUSEMOVE",
    "INBETWEEN_MOUSEMOVE",
    "WHEELUPMOUSE",
    "WHEELDOWNMOUSE",
    "WHEELINMOUSE",
    "WHEELOUTMOUSE",
    "TRACKPADPAN",
    "TRACKPADZOOM",
    "MOUSEROTATE",
}


def _pointer(value) -> int:
    try:
        return int(value.as_pointer())
    except (AttributeError, ReferenceError, TypeError):
        return 0


def _canvas_key(window, area, region) -> tuple[int, int, int]:
    return (_pointer(window), _pointer(area), _pointer(region))


def _forget_canvas_operator(operator) -> None:
    """Drop cached identity without dereferencing a removed StructRNA."""
    for key, cached in tuple(_ACTIVE_CANVASES.items()):
        if cached is operator:
            _ACTIVE_CANVASES.pop(key, None)
            _cleanup_canvas_resources(key)
            _CANVAS_HISTORY_SESSIONS.pop(key, None)
            _HISTORY_RESTORE_PENDING.pop(key, None)


def _canvas_operator_is_live(operator) -> bool:
    """Safely validate a cached modal wrapper before any field access."""
    if operator is None:
        return False
    try:
        if not bool(operator._running):
            return False
        pointer_method = getattr(operator, "as_pointer", None)
        if callable(pointer_method) and int(pointer_method()) == 0:
            return False
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        return False
    return True


def _find_window_region(area):
    if area is None or getattr(area, "type", None) != "VIEW_3D":
        return None
    return next(
        (region for region in area.regions if region.type == "WINDOW"),
        None,
    )


def _owner_area_still_exists(window_manager, screen, key) -> bool:
    """Return whether a suspended canvas's exact owning UI region survives."""
    try:
        if screen is None:
            return False
        windows = getattr(window_manager, "windows", None)
        if windows is not None and not any(
            _pointer(window) == key[0] for window in windows
        ):
            return False
        exact_area = next(
            (area for area in screen.areas if _pointer(area) == key[1]),
            None,
        )
        if exact_area is None or exact_area.type != "VIEW_3D":
            return False
        return any(
            _pointer(region) == key[2] and region.type == "WINDOW"
            for region in exact_area.regions
        )
    except (AttributeError, ReferenceError, TypeError):
        return False


def _resolve_owner_area_region(screen, key):
    """Re-resolve UI elements by pointer instead of retaining stale wrappers."""
    try:
        area = next(
            (item for item in screen.areas if _pointer(item) == key[1]),
            None,
        )
        if area is None or area.type != "VIEW_3D":
            return None, None
        region = next(
            (
                item
                for item in area.regions
                if _pointer(item) == key[2] and item.type == "WINDOW"
            ),
            None,
        )
        return area, region
    except (AttributeError, ReferenceError, TypeError):
        return None, None


def _restore_timer_api():
    return getattr(getattr(bpy, "app", None), "timers", None)


def _history_session(context, key) -> _CanvasHistorySession:
    return _CanvasHistorySession(
        key=key,
        screen_pointer=_pointer(context.screen),
        scene_name=str(getattr(context.scene, "name", "")),
    )


def _resolve_history_owner(state: _CanvasHistorySession):
    """Re-resolve current UI RNA after Undo/Redo from primitive identity."""
    context = getattr(bpy, "context", None)
    window_manager = getattr(context, "window_manager", None)
    try:
        windows = tuple(window_manager.windows)
    except (AttributeError, ReferenceError, TypeError):
        return None, None, None
    window = next(
        (item for item in windows if _pointer(item) == state.key[0]),
        None,
    )
    if window is None:
        return None, None, None
    try:
        screen = window.screen
        scene = window.scene
        if (
            _pointer(screen) != state.screen_pointer
            or str(getattr(scene, "name", "")) != state.scene_name
        ):
            return None, None, None
    except (AttributeError, ReferenceError, RuntimeError):
        return None, None, None
    area, region = _resolve_owner_area_region(screen, state.key)
    return window, area, region


def _invoke_history_restore(state, window, area, region):
    with bpy.context.temp_override(
        window=window,
        area=area,
        region=region,
    ):
        return bpy.ops.adaptive_atlas.canvas_modal("INVOKE_DEFAULT")


@_persistent_handler
def _history_pre(_scene=None) -> None:
    """Quiesce canvases and preserve Atlas outside Blender global history."""
    global _HISTORY_TRANSITION_ACTIVE, _BLENDER_HISTORY_ATLAS_SNAPSHOT
    global _BLENDER_HISTORY_OWNER_IDENTITIES
    _HISTORY_TRANSITION_ACTIVE = True
    scene = _scene or getattr(getattr(bpy, "context", None), "scene", None)
    try:
        _BLENDER_HISTORY_ATLAS_SNAPSHOT = (
            None if scene is None else capture_atlas_snapshot(scene)
        )
        _BLENDER_HISTORY_OWNER_IDENTITIES = tuple(
            (
                int(getattr(obj, "session_uid", 0)),
                str(obj.adaptive_atlas.allocation_id or "").strip(),
            )
            for obj in getattr(scene, "objects", ())
            if int(getattr(obj, "session_uid", 0)) > 0
            and getattr(obj, "adaptive_atlas", None) is not None
            and str(obj.adaptive_atlas.allocation_id or "").strip()
        )
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        _BLENDER_HISTORY_ATLAS_SNAPSHOT = None
        _BLENDER_HISTORY_OWNER_IDENTITIES = ()
    for key in tuple(_ACTIVE_CANVASES):
        state = _CANVAS_HISTORY_SESSIONS.get(key)
        if state is not None:
            _HISTORY_RESTORE_PENDING[key] = state
        _ACTIVE_CANVASES.pop(key, None)
        _cleanup_canvas_resources(key)


@_persistent_handler
def _history_post(scene=None) -> None:
    """Restore Atlas unchanged, then resume through freshly resolved context."""
    global _HISTORY_TRANSITION_ACTIVE, _BLENDER_HISTORY_ATLAS_SNAPSHOT
    global _BLENDER_HISTORY_OWNER_IDENTITIES
    _HISTORY_TRANSITION_ACTIVE = False
    restored_scene = scene or getattr(getattr(bpy, "context", None), "scene", None)
    snapshot = _BLENDER_HISTORY_ATLAS_SNAPSHOT
    owner_identities = _BLENDER_HISTORY_OWNER_IDENTITIES
    _BLENDER_HISTORY_ATLAS_SNAPSHOT = None
    _BLENDER_HISTORY_OWNER_IDENTITIES = ()
    if restored_scene is not None and snapshot is not None:
        try:
            objects_by_session_uid = {
                int(getattr(obj, "session_uid", 0)): obj
                for obj in getattr(restored_scene, "objects", ())
                if int(getattr(obj, "session_uid", 0)) > 0
                and getattr(obj, "adaptive_atlas", None) is not None
            }
            for session_uid, owner_uuid in owner_identities:
                owner = objects_by_session_uid.get(session_uid)
                if owner is not None:
                    owner.adaptive_atlas.allocation_id = owner_uuid
            restore_atlas_snapshot(restored_scene, snapshot)
        except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError) as error:
            try:
                state = get_editor_state(restored_scene)
                state.status_message = f"Could not isolate Atlas from Blender Undo: {error}"
                state.status_severity = "ERROR"
            except (AttributeError, ReferenceError, RuntimeError, TypeError):
                pass
    if scene is not None:
        try:
            get_editor_state(scene).request_refresh()
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            pass
    if _HISTORY_RESTORE_PENDING:
        _ensure_workspace_restore_timer()


def _handler_list(name):
    return getattr(
        getattr(getattr(bpy, "app", None), "handlers", None),
        name,
        None,
    )


def register_canvas_handlers() -> None:
    for name, handler in (
        ("undo_pre", _history_pre),
        ("undo_post", _history_post),
        ("redo_pre", _history_pre),
        ("redo_post", _history_post),
    ):
        handlers = _handler_list(name)
        if handlers is not None and handler not in handlers:
            handlers.append(handler)


def unregister_canvas_handlers() -> None:
    for name, handler in (
        ("undo_pre", _history_pre),
        ("undo_post", _history_post),
        ("redo_pre", _history_pre),
        ("redo_post", _history_post),
    ):
        handlers = _handler_list(name)
        if handlers is not None and handler in handlers:
            handlers.remove(handler)


def _ensure_workspace_restore_timer() -> None:
    global _RESTORE_TIMER_REGISTERED
    timers = _restore_timer_api()
    if timers is None:
        return
    try:
        if not timers.is_registered(_workspace_restore_timer):
            timers.register(_workspace_restore_timer, first_interval=0.1)
        _RESTORE_TIMER_REGISTERED = True
    except (AttributeError, RuntimeError, ValueError):
        _RESTORE_TIMER_REGISTERED = False


def _unregister_workspace_restore_timer() -> None:
    global _RESTORE_TIMER_REGISTERED
    timers = _restore_timer_api()
    if timers is not None:
        try:
            if timers.is_registered(_workspace_restore_timer):
                timers.unregister(_workspace_restore_timer)
        except (AttributeError, RuntimeError, ValueError):
            pass
    _RESTORE_TIMER_REGISTERED = False


def _invoke_canvas_restore(state, area, region):
    window, _resolved_area, _resolved_region = _resolve_history_owner(state)
    if window is None:
        return {"CANCELLED"}
    with bpy.context.temp_override(
        window=window,
        area=area,
        region=region,
    ):
        return bpy.ops.adaptive_atlas.canvas_modal("INVOKE_DEFAULT")


def _suspend_canvas(operator) -> None:
    """Detach draw/input resources while retaining only safe session identity."""
    if not _canvas_operator_is_live(operator):
        _forget_canvas_operator(operator)
        return
    try:
        if operator._key is None:
            operator._finish()
            return
        state = _CANVAS_HISTORY_SESSIONS.get(operator._key)
        if state is None:
            state = _CanvasRestoreState(
                key=operator._key,
                screen_pointer=int(operator._screen_pointer),
                scene_name=str(operator._scene_name),
            )
            _CANVAS_HISTORY_SESSIONS[operator._key] = state
        _SUSPENDED_CANVASES[operator._key] = state
        operator._finish(preserve_session=True)
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        _forget_canvas_operator(operator)
    _ensure_workspace_restore_timer()


def _workspace_restore_timer():
    """Detach inactive workspace handlers and recreate one fresh modal on return."""
    global _RESTORE_TIMER_REGISTERED
    if _HISTORY_TRANSITION_ACTIVE:
        return 0.1

    for key, state in tuple(_HISTORY_RESTORE_PENDING.items()):
        if key in _ACTIVE_CANVASES:
            _HISTORY_RESTORE_PENDING.pop(key, None)
            continue
        window, area, region = _resolve_history_owner(state)
        if window is not None and (area is None or region is None):
            _HISTORY_RESTORE_PENDING.pop(key, None)
            _CANVAS_HISTORY_SESSIONS.pop(key, None)
            continue
        if window is None:
            continue
        try:
            result = _invoke_history_restore(
                state,
                window,
                area,
                region,
            )
        except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
            result = {"CANCELLED"}
        if "RUNNING_MODAL" in result or key in _ACTIVE_CANVASES:
            _HISTORY_RESTORE_PENDING.pop(key, None)

    for key, operator in tuple(_ACTIVE_CANVASES.items()):
        if not _canvas_operator_is_live(operator):
            _forget_canvas_operator(operator)
            continue
        try:
            owner_exists = operator._owner_still_exists()
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            owner_exists = False
        if not owner_exists:
            try:
                operator._finish()
            except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
                _forget_canvas_operator(operator)
            continue
        try:
            owner_active = (
                _pointer(operator._window.screen) == operator._screen_pointer
            )
        except (AttributeError, ReferenceError, TypeError):
            owner_active = False
        if not owner_active:
            _suspend_canvas(operator)

    for key, state in tuple(_SUSPENDED_CANVASES.items()):
        _window, area, region = _resolve_history_owner(state)
        if _window is not None and (area is None or region is None):
            _SUSPENDED_CANVASES.pop(key, None)
            _CANVAS_HISTORY_SESSIONS.pop(key, None)
            continue
        if area is None or region is None:
            continue
        if key in _ACTIVE_CANVASES:
            _SUSPENDED_CANVASES.pop(key, None)
            continue

        _SUSPENDED_CANVASES.pop(key, None)
        try:
            result = _invoke_canvas_restore(state, area, region)
        except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
            result = {"CANCELLED"}
        if "RUNNING_MODAL" not in result and key not in _ACTIVE_CANVASES:
            _SUSPENDED_CANVASES[key] = state

    if _ACTIVE_CANVASES or _SUSPENDED_CANVASES or _HISTORY_RESTORE_PENDING:
        return 0.1
    _RESTORE_TIMER_REGISTERED = False
    return None


def canvas_is_open(window, area) -> bool:
    """Return whether the exact 3D View already owns a running canvas."""
    region = _find_window_region(area)
    if region is None:
        return False
    key = _canvas_key(window, area, region)
    operator = _ACTIVE_CANVASES.get(key)
    if operator is not None and not _canvas_operator_is_live(operator):
        _forget_canvas_operator(operator)
        operator = None
    return operator is not None


def shutdown_all_canvases() -> None:
    """Remove every draw handler during extension unregistration."""
    global _HISTORY_TRANSITION_ACTIVE, _BLENDER_HISTORY_ATLAS_SNAPSHOT
    global _BLENDER_HISTORY_OWNER_IDENTITIES
    for operator in tuple(_ACTIVE_CANVASES.values()):
        try:
            if not _canvas_operator_is_live(operator):
                _forget_canvas_operator(operator)
                continue
            operator._finish()
        except (AttributeError, ReferenceError, RuntimeError, ValueError):
            pass
    _ACTIVE_CANVASES.clear()
    _SUSPENDED_CANVASES.clear()
    _CANVAS_HISTORY_SESSIONS.clear()
    _HISTORY_RESTORE_PENDING.clear()
    _HISTORY_TRANSITION_ACTIVE = False
    _BLENDER_HISTORY_ATLAS_SNAPSHOT = None
    _BLENDER_HISTORY_OWNER_IDENTITIES = ()
    for key in tuple(_CANVAS_RESOURCES):
        _cleanup_canvas_resources(key)
    _unregister_workspace_restore_timer()
    unregister_canvas_handlers()


def notify_canvas_data_changed(scene) -> None:
    """Invalidate and redraw canvases that display this Scene's atlas data."""
    scene_pointer = _pointer(scene)
    get_editor_state(scene).request_refresh()
    for operator in tuple(_ACTIVE_CANVASES.values()):
        if not _canvas_operator_is_live(operator):
            _forget_canvas_operator(operator)
            continue
        try:
            same_scene = operator._scene_pointer == scene_pointer
        except (AttributeError, ReferenceError, RuntimeError):
            _forget_canvas_operator(operator)
            continue
        if same_scene:
            try:
                invalidate = getattr(operator, "_invalidate_snapshot", None)
                if callable(invalidate):
                    invalidate()
                else:
                    operator._snapshot = None
                operator._area.tag_redraw()
            except (AttributeError, ReferenceError, RuntimeError):
                _forget_canvas_operator(operator)


def _selected_view_layer_objects(view_layer) -> tuple:
    selected = []
    try:
        objects = tuple(view_layer.objects)
    except (AttributeError, ReferenceError, TypeError):
        objects = ()
    for obj in objects:
        try:
            if obj.select_get(view_layer=view_layer):
                selected.append(obj)
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            continue
    return tuple(selected)


def _selected_context_objects(context) -> tuple:
    """Use Blender's maintained selection collection without scanning a ViewLayer."""
    try:
        return tuple(context.selected_objects)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        return _selected_view_layer_objects(context.view_layer)


def _selection_signature(
    view_layer,
    selected_objects=None,
) -> tuple[int, tuple[int, ...]]:
    selected = (
        _selected_view_layer_objects(view_layer)
        if selected_objects is None else tuple(selected_objects)
    )
    active = view_layer.objects.active
    if not any(obj is active for obj in selected):
        active = None
    return (
        _pointer(active),
        tuple(
            sorted(
                _pointer(obj)
                for obj in selected
            )
        ),
    )


def _scene_owner_signature(scene) -> tuple:
    """Return a lightweight allocation-owner signature for deletion polling."""
    signature = []
    try:
        objects = tuple(scene.objects)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        return ()
    for obj in objects:
        try:
            data = getattr(obj, "adaptive_atlas", None)
            owner = "" if data is None else str(data.allocation_id or "").strip()
            if not owner and not bool(getattr(data, "enabled", False)):
                continue
            signature.append((
                _pointer(obj),
                str(getattr(obj, "name", "")),
                str(getattr(obj, "type", "")),
                bool(getattr(data, "enabled", False)),
                str(getattr(data, "allocation_state", "")),
                owner,
                str(getattr(data, "assigned_region_id", "")),
                bool(getattr(data, "locked", False)),
            ))
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            continue
    return tuple(signature)


def _double_click_seconds(context) -> float:
    try:
        milliseconds = int(context.preferences.inputs.mouse_double_click_time)
    except (AttributeError, TypeError, ValueError):
        milliseconds = 350
    return min(1.0, max(0.1, milliseconds / 1000.0))


def _preferred_geometry(context) -> EditorGeometry | None:
    preferences = get_addon_preferences(context)
    if preferences is None:
        return None
    if not preferences.editor_geometry_initialized:
        geometry = default_editor_geometry(context.region.width, context.region.height)
        preferences.editor_geometry_initialized = True
        preferences.editor_x = preferences.compact_x = geometry.x
        preferences.editor_y = preferences.compact_y = geometry.y
        preferences.editor_width = preferences.compact_width = geometry.width
        preferences.editor_height = preferences.compact_height = geometry.height
    geometry = clamp_editor_geometry(
        EditorGeometry(
            preferences.editor_x,
            preferences.editor_y,
            preferences.editor_width,
            preferences.editor_height,
        ),
        context.region.width,
        context.region.height,
    )
    preferences.editor_x = geometry.x
    preferences.editor_y = geometry.y
    preferences.editor_width = geometry.width
    preferences.editor_height = geometry.height
    return geometry


def _store_geometry(context, geometry: EditorGeometry) -> EditorGeometry | None:
    preferences = get_addon_preferences(context)
    if preferences is None:
        return None
    geometry = clamp_editor_geometry(
        geometry,
        context.region.width,
        context.region.height,
    )
    preferences.editor_geometry_initialized = True
    preferences.editor_x = geometry.x
    preferences.editor_y = geometry.y
    preferences.editor_width = geometry.width
    preferences.editor_height = geometry.height
    if not preferences.editor_expanded:
        preferences.compact_x = geometry.x
        preferences.compact_y = geometry.y
        preferences.compact_width = geometry.width
        preferences.compact_height = geometry.height
    return geometry


def _toggle_expanded(context) -> None:
    preferences = get_addon_preferences(context)
    if preferences is None:
        return
    current = _preferred_geometry(context)
    if current is None:
        return
    if preferences.editor_expanded:
        preferences.editor_expanded = False
        compact = EditorGeometry(
            preferences.compact_x,
            preferences.compact_y,
            preferences.compact_width,
            preferences.compact_height,
        )
        _store_geometry(context, compact)
        return
    preferences.compact_x = current.x
    preferences.compact_y = current.y
    preferences.compact_width = current.width
    preferences.compact_height = current.height
    right = current.x + current.width
    expanded = EditorGeometry(
        right - max(360.0, current.width * 1.65),
        current.y,
        max(360.0, current.width * 1.65),
        max(560.0, current.height * 1.25),
    )
    preferences.editor_expanded = True
    _store_geometry(context, expanded)


def _draw_rect(shader, batch_for_shader, rect, color) -> None:
    vertices = (
        (rect.x, rect.y),
        (rect.right, rect.y),
        (rect.right, rect.top),
        (rect.x, rect.top),
    )
    batch = batch_for_shader(
        shader,
        "TRIS",
        {"pos": vertices},
        indices=((0, 1, 2), (0, 2, 3)),
    )
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_outline(shader, batch_for_shader, rect, color, width=1.0) -> None:
    import gpu

    vertices = (
        (rect.x, rect.y),
        (rect.right, rect.y),
        (rect.right, rect.top),
        (rect.x, rect.top),
        (rect.x, rect.y),
    )
    batch = batch_for_shader(shader, "LINE_STRIP", {"pos": vertices})
    gpu.state.line_width_set(width)
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_inner_border(
    shader,
    batch_for_shader,
    rect,
    color,
    width=1.0,
) -> None:
    """Draw a uniform border entirely inside a rectangle's bounds."""
    thickness = min(float(width), rect.width * 0.5, rect.height * 0.5)
    if thickness <= 0.0:
        return
    inner_height = max(0.0, rect.height - 2.0 * thickness)
    edges = (
        ScreenRect(rect.x, rect.y, rect.width, thickness),
        ScreenRect(rect.x, rect.top - thickness, rect.width, thickness),
        ScreenRect(rect.x, rect.y + thickness, thickness, inner_height),
        ScreenRect(
            rect.right - thickness,
            rect.y + thickness,
            thickness,
            inner_height,
        ),
    )
    for edge in edges:
        _draw_rect(shader, batch_for_shader, edge, color)


def _draw_text(blf, text, x, y, size=11, color=(0.9, 0.9, 0.9, 1.0)) -> None:
    font_id = 0
    blf.size(font_id, size)
    blf.color(font_id, *color)
    blf.position(font_id, x, y, 0)
    blf.draw(font_id, text)


def _draw_button(
    shader,
    batch_for_shader,
    blf,
    rect,
    label,
    *,
    enabled,
    depressed=False,
) -> None:
    if depressed and enabled:
        fill = (0.12, 0.42, 0.52, 0.98)
        outline = (0.30, 0.88, 0.96, 1.0)
    else:
        fill = (0.15, 0.18, 0.22, 0.96) if enabled else (0.08, 0.09, 0.11, 0.85)
        outline = (0.46, 0.50, 0.57, 1.0) if enabled else (0.22, 0.24, 0.28, 1.0)
    text_color = (0.9, 0.92, 0.95, 1.0) if enabled else (0.42, 0.44, 0.48, 1.0)
    _draw_rect(shader, batch_for_shader, rect, fill)
    _draw_outline(shader, batch_for_shader, rect, outline)
    _draw_text(blf, label, rect.x + 7.0, rect.y + 5.0, 10, text_color)


def _preference_color(preferences, field):
    if preferences is None:
        return DEFAULT_EDITOR_COLORS[field]
    return tuple(getattr(preferences, field, DEFAULT_EDITOR_COLORS[field]))


def _region_style(region, preferences=None):
    label = region_display_label(region)
    colors = {
        "S": _preference_color(preferences, "split_color"),
        "S-O": _preference_color(preferences, "split_occupied_color"),
        "S-L": _preference_color(preferences, "split_locked_color"),
        "S-!": _preference_color(preferences, "error_color"),
        "O": _preference_color(preferences, "occupied_color"),
        "L": _preference_color(preferences, "locked_color"),
        "!": _preference_color(preferences, "error_color"),
        "F": _preference_color(preferences, "free_color"),
    }
    return colors[label], label


def _inset_rect(rect, amount) -> ScreenRect:
    inset = min(float(amount), rect.width * 0.25, rect.height * 0.25)
    return ScreenRect(
        rect.x + inset,
        rect.y + inset,
        max(0.0, rect.width - 2.0 * inset),
        max(0.0, rect.height - 2.0 * inset),
    )


def _owner_name(region, scene) -> str:
    if not region or not region.owner_uuid:
        return ""
    try:
        owner = BlenderRegionBridge(scene).resolve_uuid_to_object(region.owner_uuid)
    except RegionBridgeError:
        owner = None
    return owner.name if owner is not None else region.owner_label or "Unresolved"


def _include_manual_button_state(enabled: bool) -> tuple[str, bool]:
    """Return the authoritative artist-facing toggle label and visual state."""
    return "Include Manual", bool(enabled)


def _draw_selection_presentation(
    shader,
    batch_for_shader,
    blf,
    rect,
    presentation,
    preferences=None,
) -> None:
    """Draw one already-resolved visual selection treatment for one cell."""
    if presentation.object_kind is not None:
        inset = (
            4.0
            if presentation.editor_kind is EditorSelectionKind.PRIMARY
            else 2.0
        )
        _draw_inner_border(
            shader,
            batch_for_shader,
            _inset_rect(rect, inset),
            (
                *_preference_color(
                    preferences,
                    "active_highlight_color"
                    if presentation.object_kind is ObjectHighlightKind.ACTIVE
                    else "secondary_highlight_color",
                )[:3],
                presentation.object_strength,
            ),
            (
                3.0
                if presentation.object_kind is ObjectHighlightKind.ACTIVE
                else 2.0
            ),
        )
        marker = {
            ObjectHighlightKind.ACTIVE: "A",
            ObjectHighlightKind.SELECTED: "+",
            ObjectHighlightKind.CONTEXTUAL: ".",
        }[presentation.object_kind]
        if presentation.object_is_ancestor:
            marker += ">"
        if rect.width >= 26.0 and rect.height >= 26.0:
            _draw_text(
                blf,
                marker,
                rect.right - (18.0 if len(marker) > 1 else 11.0),
                rect.top - 12.0,
                9,
                (0.40, 1.0, 1.0, presentation.object_strength),
            )

    if presentation.editor_kind is EditorSelectionKind.FREE_GROUP:
        _draw_inner_border(
            shader,
            batch_for_shader,
            rect,
            (*_preference_color(preferences, "selection_highlight_color")[:3], 0.72),
            2.0,
        )
    elif presentation.editor_kind is EditorSelectionKind.PRIMARY:
        _draw_inner_border(
            shader,
            batch_for_shader,
            rect,
            _preference_color(preferences, "selection_highlight_color"),
            3.0,
        )


def _draw_canvas_snapshot(
    snapshot,
    scene,
    preferences=None,
    *,
    batch_cache=None,
) -> None:
    import blf
    import gpu
    from gpu_extras.batch import batch_for_shader as create_batch_for_shader

    def batch_for_shader(shader, primitive, content, *, indices=None):
        if batch_cache is None:
            return create_batch_for_shader(
                shader,
                primitive,
                content,
                indices=indices,
            )
        key = (
            primitive,
            tuple(
                (name, tuple(tuple(value) for value in values))
                for name, values in sorted(content.items())
            ),
            None if indices is None else tuple(tuple(item) for item in indices),
        )
        batch = batch_cache.get(key)
        if batch is None:
            batch = create_batch_for_shader(
                shader,
                primitive,
                content,
                indices=indices,
            )
            batch_cache[key] = batch
        return batch

    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    previous_blend = gpu.state.blend_get()
    previous_line_width = gpu.state.line_width_get()
    try:
        gpu.state.blend_set("ALPHA")
        layout = snapshot.layout
        _draw_rect(
            shader,
            batch_for_shader,
            layout.editor_rect,
            _preference_color(preferences, "editor_background_color"),
        )
        _draw_outline(
            shader,
            batch_for_shader,
            layout.editor_rect,
            _preference_color(preferences, "editor_border_color"),
        )
        _draw_text(
            blf,
            "Adaptive Atlas",
            layout.header_rect.x + 2.0,
            layout.header_rect.y + 7.0,
            12,
        )

        buttons = {
            button.action: button.screen_rect
            for button in layout.button_rects
        }
        close_rect = buttons["CLOSE"]
        _draw_rect(shader, batch_for_shader, close_rect, (0.24, 0.08, 0.09, 0.95))
        _draw_outline(shader, batch_for_shader, close_rect, (0.7, 0.25, 0.27, 1.0))
        _draw_text(blf, "X", close_rect.x + 7.0, close_rect.y + 5.0, 11)
        include_manual_label, include_manual_depressed = (
            _include_manual_button_state(snapshot.include_manual)
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["EXPAND"],
            "C" if getattr(preferences, "editor_expanded", False) else "E",
            enabled=True,
        )
        for handle in layout.resize_handles[:4]:
            _draw_inner_border(
                shader,
                batch_for_shader,
                handle.screen_rect,
                _preference_color(preferences, "editor_border_color"),
                2.0,
            )

        breadcrumb = " > ".join(
            item.label.replace(" Region", "") for item in snapshot.breadcrumbs
        )
        _draw_text(
            blf,
            breadcrumb[:42],
            layout.breadcrumb_rect.x + 2.0,
            layout.breadcrumb_rect.y + 4.0,
            9,
            (0.70, 0.74, 0.80, 1.0),
        )

        by_id = {region.region_id: region for region in snapshot.visible_regions}
        selection_presentations = {
            item.region_id: item
            for item in resolve_region_selection_presentations(snapshot)
        }
        for cell in layout.visible_cell_rects:
            region = by_id[cell.region_id]
            fill, marker = _region_style(region, preferences)
            _draw_rect(shader, batch_for_shader, cell.screen_rect, fill)
            _draw_outline(
                shader,
                batch_for_shader,
                cell.screen_rect,
                (0.48, 0.51, 0.56, 1.0),
            )
            if cell.screen_rect.width >= 26.0 and cell.screen_rect.height >= 26.0:
                _draw_text(
                    blf,
                    str(region.cell_number),
                    cell.screen_rect.x + 4.0,
                    cell.screen_rect.top - 12.0,
                    9,
                    (0.93, 0.95, 0.97, 1.0),
                )
                _draw_text(
                    blf,
                    marker,
                    cell.screen_rect.x + 4.0,
                    cell.screen_rect.y + 4.0,
                    10,
                )
            elif cell.screen_rect.width >= 18.0 and cell.screen_rect.height >= 18.0:
                _draw_text(
                    blf,
                    marker,
                    cell.screen_rect.x + 3.0,
                    cell.screen_rect.y + 3.0,
                    9,
                )
            presentation = selection_presentations.get(cell.region_id)
            if presentation is not None:
                _draw_selection_presentation(
                    shader,
                    batch_for_shader,
                    blf,
                    cell.screen_rect,
                    presentation,
                    preferences,
                )

        info = layout.info_rect
        selected = snapshot.selected_region
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["BACK"],
            "← Back",
            enabled=bool(snapshot.view_region_id),
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["ENTER"],
            "Enter",
            enabled=(
                selected is not None
                and selected.structural_state is NodeState.SPLIT
            ),
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["SPLIT"],
            "Split",
            enabled=snapshot.split_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["MERGE"],
            (
                "Merge Selected"
                if snapshot.selected_free_region_ids
                else "Merge"
            ),
            enabled=snapshot.merge_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["ASSIGN"],
            "Assign",
            enabled=snapshot.assign_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["LOCK"],
            "Lock",
            enabled=snapshot.lock_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["UNLOCK"],
            "Unlock",
            enabled=snapshot.unlock_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["FREE"],
            "Free",
            enabled=snapshot.free_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["PACK"],
            "Pack",
            enabled=snapshot.pack_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["PACK_ALL"],
            "Pack All",
            enabled=snapshot.pack_all_enabled,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["INCLUDE_MANUAL"],
            include_manual_label,
            enabled=True,
            depressed=include_manual_depressed,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["VALIDATE"],
            "Validate Atlas",
            enabled=True,
        )
        history = get_atlas_history(scene)
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["UNDO_ATLAS"],
            "Undo",
            enabled=history.can_undo,
        )
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["REDO_ATLAS"],
            "Redo",
            enabled=history.can_redo,
        )
        if selected is None:
            _draw_text(
                blf,
                "No region selected",
                info.x + 2.0,
                info.top - 14.0,
            )
            _draw_text(
                blf,
                "Click a cell to select",
                info.x + 2.0,
                info.top - 31.0,
                10,
            )
        else:
            tier_line, address_line, pixel_line, state_line = region_info_lines(
                selected
            )
            _draw_text(
                blf,
                tier_line,
                info.x + 2.0,
                info.top - 14.0,
                11,
            )
            _draw_text(
                blf,
                address_line,
                info.x + 2.0,
                info.top - 30.0,
                10,
            )
            _draw_text(
                blf,
                pixel_line,
                info.x + 2.0,
                info.top - 45.0,
                9,
            )
            _draw_text(
                blf,
                state_line,
                info.x + 2.0,
                info.top - 60.0,
                9,
            )
            owner_name = _owner_name(selected, scene)
            if snapshot.merge_selected_summary:
                detail = snapshot.merge_selected_summary
            elif (
                snapshot.status_message
                and not snapshot.status_message.startswith("Selected:")
            ):
                detail = snapshot.status_message
            elif owner_name:
                detail = f"Owner: {owner_name[:24]}"
            elif selected.structural_state is NodeState.SPLIT:
                detail = "Enter: Open split region"
            else:
                detail = "Click: Select region"
            if detail:
                _draw_text(
                    blf,
                    detail[:34],
                    info.x + 2.0,
                    info.top - 75.0,
                    9,
                )
        stats = snapshot.statistics
        _draw_text(
            blf,
            f"{stats.atlas_width}² · {stats.usage_percentage:.1f}% · "
            f"{stats.allocation_count} alloc · {stats.locked_count} locked",
            info.x + 2.0,
            info.top - 94.0,
            9,
            (0.70, 0.74, 0.80, 1.0),
        )
        _draw_text(
            blf,
            f"Raw free: {stats.raw_free_pixel_area}px² · "
            f"Largest allocatable: {stats.largest_available_region}²",
            info.x + 2.0,
            info.top - 109.0,
            9,
            (0.70, 0.74, 0.80, 1.0),
        )
        center = snapshot.message_center
        validation_count = snapshot.validation_issue_count
        _draw_button(
            shader,
            batch_for_shader,
            blf,
            buttons["MESSAGE_TOGGLE"],
            (
                f"⚠ {validation_count} Message{'s' if validation_count != 1 else ''}  >"
                if validation_count
                else f"Messages: {len(center.entries)}  >"
            ),
            enabled=bool(center.entries),
        )
        panel = layout.message_panel_rect
        message_list = layout.message_list_rect
        if panel is not None and message_list is not None:
            _draw_rect(
                shader,
                batch_for_shader,
                panel,
                _preference_color(preferences, "editor_background_color"),
            )
            _draw_outline(
                shader,
                batch_for_shader,
                panel,
                _preference_color(preferences, "editor_border_color"),
            )
            _draw_text(blf, "Messages", panel.x + 8.0, panel.top - 20.0, 12)
            _draw_button(
                shader,
                batch_for_shader,
                blf,
                buttons["MESSAGE_CLOSE"],
                "Close",
                enabled=True,
            )
            last_page = ((len(center.entries) - 1) // MESSAGE_PAGE_SIZE) * MESSAGE_PAGE_SIZE
            _draw_button(
                shader,
                batch_for_shader,
                blf,
                buttons["MESSAGE_PREV"],
                "Prev",
                enabled=center.index > 0,
            )
            _draw_button(
                shader,
                batch_for_shader,
                blf,
                buttons["MESSAGE_NEXT"],
                "Next",
                enabled=center.index < last_page,
            )
            page = center.entries[center.index:center.index + MESSAGE_PAGE_SIZE]
            row_height = message_list.height / float(MESSAGE_PAGE_SIZE)
            width = max(16, int((message_list.width - 8.0) / 6.5))
            for row_index, entry in enumerate(page):
                row_top = message_list.top - row_index * row_height
                color = (
                    _preference_color(preferences, "error_color")
                    if entry.severity.value == "ERROR"
                    else (0.95, 0.68, 0.20, 1.0)
                    if entry.severity.value == "WARNING"
                    else (0.70, 0.78, 0.88, 1.0)
                )
                _draw_text(
                    blf,
                    entry.severity.value,
                    message_list.x + 2.0,
                    row_top - 13.0,
                    8,
                    color,
                )
                lines = textwrap.wrap(
                    entry.message,
                    width=width,
                    break_long_words=False,
                    break_on_hyphens=False,
                )
                for line_index, line in enumerate(lines[:2]):
                    _draw_text(
                        blf,
                        line,
                        message_list.x + 2.0,
                        row_top - 27.0 - 12.0 * line_index,
                        8,
                        color,
                    )
    finally:
        gpu.state.line_width_set(previous_line_width)
        gpu.state.blend_set(previous_blend)


class ADAPTIVEATLAS_OT_canvas_action(bpy.types.Operator):
    """One finite Atlas mutation and one Atlas-local history transaction."""

    bl_idname = "adaptive_atlas.canvas_action"
    bl_label = "Adaptive Atlas Action"
    bl_options = {"REGISTER", "INTERNAL"}

    action: EnumProperty(
        items=(
            ("ASSIGN", "Assign", "Assign or move the active object"),
            ("SPLIT", "Split", "Split the selected region"),
            ("MERGE", "Merge", "Merge the selected region"),
            ("LOCK", "Lock", "Lock the selected allocation"),
            ("UNLOCK", "Unlock", "Unlock the selected allocation"),
            ("FREE", "Free", "Free the selected allocation"),
            ("PACK", "Pack", "Pack selected participating objects"),
            ("PACK_ALL", "Pack All", "Pack all participating objects"),
        ),
    )
    include_manual: BoolProperty(default=False, options={"HIDDEN"})

    def execute(self, context):
        migrated, message = migrate_project_schema(context.scene)
        if not migrated:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}
        state = get_editor_state(context.scene)
        controller = AtlasCanvasController(context.scene, state)
        before = begin_atlas_transaction(context.scene)
        if self.action == "FREE":
            success, message = set_objects_free(
                context.scene,
                _selected_view_layer_objects(context.view_layer),
            )
            result = controller.apply_project_action_result(success, message)
        elif self.action == "ASSIGN":
            result = controller.perform_selected_allocation_action(
                self.action,
                active_object=context.view_layer.objects.active,
            )
        elif self.action in {"LOCK", "UNLOCK"}:
            selected = tuple(
                obj
                for obj in _selected_context_objects(context)
                if getattr(obj, "type", None) == "MESH"
                and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
                and str(getattr(obj.adaptive_atlas, "allocation_state", ""))
                == "ALLOCATED"
            )
            success, message = set_objects_locked(
                context.scene,
                selected,
                self.action == "LOCK",
            )
            result = controller.apply_project_action_result(success, message)
        elif self.action == "SPLIT":
            result = controller.split_selected()
        elif self.action == "MERGE":
            result = controller.merge_selected_or_current()
        else:
            scope = (
                None
                if self.action == "PACK_ALL"
                else _selected_view_layer_objects(context.view_layer)
            )
            pack_result = run_scene_pack_with_feedback(
                context,
                scope_objects=scope,
                include_manual=bool(self.include_manual),
            )
            result = controller.apply_project_action_result(
                pack_result.mutated,
                pack_result.message,
            )
            if pack_result.no_op:
                self.report({"INFO"}, pack_result.message)
                return {"CANCELLED"}
        self.report({"INFO"} if result.success else {"ERROR"}, result.message)
        if not result.success:
            return {"CANCELLED"}
        commit_atlas_transaction(
            context.scene,
            self.action.replace("_", " ").title(),
            before,
        )
        notify_canvas_data_changed(context.scene)
        return {"FINISHED"}


class ADAPTIVEATLAS_OT_atlas_history(bpy.types.Operator):
    """Apply Atlas-local history without invoking Blender global Undo/Redo."""

    bl_idname = "adaptive_atlas.atlas_history"
    bl_label = "Adaptive Atlas History"
    bl_options = {"INTERNAL"}

    action: EnumProperty(
        items=(
            ("UNDO", "Undo", "Undo one Atlas transaction"),
            ("REDO", "Redo", "Redo one Atlas transaction"),
        )
    )

    def execute(self, context):
        success, message = (
            undo_atlas(context.scene)
            if self.action == "UNDO"
            else redo_atlas(context.scene)
        )
        state = get_editor_state(context.scene)
        state.status_message = message
        state.status_severity = "INFO" if success else "ERROR"
        if success:
            controller = AtlasCanvasController(context.scene, state)
            controller._normalize_after_mutation(state.canvas_selected_region_id)
            notify_canvas_data_changed(context.scene)
        self.report({"INFO"} if success else {"WARNING"}, message)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_canvas_modal(bpy.types.Operator):
    """Own one navigable canvas in the exact invoking 3D View region."""

    bl_idname = "adaptive_atlas.canvas_modal"
    bl_label = "Atlas Editor"
    bl_options = {"INTERNAL"}

    _running = False
    _draw_handle = None
    _key = None
    _window = None
    _screen = None
    _screen_pointer = 0
    _area = None
    _scene_name = ""
    _scene_pointer = 0
    _snapshot = None
    _timer = None
    _window_manager = None
    _last_selection_signature = (0, ())
    _last_owner_signature = ()
    _last_runtime_epoch = -1
    _snapshot_key = None
    _gpu_batch_cache = None
    _suspended = False
    _last_left_press_time = 0.0
    _last_left_press_region_id = ""
    _last_double_action_time = 0.0
    _last_double_action_region_id = ""
    _interaction_mode = ""
    _interaction_start_mouse = (0.0, 0.0)
    _interaction_start_geometry = None

    @classmethod
    def poll(cls, context):
        return (
            context.window is not None
            and context.area is not None
            and context.area.type == "VIEW_3D"
            and context.region is not None
            and context.region.type == "WINDOW"
        )

    def _matches_owner(self, context) -> bool:
        if not self._running:
            return False
        session = _CANVAS_HISTORY_SESSIONS.get(self._key)
        if (
            _pointer(context.window) != self._key[0]
            or _pointer(context.area) != self._key[1]
            or _pointer(context.region) != self._key[2]
            or (
                session is not None
                and str(getattr(context.scene, "name", ""))
                != session.scene_name
            )
        ):
            return False
        return (
            getattr(context.area, "type", None) == "VIEW_3D"
            and getattr(context.region, "type", None) == "WINDOW"
        )

    def _owner_still_exists(self) -> bool:
        return _owner_area_still_exists(
            self._window_manager,
            self._screen,
            self._key,
        )

    def _invalidate_snapshot(self) -> None:
        self._snapshot = None
        self._snapshot_key = None
        if self._gpu_batch_cache is not None:
            self._gpu_batch_cache.clear()

    def _current_snapshot_key(self, context, geometry, message_panel_side):
        state = get_editor_state(context.scene)
        return (
            state.refresh_revision,
            int(context.region.width),
            int(context.region.height),
            None if geometry is None else (
                geometry.x,
                geometry.y,
                geometry.width,
                geometry.height,
            ),
            str(message_panel_side),
            self._last_selection_signature,
        )

    def _refresh_snapshot(self, context):
        scene = context.scene
        view_layer = context.view_layer
        controller = AtlasCanvasController(
            scene,
            get_editor_state(scene),
        )
        preferences = get_addon_preferences(context)
        geometry = _preferred_geometry(context)
        message_panel_side = getattr(preferences, "message_panel_side", "RIGHT")
        snapshot_key = self._current_snapshot_key(
            context,
            geometry,
            message_panel_side,
        )
        if self._snapshot is not None and self._snapshot_key == snapshot_key:
            return controller, self._snapshot
        selected_objects = _selected_context_objects(context)
        active_object = view_layer.objects.active
        if not any(obj is active_object for obj in selected_objects):
            active_object = None
        self._snapshot = controller.snapshot(
            context.region.width,
            context.region.height,
            active_object=active_object,
            selected_objects=selected_objects,
            geometry=geometry,
            message_panel_side=message_panel_side,
        )
        self._snapshot_key = self._current_snapshot_key(
            context,
            geometry,
            message_panel_side,
        )
        return controller, self._snapshot

    def _draw(self) -> None:
        if _HISTORY_TRANSITION_ACTIVE:
            return
        try:
            if _ACTIVE_CANVASES.get(self._key) is not self:
                return
        except (AttributeError, ReferenceError, RuntimeError):
            return
        context = bpy.context
        try:
            matches_owner = self._matches_owner(context)
        except ReferenceError:
            _forget_canvas_operator(self)
            return
        if not matches_owner:
            return
        try:
            _controller, snapshot = self._refresh_snapshot(context)
            _draw_canvas_snapshot(
                snapshot,
                context.scene,
                get_addon_preferences(context),
                batch_cache=self._gpu_batch_cache,
            )
        except (RegionBridgeError, ValueError, ReferenceError):
            if not _canvas_operator_is_live(self):
                _forget_canvas_operator(self)
            return

    def _finish(self, *, preserve_session: bool = False) -> None:
        key = self._key
        owns_runtime = key is not None and _ACTIVE_CANVASES.get(key) is self
        history_pending = key is not None and key in _HISTORY_RESTORE_PENDING
        may_cleanup = owns_runtime or (
            key is not None
            and key not in _ACTIVE_CANVASES
            and not history_pending
        )
        if may_cleanup:
            if key in _CANVAS_RESOURCES:
                _cleanup_canvas_resources(self._key)
                self._timer = None
                self._draw_handle = None
            else:
                if self._timer is not None:
                    try:
                        self._window_manager.event_timer_remove(self._timer)
                    except (AttributeError, ReferenceError, RuntimeError, ValueError):
                        pass
                    self._timer = None
                if self._draw_handle is not None:
                    try:
                        bpy.types.SpaceView3D.draw_handler_remove(
                            self._draw_handle,
                            "WINDOW",
                        )
                    except (AttributeError, ReferenceError, RuntimeError, ValueError):
                        pass
                    self._draw_handle = None
        if owns_runtime:
            _ACTIVE_CANVASES.pop(key, None)
        self._running = False
        self._suspended = False
        self._window_manager = None
        self._interaction_mode = ""
        self._interaction_start_geometry = None
        self._snapshot = None
        self._snapshot_key = None
        if self._gpu_batch_cache is not None:
            self._gpu_batch_cache.clear()
        self._gpu_batch_cache = None
        if owns_runtime and not preserve_session:
            _CANVAS_HISTORY_SESSIONS.pop(key, None)
        if owns_runtime and not preserve_session:
            try:
                get_editor_state(bpy.context.scene).include_manual = False
            except (AttributeError, ReferenceError, RuntimeError, TypeError):
                pass
        try:
            self._area.tag_redraw()
        except (AttributeError, ReferenceError):
            pass

    def invoke(self, context, _event):
        if not self.poll(context):
            self.report({"ERROR"}, "Open Atlas Editor from a 3D View.")
            return {"CANCELLED"}
        if not context.scene.adaptive_atlas.region_state_json:
            self.report({"ERROR"}, "Initialize the atlas before opening the editor.")
            return {"CANCELLED"}

        key = _canvas_key(context.window, context.area, context.region)
        existing = _ACTIVE_CANVASES.get(key)
        if existing is not None and _canvas_operator_is_live(existing):
            self.report({"INFO"}, "Atlas Editor is already open in this 3D View.")
            return {"CANCELLED"}
        if existing is not None:
            _forget_canvas_operator(existing)

        self._key = key
        _CANVAS_HISTORY_SESSIONS[key] = _history_session(context, key)
        self._window = context.window
        self._screen = context.screen
        self._screen_pointer = _pointer(context.screen)
        self._window_manager = context.window_manager
        self._area = context.area
        self._scene_name = str(getattr(context.scene, "name", ""))
        self._scene_pointer = _pointer(context.scene)
        reconciled, message = reconcile_scene_allocations(context.scene)
        if not reconciled:
            state = get_editor_state(context.scene)
            state.status_message = message
            state.status_severity = "ERROR"
        selected_objects = _selected_context_objects(context)
        self._last_selection_signature = _selection_signature(
            context.view_layer,
            selected_objects,
        )
        self._last_owner_signature = _scene_owner_signature(context.scene)
        self._last_runtime_epoch = runtime_cache_epoch()
        self._snapshot_key = None
        self._gpu_batch_cache = {}
        self._last_left_press_time = 0.0
        self._last_left_press_region_id = ""
        self._last_double_action_time = 0.0
        self._last_double_action_region_id = ""
        self._interaction_mode = ""
        self._interaction_start_geometry = None
        self._running = True
        try:
            self._draw_handle = bpy.types.SpaceView3D.draw_handler_add(
                self._draw,
                (),
                "WINDOW",
                "POST_PIXEL",
            )
        except (ReferenceError, RuntimeError, ValueError) as error:
            self._running = False
            _CANVAS_HISTORY_SESSIONS.pop(key, None)
            self.report({"ERROR"}, f"Could not draw Atlas Editor: {error}")
            return {"CANCELLED"}
        try:
            self._timer = context.window_manager.event_timer_add(
                0.5,
                window=context.window,
            )
        except (ReferenceError, RuntimeError, ValueError) as error:
            self._finish()
            self.report({"ERROR"}, f"Could not monitor object selection: {error}")
            return {"CANCELLED"}
        _ACTIVE_CANVASES[key] = self
        _CANVAS_RESOURCES[key] = _CanvasResources(
            draw_handle=self._draw_handle,
            timer=self._timer,
            window_manager=self._window_manager,
            area=self._area,
        )
        if not context.window_manager.modal_handler_add(self):
            self._finish()
            self.report({"ERROR"}, "Could not start Atlas Editor input handling.")
            return {"CANCELLED"}
        _ensure_workspace_restore_timer()
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _preflight_modal_mutation(self, action: str, controller, context) -> bool:
        if action == "ASSIGN" and hasattr(controller, "validate_selected_assignment"):
            validation = controller.validate_selected_assignment(
                context.view_layer.objects.active,
            )
            if not validation.success:
                try:
                    self._area.tag_redraw()
                except (AttributeError, ReferenceError):
                    pass
                return False
        if action in {"PACK", "PACK_ALL"}:
            scope = (
                None
                if action == "PACK_ALL"
                else _selected_view_layer_objects(context.view_layer)
            )
            no_op = inspect_pack_scope(
                context.scene,
                scope_objects=scope,
                include_manual=get_editor_state(context.scene).include_manual,
            )
            if no_op is not None:
                controller.apply_project_action_result(False, no_op.message)
                try:
                    context.area.tag_redraw()
                except (AttributeError, ReferenceError):
                    pass
                return False
        return True

    def _run_mutation(self, context, action: str):
        try:
            return bpy.ops.adaptive_atlas.canvas_action(
                action=action,
                include_manual=get_editor_state(context.scene).include_manual,
            )
        except RuntimeError as error:
            # Blender promotes ERROR reports from nested operators to Python
            # exceptions. Keep the modal alive and expose the specific reason.
            get_editor_state(context.scene).status_message = str(error)
            get_editor_state(context.scene).status_severity = "ERROR"
            context.area.tag_redraw()
            return {"CANCELLED"}

    def _begin_geometry_interaction(self, context, mode, mouse_x, mouse_y):
        geometry = _preferred_geometry(context)
        if geometry is None:
            return False
        self._interaction_mode = mode
        self._interaction_start_mouse = (mouse_x, mouse_y)
        self._interaction_start_geometry = geometry
        return True

    def _update_geometry_interaction(self, context, mouse_x, mouse_y):
        start = self._interaction_start_geometry
        if start is None:
            return
        delta_x = mouse_x - self._interaction_start_mouse[0]
        delta_y = mouse_y - self._interaction_start_mouse[1]
        if self._interaction_mode == "DRAG":
            candidate = EditorGeometry(
                start.x + delta_x,
                start.y + delta_y,
                start.width,
                start.height,
            )
        else:
            direction = self._interaction_mode.removeprefix("RESIZE_")
            candidate = resize_editor_geometry(
                start,
                direction,
                delta_x,
                delta_y,
                context.region.width,
                context.region.height,
            )
        _store_geometry(context, candidate)
        self._invalidate_snapshot()
        context.area.tag_redraw()

    def _modal_impl(self, context, event):
        key = self._key
        if (
            key in _CANVAS_HISTORY_SESSIONS
            and _ACTIVE_CANVASES.get(key) is not self
        ):
            # The pre-history instance has been retired. Do not touch any RNA
            # it retained; a fresh modal is restored after Blender settles.
            return {"CANCELLED"}
        if _HISTORY_TRANSITION_ACTIVE:
            return {"RUNNING_MODAL"}
        if not self._running:
            self._finish()
            return {"CANCELLED"}

        if _pointer(context.window) != key[0]:
            return {"PASS_THROUGH"}

        session = _CANVAS_HISTORY_SESSIONS.get(key)
        owner_screen_is_active = bool(
            session is None
            or _pointer(context.screen) == session.screen_pointer
        )
        if not owner_screen_is_active:
            _suspend_canvas(self)
            return {"CANCELLED"}

        if (
            session is not None
            and str(getattr(context.scene, "name", "")) != session.scene_name
        ):
            self._finish()
            return {"CANCELLED"}

        if not self._matches_owner(context):
            return {"PASS_THROUGH"}

        # Resolve the current ViewLayer only after history synchronization and
        # exact context ownership checks. Never poll a retained pre-undo layer.
        view_layer = context.view_layer
        if event.type == "TIMER":
            changed = False
            selected_objects = _selected_context_objects(context)
            selection_signature = _selection_signature(
                view_layer,
                selected_objects,
            )
            if selection_signature != self._last_selection_signature:
                self._last_selection_signature = selection_signature
                get_editor_state(context.scene).request_refresh()
                changed = True

            current_runtime_epoch = runtime_cache_epoch()
            if current_runtime_epoch != self._last_runtime_epoch:
                self._last_runtime_epoch = current_runtime_epoch
                owner_signature = _scene_owner_signature(context.scene)
                if owner_signature != self._last_owner_signature:
                    reconciled, message = reconcile_scene_allocations(context.scene)
                    self._last_owner_signature = _scene_owner_signature(context.scene)
                    if not reconciled:
                        state = get_editor_state(context.scene)
                        state.status_message = message
                        state.status_severity = "ERROR"
                        state.request_refresh()
                    changed = True
            if changed:
                self._invalidate_snapshot()
                try:
                    context.area.tag_redraw()
                except (AttributeError, ReferenceError):
                    pass
            return {"RUNNING_MODAL"}

        try:
            controller, snapshot = self._refresh_snapshot(context)
        except (RegionBridgeError, ValueError, ReferenceError):
            self._finish()
            return {"CANCELLED"}

        # The operator is invoked with this exact WINDOW region overridden, so
        # these coordinates share the POST_PIXEL origin used by the layout.
        mouse_x = event.mouse_region_x
        mouse_y = event.mouse_region_y
        inside = snapshot.layout.interaction_rect.contains(mouse_x, mouse_y)

        if event.type == "U" and event.value == "PRESS" and event.alt and inside:
            action = "REDO" if event.shift else "UNDO"
            try:
                bpy.ops.adaptive_atlas.atlas_history(action=action)
            except RuntimeError as error:
                state = get_editor_state(context.scene)
                state.status_message = str(error)
                state.status_severity = "ERROR"
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if self._interaction_mode:
            if event.type == "MOUSEMOVE":
                self._update_geometry_interaction(context, mouse_x, mouse_y)
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                self._interaction_mode = ""
                self._interaction_start_geometry = None
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        now = time.monotonic()
        if event.type == "LEFTMOUSE" and event.value == "DOUBLE_CLICK" and inside:
            region_id = snapshot.layout.region_at(mouse_x, mouse_y)
            duplicate_fallback = bool(
                region_id
                and region_id == self._last_double_action_region_id
                and now - self._last_double_action_time <= 0.1
            )
            if (
                region_id
                and not snapshot.layout.button_at(mouse_x, mouse_y)
                and not duplicate_fallback
            ):
                selected = controller.select_from_layout(
                    snapshot.layout,
                    mouse_x,
                    mouse_y,
                    view_layer=view_layer,
                )
                region = controller.bridge.find_region(selected.region_id)
                if region is not None and region.structural_state is NodeState.SPLIT:
                    controller.enter_selected()
                elif region is not None and region.structural_state is NodeState.FREE:
                    if self._preflight_modal_mutation("ASSIGN", controller, context):
                        self._run_mutation(context, "ASSIGN")
                self._last_double_action_time = now
                self._last_double_action_region_id = region_id
            self._last_left_press_time = 0.0
            self._last_left_press_region_id = ""
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS" and inside:
            action = snapshot.layout.button_at(mouse_x, mouse_y)
            region_id = snapshot.layout.region_at(mouse_x, mouse_y)
            resize_direction = snapshot.layout.resize_at(mouse_x, mouse_y)
            if resize_direction:
                if self._begin_geometry_interaction(
                    context,
                    f"RESIZE_{resize_direction}",
                    mouse_x,
                    mouse_y,
                ):
                    return {"RUNNING_MODAL"}
            if action == "CLOSE":
                self._finish()
                return {"FINISHED"}
            if action == "EXPAND":
                _toggle_expanded(context)
                self._snapshot = None
            elif (
                snapshot.layout.header_rect.contains(mouse_x, mouse_y)
                and not action
            ):
                if self._begin_geometry_interaction(
                    context,
                    "DRAG",
                    mouse_x,
                    mouse_y,
                ):
                    return {"RUNNING_MODAL"}
            if action == "BACK":
                controller.back()
            elif action == "EXPAND":
                pass
            elif action == "ENTER":
                controller.enter_selected()
            elif action in {"SPLIT", "MERGE", "ASSIGN", "LOCK", "UNLOCK", "FREE", "PACK", "PACK_ALL"}:
                if self._preflight_modal_mutation(action, controller, context):
                    self._run_mutation(context, action)
            elif action == "INCLUDE_MANUAL":
                controller.toggle_include_manual()
            elif action == "VALIDATE":
                controller.validate_atlas()
            elif action == "UNDO_ATLAS":
                if get_atlas_history(context.scene).can_undo:
                    bpy.ops.adaptive_atlas.atlas_history(action="UNDO")
            elif action == "REDO_ATLAS":
                if get_atlas_history(context.scene).can_redo:
                    bpy.ops.adaptive_atlas.atlas_history(action="REDO")
            elif action == "MESSAGE_TOGGLE":
                if snapshot.message_center.entries:
                    controller.message_center_action("MESSAGE_TOGGLE")
            elif action == "MESSAGE_CLOSE":
                controller.message_center_action("MESSAGE_CLOSE")
            elif action in {"MESSAGE_PREV", "MESSAGE_NEXT"}:
                if snapshot.message_center.expanded and len(snapshot.message_center.entries) > MESSAGE_PAGE_SIZE:
                    controller.message_center_action(action)
            elif (
                snapshot.layout.message_panel_rect is not None
                and snapshot.layout.message_panel_rect.contains(mouse_x, mouse_y)
            ):
                pass
            elif (
                region_id
                and not bool(event.shift)
                and region_id == self._last_left_press_region_id
                and now - self._last_left_press_time
                <= _double_click_seconds(context)
            ):
                selected = controller.select_from_layout(
                    snapshot.layout,
                    mouse_x,
                    mouse_y,
                    view_layer=view_layer,
                )
                region = controller.bridge.find_region(selected.region_id)
                if region is not None and region.structural_state is NodeState.SPLIT:
                    controller.enter_selected()
                elif region is not None and region.structural_state is NodeState.FREE:
                    if self._preflight_modal_mutation("ASSIGN", controller, context):
                        self._run_mutation(context, "ASSIGN")
                self._last_double_action_time = now
                self._last_double_action_region_id = region_id
                self._last_left_press_time = 0.0
                self._last_left_press_region_id = ""
            else:
                controller.select_from_layout(
                    snapshot.layout,
                    mouse_x,
                    mouse_y,
                    view_layer=view_layer,
                    extend=bool(event.shift),
                )
                if region_id and not bool(event.shift):
                    self._last_left_press_time = now
                    self._last_left_press_region_id = region_id
                else:
                    self._last_left_press_time = 0.0
                    self._last_left_press_region_id = ""
            if action:
                self._last_left_press_time = 0.0
                self._last_left_press_region_id = ""
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type in _POINTER_EVENTS and inside:
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def modal(self, context, event):
        try:
            return self._modal_impl(context, event)
        except ReferenceError:
            # Blender may invalidate an operator StructRNA after a nested
            # finite mutation. Never leave that dead wrapper cached as open.
            _forget_canvas_operator(self)
            return {"CANCELLED"}

    def cancel(self, _context):
        try:
            self._finish()
        except ReferenceError:
            _forget_canvas_operator(self)

    def __del__(self):
        try:
            self._finish()
        except (AttributeError, ReferenceError, RuntimeError):
            _forget_canvas_operator(self)


class ADAPTIVEATLAS_OT_open_canvas(bpy.types.Operator):
    """Start the canvas in this area's exact WINDOW region."""

    bl_idname = "adaptive_atlas.open_canvas"
    bl_label = "Open Atlas Editor"
    bl_description = "Open the navigable Atlas canvas in this 3D View"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return (
            context.window is not None
            and context.area is not None
            and context.area.type == "VIEW_3D"
            and hasattr(context.scene, "adaptive_atlas")
            and bool(context.scene.adaptive_atlas.region_state_json)
        )

    def execute(self, context):
        target_region = _find_window_region(context.area)
        if target_region is None:
            self.report({"ERROR"}, "This 3D View has no drawable WINDOW region.")
            return {"CANCELLED"}
        if canvas_is_open(context.window, context.area):
            self.report({"INFO"}, "Atlas Editor is already open in this 3D View.")
            context.area.tag_redraw()
            return {"FINISHED"}
        _SUSPENDED_CANVASES.pop(
            _canvas_key(context.window, context.area, target_region),
            None,
        )

        with context.temp_override(
            window=context.window,
            area=context.area,
            region=target_region,
        ):
            result = bpy.ops.adaptive_atlas.canvas_modal("INVOKE_DEFAULT")
        if "RUNNING_MODAL" not in result:
            self.report({"ERROR"}, "Could not open the Atlas Editor.")
            return {"CANCELLED"}
        return {"FINISHED"}


CANVAS_OPERATOR_CLASSES = (
    ADAPTIVEATLAS_OT_canvas_action,
    ADAPTIVEATLAS_OT_atlas_history,
    ADAPTIVEATLAS_OT_canvas_modal,
    ADAPTIVEATLAS_OT_open_canvas,
)
