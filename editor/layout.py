"""Canonical screen-space geometry for the navigable Atlas canvas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


DEFAULT_WIDTH_RATIO = 0.18
MIN_EDITOR_WIDTH = 184.0
MAX_EDITOR_WIDTH = 336.0
VIEWPORT_MARGIN = 16.0
PANEL_PADDING = 8.0
HEADER_HEIGHT = 26.0
BREADCRUMB_HEIGHT = 20.0
INFO_HEIGHT = 306.0
MIN_INFO_HEIGHT = 306.0
BUTTON_HEIGHT = 20.0
BUTTON_GAP = 6.0
RESIZE_HANDLE_SIZE = 14.0
RESIZE_EDGE_SIZE = 6.0
MESSAGE_PANEL_GAP = 4.0
MESSAGE_PANEL_WIDTH = 280.0


@dataclass(frozen=True, slots=True)
class EditorGeometry:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class ScreenRect:
    """One immutable rectangle in region-relative POST_PIXEL coordinates."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def top(self) -> float:
        return self.y + self.height

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width * 0.5, self.y + self.height * 0.5)

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.right and self.y <= y <= self.top


@dataclass(frozen=True, slots=True)
class CanvasCellLayout:
    """Stable region identity paired with its exact rendered rectangle."""

    region_id: str
    screen_rect: ScreenRect


@dataclass(frozen=True, slots=True)
class CanvasButtonLayout:
    """One editor control and its exact rendered rectangle."""

    action: str
    screen_rect: ScreenRect


@dataclass(frozen=True, slots=True)
class CanvasResizeHandleLayout:
    """One canonical edge/corner resize hitbox."""

    direction: str
    screen_rect: ScreenRect


@dataclass(frozen=True, slots=True)
class EditorLayout:
    """Complete canonical geometry used by both drawing and hit-testing."""

    editor_rect: ScreenRect
    header_rect: ScreenRect
    breadcrumb_rect: ScreenRect
    canvas_rect: ScreenRect
    info_rect: ScreenRect
    interaction_rect: ScreenRect
    message_indicator_rect: ScreenRect
    message_panel_rect: ScreenRect | None
    message_list_rect: ScreenRect | None
    resize_handle_rect: ScreenRect
    resize_handles: tuple[CanvasResizeHandleLayout, ...]
    button_rects: tuple[CanvasButtonLayout, ...]
    visible_cell_rects: tuple[CanvasCellLayout, ...]

    def button_at(self, x: float, y: float) -> str:
        for button in self.button_rects:
            if button.screen_rect.contains(x, y):
                return button.action
        return ""

    def region_at(self, x: float, y: float) -> str:
        for cell in self.visible_cell_rects:
            if cell.screen_rect.contains(x, y):
                return cell.region_id
        return ""

    def resize_at(self, x: float, y: float) -> str:
        for handle in self.resize_handles:
            if handle.screen_rect.contains(x, y):
                return handle.direction
        return ""


def _editor_width(viewport_width: float, viewport_height: float) -> float:
    available_width = max(1.0, viewport_width - 2.0 * VIEWPORT_MARGIN)
    available_height = max(1.0, viewport_height - 2.0 * VIEWPORT_MARGIN)
    height_limited_width = max(
        1.0,
        available_height
        - INFO_HEIGHT
        - BREADCRUMB_HEIGHT
        - HEADER_HEIGHT
        - 2.0 * PANEL_PADDING,
    )
    preferred = viewport_width * DEFAULT_WIDTH_RATIO
    preferred = max(MIN_EDITOR_WIDTH, min(MAX_EDITOR_WIDTH, preferred))
    return min(preferred, available_width, height_limited_width)


