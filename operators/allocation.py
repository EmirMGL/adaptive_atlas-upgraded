"""Blender operators that bridge object metadata to the pure allocator."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import uuid

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty

from ..core.allocation_models import AllocationRect, AllocationRequest
from ..core.allocator import (
    HierarchicalAtlasAllocator,
    pack_with_fixed_allocations,
)
from ..core.constants import available_requested_resolutions
from ..utils.property_sync import set_locked_without_callback


NO_ELIGIBLE_PACK_MESSAGE = "No eligible Atlas objects to pack."
NO_MOVABLE_PACK_MESSAGE = (
    "Nothing to pack: no movable Atlas allocations in the current scope."
)


class _PackProgressFeedback:
    """Main-thread Blender-native progress without changing pack execution."""

    def __init__(self, context):
        self.window_manager = getattr(context, "window_manager", None)
        self.workspace = getattr(context, "workspace", None)

    def __enter__(self):
        begin = getattr(self.window_manager, "progress_begin", None)
        status = getattr(self.workspace, "status_text_set", None)
        try:
            if callable(begin):
                begin(0, 100)
            if callable(status):
                status("Adaptive Atlas: preparing deterministic pack…")
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            pass
        return self

    def update(self, done, total, label):
        update = getattr(self.window_manager, "progress_update", None)
        status = getattr(self.workspace, "status_text_set", None)
        try:
            if callable(update):
                update(100.0 * done / max(1, total))
            if callable(status):
                status(f"Adaptive Atlas: {label} ({done}/{max(1, total)})")
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            pass

    def __exit__(self, _error_type, _error, _traceback):
        end = getattr(self.window_manager, "progress_end", None)
        status = getattr(self.workspace, "status_text_set", None)
        try:
            if callable(end):
                end()
            if callable(status):
                status(None)
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            pass
        return False


def run_scene_pack_with_feedback(context, **kwargs) -> PackOperationResult:
    """Run the canonical pack with visible status/progress on Blender's UI."""
    with _PackProgressFeedback(context) as feedback:
        return run_scene_pack_result(
            context.scene,
            progress_callback=feedback.update,
            **kwargs,
        )


class PackOperationStatus(str, Enum):
    MUTATED = "MUTATED"
    NO_OP = "NO_OP"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class PackOperationResult:
    """Structured packing result so an expected no-op is not an error."""

    status: PackOperationStatus
    message: str

    @property
    def mutated(self) -> bool:
        return self.status is PackOperationStatus.MUTATED

    @property
    def no_op(self) -> bool:
        return self.status is PackOperationStatus.NO_OP


def _notify_canvas_data_changed(scene) -> None:
    from .canvas import notify_canvas_data_changed

    notify_canvas_data_changed(scene)


def _is_supported_mesh(obj) -> bool:
    try:
        return (
            obj is not None
            and obj.type == "MESH"
            and getattr(obj, "adaptive_atlas", None) is not None
        )
    except (AttributeError, ReferenceError, RuntimeError):
        return False


def _scene_mesh_objects(scene) -> tuple:
    try:
        objects = tuple(scene.objects)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        return ()
    return tuple(obj for obj in objects if _is_supported_mesh(obj))


def _participating_mesh_objects(scene) -> list:
    participating = []
    for obj in _scene_mesh_objects(scene):
        try:
            if obj.adaptive_atlas.enabled:
                participating.append(obj)
        except (AttributeError, ReferenceError, RuntimeError):
            continue
    return participating


def _candidate_allocation_ids(objects: list) -> tuple[list[tuple], str | None]:
    """Plan unique IDs without mutating objects before packing succeeds."""
    groups: dict[str, list] = {}
    planned: dict[int, str] = {}

    for obj in objects:
        allocation_id = obj.adaptive_atlas.allocation_id.strip()
        if allocation_id:
            groups.setdefault(allocation_id, []).append(obj)
        else:
            planned[id(obj)] = uuid.uuid4().hex

    for allocation_id, owners in groups.items():
        locked = [obj for obj in owners if obj.adaptive_atlas.locked]
        if len(locked) > 1:
            names = ", ".join(obj.name for obj in locked)
            return [], (
                f"Locked objects share allocation ID '{allocation_id}': {names}"
            )

        keeper = locked[0] if locked else owners[0]
        planned[id(keeper)] = allocation_id
        for obj in owners:
            if obj is not keeper:
                planned[id(obj)] = uuid.uuid4().hex

    return [(obj, planned[id(obj)]) for obj in objects], None


_ALLOCATION_FIELDS = (
    "allocation_id",
    "requested_resolution",
    "allocation_mode",
    "locked",
    "assigned_x",
    "assigned_y",
    "assigned_width",
    "assigned_height",
    "assigned_region_id",
    "allocation_state",
    "allocation_message",
)

_PROJECT_PACK_FIELDS = (
    "initialized",
    "last_pack_success",
    "last_pack_message",
    "region_state_json",
    "region_state_version",
)

_RECONCILING_SCENES = set()


def _normalized_mode(data) -> str:
    value = str(getattr(data, "allocation_mode", "") or "")
    return "AUTO" if value == "AUTOMATIC" else value


def _fixed_rectangle(obj, allocation_id: str) -> tuple[AllocationRect | None, str | None]:
    data = obj.adaptive_atlas
    if data.allocation_state != "ALLOCATED":
        if data.locked:
            return None, f"Locked object '{obj.name}' has no valid allocation"
        return None, None
    if (
        data.assigned_width <= 0
        or data.assigned_width != data.assigned_height
    ):
        return None, f"Object '{obj.name}' has invalid allocation metadata"
    return AllocationRect(
        allocation_id=allocation_id,
        x=data.assigned_x,
        y=data.assigned_y,
        width=data.assigned_width,
        height=data.assigned_height,
        owner_type=data.owner_type,
        owner_label=obj.name,
        locked=bool(data.locked),
        region_id=data.assigned_region_id,
    ), None


