"""Blender runtime for the compact, navigable Atlas canvas."""

from __future__ import annotations

from dataclasses import dataclass
import time

import bpy

from ..core.allocation_models import NodeState
from ..editor import (
    AtlasCanvasController,
    BlenderRegionBridge,
    EditorSelectionKind,
    ObjectHighlightKind,
    RegionBridgeError,
    ScreenRect,
    get_editor_state,
    region_display_label,
    region_info_lines,
    resolve_region_selection_presentations,
)
from .allocation import run_scene_pack


_ACTIVE_CANVASES = {}
_SUSPENDED_CANVASES = {}
_RESTORE_TIMER_REGISTERED = False


@dataclass(slots=True)
class _CanvasRestoreState:
    """Minimal session identity retained while its workspace is inactive."""

    key: tuple[int, int, int]
    window: object
    window_manager: object
    screen: object
    scene: object
    scene_pointer: int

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


def _ensure_workspace_restore_timer() -> None:
    global _RESTORE_TIMER_REGISTERED
    timers = _restore_timer_api()
    if timers is None or _RESTORE_TIMER_REGISTERED:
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
    with bpy.context.temp_override(
        window=state.window,
        area=area,
        region=region,
    ):
        return bpy.ops.adaptive_atlas.canvas_modal("INVOKE_DEFAULT")


def _suspend_canvas(operator) -> None:
    """Detach draw/input resources while retaining only safe session identity."""
    if operator._key is None:
        operator._finish()
        return
    _SUSPENDED_CANVASES[operator._key] = _CanvasRestoreState(
        key=operator._key,
        window=operator._window,
        window_manager=operator._window_manager,
        screen=operator._screen,
        scene=operator._scene,
        scene_pointer=operator._scene_pointer,
    )
    operator._finish()
    _ensure_workspace_restore_timer()


def _workspace_restore_timer():
    """Detach inactive workspace handlers and recreate one fresh modal on return."""
    global _RESTORE_TIMER_REGISTERED
    for operator in tuple(_ACTIVE_CANVASES.values()):
        if not getattr(operator, "_running", False):
            continue
        if not operator._owner_still_exists():
            operator._finish()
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
        if not _owner_area_still_exists(
            state.window_manager,
            state.screen,
            key,
        ):
            _SUSPENDED_CANVASES.pop(key, None)
            continue
        try:
            if (
                _pointer(state.window.screen) != _pointer(state.screen)
                or _pointer(state.window.scene) != state.scene_pointer
            ):
                continue
        except (AttributeError, ReferenceError, TypeError):
            _SUSPENDED_CANVASES.pop(key, None)
            continue
        if key in _ACTIVE_CANVASES:
            _SUSPENDED_CANVASES.pop(key, None)
            continue
        area, region = _resolve_owner_area_region(state.screen, key)
        if area is None or region is None:
            _SUSPENDED_CANVASES.pop(key, None)
            continue

        _SUSPENDED_CANVASES.pop(key, None)
        try:
            result = _invoke_canvas_restore(state, area, region)
        except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
            result = {"CANCELLED"}
        if "RUNNING_MODAL" not in result and key not in _ACTIVE_CANVASES:
            _SUSPENDED_CANVASES[key] = state

    if _ACTIVE_CANVASES or _SUSPENDED_CANVASES:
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
    return bool(
        (operator is not None and getattr(operator, "_running", False))
        or key in _SUSPENDED_CANVASES
    )


def shutdown_all_canvases() -> None:
    """Remove every draw handler during extension unregistration."""
    for operator in tuple(_ACTIVE_CANVASES.values()):
        try:
            operator._finish()
        except (AttributeError, ReferenceError, RuntimeError, ValueError):
            pass
    _ACTIVE_CANVASES.clear()
    _SUSPENDED_CANVASES.clear()
    _unregister_workspace_restore_timer()


def notify_canvas_data_changed(scene) -> None:
    """Invalidate and redraw canvases that display this Scene's atlas data."""
    scene_pointer = _pointer(scene)
    get_editor_state(scene).request_refresh()
    for operator in tuple(_ACTIVE_CANVASES.values()):
        if (
            getattr(operator, "_running", False)
            and operator._scene_pointer == scene_pointer
        ):
            operator._snapshot = None
            try:
                operator._area.tag_redraw()
            except (AttributeError, ReferenceError):
                pass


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


def _selection_signature(view_layer) -> tuple[int, tuple[int, ...]]:
    return (
        _pointer(view_layer.objects.active),
        tuple(
            sorted(
                _pointer(obj)
                for obj in _selected_view_layer_objects(view_layer)
            )
        ),
    )


