"""Bridge, transient state, and pure layout for the Atlas Editor."""

from .bridge import (
    BlenderRegionBridge,
    BreadcrumbItem,
    BridgeActionResult,
    RegionBridgeError,
    RegionRecord,
)
from .canvas import (
    OBJECT_HIGHLIGHT_STRENGTH,
    AtlasCanvasController,
    CanvasSnapshot,
    EditorSelectionKind,
    ObjectHighlightKind,
    RegionObjectHighlight,
    ResolvedRegionSelection,
    region_display_label,
    region_info_lines,
    resolve_region_selection_presentations,
)
from .inspector import InspectorSnapshot, RegionInspectorController
from .layout import (
    CanvasButtonLayout,
    CanvasCellLayout,
    EditorLayout,
    ScreenRect,
    compute_editor_layout,
)
from .state import (
    EditorState,
    clear_editor_states,
    get_editor_state,
    reset_editor_state,
)

__all__ = (
    "BlenderRegionBridge",
    "BreadcrumbItem",
    "BridgeActionResult",
    "AtlasCanvasController",
    "CanvasButtonLayout",
    "CanvasCellLayout",
    "CanvasSnapshot",
    "EditorState",
    "EditorSelectionKind",
    "EditorLayout",
    "InspectorSnapshot",
    "OBJECT_HIGHLIGHT_STRENGTH",
    "ObjectHighlightKind",
    "RegionBridgeError",
    "RegionInspectorController",
    "RegionRecord",
    "RegionObjectHighlight",
    "ResolvedRegionSelection",
    "ScreenRect",
    "clear_editor_states",
    "compute_editor_layout",
    "get_editor_state",
    "reset_editor_state",
    "region_display_label",
    "region_info_lines",
    "resolve_region_selection_presentations",
)