def _request_size(obj, resolution_overrides) -> tuple[int, str | None]:
    data = obj.adaptive_atlas
    requested = int(resolution_overrides.get(id(obj), data.requested_resolution))
    if requested > 0:
        return requested, None
    return 0, f"Object '{obj.name}' must use an explicit numeric resolution"


def _eligible_pack_objects(scene, scope_objects=None) -> tuple:
    """Filter Pack/Pack All scope at the authoritative backend boundary."""
    project = scene.adaptive_atlas
    allowed = set(
        available_requested_resolutions(
            int(project.atlas_size),
            int(project.minimum_region_size),
        )
    )
    scene_objects = _scene_mesh_objects(scene)
    scene_ids = {id(obj) for obj in scene_objects}
    requested_ids = None if scope_objects is None else {
        id(obj)
        for obj in tuple(scope_objects)
        if _is_supported_mesh(obj) and id(obj) in scene_ids
    }
    eligible = []
    for obj in scene_objects:
        try:
            data = obj.adaptive_atlas
            if requested_ids is not None and id(obj) not in requested_ids:
                continue
            if not data.enabled:
                continue
            if _normalized_mode(data) not in {"AUTO", "MANUAL"}:
                continue
            if int(data.requested_resolution) not in allowed:
                continue
            eligible.append(obj)
        except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
            continue
    return tuple(eligible)


def inspect_pack_scope(
    scene,
    *,
    scope_objects=None,
    include_manual: bool = False,
) -> PackOperationResult | None:
    """Return a normal no-op result when the canonical scope cannot move."""
    eligible = _eligible_pack_objects(scene, scope_objects)
    if not eligible:
        return PackOperationResult(
            PackOperationStatus.NO_OP,
            NO_ELIGIBLE_PACK_MESSAGE,
        )
    movable = False
    for obj in eligible:
        try:
            data = obj.adaptive_atlas
            if not bool(data.locked) and (
                _normalized_mode(data) == "AUTO" or include_manual
            ):
                movable = True
                break
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            continue
    if not movable:
        return PackOperationResult(
            PackOperationStatus.NO_OP,
            NO_MOVABLE_PACK_MESSAGE,
        )
    return None


def _build_candidate_layout(
    scene,
    *,
    scope_objects=None,
    include_manual: bool = False,
    resolution_overrides=None,
    progress_callback=None,
):
    project = scene.adaptive_atlas
    objects = _participating_mesh_objects(scene)
    eligible_scope = _eligible_pack_objects(scene, scope_objects)
    scope_ids = {id(obj) for obj in eligible_scope}
    if not scope_ids:
        return None, (), NO_ELIGIBLE_PACK_MESSAGE
    resolution_overrides = {} if resolution_overrides is None else resolution_overrides

    owners, identifier_error = _candidate_allocation_ids(objects)
    if identifier_error:
        return None, (), identifier_error

    movable_requests: list[AllocationRequest] = []
    fixed_allocations: list[AllocationRect] = []

    for obj, allocation_id in owners:
        data = obj.adaptive_atlas
        label = obj.name

        mode = _normalized_mode(data)
        in_scope = id(obj) in scope_ids
        movable = bool(
            in_scope
            and not data.locked
            and (mode == "AUTO" or include_manual)
        )
        if not movable:
            fixed, error = _fixed_rectangle(obj, allocation_id)
            if error:
                return None, (), error
            if fixed is not None:
                fixed_allocations.append(fixed)
            continue

        request_size, error = _request_size(obj, resolution_overrides)
        if error:
            return None, (), error
        movable_requests.append(
            AllocationRequest(
                allocation_id=allocation_id,
                size=request_size,
                owner_type=data.owner_type,
                owner_label=label,
            )
        )

    if not movable_requests:
        return None, (), NO_MOVABLE_PACK_MESSAGE

    result = pack_with_fixed_allocations(
        project.atlas_size,
        project.minimum_region_size,
        movable_requests,
        fixed_allocations,
        default_cell_size=project.default_cell_size,
        progress_callback=progress_callback,
    )
    return result, owners, None