def default_editor_geometry(
    viewport_width: float,
    viewport_height: float,
) -> EditorGeometry:
    width = _editor_width(viewport_width, viewport_height)
    height = (
        width
        + INFO_HEIGHT
        + BREADCRUMB_HEIGHT
        + HEADER_HEIGHT
        + 2.0 * PANEL_PADDING
    )
    return clamp_editor_geometry(
        EditorGeometry(
            VIEWPORT_MARGIN,
            VIEWPORT_MARGIN,
            width,
            height,
        ),
        viewport_width,
        viewport_height,
    )


def clamp_editor_geometry(
    geometry: EditorGeometry,
    viewport_width: float,
    viewport_height: float,
) -> EditorGeometry:
    """Keep geometry reachable, shifting before shrinking whenever possible."""
    available_width = max(1.0, viewport_width - 2.0 * VIEWPORT_MARGIN)
    available_height = max(1.0, viewport_height - 2.0 * VIEWPORT_MARGIN)
    width = min(max(1.0, float(geometry.width)), available_width)
    height = min(max(1.0, float(geometry.height)), available_height)
    max_x = max(VIEWPORT_MARGIN, viewport_width - VIEWPORT_MARGIN - width)
    max_y = max(VIEWPORT_MARGIN, viewport_height - VIEWPORT_MARGIN - height)
    return EditorGeometry(
        min(max(float(geometry.x), VIEWPORT_MARGIN), max_x),
        min(max(float(geometry.y), VIEWPORT_MARGIN), max_y),
        width,
        height,
    )


def resize_editor_geometry(
    geometry: EditorGeometry,
    direction: str,
    delta_x: float,
    delta_y: float,
    viewport_width: float,
    viewport_height: float,
) -> EditorGeometry:
    """Resize one canonical edge/corner while keeping the opposite edge fixed."""
    left = float(geometry.x)
    bottom = float(geometry.y)
    right = left + float(geometry.width)
    top = bottom + float(geometry.height)
    available_width = max(1.0, viewport_width - 2.0 * VIEWPORT_MARGIN)
    available_height = max(1.0, viewport_height - 2.0 * VIEWPORT_MARGIN)
    minimum_width = min(MIN_EDITOR_WIDTH, available_width)
    minimum_height = min(360.0, available_height)

    if "LEFT" in direction:
        left = min(left + delta_x, right - minimum_width)
    if "RIGHT" in direction:
        right = max(right + delta_x, left + minimum_width)
    if "BOTTOM" in direction:
        bottom = min(bottom + delta_y, top - minimum_height)
    if "TOP" in direction:
        top = max(top + delta_y, bottom + minimum_height)

    return clamp_editor_geometry(
        EditorGeometry(left, bottom, right - left, top - bottom),
        viewport_width,
        viewport_height,
    )


