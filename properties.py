"""Persistent Blender properties for Adaptive Atlas projects and objects."""

import uuid

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from .core.constants import (
    AUTO_RESOLUTION,
    DEFAULT_ATLAS_SIZE,
    DEFAULT_CELL_SIZE,
    DEFAULT_MINIMUM_REGION_SIZE,
    DEFAULT_PADDING_PIXELS,
)
from .utils.property_sync import lock_update_is_suppressed


def _ensure_identifier_when_enabled(allocation, _context) -> None:
    if allocation.enabled and not allocation.allocation_id:
        allocation.allocation_id = uuid.uuid4().hex


def _synchronize_lock_when_changed(allocation, context) -> None:
    """Route checkbox edits through the canonical allocation backend."""
    if lock_update_is_suppressed(allocation):
        return
    owner = getattr(allocation, "id_data", None)
    scene = getattr(context, "scene", None) if context is not None else None
    if (
        owner is None
        or scene is None
        or not any(item is owner for item in scene.objects)
    ):
        return

    from .operators.allocation import synchronize_lock_property_change

    synchronize_lock_property_change(
        scene,
        owner,
        bool(allocation.locked),
    )


def ensure_object_allocation_id(obj) -> str:
    """Return a persistent UUID for an object's allocation owner."""
    allocation = obj.adaptive_atlas
    if not allocation.allocation_id:
        allocation.allocation_id = uuid.uuid4().hex
    return allocation.allocation_id


class ADAPTIVEATLAS_PG_project(bpy.types.PropertyGroup):
    """Scene-level project settings stored in the .blend file."""

    atlas_name: StringProperty(
        name="Atlas Name",
        description="Name used for this atlas project",
        default="AdaptiveAtlas",
    )

    atlas_size: IntProperty(
        name="Atlas Size",
        description="Square atlas dimension in pixels",
        default=DEFAULT_ATLAS_SIZE,
        min=1,
    )

    default_cell_size: IntProperty(
        name="Default Cell Size",
        description="Initial visible square region size in pixels",
        default=DEFAULT_CELL_SIZE,
        min=1,
    )

    minimum_region_size: IntProperty(
        name="Minimum Cell Size",
        description="Hard floor for recursive region subdivision in pixels",
        default=DEFAULT_MINIMUM_REGION_SIZE,
        min=1,
    )

    padding_pixels: IntProperty(
        name="Padding",
        description="Reserved padding in pixels inside each future allocation",
        default=DEFAULT_PADDING_PIXELS,
        min=0,
    )

    output_directory: StringProperty(
        name="Output Directory",
        description="Directory reserved for later atlas outputs",
        default="//",
        subtype="DIR_PATH",
    )

    initialized: BoolProperty(
        name="Initialized",
        default=False,
        options={"HIDDEN"},
    )

    last_pack_success: BoolProperty(
        name="Last Pack Succeeded",
        default=False,
        options={"HIDDEN"},
    )

    last_pack_message: StringProperty(
        name="Last Pack Message",
        default="",
        options={"HIDDEN"},
    )

    region_state_json: StringProperty(
        name="Region State",
        description="Serialized stable region hierarchy",
        default="",
        options={"HIDDEN"},
    )

    region_state_version: IntProperty(
        name="Region State Version",
        default=1,
        min=1,
        options={"HIDDEN"},
    )


class ADAPTIVEATLAS_PG_object_allocation(bpy.types.PropertyGroup):
    """Persistent object-owned allocation request and assigned pixel rectangle."""

    allocation_id: StringProperty(
        name="Allocation ID",
        description="Stable internal allocation-owner identifier",
        default="",
        options={"HIDDEN"},
    )

    owner_type: EnumProperty(
        name="Owner Type",
        items=(
            (
                "OBJECT",
                "Object",
                "The allocation belongs to the complete mesh object",
            ),
        ),
        default="OBJECT",
        options={"HIDDEN"},
    )

    enabled: BoolProperty(
        name="Use in Atlas",
        description="Include this mesh object in allocation operations",
        default=False,
        update=_ensure_identifier_when_enabled,
    )

    requested_resolution: IntProperty(
        name="Requested Resolution",
        description="Requested square allocation in pixels; zero means Auto",
        default=AUTO_RESOLUTION,
        min=AUTO_RESOLUTION,
    )

    allocation_mode: EnumProperty(
        name="Allocation Mode",
        items=(
            (
                "AUTOMATIC",
                "Automatic",
                "Place this request automatically during packing",
            ),
            (
                "MANUAL",
                "Manual",
                "Use exact leaf-region placement through the allocator bridge",
            ),
        ),
        default="AUTOMATIC",
    )

    locked: BoolProperty(
        name="Locked",
        description="Keep a valid assigned rectangle fixed during repacking",
        default=False,
        update=_synchronize_lock_when_changed,
    )

    assigned_x: IntProperty(name="Assigned X", default=-1, min=-1)
    assigned_y: IntProperty(name="Assigned Y", default=-1, min=-1)
    assigned_width: IntProperty(name="Assigned Width", default=0, min=0)
    assigned_height: IntProperty(name="Assigned Height", default=0, min=0)

    assigned_region_id: StringProperty(
        name="Assigned Region ID",
        description="Stable leaf-region identity linked to this object",
        default="",
        options={"HIDDEN"},
    )

    allocation_state: EnumProperty(
        name="Allocation State",
        items=(
            ("UNALLOCATED", "Unallocated", "No atlas rectangle is assigned"),
            ("ALLOCATED", "Allocated", "The assigned rectangle is valid"),
            ("INVALID", "Invalid", "The assigned rectangle failed validation"),
        ),
        default="UNALLOCATED",
        options={"HIDDEN"},
    )

    allocation_message: StringProperty(
        name="Allocation Message",
        default="",
        options={"HIDDEN"},
    )


_CLASSES = (
    ADAPTIVEATLAS_PG_project,
    ADAPTIVEATLAS_PG_object_allocation,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.Scene.adaptive_atlas = PointerProperty(
        name="Adaptive Atlas",
        type=ADAPTIVEATLAS_PG_project,
    )
    bpy.types.Object.adaptive_atlas = PointerProperty(
        name="Adaptive Atlas Allocation",
        type=ADAPTIVEATLAS_PG_object_allocation,
    )


def unregister() -> None:
    if hasattr(bpy.types.Object, "adaptive_atlas"):
        del bpy.types.Object.adaptive_atlas
    if hasattr(bpy.types.Scene, "adaptive_atlas"):
        del bpy.types.Scene.adaptive_atlas

    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
