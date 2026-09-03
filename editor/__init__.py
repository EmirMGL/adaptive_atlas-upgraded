"""Non-visual controller and transient state for the future Atlas Editor."""

from .bridge import (
    BlenderRegionBridge,
    BreadcrumbItem,
    BridgeActionResult,
    RegionBridgeError,
    RegionRecord,
)
from .state import EditorState

__all__ = (
    "BlenderRegionBridge",
    "BreadcrumbItem",
    "BridgeActionResult",
    "EditorState",
    "RegionBridgeError",
    "RegionRecord",
)