def compute_editor_layout(
    viewport_width: float,
    viewport_height: float,
    atlas_size: int,
    visible_regions: Iterable[object],
    *,
    view_x: int = 0,
    view_y: int = 0,
    view_size: int | None = None,
    geometry: EditorGeometry | None = None,
    message_panel_expanded: bool = False,
    message_panel_side: str = "RIGHT",
) -> EditorLayout:
    """Return compact editor geometry and exact pixel-to-screen cells."""
    if viewport_width <= 0 or viewport_height <= 0:
        raise ValueError("Viewport dimensions must be positive.")
    if atlas_size <= 0:
        raise ValueError("Atlas size must be positive.")
    if view_size is None:
        view_size = atlas_size
    if view_size <= 0:
        raise ValueError("Canvas pixel-view size must be positive.")

    if geometry is None:
        geometry = default_editor_geometry(viewport_width, viewport_height)
    else:
        geometry = clamp_editor_geometry(
            geometry,
            viewport_width,
            viewport_height,
        )
    editor_width = geometry.width
    editor_height = geometry.height
    editor_x = geometry.x
    editor_y = geometry.y
    inner_width = max(1.0, editor_width - 2.0 * PANEL_PADDING)
    canvas_height_limit = max(
        1.0,
        editor_height
        - MIN_INFO_HEIGHT
        - BREADCRUMB_HEIGHT
        - HEADER_HEIGHT
        - 4.0 * PANEL_PADDING,
    )
    canvas_size = min(inner_width, canvas_height_limit)
    info_height = max(
        1.0,
        editor_height
        - canvas_size
        - BREADCRUMB_HEIGHT
        - HEADER_HEIGHT
        - 4.0 * PANEL_PADDING,
    )
    editor_rect = ScreenRect(
        editor_x,
        editor_y,
        editor_width,
        editor_height,
    )
    info_rect = ScreenRect(
        editor_x + PANEL_PADDING,
        editor_y + PANEL_PADDING,
        canvas_size,
        info_height,
    )
    canvas_rect = ScreenRect(
        editor_x + PANEL_PADDING,
        info_rect.top + PANEL_PADDING,
        canvas_size,
        canvas_size,
    )
    breadcrumb_rect = ScreenRect(
        editor_x + PANEL_PADDING,
        canvas_rect.top + PANEL_PADDING,
        canvas_size,
        BREADCRUMB_HEIGHT,
    )
    header_rect = ScreenRect(
        editor_x + PANEL_PADDING,
        breadcrumb_rect.top,
        canvas_size,
        HEADER_HEIGHT,
    )
    close_size = HEADER_HEIGHT - 4.0
    close_rect = ScreenRect(
        header_rect.right - close_size,
        header_rect.y + 2.0,
        close_size,
        close_size,
    )
    expand_rect = ScreenRect(
        close_rect.x - close_size - 4.0,
        close_rect.y,
        close_size,
        close_size,
    )
    resize_handle_rect = ScreenRect(
        editor_rect.right - RESIZE_HANDLE_SIZE,
        editor_rect.y,
        RESIZE_HANDLE_SIZE,
        RESIZE_HANDLE_SIZE,
    )
    corner = min(RESIZE_HANDLE_SIZE, editor_rect.width * 0.25, editor_rect.height * 0.25)
    edge_width = max(0.0, editor_rect.width - 2.0 * corner)
    edge_height = max(0.0, editor_rect.height - 2.0 * corner)
    resize_handles = (
        CanvasResizeHandleLayout(
            "BOTTOM_LEFT",
            ScreenRect(editor_rect.x, editor_rect.y, corner, corner),
        ),
        CanvasResizeHandleLayout(
            "BOTTOM_RIGHT",
            resize_handle_rect,
        ),
        CanvasResizeHandleLayout(
            "TOP_LEFT",
            ScreenRect(editor_rect.x, editor_rect.top - corner, corner, corner),
        ),
        CanvasResizeHandleLayout(
            "TOP_RIGHT",
            ScreenRect(editor_rect.right - corner, editor_rect.top - corner, corner, corner),
        ),
        CanvasResizeHandleLayout(
            "LEFT",
            ScreenRect(editor_rect.x, editor_rect.y + corner, RESIZE_EDGE_SIZE, edge_height),
        ),
        CanvasResizeHandleLayout(
            "RIGHT",
            ScreenRect(editor_rect.right - RESIZE_EDGE_SIZE, editor_rect.y + corner, RESIZE_EDGE_SIZE, edge_height),
        ),
        CanvasResizeHandleLayout(
            "BOTTOM",
            ScreenRect(editor_rect.x + corner, editor_rect.y, edge_width, RESIZE_EDGE_SIZE),
        ),
        CanvasResizeHandleLayout(
            "TOP",
            ScreenRect(editor_rect.x + corner, editor_rect.top - RESIZE_EDGE_SIZE, edge_width, RESIZE_EDGE_SIZE),
        ),
    )
    controls_y = info_rect.y + RESIZE_HANDLE_SIZE + 2.0
    navigation_width = (canvas_size - BUTTON_GAP) * 0.5
    back_rect = ScreenRect(
        info_rect.x,
        controls_y,
        navigation_width,
        BUTTON_HEIGHT,
    )
    enter_rect = ScreenRect(
        back_rect.right + BUTTON_GAP,
        controls_y,
        navigation_width,
        BUTTON_HEIGHT,
    )
    split_rect = ScreenRect(
        info_rect.x,
        back_rect.top + BUTTON_GAP,
        navigation_width,
        BUTTON_HEIGHT,
    )
    merge_rect = ScreenRect(
        split_rect.right + BUTTON_GAP,
        split_rect.y,
        navigation_width,
        BUTTON_HEIGHT,
    )
    allocation_width = (canvas_size - 2.0 * BUTTON_GAP) / 3.0
    assign_rect = ScreenRect(
        info_rect.x,
        split_rect.top + BUTTON_GAP,
        allocation_width,
        BUTTON_HEIGHT,
    )
    lock_rect = ScreenRect(
        assign_rect.right + BUTTON_GAP,
        assign_rect.y,
        allocation_width,
        BUTTON_HEIGHT,
    )
    unlock_rect = ScreenRect(
        lock_rect.right + BUTTON_GAP,
        assign_rect.y,
        allocation_width,
        BUTTON_HEIGHT,
    )
    free_rect = ScreenRect(
        info_rect.x,
        assign_rect.top + BUTTON_GAP,
        allocation_width,
        BUTTON_HEIGHT,
    )
    pack_rect = ScreenRect(
        free_rect.right + BUTTON_GAP,
        free_rect.y,
        allocation_width,
        BUTTON_HEIGHT,
    )
    repack_rect = ScreenRect(
        pack_rect.right + BUTTON_GAP,
        free_rect.y,
        allocation_width,
        BUTTON_HEIGHT,
    )
    pack_all_rect = repack_rect
    include_manual_width = (canvas_size - BUTTON_GAP) * 0.5
    include_manual_rect = ScreenRect(
        info_rect.x,
        free_rect.top + BUTTON_GAP,
        include_manual_width,
        BUTTON_HEIGHT,
    )
    validate_rect = ScreenRect(
        include_manual_rect.right + BUTTON_GAP,
        include_manual_rect.y,
        include_manual_width,
        BUTTON_HEIGHT,
    )
    history_width = (canvas_size - BUTTON_GAP) * 0.5
    undo_rect = ScreenRect(
        info_rect.x,
        validate_rect.top + BUTTON_GAP,
        history_width,
        BUTTON_HEIGHT,
    )
    redo_rect = ScreenRect(
        undo_rect.right + BUTTON_GAP,
        undo_rect.y,
        history_width,
        BUTTON_HEIGHT,
    )
    message_indicator_rect = ScreenRect(
        info_rect.x,
        undo_rect.top + BUTTON_GAP,
        canvas_size,
        BUTTON_HEIGHT,
    )
    message_panel_rect = None
    message_list_rect = None
    panel_buttons = []
    interaction_rect = editor_rect
    if message_panel_expanded:
        panel_side = str(message_panel_side).upper()
        if panel_side not in {"LEFT", "RIGHT"}:
            panel_side = "RIGHT"
        if panel_side == "LEFT":
            available = max(
                1.0,
                editor_rect.x - VIEWPORT_MARGIN - MESSAGE_PANEL_GAP,
            )
            panel_width = min(MESSAGE_PANEL_WIDTH, available)
            message_panel_rect = ScreenRect(
                editor_rect.x - MESSAGE_PANEL_GAP - panel_width,
                editor_rect.y,
                panel_width,
                editor_rect.height,
            )
            interaction_rect = ScreenRect(
                message_panel_rect.x,
                editor_rect.y,
                editor_rect.right - message_panel_rect.x,
                editor_rect.height,
            )
        else:
            available = max(
                1.0,
                viewport_width
                - VIEWPORT_MARGIN
                - editor_rect.right
                - MESSAGE_PANEL_GAP,
            )
            panel_width = min(MESSAGE_PANEL_WIDTH, available)
            message_panel_rect = ScreenRect(
                editor_rect.right + MESSAGE_PANEL_GAP,
                editor_rect.y,
                panel_width,
                editor_rect.height,
            )
            interaction_rect = ScreenRect(
                editor_rect.x,
                editor_rect.y,
                message_panel_rect.right - editor_rect.x,
                editor_rect.height,
            )
        panel_button_width = min(64.0, max(1.0, (panel_width - 18.0) / 3.0))
        message_close_rect = ScreenRect(
            message_panel_rect.right - panel_button_width - PANEL_PADDING,
            message_panel_rect.top - BUTTON_HEIGHT - PANEL_PADDING,
            panel_button_width,
            BUTTON_HEIGHT,
        )
        message_prev_rect = ScreenRect(
            message_panel_rect.x + PANEL_PADDING,
            message_panel_rect.y + PANEL_PADDING,
            panel_button_width,
            BUTTON_HEIGHT,
        )
        message_next_rect = ScreenRect(
            message_prev_rect.right + BUTTON_GAP,
            message_prev_rect.y,
            panel_button_width,
            BUTTON_HEIGHT,
        )
        message_list_rect = ScreenRect(
            message_panel_rect.x + PANEL_PADDING,
            message_prev_rect.top + BUTTON_GAP,
            max(1.0, panel_width - 2.0 * PANEL_PADDING),
            max(
                1.0,
                message_close_rect.y - BUTTON_GAP - (message_prev_rect.top + BUTTON_GAP),
            ),
        )
        panel_buttons.extend(
            (
                CanvasButtonLayout("MESSAGE_CLOSE", message_close_rect),
                CanvasButtonLayout("MESSAGE_PREV", message_prev_rect),
                CanvasButtonLayout("MESSAGE_NEXT", message_next_rect),
            )
        )

    cells = []
    scale = canvas_size / float(view_size)
    for region in visible_regions:
        cells.append(
            CanvasCellLayout(
                region_id=region.region_id,
                screen_rect=ScreenRect(
                    canvas_rect.x + float(region.x - view_x) * scale,
                    canvas_rect.y + float(region.y - view_y) * scale,
                    float(region.size) * scale,
                    float(region.size) * scale,
                ),
            )
        )

    return EditorLayout(
        editor_rect=editor_rect,
        header_rect=header_rect,
        breadcrumb_rect=breadcrumb_rect,
        canvas_rect=canvas_rect,
        info_rect=info_rect,
        interaction_rect=interaction_rect,
        message_indicator_rect=message_indicator_rect,
        message_panel_rect=message_panel_rect,
        message_list_rect=message_list_rect,
        resize_handle_rect=resize_handle_rect,
        resize_handles=resize_handles,
        button_rects=(
            CanvasButtonLayout("CLOSE", close_rect),
            CanvasButtonLayout("EXPAND", expand_rect),
            CanvasButtonLayout("BACK", back_rect),
            CanvasButtonLayout("ENTER", enter_rect),
            CanvasButtonLayout("SPLIT", split_rect),
            CanvasButtonLayout("MERGE", merge_rect),
            CanvasButtonLayout("ASSIGN", assign_rect),
            CanvasButtonLayout("LOCK", lock_rect),
            CanvasButtonLayout("UNLOCK", unlock_rect),
            CanvasButtonLayout("FREE", free_rect),
            CanvasButtonLayout("PACK", pack_rect),
            CanvasButtonLayout("PACK_ALL", pack_all_rect),
            CanvasButtonLayout("INCLUDE_MANUAL", include_manual_rect),
            CanvasButtonLayout("VALIDATE", validate_rect),
            CanvasButtonLayout("UNDO_ATLAS", undo_rect),
            CanvasButtonLayout("REDO_ATLAS", redo_rect),
            CanvasButtonLayout("MESSAGE_TOGGLE", message_indicator_rect),
            *panel_buttons,
        ),
        visible_cell_rects=tuple(cells),
    )