def _double_click_seconds(context) -> float:
    try:
        milliseconds = int(context.preferences.inputs.mouse_double_click_time)
    except (AttributeError, TypeError, ValueError):
        milliseconds = 350
    return min(1.0, max(0.1, milliseconds / 1000.0))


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
) -> None:
    fill = (0.15, 0.18, 0.22, 0.96) if enabled else (0.08, 0.09, 0.11, 0.85)
    outline = (0.46, 0.50, 0.57, 1.0) if enabled else (0.22, 0.24, 0.28, 1.0)
    text_color = (0.9, 0.92, 0.95, 1.0) if enabled else (0.42, 0.44, 0.48, 1.0)
    _draw_rect(shader, batch_for_shader, rect, fill)
    _draw_outline(shader, batch_for_shader, rect, outline)
    _draw_text(blf, label, rect.x + 7.0, rect.y + 5.0, 10, text_color)


def _region_style(region):
    label = region_display_label(region)
    colors = {
        "S": (0.12, 0.28, 0.48, 0.92),
        "S-O": (0.07, 0.40, 0.39, 0.92),
        "S-L": (0.52, 0.12, 0.25, 0.92),
        "S-!": (0.58, 0.22, 0.06, 0.94),
        "O": (0.12, 0.40, 0.25, 0.92),
        "L": (0.55, 0.06, 0.08, 0.94),
        "!": (0.55, 0.20, 0.08, 0.92),
        "F": (0.16, 0.18, 0.21, 0.90),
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


def _draw_selection_presentation(
    shader,
    batch_for_shader,
    blf,
    rect,
    presentation,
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
            (0.18, 0.90, 0.95, presentation.object_strength),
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
            (1.0, 0.72, 0.16, 0.72),
            2.0,
        )
    elif presentation.editor_kind is EditorSelectionKind.PRIMARY:
        _draw_inner_border(
            shader,
            batch_for_shader,
            rect,
            (1.0, 0.72, 0.16, 1.0),
            3.0,
        )


def _draw_canvas_snapshot(snapshot, scene) -> None:
    import blf
    import gpu
    from gpu_extras.batch import batch_for_shader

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
            (0.035, 0.04, 0.05, 0.94),
        )
        _draw_outline(
            shader,
            batch_for_shader,
            layout.editor_rect,
            (0.35, 0.38, 0.43, 1.0),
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
            fill, marker = _region_style(region)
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
            buttons["REPACK"],
            "Repack",
            enabled=snapshot.repack_enabled,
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
    finally:
        gpu.state.line_width_set(previous_line_width)
        gpu.state.blend_set(previous_blend)


class ADAPTIVEATLAS_OT_canvas_modal(bpy.types.Operator):
    """Own one navigable canvas in the exact invoking 3D View region."""

    bl_idname = "adaptive_atlas.canvas_modal"
    bl_label = "Adaptive Atlas Canvas"
    bl_options = {"INTERNAL"}

    _running = False
    _draw_handle = None
    _key = None
    _window = None
    _screen = None
    _screen_pointer = 0
    _area = None
    _region = None
    _scene = None
    _view_layer = None
    _scene_pointer = 0
    _snapshot = None
    _timer = None
    _window_manager = None
    _last_selection_signature = (0, ())
    _suspended = False
    _last_left_press_time = 0.0
    _last_left_press_region_id = ""
    _last_double_action_time = 0.0
    _last_double_action_region_id = ""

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
        if (
            _pointer(context.window) != self._key[0]
            or _pointer(context.area) != self._key[1]
            or _pointer(context.region) != self._key[2]
            or _pointer(context.scene) != self._scene_pointer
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

    def _refresh_snapshot(self, context):
        controller = AtlasCanvasController(
            self._scene,
            get_editor_state(self._scene),
        )
        self._snapshot = controller.snapshot(
            context.region.width,
            context.region.height,
            active_object=self._view_layer.objects.active,
            selected_objects=_selected_view_layer_objects(
                self._view_layer
            ),
        )
        return controller, self._snapshot

    def _draw(self) -> None:
        context = bpy.context
        if not self._matches_owner(context):
            return
        try:
            _controller, snapshot = self._refresh_snapshot(context)
            _draw_canvas_snapshot(snapshot, self._scene)
        except (RegionBridgeError, ValueError, ReferenceError):
            return

    def _finish(self) -> None:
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
            except (ReferenceError, RuntimeError, ValueError):
                pass
            self._draw_handle = None
        if self._key is not None and _ACTIVE_CANVASES.get(self._key) is self:
            _ACTIVE_CANVASES.pop(self._key, None)
        self._running = False
        self._suspended = False
        self._window_manager = None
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
        if existing is not None and getattr(existing, "_running", False):
            self.report({"INFO"}, "Atlas Editor is already open in this 3D View.")
            return {"CANCELLED"}

        self._key = key
        self._window = context.window
        self._screen = context.screen
        self._screen_pointer = _pointer(context.screen)
        self._window_manager = context.window_manager
        self._area = context.area
        self._region = context.region
        self._scene = context.scene
        self._view_layer = context.view_layer
        self._scene_pointer = _pointer(context.scene)
        self._last_selection_signature = _selection_signature(
            context.view_layer
        )
        self._last_left_press_time = 0.0
        self._last_left_press_region_id = ""
        self._last_double_action_time = 0.0
        self._last_double_action_region_id = ""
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
            self.report({"ERROR"}, f"Could not draw Atlas Editor: {error}")
            return {"CANCELLED"}
        try:
            self._timer = context.window_manager.event_timer_add(
                0.2,
                window=context.window,
            )
        except (ReferenceError, RuntimeError, ValueError) as error:
            self._finish()
            self.report({"ERROR"}, f"Could not monitor object selection: {error}")
            return {"CANCELLED"}
        _ACTIVE_CANVASES[key] = self
        if not context.window_manager.modal_handler_add(self):
            self._finish()
            self.report({"ERROR"}, "Could not start Atlas Editor input handling.")
            return {"CANCELLED"}
        _ensure_workspace_restore_timer()
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _run_project_action(self, controller, action: str):
        success, message = run_scene_pack(self._scene)
        if success and action == "REPACK":
            message = message.replace("Packed ", "Repacked ", 1)
        return controller.apply_project_action_result(success, message)

    def modal(self, context, event):
        if not self._running or not self._owner_still_exists():
            self._finish()
            return {"CANCELLED"}

        if _pointer(context.window) != self._key[0]:
            return {"PASS_THROUGH"}

        owner_screen_is_active = (
            _pointer(self._window.screen) == self._screen_pointer
        )
        if not owner_screen_is_active:
            _suspend_canvas(self)
            return {"CANCELLED"}

        if _pointer(self._window.scene) != self._scene_pointer:
            self._finish()
            return {"CANCELLED"}

        selection_signature = _selection_signature(self._view_layer)
        if selection_signature != self._last_selection_signature:
            self._last_selection_signature = selection_signature
            self._snapshot = None
            get_editor_state(self._scene).request_refresh()
            try:
                self._area.tag_redraw()
            except (AttributeError, ReferenceError):
                pass

        if not self._matches_owner(context):
            return {"PASS_THROUGH"}

        try:
            controller, snapshot = self._refresh_snapshot(context)
        except (RegionBridgeError, ValueError, ReferenceError):
            self._finish()
            return {"CANCELLED"}

        # The operator is invoked with this exact WINDOW region overridden, so
        # these coordinates share the POST_PIXEL origin used by the layout.
        mouse_x = event.mouse_region_x
        mouse_y = event.mouse_region_y
        inside = snapshot.layout.editor_rect.contains(mouse_x, mouse_y)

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
                controller.activate_from_layout(
                    snapshot.layout,
                    mouse_x,
                    mouse_y,
                    active_object=self._view_layer.objects.active,
                    view_layer=self._view_layer,
                )
                self._last_double_action_time = now
                self._last_double_action_region_id = region_id
            self._last_left_press_time = 0.0
            self._last_left_press_region_id = ""
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS" and inside:
            action = snapshot.layout.button_at(mouse_x, mouse_y)
            region_id = snapshot.layout.region_at(mouse_x, mouse_y)
            if action == "CLOSE":
                self._finish()
                return {"FINISHED"}
            if action == "BACK":
                controller.back()
            elif action == "ENTER":
                controller.enter_selected()
            elif action == "SPLIT":
                controller.split_selected()
            elif action == "MERGE":
                controller.merge_selected_or_current()
            elif action in {"ASSIGN", "LOCK", "UNLOCK", "FREE"}:
                controller.perform_selected_allocation_action(
                    action,
                    active_object=self._view_layer.objects.active,
                )
            elif action in {"PACK", "REPACK"}:
                self._run_project_action(controller, action)
            elif (
                region_id
                and not bool(event.shift)
                and region_id == self._last_left_press_region_id
                and now - self._last_left_press_time
                <= _double_click_seconds(context)
            ):
                controller.activate_from_layout(
                    snapshot.layout,
                    mouse_x,
                    mouse_y,
                    active_object=self._view_layer.objects.active,
                    view_layer=self._view_layer,
                )
                self._last_double_action_time = now
                self._last_double_action_region_id = region_id
                self._last_left_press_time = 0.0
                self._last_left_press_region_id = ""
            else:
                controller.select_from_layout(
                    snapshot.layout,
                    mouse_x,
                    mouse_y,
                    view_layer=self._view_layer,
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

    def cancel(self, _context):
        self._finish()

    def __del__(self):
        self._finish()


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
    ADAPTIVEATLAS_OT_canvas_modal,
    ADAPTIVEATLAS_OT_open_canvas,
)