def run_scene_pack_result(
    scene,
    *,
    scope_objects=None,
    include_manual: bool = False,
    resolution_overrides=None,
    progress_callback=None,
) -> PackOperationResult:
    """Run one transactional pack and distinguish no work from failure."""
    project = scene.adaptive_atlas
    no_op = inspect_pack_scope(
        scene,
        scope_objects=scope_objects,
        include_manual=include_manual,
    )
    if no_op is not None:
        return no_op
    reconciled, reconciliation_message = reconcile_scene_allocations(scene)
    if not reconciled:
        return PackOperationResult(
            PackOperationStatus.ERROR,
            reconciliation_message,
        )
    if hasattr(project, "project_data_schema_version"):
        from ..properties import migrate_project_schema

        migrated, migration_message = migrate_project_schema(scene)
        if not migrated:
            project.last_pack_success = False
            project.last_pack_message = migration_message
            return PackOperationResult(
                PackOperationStatus.ERROR,
                migration_message,
            )
    result, owners, preflight_error = _build_candidate_layout(
        scene,
        scope_objects=scope_objects,
        include_manual=include_manual,
        resolution_overrides=resolution_overrides,
        progress_callback=progress_callback,
    )

    if preflight_error:
        if preflight_error in {
            NO_ELIGIBLE_PACK_MESSAGE,
            NO_MOVABLE_PACK_MESSAGE,
        }:
            return PackOperationResult(
                PackOperationStatus.NO_OP,
                preflight_error,
            )
        project.last_pack_success = False
        project.last_pack_message = preflight_error
        return PackOperationResult(PackOperationStatus.ERROR, preflight_error)

    if result is None or not result.success:
        failures = () if result is None else result.failures
        message = (
            failures[0].message
            if failures
            else "Allocation failed for an unknown reason"
        )
        if len(failures) > 1:
            message = f"{message} ({len(failures)} failures total)"
        project.last_pack_success = False
        project.last_pack_message = message
        return PackOperationResult(PackOperationStatus.ERROR, message)

    by_id = {rect.allocation_id: rect for rect in result.allocations}
    allocation_snapshots = tuple(
        (obj.adaptive_atlas, tuple(getattr(obj.adaptive_atlas, field) for field in _ALLOCATION_FIELDS))
        for obj, _allocation_id in owners
    )
    project_snapshot = tuple(getattr(project, field) for field in _PROJECT_PACK_FIELDS)
    try:
        for obj, allocation_id in owners:
            rect = by_id.get(allocation_id)
            if rect is None:
                continue
            data = obj.adaptive_atlas
            data.allocation_id = allocation_id
            data.assigned_x = rect.x
            data.assigned_y = rect.y
            data.assigned_width = rect.width
            data.assigned_height = rect.height
            data.assigned_region_id = rect.region_id
            data.allocation_state = "ALLOCATED"
            data.allocation_message = "Locked" if data.locked else "Packed"

        locked_count = sum(1 for obj, _identifier in owners if obj.adaptive_atlas.locked)
        project.initialized = True
        project.last_pack_success = True
        project.region_state_json = result.region_state_json
        project.region_state_version = 1
        project.last_pack_message = (
            f"Packed {len(result.allocations)} allocations; "
            f"preserved {locked_count} locked"
        )
    except Exception as error:
        for data, values in allocation_snapshots:
            for field, value in zip(_ALLOCATION_FIELDS, values):
                if field == "locked":
                    set_locked_without_callback(data, value)
                else:
                    setattr(data, field, value)
        for field, value in zip(_PROJECT_PACK_FIELDS, project_snapshot):
            setattr(project, field, value)
        return PackOperationResult(
            PackOperationStatus.ERROR,
            f"Could not commit packing safely: {error}",
        )

    _notify_canvas_data_changed(scene)
    return PackOperationResult(
        PackOperationStatus.MUTATED,
        project.last_pack_message,
    )


def run_scene_pack(
    scene,
    *,
    scope_objects=None,
    include_manual: bool = False,
    resolution_overrides=None,
) -> tuple[bool, str]:
    """Compatibility tuple API; only a committed pack reports success."""
    result = run_scene_pack_result(
        scene,
        scope_objects=scope_objects,
        include_manual=include_manual,
        resolution_overrides=resolution_overrides,
    )
    return result.mutated, result.message


def _run_transactional_pack(
    operator,
    context,
    *,
    pack_all: bool,
    history_label: str | None = None,
):
    from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

    before = begin_atlas_transaction(context.scene)
    scope = None if pack_all else _selected_participating_objects(context)
    result = run_scene_pack_with_feedback(
        context,
        scope_objects=scope,
        include_manual=bool(getattr(operator, "include_manual", False)),
    )
    operator.report(
        {"ERROR"} if result.status is PackOperationStatus.ERROR else {"INFO"},
        result.message,
    )
    if result.mutated:
        commit_atlas_transaction(
            context.scene,
            history_label or ("Pack All" if pack_all else "Pack"),
            before,
        )
        return {"FINISHED"}
    return {"CANCELLED"}


def _selected_mesh_objects(context) -> list:
    try:
        selected = tuple(context.selected_objects)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        return []
    return [obj for obj in selected if _is_supported_mesh(obj)]


def _selected_participating_objects(context) -> list:
    return [
        obj
        for obj in _selected_mesh_objects(context)
        if obj.adaptive_atlas.enabled
    ]


def _existing_allocated_objects(scene) -> tuple:
    """Return the canonical live set protected by production workflow actions."""
    return tuple(
        obj
        for obj in _participating_mesh_objects(scene)
        if obj.adaptive_atlas.allocation_state == "ALLOCATED"
    )


def _new_unallocated_objects(scene) -> tuple:
    """Return participating meshes that do not yet own an Atlas leaf."""
    return tuple(
        obj
        for obj in _participating_mesh_objects(scene)
        if obj.adaptive_atlas.allocation_state != "ALLOCATED"
    )


def clear_assignment_metadata(
    data,
    *,
    message: str = "Allocation freed",
) -> None:
    """Clear hierarchy-derived fields while preserving object identity/request."""
    set_locked_without_callback(data, False)
    data.assigned_x = -1
    data.assigned_y = -1
    data.assigned_width = 0
    data.assigned_height = 0
    data.assigned_region_id = ""
    data.allocation_state = "UNALLOCATED"
    data.allocation_message = message


def _rebuild_allocator_from_object_metadata(scene):
    project = scene.adaptive_atlas
    try:
        allocator = HierarchicalAtlasAllocator(
            project.atlas_size,
            project.minimum_region_size,
            project.default_cell_size,
        )
    except ValueError as error:
        return None, str(error)

    allocated_objects = [
        obj
        for obj in scene.objects
        if (
            obj.type == "MESH"
            and obj.adaptive_atlas.enabled
            and obj.adaptive_atlas.allocation_state == "ALLOCATED"
        )
    ]
    for obj in sorted(
        allocated_objects,
        key=lambda item: (-item.adaptive_atlas.assigned_width, item.name),
    ):
        data = obj.adaptive_atlas
        if not data.allocation_id:
            return None, f"Allocated object '{obj.name}' has no allocation ID"
        result = allocator.reserve(
            AllocationRect(
                allocation_id=data.allocation_id,
                x=data.assigned_x,
                y=data.assigned_y,
                width=data.assigned_width,
                height=data.assigned_height,
                owner_type=data.owner_type,
                owner_label=obj.name,
                locked=data.locked,
                region_id=data.assigned_region_id,
            )
        )
        if not result.success:
            return None, result.failure.message
    return allocator, None


