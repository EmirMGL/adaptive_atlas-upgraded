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
    DEFAULT_ATLAS_SIZE,
    DEFAULT_CELL_SIZE,
    DEFAULT_MINIMUM_REGION_SIZE,
    DEFAULT_PADDING_PIXELS,
)
from .core.uv import preferred_source_uv_layer_name
from .utils.property_sync import lock_update_is_suppressed


PROJECT_DATA_SCHEMA_VERSION = 5

OUTPUT_FILE_FORMAT_ITEMS = (
    ("PNG", "PNG", "Lossless Portable Network Graphics"),
    ("TIFF", "TIFF", "Lossless Tagged Image File Format"),
)

OUTPUT_OVERWRITE_POLICY_ITEMS = (
    ("NEVER", "Never", "Refuse to replace any existing output file"),
    ("CONFIRM", "Confirm", "Ask before replacing existing generated output files"),
    ("OVERWRITE", "Overwrite", "Replace existing generated output files without another prompt"),
)

OUTPUT_CONFIGURATION_FIELDS = (
    "output_base_color",
    "output_roughness",
    "output_metallic",
    "output_normal",
    "output_ao",
    "output_emission",
    "output_alpha",
    "packed_orm",
    "output_overwrite_policy",
    "output_base_color_filename",
    "output_base_color_format",
    "output_roughness_filename",
    "output_roughness_format",
    "output_metallic_filename",
    "output_metallic_format",
    "output_normal_filename",
    "output_normal_format",
    "output_ao_filename",
    "output_ao_format",
    "output_emission_filename",
    "output_emission_format",
    "output_alpha_filename",
    "output_alpha_format",
)


def _persistent_handler(function):
    handlers = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "persistent", None)
    return function if handlers is None else handlers(function)


