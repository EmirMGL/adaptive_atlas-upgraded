"""Non-visual controller and transient state for the future Atlas Editor."""

from .bridge import (
    BlenderRegionBridge,
    BreadcrumbItem,
    BridgeActionResult,
    RegionBridgeError,
    RegionRecord,
)
from .inspector import InspectorSnapshot, RegionInspectorController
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
    "EditorState",
    "InspectorSnapshot",
    "RegionBridgeError",
    "RegionInspectorController",
    "RegionRecord",
    "clear_editor_states",
    "get_editor_state",
    "reset_editor_state",
)