def _load_project_allocator(project, scene=None):
    if not project.region_state_json:
        if scene is None:
            return None, "Atlas region state is not initialized; initialize or pack first"
        return _rebuild_allocator_from_object_metadata(scene)
    try:
        allocator = HierarchicalAtlasAllocator.from_json(project.region_state_json)
    except ValueError as error:
        return None, f"Stored atlas region state is invalid: {error}"

    expected = (
        project.atlas_size,
        project.default_cell_size,
        project.minimum_region_size,
    )
    actual = (
        allocator.atlas_size,
        allocator.default_cell_size,
        allocator.minimum_size,
    )
    if actual != expected:
        return None, "Project settings changed; initialize or pack again"
    return allocator, None


def reconcile_scene_allocations(scene) -> tuple[bool, str]:
    """Release hierarchy owners that no longer have one valid Scene object."""
    scene_key = id(scene)
    if scene_key in _RECONCILING_SCENES:
        return True, "Allocation reconciliation already active"
    project = getattr(scene, "adaptive_atlas", None)
    if project is None or not str(getattr(project, "region_state_json", "") or ""):
        return True, "No stored allocations to reconcile"

    _RECONCILING_SCENES.add(scene_key)
    try:
        allocator, error = _load_project_allocator(project, scene)
        if error:
            return False, error
        owners_by_uuid = {}
        for obj in _scene_mesh_objects(scene):
            try:
                owner_id = str(obj.adaptive_atlas.allocation_id or "").strip()
            except (AttributeError, ReferenceError, RuntimeError):
                continue
            if owner_id:
                owners_by_uuid.setdefault(owner_id, []).append(obj)

        stale = []
        stale_objects = []
        for rectangle in allocator.allocations():
            owners = owners_by_uuid.get(rectangle.allocation_id, ())
            valid = []
            for obj in owners:
                try:
                    data = obj.adaptive_atlas
                    if data.enabled and data.allocation_state == "ALLOCATED":
                        valid.append(obj)
                except (AttributeError, ReferenceError, RuntimeError):
                    continue
            # Duplicate live UUID ownership is a preflight error; preserve it
            # rather than guessing which legitimate object owns the region.
            if valid:
                continue
            stale.append(rectangle)
            stale_objects.extend(owners)

        if not stale:
            return True, "Allocation ownership is synchronized"

        candidate = allocator.clone()
        for rectangle in stale:
            node = candidate.find_region(rectangle.region_id)
            if node is None or node.allocation_id != rectangle.allocation_id:
                return False, "Stale allocation could not be reconciled safely"
            if node.locked:
                unlocked = candidate.set_region_locked(node.region_id, False)
                if not unlocked.success:
                    return False, unlocked.failure.message
            freed = candidate.free_region(node.region_id)
            if not freed.success:
                return False, freed.failure.message
        invariant_errors = candidate.validate_invariants()
        if invariant_errors:
            return False, invariant_errors[0]

        object_snapshots = tuple(
            (
                obj.adaptive_atlas,
                tuple(getattr(obj.adaptive_atlas, field) for field in _ALLOCATION_FIELDS),
            )
            for obj in stale_objects
            if _is_supported_mesh(obj)
        )
        project_snapshot = tuple(
            getattr(project, field) for field in _PROJECT_PACK_FIELDS
        )
        try:
            project.region_state_json = candidate.to_json()
            project.region_state_version = 1
            project.last_pack_success = False
            project.last_pack_message = (
                f"Released {len(stale)} stale allocation owner(s)"
            )
            for data, _values in object_snapshots:
                clear_assignment_metadata(
                    data,
                    message="Stale allocation ownership released",
                )
        except Exception as commit_error:
            for data, values in object_snapshots:
                for field, value in zip(_ALLOCATION_FIELDS, values):
                    if field == "locked":
                        set_locked_without_callback(data, value)
                    else:
                        setattr(data, field, value)
            for field, value in zip(_PROJECT_PACK_FIELDS, project_snapshot):
                setattr(project, field, value)
            return False, f"Could not reconcile deleted allocation safely: {commit_error}"
    finally:
        _RECONCILING_SCENES.discard(scene_key)

    _notify_canvas_data_changed(scene)
    return True, f"Released {len(stale)} stale allocation owner(s)"


def _lock_metadata_error(obj, node) -> str:
    data = obj.adaptive_atlas
    if not data.enabled or data.allocation_state != "ALLOCATED":
        return f"Object '{obj.name}' has no valid allocation"
    if not data.allocation_id or data.allocation_id != node.allocation_id:
        return f"Allocation identity mismatch for '{obj.name}'"
    if data.assigned_region_id != node.region_id:
        return f"Region identity mismatch for '{obj.name}'"
    if (
        data.assigned_x,
        data.assigned_y,
        data.assigned_width,
        data.assigned_height,
    ) != (node.x, node.y, node.size, node.size):
        return f"Allocation rectangle mismatch for '{obj.name}'"
    return ""


