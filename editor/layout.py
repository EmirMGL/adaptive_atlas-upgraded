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
INFO_HEIGHT = 180.0
BUTTON_HEIGHT = 20.0
BUTTON_GAP = 6.0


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
class EditorLayout:
    """Complete canonical geometry used by both drawing and hit-testing."""

    editor_rect: ScreenRect
    header_rect: ScreenRect
    breadcrumb_rect: ScreenRect
    canvas_rect: ScreenRect
    info_rect: ScreenRect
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


def compute_editor_layout(
    viewport_width: float,
    viewport_height: float,
    atlas_size: int,
    visible_regions: Iterable[object],
    *,
    view_x: int = 0,
    view_y: int = 0,
    view_size: int | None = None,
) -> EditorLayout:
    """Return bottom-right editor geometry and exact pixel-to-screen cells."""
    if viewport_width <= 0 or viewport_height <= 0:
        raise ValueError("Viewport dimensions must be positive.")
    if atlas_size <= 0:
        raise ValueError("Atlas size must be positive.")
    if view_size is None:
        view_size = atlas_size
    if view_size <= 0:
        raise ValueError("Canvas pixel-view size must be positive.")

    editor_width = _editor_width(viewport_width, viewport_height)
    canvas_size = max(1.0, editor_width - 2.0 * PANEL_PADDING)
    editor_height = (
        editor_width
        + INFO_HEIGHT
        + BREADCRUMB_HEIGHT
        + HEADER_HEIGHT
        + 2.0 * PANEL_PADDING
    )
    editor_x = max(
        VIEWPORT_MARGIN,
        viewport_width - VIEWPORT_MARGIN - editor_width,
    )
    editor_y = VIEWPORT_MARGIN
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
        INFO_HEIGHT,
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
    navigation_width = (canvas_size - BUTTON_GAP) * 0.5
    back_rect = ScreenRect(
        info_rect.x,
        info_rect.y,
        navigation_width,
        BUTTON_HEIGHT,
    )
    enter_rect = ScreenRect(
        back_rect.right + BUTTON_GAP,
        info_rect.y,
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
        button_rects=(
            CanvasButtonLayout("CLOSE", close_rect),
            CanvasButtonLayout("BACK", back_rect),
            CanvasButtonLayout("ENTER", enter_rect),
            CanvasButtonLayout("SPLIT", split_rect),
            CanvasButtonLayout("MERGE", merge_rect),
            CanvasButtonLayout("ASSIGN", assign_rect),
            CanvasButtonLayout("LOCK", lock_rect),
            CanvasButtonLayout("UNLOCK", unlock_rect),
            CanvasButtonLayout("FREE", free_rect),
            CanvasButtonLayout("PACK", pack_rect),
            CanvasButtonLayout("REPACK", repack_rect),
        ),
        visible_cell_rects=tuple(cells),
    )