def _ensure_identifier_when_enabled(allocation, _context) -> None:
    if allocation.enabled and not allocation.allocation_id:
        allocation.allocation_id = uuid.uuid4().hex
    if allocation.enabled and not getattr(allocation, "source_uv_layer", ""):
        owner = getattr(allocation, "id_data", None)
        mesh = getattr(owner, "data", None)
        if mesh is not None:
            allocation.source_uv_layer = preferred_source_uv_layer_name(mesh)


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
        description=(
            "Legacy compatibility value; ignored by AdaptiveAtlasUV placement"
        ),
        default=DEFAULT_PADDING_PIXELS,
        min=0,
    )

    output_directory: StringProperty(
        name="Output Directory",
        description="Directory where selected Atlas texture files are saved",
        default="//",
        subtype="DIR_PATH",
    )

    output_overwrite_policy: EnumProperty(
        name="Overwrite",
        description="Policy for existing Adaptive Atlas texture output files",
        items=OUTPUT_OVERWRITE_POLICY_ITEMS,
        default="CONFIRM",
    )

    output_base_color: BoolProperty(
        name="Base Color",
        description="Create Base Color as a standalone Atlas output",
        default=True,
    )

    output_roughness: BoolProperty(
        name="Roughness",
        description="Create Roughness as a standalone Atlas output",
        default=True,
    )

    output_metallic: BoolProperty(
        name="Metallic",
        description="Create Metallic as a standalone Atlas output",
        default=False,
    )

    output_normal: BoolProperty(
        name="Normal",
        description="Create Normal as a standalone Atlas output",
        default=True,
    )

    output_ao: BoolProperty(
        name="Ambient Occlusion",
        description="Create Ambient Occlusion as a standalone Atlas output",
        default=False,
    )

    output_emission: BoolProperty(
        name="Emission",
        description="Create Emission as a standalone Atlas output",
        default=False,
    )

    output_alpha: BoolProperty(
        name="Alpha",
        description="Create Alpha as a standalone Atlas output",
        default=False,
    )

    output_base_color_filename: StringProperty(
        name="Base Color Filename",
        description="Optional Base Color filename; the selected format adds its extension",
        default="",
    )
    output_base_color_format: EnumProperty(
        name="Base Color Format",
        items=OUTPUT_FILE_FORMAT_ITEMS,
        default="PNG",
    )
    output_roughness_filename: StringProperty(
        name="Roughness Filename",
        description="Optional Roughness filename; the selected format adds its extension",
        default="",
    )
    output_roughness_format: EnumProperty(
        name="Roughness Format",
        items=OUTPUT_FILE_FORMAT_ITEMS,
        default="PNG",
    )
    output_metallic_filename: StringProperty(
        name="Metallic Filename",
        description="Optional Metallic filename; the selected format adds its extension",
        default="",
    )
    output_metallic_format: EnumProperty(
        name="Metallic Format",
        items=OUTPUT_FILE_FORMAT_ITEMS,
        default="PNG",
    )
    output_normal_filename: StringProperty(
        name="Normal Filename",
        description="Optional Normal filename; the selected format adds its extension",
        default="",
    )
    output_normal_format: EnumProperty(
        name="Normal Format",
        items=OUTPUT_FILE_FORMAT_ITEMS,
        default="PNG",
    )
    output_ao_filename: StringProperty(
        name="Ambient Occlusion Filename",
        description="Optional Ambient Occlusion filename; the selected format adds its extension",
        default="",
    )
    output_ao_format: EnumProperty(
        name="Ambient Occlusion Format",
        items=OUTPUT_FILE_FORMAT_ITEMS,
        default="PNG",
    )
    output_emission_filename: StringProperty(
        name="Emission Filename",
        description="Optional Emission filename; the selected format adds its extension",
        default="",
    )
    output_emission_format: EnumProperty(
        name="Emission Format",
        items=OUTPUT_FILE_FORMAT_ITEMS,
        default="PNG",
    )
    output_alpha_filename: StringProperty(
        name="Alpha Filename",
        description="Optional Alpha filename; the selected format adds its extension",
        default="",
    )
    output_alpha_format: EnumProperty(
        name="Alpha Format",
        items=OUTPUT_FILE_FORMAT_ITEMS,
        default="PNG",
    )

    packed_orm: BoolProperty(
        name="ORM",
        description=(
            "Create an ORM packed destination using AO, Roughness, and Metallic"
        ),
        default=False,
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

    project_data_schema_version: IntProperty(
        name="Adaptive Atlas Project Schema",
        default=PROJECT_DATA_SCHEMA_VERSION,
        min=1,
        options={"HIDDEN"},
    )

    project_data_schema_error: StringProperty(
        name="Adaptive Atlas Schema Error",
        default="",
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
        description="Explicit requested square allocation size in pixels",
        default=DEFAULT_CELL_SIZE,
        min=1,
    )

    source_uv_layer: StringProperty(
        name="Source UV",
        description=(
            "Explicit existing UV layer used as the source for analysis and "
            "future AdaptiveAtlasUV regeneration"
        ),
        default="",
    )

    allocation_mode: EnumProperty(
        name="Allocation Mode",
        items=(
            (
                "AUTO",
                "Auto",
                "Ordinary packing may relocate this object when it is in scope",
            ),
            (
                "MANUAL",
                "Manual",
                "Preserve placement unless Include Manual is enabled for packing",
            ),
            (
                "AUTOMATIC",
                "Legacy Automatic",
                "Compatibility value migrated to Auto when old project data loads",
            ),
        ),
        default="AUTO",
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


def _legacy_resolution_fallback(project) -> int:
    """Return the documented numeric fallback for an unallocated legacy AUTO."""
    from .core.constants import available_requested_resolutions

    allowed = available_requested_resolutions(
        int(project.atlas_size),
        int(project.minimum_region_size),
    )
    if not allowed:
        raise ValueError("Project settings provide no legal requested resolution")
    preferred = int(project.default_cell_size)
    not_larger = tuple(size for size in allowed if size <= preferred)
    return max(not_larger) if not_larger else min(allowed)


def migrate_project_schema(scene) -> tuple[bool, str]:
    """Transactionally migrate legacy placement and Resolution AUTO semantics."""
    project = scene.adaptive_atlas
    version = int(getattr(project, "project_data_schema_version", 1))
    if version == PROJECT_DATA_SCHEMA_VERSION:
        return True, "Project schema is current"
    if version > PROJECT_DATA_SCHEMA_VERSION:
        message = (
            f"Project schema {version} is newer than supported schema "
            f"{PROJECT_DATA_SCHEMA_VERSION}."
        )
        project.project_data_schema_error = message
        return False, message
    if version not in {1, 2, 3, 4}:
        message = f"Project schema {version} cannot be migrated safely."
        project.project_data_schema_error = message
        return False, message

    from .editor.analysis import validate_atlas_project

    before_report = validate_atlas_project(
        scene,
        allow_legacy_modes=True,
        allow_legacy_resolution=True,
    )
    if not before_report.valid:
        message = "Schema migration rejected: " + before_report.issues[0].message
        project.project_data_schema_error = message
        return False, message

    objects_and_allocations = tuple(
        (obj, obj.adaptive_atlas)
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and hasattr(obj, "adaptive_atlas")
    )
    allocations = tuple(data for _obj, data in objects_and_allocations)
    modes_before = tuple(str(data.allocation_mode) for data in allocations)
    resolutions_before = tuple(int(data.requested_resolution) for data in allocations)
    source_layers_before = tuple(
        str(getattr(data, "source_uv_layer", "")) for data in allocations
    )
    output_configuration_before = tuple(
        getattr(project, field, False)
        for field in OUTPUT_CONFIGURATION_FIELDS
    )
    schema_before = version
    error_before = str(getattr(project, "project_data_schema_error", ""))
    try:
        if version <= 3:
            fallback = _legacy_resolution_fallback(project)
            for obj, data in objects_and_allocations:
                if version == 1:
                    # 0.2.8 moved both old values during ordinary packing. Mapping
                    # both to AUTO preserves that behavior instead of newly pinning.
                    data.allocation_mode = "AUTO"
                elif data.allocation_mode == "AUTOMATIC":
                    data.allocation_mode = "AUTO"
                if int(data.requested_resolution) <= 0:
                    if (
                        data.allocation_state == "ALLOCATED"
                        and int(data.assigned_width) > 0
                        and int(data.assigned_width) == int(data.assigned_height)
                    ):
                        data.requested_resolution = int(data.assigned_width)
                    else:
                        data.requested_resolution = fallback
                if data.enabled and not getattr(data, "source_uv_layer", ""):
                    mesh = getattr(obj, "data", None)
                    if mesh is not None:
                        data.source_uv_layer = preferred_source_uv_layer_name(mesh)
        project.project_data_schema_version = PROJECT_DATA_SCHEMA_VERSION
        project.project_data_schema_error = ""
        after_report = validate_atlas_project(scene)
        if not after_report.valid:
            raise ValueError(after_report.issues[0].message)
    except Exception as error:
        for data, mode, resolution, source_layer in zip(
            allocations,
            modes_before,
            resolutions_before,
            source_layers_before,
        ):
            data.allocation_mode = mode
            data.requested_resolution = resolution
            data.source_uv_layer = source_layer
        project.project_data_schema_version = schema_before
        project.project_data_schema_error = error_before
        for field, value in zip(
            OUTPUT_CONFIGURATION_FIELDS,
            output_configuration_before,
        ):
            setattr(project, field, value)
        message = f"Schema migration rejected: {error}"
        project.project_data_schema_error = message
        return False, message
    return True, (
        f"Adaptive Atlas project schema migrated from {version} to "
        f"{PROJECT_DATA_SCHEMA_VERSION}"
    )


def migrate_all_projects() -> None:
    for scene in tuple(getattr(getattr(bpy, "data", None), "scenes", ())):
        if hasattr(scene, "adaptive_atlas"):
            migrate_project_schema(scene)


@_persistent_handler
def _migrate_projects_after_load(_unused=None) -> None:
    migrate_all_projects()
    from .operators.allocation import reconcile_scene_allocations

    for scene in tuple(getattr(getattr(bpy, "data", None), "scenes", ())):
        if hasattr(scene, "adaptive_atlas"):
            reconcile_scene_allocations(scene)


@_persistent_handler
def _reconcile_deleted_allocations(scene, _depsgraph=None) -> None:
    if scene is None or not hasattr(scene, "adaptive_atlas"):
        return
    from .operators.allocation import reconcile_scene_allocations

    reconcile_scene_allocations(scene)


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
    handlers = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "load_post", None)
    if handlers is not None and _migrate_projects_after_load not in handlers:
        handlers.append(_migrate_projects_after_load)
    depsgraph_handlers = getattr(
        getattr(getattr(bpy, "app", None), "handlers", None),
        "depsgraph_update_post",
        None,
    )
    if depsgraph_handlers is not None and _reconcile_deleted_allocations not in depsgraph_handlers:
        depsgraph_handlers.append(_reconcile_deleted_allocations)
    migrate_all_projects()


def unregister() -> None:
    handlers = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "load_post", None)
    if handlers is not None and _migrate_projects_after_load in handlers:
        handlers.remove(_migrate_projects_after_load)
    depsgraph_handlers = getattr(
        getattr(getattr(bpy, "app", None), "handlers", None),
        "depsgraph_update_post",
        None,
    )
    if depsgraph_handlers is not None and _reconcile_deleted_allocations in depsgraph_handlers:
        depsgraph_handlers.remove(_reconcile_deleted_allocations)
    if hasattr(bpy.types.Object, "adaptive_atlas"):
        del bpy.types.Object.adaptive_atlas
    if hasattr(bpy.types.Scene, "adaptive_atlas"):
        del bpy.types.Scene.adaptive_atlas

    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