def set_objects_locked(scene, objects, locked: bool) -> tuple[bool, str]:
    """Transactionally synchronize hierarchy and object lock metadata."""
    objects = tuple(objects)
    if not objects:
        return False, "Select at least one mesh object"

    if locked:
        invalid = [
            obj.name
            for obj in objects
            if (
                obj.type != "MESH"
                or not obj.adaptive_atlas.enabled
                or obj.adaptive_atlas.allocation_state != "ALLOCATED"
                or obj.adaptive_atlas.assigned_width <= 0
                or obj.adaptive_atlas.assigned_width
                != obj.adaptive_atlas.assigned_height
            )
        ]
        if invalid:
            return False, (
                "Cannot lock objects without valid allocations: "
                + ", ".join(invalid)
            )

    project = scene.adaptive_atlas
    allocator, error = _load_project_allocator(project, scene)
    if error:
        return False, error
    candidate = allocator.clone()
    changed_objects = []
    for obj in objects:
        data = obj.adaptive_atlas
        if data.allocation_state != "ALLOCATED":
            if not locked:
                changed_objects.append(obj)
            continue
        node = candidate.find_node(data.allocation_id)
        if node is None:
            return False, f"Allocation for '{obj.name}' is missing from region state"
        metadata_error = _lock_metadata_error(obj, node)
        if metadata_error:
            return False, metadata_error
        result = candidate.set_region_locked(node.region_id, locked)
        if not result.success:
            message = (
                result.failure.message
                if result.failure is not None
                else f"Could not change lock state for '{obj.name}'"
            )
            return False, message
        changed_objects.append(obj)

    invariant_errors = candidate.validate_invariants()
    if invariant_errors:
        return False, invariant_errors[0]

    project.region_state_json = candidate.to_json()
    project.region_state_version = 1
    for obj in changed_objects:
        data = obj.adaptive_atlas
        set_locked_without_callback(data, locked)
        if data.allocation_state == "ALLOCATED":
            data.allocation_message = "Locked" if locked else "Packed"

    action = "Locked" if locked else "Unlocked"
    message = f"{action} {len(changed_objects)} allocation(s)"
    _notify_canvas_data_changed(scene)
    return True, message


def synchronize_lock_property_change(scene, obj, locked: bool) -> None:
    """Commit a checkbox edit or restore the hierarchy's prior lock value."""
    success, message = set_objects_locked(scene, (obj,), locked)
    if success:
        return

    data = obj.adaptive_atlas
    authoritative_lock = not locked
    allocator, _error = _load_project_allocator(scene.adaptive_atlas, scene)
    if allocator is not None and data.allocation_id:
        node = allocator.find_node(data.allocation_id)
        if node is not None:
            authoritative_lock = bool(node.locked)
    set_locked_without_callback(data, authoritative_lock)
    data.allocation_message = message
    scene.adaptive_atlas.last_pack_message = message
    _notify_canvas_data_changed(scene)


def assign_object_to_region(scene, obj, target_region_id: str):
    """Use the canonical resolution-aware bridge for non-visual placement."""
    from ..editor.bridge import BlenderRegionBridge

    result = BlenderRegionBridge(scene).assign_object(obj, target_region_id)
    if not result.success:
        return False, result.message
    _notify_canvas_data_changed(scene)
    return True, result.message


def set_objects_allocation_mode(scene, objects, mode: str) -> tuple[bool, str]:
    """Apply placement policy only; never move or repack as a side effect."""
    if mode not in {"AUTO", "MANUAL"}:
        return False, "Allocation Mode must be Auto or Manual"
    targets = tuple(
        obj
        for obj in objects
        if getattr(obj, "type", None) == "MESH"
        and obj.adaptive_atlas.enabled
    )
    if not targets:
        return False, "Select at least one participating mesh object"
    before = tuple(obj.adaptive_atlas.allocation_mode for obj in targets)
    try:
        for obj in targets:
            obj.adaptive_atlas.allocation_mode = mode
    except Exception as error:
        for obj, value in zip(targets, before):
            obj.adaptive_atlas.allocation_mode = value
        return False, f"Could not change Allocation Mode safely: {error}"
    _notify_canvas_data_changed(scene)
    return True, f"Set Allocation Mode to {mode.title()} for {len(targets)} object(s)"


def set_objects_resolution(scene, objects, value: int) -> tuple[bool, str]:
    """Apply one requested resolution atomically across participating objects."""
    project = scene.adaptive_atlas
    allowed = available_requested_resolutions(
        project.atlas_size,
        project.minimum_region_size,
    )
    if value not in allowed:
        return False, "Resolution is not valid for the current atlas settings"
    targets = tuple(
        obj
        for obj in objects
        if getattr(obj, "type", None) == "MESH"
        and obj.adaptive_atlas.enabled
    )
    if not targets:
        return False, "Select at least one participating mesh object"

    restructuring = tuple(
        obj
        for obj in targets
        if obj.adaptive_atlas.allocation_state == "ALLOCATED"
        and value > 0
        and (
            obj.adaptive_atlas.assigned_width != value
            or obj.adaptive_atlas.assigned_height != value
        )
    )
    locked = tuple(obj for obj in restructuring if obj.adaptive_atlas.locked)
    if locked:
        return False, (
            "Unlock allocations before changing their size: "
            + ", ".join(obj.name for obj in locked)
        )

    all_data = tuple(
        obj.adaptive_atlas
        for obj in _participating_mesh_objects(scene)
    )
    data_before = tuple(
        (data, tuple(getattr(data, field) for field in _ALLOCATION_FIELDS))
        for data in all_data
    )
    project_before = tuple(getattr(project, field) for field in _PROJECT_PACK_FIELDS)

    if restructuring:
        overrides = {id(obj): int(value) for obj in restructuring}
        success, message = run_scene_pack(
            scene,
            scope_objects=restructuring,
            include_manual=True,
            resolution_overrides=overrides,
        )
        if not success:
            return False, message

    try:
        for obj in targets:
            obj.adaptive_atlas.requested_resolution = int(value)
            if obj.adaptive_atlas.allocation_state != "ALLOCATED":
                obj.adaptive_atlas.allocation_message = "Resolution changed; pack again"
        project.last_pack_success = bool(
            project.last_pack_success
            and all(obj.adaptive_atlas.allocation_state == "ALLOCATED" for obj in targets)
        )
    except Exception as error:
        for data, values in data_before:
            for field, old_value in zip(_ALLOCATION_FIELDS, values):
                if field == "locked":
                    set_locked_without_callback(data, old_value)
                else:
                    setattr(data, field, old_value)
        for field, old_value in zip(_PROJECT_PACK_FIELDS, project_before):
            setattr(project, field, old_value)
        return False, f"Could not change batch resolution safely: {error}"

    _notify_canvas_data_changed(scene)
    return True, f"Set Resolution to {value} for {len(targets)} object(s)"


def set_objects_participating(scene, objects, enabled: bool) -> tuple[bool, str]:
    """Enable meshes or transactionally remove allocations before disabling."""
    targets = tuple(
        obj for obj in objects if getattr(obj, "type", None) == "MESH"
    )
    if not targets:
        return False, "Select at least one mesh object"
    project = scene.adaptive_atlas
    all_data = tuple(
        obj.adaptive_atlas
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and hasattr(obj, "adaptive_atlas")
    )
    data_before = tuple(
        (
            data,
            bool(data.enabled),
            tuple(getattr(data, field) for field in _ALLOCATION_FIELDS),
        )
        for data in all_data
    )
    project_before = tuple(getattr(project, field) for field in _PROJECT_PACK_FIELDS)

    if enabled:
        try:
            for obj in targets:
                obj.adaptive_atlas.enabled = True
                if not obj.adaptive_atlas.allocation_id:
                    obj.adaptive_atlas.allocation_id = uuid.uuid4().hex
        except Exception as error:
            for data, old_enabled, values in data_before:
                data.enabled = old_enabled
                for field, old_value in zip(_ALLOCATION_FIELDS, values):
                    if field == "locked":
                        set_locked_without_callback(data, old_value)
                    else:
                        setattr(data, field, old_value)
            return False, f"Could not enable objects safely: {error}"
        _notify_canvas_data_changed(scene)
        return True, f"Enabled {len(targets)} mesh object(s) for Adaptive Atlas"

    allocated = tuple(
        obj for obj in targets if obj.adaptive_atlas.allocation_state == "ALLOCATED"
    )
    locked = tuple(obj for obj in allocated if obj.adaptive_atlas.locked)
    if locked:
        return False, (
            "Unlock allocations before removing them from Adaptive Atlas: "
            + ", ".join(obj.name for obj in locked)
        )
    try:
        if allocated:
            allocator, error = _load_project_allocator(project, scene)
            if error:
                return False, error
            candidate = allocator.clone()
            for obj in allocated:
                node = candidate.find_node(obj.adaptive_atlas.allocation_id)
                if node is None:
                    return False, f"Allocation for '{obj.name}' is missing from region state"
                result = candidate.free_region(node.region_id)
                if not result.success:
                    return False, result.failure.message
            invariant_errors = candidate.validate_invariants()
            if invariant_errors:
                return False, invariant_errors[0]
            project.region_state_json = candidate.to_json()
        for obj in targets:
            if obj.adaptive_atlas.allocation_state == "ALLOCATED":
                clear_assignment_metadata(obj.adaptive_atlas, message="Removed from atlas")
            obj.adaptive_atlas.enabled = False
        project.last_pack_success = False
        project.last_pack_message = f"Removed {len(targets)} object(s) from Adaptive Atlas"
    except Exception as error:
        for data, old_enabled, values in data_before:
            data.enabled = old_enabled
            for field, old_value in zip(_ALLOCATION_FIELDS, values):
                if field == "locked":
                    set_locked_without_callback(data, old_value)
                else:
                    setattr(data, field, old_value)
        for field, old_value in zip(_PROJECT_PACK_FIELDS, project_before):
            setattr(project, field, old_value)
        return False, f"Could not disable objects safely: {error}"
    _notify_canvas_data_changed(scene)
    return True, f"Disabled {len(targets)} mesh object(s) for Adaptive Atlas"


def set_objects_free(scene, objects) -> tuple[bool, str]:
    """Free the applicable selected batch in one atomic hierarchy commit."""
    targets = tuple(
        obj
        for obj in objects
        if _is_supported_mesh(obj)
        and obj.adaptive_atlas.enabled
        and obj.adaptive_atlas.allocation_state == "ALLOCATED"
    )
    if not targets:
        return False, "No eligible Atlas allocations to free."
    locked = tuple(obj for obj in targets if obj.adaptive_atlas.locked)
    if locked:
        return False, (
            "Unlock allocations before freeing: "
            + ", ".join(obj.name for obj in locked)
        )

    project = scene.adaptive_atlas
    allocator, error = _load_project_allocator(project, scene)
    if error:
        return False, error
    candidate = allocator.clone()
    for obj in targets:
        data = obj.adaptive_atlas
        node = candidate.find_node(data.allocation_id)
        if node is None:
            return False, f"Allocation for '{obj.name}' is missing from region state"
        metadata_error = _lock_metadata_error(obj, node)
        if metadata_error:
            return False, metadata_error
        result = candidate.free_region(node.region_id)
        if not result.success:
            return False, result.failure.message
    invariant_errors = candidate.validate_invariants()
    if invariant_errors:
        return False, invariant_errors[0]

    snapshots = tuple(
        (obj.adaptive_atlas, tuple(getattr(obj.adaptive_atlas, field) for field in _ALLOCATION_FIELDS))
        for obj in targets
    )
    project_snapshot = tuple(getattr(project, field) for field in _PROJECT_PACK_FIELDS)
    try:
        project.region_state_json = candidate.to_json()
        project.region_state_version = 1
        project.last_pack_success = False
        project.last_pack_message = f"Freed {len(targets)} allocation(s)"
        for data, _values in snapshots:
            clear_assignment_metadata(data)
    except Exception as commit_error:
        for data, values in snapshots:
            for field, value in zip(_ALLOCATION_FIELDS, values):
                if field == "locked":
                    set_locked_without_callback(data, value)
                else:
                    setattr(data, field, value)
        for field, value in zip(_PROJECT_PACK_FIELDS, project_snapshot):
            setattr(project, field, value)
        return False, f"Could not free allocations safely: {commit_error}"
    _notify_canvas_data_changed(scene)
    return True, project.last_pack_message


def batch_resolution_confirmation_counts(objects, value: int) -> tuple[int, int, int]:
    """Return selected, allocated, and structurally affected batch counts."""
    targets = tuple(
        obj
        for obj in objects
        if _is_supported_mesh(obj) and obj.adaptive_atlas.enabled
    )
    allocated = tuple(
        obj for obj in targets if obj.adaptive_atlas.allocation_state == "ALLOCATED"
    )
    restructuring = tuple(
        obj
        for obj in allocated
        if (
            obj.adaptive_atlas.assigned_width != int(value)
            or obj.adaptive_atlas.assigned_height != int(value)
        )
    )
    return len(targets), len(allocated), len(restructuring)


def participation_removal_count(objects, enabled: bool) -> int:
    if enabled:
        return 0
    return sum(
        1
        for obj in objects
        if _is_supported_mesh(obj)
        and obj.adaptive_atlas.enabled
        and obj.adaptive_atlas.allocation_state == "ALLOCATED"
    )


class ADAPTIVEATLAS_OT_pack_allocations(bpy.types.Operator):
    bl_idname = "adaptive_atlas.pack_allocations"
    bl_label = "Pack"
    bl_description = "Pack selected participating objects around fixed allocations"
    bl_options = {"REGISTER"}

    include_manual: BoolProperty(name="Include Manual", default=False)

    def execute(self, context):
        return _run_transactional_pack(self, context, pack_all=False)


class ADAPTIVEATLAS_OT_pack_all(bpy.types.Operator):
    bl_idname = "adaptive_atlas.pack_all"
    bl_label = "Pack All"
    bl_description = "Pack all eligible participating objects"
    bl_options = {"REGISTER"}

    include_manual: BoolProperty(name="Include Manual", default=False)

    def execute(self, context):
        return _run_transactional_pack(self, context, pack_all=True)


class ADAPTIVEATLAS_OT_repack_unlocked(bpy.types.Operator):
    bl_idname = "adaptive_atlas.repack_unlocked"
    bl_label = "Repack Unlocked"
    bl_description = "Repack unlocked objects around exact locked rectangles"
    bl_options = {"REGISTER"}

    def execute(self, context):
        # This production action deliberately includes MANUAL allocations while
        # the canonical backend continues to treat every lock as immutable.
        self.include_manual = True
        return _run_transactional_pack(
            self,
            context,
            pack_all=True,
            history_label="Repack Unlocked",
        )


class ADAPTIVEATLAS_OT_lock_all_existing(bpy.types.Operator):
    bl_idname = "adaptive_atlas.lock_all_existing"
    bl_label = "Lock All Existing"
    bl_description = "Lock every current valid allocation without moving it"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        existing = _existing_allocated_objects(context.scene)
        targets = tuple(obj for obj in existing if not obj.adaptive_atlas.locked)
        if not existing:
            self.report({"INFO"}, "No existing Atlas allocations to lock.")
            return {"CANCELLED"}
        if not targets:
            self.report({"INFO"}, "All existing Atlas allocations are already locked.")
            return {"CANCELLED"}
        before = begin_atlas_transaction(context.scene)
        success, message = set_objects_locked(context.scene, targets, True)
        self.report({"INFO"} if success else {"ERROR"}, message)
        if success:
            commit_atlas_transaction(context.scene, "Lock All Existing", before)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_pack_new_only(bpy.types.Operator):
    bl_idname = "adaptive_atlas.pack_new_only"
    bl_label = "Pack New Only"
    bl_description = (
        "Allocate only currently unallocated participating meshes while "
        "preserving every existing allocation exactly"
    )
    bl_options = {"REGISTER"}

    def execute(self, context):
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        new_objects = _new_unallocated_objects(context.scene)
        if not new_objects:
            self.report({"INFO"}, "No new unallocated Atlas objects to pack.")
            return {"CANCELLED"}
        before = begin_atlas_transaction(context.scene)
        result = run_scene_pack_with_feedback(
            context,
            scope_objects=new_objects,
            # A MANUAL object without an allocation has no placement to
            # preserve. This opt-in lets Pack New Only give it its first leaf.
            include_manual=True,
        )
        self.report(
            {"ERROR"} if result.status is PackOperationStatus.ERROR else {"INFO"},
            result.message,
        )
        if result.mutated:
            commit_atlas_transaction(context.scene, "Pack New Only", before)
            return {"FINISHED"}
        return {"CANCELLED"}


class ADAPTIVEATLAS_OT_set_allocation_mode(bpy.types.Operator):
    bl_idname = "adaptive_atlas.set_allocation_mode"
    bl_label = "Set Allocation Mode"
    bl_options = {"REGISTER"}

    mode: EnumProperty(
        items=(("AUTO", "Auto", "Allow ordinary packing"), ("MANUAL", "Manual", "Preserve placement by default")),
    )

    def execute(self, context):
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        before = begin_atlas_transaction(context.scene)
        success, message = set_objects_allocation_mode(
            context.scene,
            _selected_mesh_objects(context),
            self.mode,
        )
        self.report({"INFO"} if success else {"ERROR"}, message)
        if success:
            commit_atlas_transaction(context.scene, "Allocation Mode", before)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_set_participation(bpy.types.Operator):
    bl_idname = "adaptive_atlas.set_participation"
    bl_label = "Set Use in Atlas"
    bl_options = {"REGISTER"}

    enabled: BoolProperty(name="Use in Atlas", default=True)
    dont_ask_again: BoolProperty(name="Don't ask me again", default=False)

    def _needs_confirmation(self, context) -> bool:
        selected = _selected_mesh_objects(context)
        return bool(
            len(selected) > 1
            and participation_removal_count(selected, bool(self.enabled)) > 0
        )

    def invoke(self, context, _event):
        from ..preferences import get_addon_preferences

        preferences = get_addon_preferences(context)
        if (
            self._needs_confirmation(context)
            and (preferences is None or preferences.confirm_removing_objects)
        ):
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def draw(self, _context):
        allocated = sum(
            1
            for obj in getattr(bpy.context, "selected_objects", ())
            if getattr(obj, "type", None) == "MESH"
            and obj.adaptive_atlas.allocation_state == "ALLOCATED"
        )
        self.layout.label(text=f"Remove {allocated} existing allocation(s)?")
        self.layout.label(text="Locked allocations will not be removed.")
        self.layout.label(text="The operation is transactional.")
        self.layout.prop(self, "dont_ask_again")

    def execute(self, context):
        from ..preferences import get_addon_preferences

        preferences = get_addon_preferences(context)
        if self.dont_ask_again and preferences is not None:
            preferences.confirm_removing_objects = False
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        before = begin_atlas_transaction(context.scene)
        success, message = set_objects_participating(
            context.scene,
            _selected_mesh_objects(context),
            bool(self.enabled),
        )
        self.report({"INFO"} if success else {"ERROR"}, message)
        if success:
            commit_atlas_transaction(context.scene, "Participation", before)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_set_batch_resolution(bpy.types.Operator):
    bl_idname = "adaptive_atlas.set_batch_resolution"
    bl_label = "Set Atlas Resolution"
    bl_options = {"REGISTER"}

    value: IntProperty(name="Resolution", min=1)
    dont_ask_again: BoolProperty(name="Don't ask me again", default=False)

    def _counts(self, context):
        return batch_resolution_confirmation_counts(
            _selected_mesh_objects(context),
            int(self.value),
        )

    def invoke(self, context, _event):
        from ..preferences import get_addon_preferences

        selected, _allocated, reallocating = self._counts(context)
        preferences = get_addon_preferences(context)
        if (
            selected > 1
            and reallocating > 0
            and (preferences is None or preferences.confirm_batch_resolution_changes)
        ):
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def draw(self, context):
        selected, allocated, reallocating = self._counts(context)
        self.layout.label(text=f"Selected: {selected} · Allocated: {allocated}")
        self.layout.label(text=f"Requiring reallocation: {reallocating}")
        self.layout.label(text="Allocations may move/resize; locked allocations will not move.")
        self.layout.label(text="Transactional failure leaves the previous state unchanged.")
        self.layout.prop(self, "dont_ask_again")

    def execute(self, context):
        from ..preferences import get_addon_preferences

        preferences = get_addon_preferences(context)
        if self.dont_ask_again and preferences is not None:
            preferences.confirm_batch_resolution_changes = False
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        before = begin_atlas_transaction(context.scene)
        success, message = set_objects_resolution(
            context.scene,
            _selected_mesh_objects(context),
            int(self.value),
        )
        self.report({"INFO"} if success else {"ERROR"}, message)
        if success:
            commit_atlas_transaction(context.scene, "Batch Resolution", before)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_validate(bpy.types.Operator):
    bl_idname = "adaptive_atlas.validate"
    bl_label = "Validate Atlas"
    bl_description = "Validate hierarchy, ownership, locks, geometry, and allocation policy"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        from ..editor.analysis import validate_atlas_project

        report = validate_atlas_project(context.scene)
        if report.valid:
            self.report({"INFO"}, "Validate Atlas: no allocation issues found")
            return {"FINISHED"}
        self.report({"ERROR"}, report.issues[0].message)
        return {"CANCELLED"}


class ADAPTIVEATLAS_OT_lock_selected(bpy.types.Operator):
    bl_idname = "adaptive_atlas.lock_selected"
    bl_label = "Lock Selected"
    bl_description = "Lock valid allocations on selected mesh objects"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        before = begin_atlas_transaction(context.scene)
        selected = [
            obj
            for obj in _selected_participating_objects(context)
            if obj.adaptive_atlas.allocation_state == "ALLOCATED"
        ]
        success, message = set_objects_locked(context.scene, selected, True)
        self.report({"INFO"} if success else {"ERROR"}, message)
        if success:
            commit_atlas_transaction(context.scene, "Lock", before)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_unlock_selected(bpy.types.Operator):
    bl_idname = "adaptive_atlas.unlock_selected"
    bl_label = "Unlock Selected"
    bl_description = "Unlock allocations on selected mesh objects"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        before = begin_atlas_transaction(context.scene)
        selected = [
            obj
            for obj in _selected_participating_objects(context)
            if obj.adaptive_atlas.allocation_state == "ALLOCATED"
        ]
        success, message = set_objects_locked(context.scene, selected, False)
        self.report({"INFO"} if success else {"ERROR"}, message)
        if success:
            commit_atlas_transaction(context.scene, "Unlock", before)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_free_selected(bpy.types.Operator):
    bl_idname = "adaptive_atlas.free_selected"
    bl_label = "Free Selected Allocation"
    bl_description = "Clear assigned rectangles on selected mesh objects"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from ..editor.history import begin_atlas_transaction, commit_atlas_transaction

        before = begin_atlas_transaction(context.scene)
        success, message = set_objects_free(
            context.scene,
            _selected_mesh_objects(context),
        )
        self.report({"INFO"} if success else {"ERROR"}, message)
        if success:
            commit_atlas_transaction(context.scene, "Free", before)
        return {"FINISHED"} if success else {"CANCELLED"}


ALLOCATION_OPERATOR_CLASSES = (
    ADAPTIVEATLAS_OT_pack_allocations,
    ADAPTIVEATLAS_OT_pack_all,
    ADAPTIVEATLAS_OT_repack_unlocked,
    ADAPTIVEATLAS_OT_lock_all_existing,
    ADAPTIVEATLAS_OT_pack_new_only,
    ADAPTIVEATLAS_OT_set_allocation_mode,
    ADAPTIVEATLAS_OT_set_participation,
    ADAPTIVEATLAS_OT_set_batch_resolution,
    ADAPTIVEATLAS_OT_validate,
    ADAPTIVEATLAS_OT_lock_selected,
    ADAPTIVEATLAS_OT_unlock_selected,
    ADAPTIVEATLAS_OT_free_selected,
)
