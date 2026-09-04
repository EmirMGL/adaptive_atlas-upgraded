"""Blender operators that bridge object metadata to the pure allocator."""

from __future__ import annotations

import uuid

import bpy

from ..core.allocation_models import AllocationRect, AllocationRequest
from ..core.allocator import HierarchicalAtlasAllocator, repack_with_locked
from ..utils.property_sync import set_locked_without_callback


def _notify_canvas_data_changed(scene) -> None:
    from .canvas import notify_canvas_data_changed

    notify_canvas_data_changed(scene)


def _participating_mesh_objects(scene) -> list:
    return [
        obj
        for obj in scene.objects
        if obj.type == "MESH" and obj.adaptive_atlas.enabled
    ]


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


def _build_candidate_layout(scene):
    project = scene.adaptive_atlas
    objects = _participating_mesh_objects(scene)
    if not objects:
        return None, (), "No enabled mesh objects to pack"

    owners, identifier_error = _candidate_allocation_ids(objects)
    if identifier_error:
        return None, (), identifier_error

    unlocked_requests: list[AllocationRequest] = []
    locked_allocations: list[AllocationRect] = []

    for obj, allocation_id in owners:
        data = obj.adaptive_atlas
        label = obj.name

        if data.locked:
            if data.allocation_state != "ALLOCATED":
                return None, (), f"Locked object '{label}' has no valid allocation"
            if (
                data.requested_resolution > 0
                and (
                    data.assigned_width != data.requested_resolution
                    or data.assigned_height != data.requested_resolution
                )
            ):
                return None, (), (
                    f"Locked object '{label}' assignment does not match its "
                    "requested resolution"
                )
            locked_allocations.append(
                AllocationRect(
                    allocation_id=allocation_id,
                    x=data.assigned_x,
                    y=data.assigned_y,
                    width=data.assigned_width,
                    height=data.assigned_height,
                    owner_type=data.owner_type,
                    owner_label=label,
                    locked=True,
                    region_id=data.assigned_region_id,
                )
            )
            continue

        if data.requested_resolution == 0:
            return None, (), (
                f"Object '{label}' uses Auto resolution; automatic sizing is not "
                "implemented in this foundation release"
            )
        unlocked_requests.append(
            AllocationRequest(
                allocation_id=allocation_id,
                size=data.requested_resolution,
                owner_type=data.owner_type,
                owner_label=label,
            )
        )

    result = repack_with_locked(
        project.atlas_size,
        project.minimum_region_size,
        unlocked_requests,
        locked_allocations,
        default_cell_size=project.default_cell_size,
    )
    return result, owners, None


def _run_transactional_pack(operator, context):
    project = context.scene.adaptive_atlas
    result, owners, preflight_error = _build_candidate_layout(context.scene)

    if preflight_error:
        project.last_pack_success = False
        project.last_pack_message = preflight_error
        operator.report({"ERROR"}, preflight_error)
        return {"CANCELLED"}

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
        operator.report({"ERROR"}, message)
        return {"CANCELLED"}

    by_id = {rect.allocation_id: rect for rect in result.allocations}
    for obj, allocation_id in owners:
        rect = by_id[allocation_id]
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
    operator.report({"INFO"}, project.last_pack_message)
    return {"FINISHED"}


def _selected_mesh_objects(context) -> list:
    return [obj for obj in context.selected_objects if obj.type == "MESH"]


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
    """Transactionally assign or move one Blender object to an exact leaf.

    This is the non-visual bridge intended for the later Atlas Editor. On
    success it synchronizes requested resolution to the selected leaf size.
    """
    project = scene.adaptive_atlas
    data = obj.adaptive_atlas
    if obj.type != "MESH" or not data.enabled:
        return False, "Only enabled mesh objects can be assigned"
    if data.locked:
        return False, "Object allocation is locked."

    allocator, error = _load_project_allocator(project, scene)
    if error:
        return False, error

    owner_id = data.allocation_id.strip() or uuid.uuid4().hex
    existing = allocator.find_owner_regions(owner_id)
    if existing:
        result = allocator.move_owner(owner_id, target_region_id)
    else:
        result = allocator.reserve_region(
            target_region_id,
            owner_id,
            owner_type=data.owner_type,
            owner_label=obj.name,
        )

    if not result.success or result.allocation is None:
        message = (
            result.failure.message
            if result.failure is not None
            else "Manual region assignment failed"
        )
        return False, message

    rect = result.allocation
    data.allocation_id = owner_id
    data.requested_resolution = rect.width
    data.allocation_mode = "MANUAL"
    data.assigned_x = rect.x
    data.assigned_y = rect.y
    data.assigned_width = rect.width
    data.assigned_height = rect.height
    data.assigned_region_id = rect.region_id
    data.allocation_state = "ALLOCATED"
    data.allocation_message = "Manually assigned"

    project.initialized = True
    project.last_pack_success = True
    project.last_pack_message = f"Assigned '{obj.name}' to {rect.region_id}"
    project.region_state_json = allocator.to_json()
    project.region_state_version = 1
    return True, project.last_pack_message


class ADAPTIVEATLAS_OT_pack_allocations(bpy.types.Operator):
    bl_idname = "adaptive_atlas.pack_allocations"
    bl_label = "Pack Allocations"
    bl_description = "Pack all enabled mesh objects while preserving locked regions"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        return _run_transactional_pack(self, context)


class ADAPTIVEATLAS_OT_repack_unlocked(bpy.types.Operator):
    bl_idname = "adaptive_atlas.repack_unlocked"
    bl_label = "Repack Unlocked"
    bl_description = "Repack unlocked objects around exact locked rectangles"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        return _run_transactional_pack(self, context)


class ADAPTIVEATLAS_OT_lock_selected(bpy.types.Operator):
    bl_idname = "adaptive_atlas.lock_selected"
    bl_label = "Lock Selected"
    bl_description = "Lock valid allocations on selected mesh objects"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        selected = _selected_mesh_objects(context)
        success, message = set_objects_locked(context.scene, selected, True)
        self.report({"INFO"} if success else {"ERROR"}, message)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_unlock_selected(bpy.types.Operator):
    bl_idname = "adaptive_atlas.unlock_selected"
    bl_label = "Unlock Selected"
    bl_description = "Unlock allocations on selected mesh objects"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        selected = _selected_mesh_objects(context)
        success, message = set_objects_locked(context.scene, selected, False)
        self.report({"INFO"} if success else {"ERROR"}, message)
        return {"FINISHED"} if success else {"CANCELLED"}


class ADAPTIVEATLAS_OT_free_selected(bpy.types.Operator):
    bl_idname = "adaptive_atlas.free_selected"
    bl_label = "Free Selected Allocation"
    bl_description = "Clear assigned rectangles on selected mesh objects"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        selected = _selected_mesh_objects(context)
        if not selected:
            self.report({"ERROR"}, "Select at least one mesh object")
            return {"CANCELLED"}

        invalid = [
            obj.name
            for obj in selected
            if (
                obj.adaptive_atlas.locked
                or obj.adaptive_atlas.allocation_state != "ALLOCATED"
            )
        ]
        if invalid:
            self.report(
                {"ERROR"},
                "Unlock and allocate objects before freeing: " + ", ".join(invalid),
            )
            return {"CANCELLED"}

        project = context.scene.adaptive_atlas
        allocator, error = _load_project_allocator(project, context.scene)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        candidate = allocator.clone()
        for obj in selected:
            data = obj.adaptive_atlas
            node = candidate.find_node(data.allocation_id)
            if node is None:
                self.report(
                    {"ERROR"},
                    f"Allocation for '{obj.name}' is missing from region state",
                )
                return {"CANCELLED"}
            result = candidate.free_region(node.region_id)
            if not result.success:
                self.report({"ERROR"}, result.failure.message)
                return {"CANCELLED"}

        for obj in selected:
            clear_assignment_metadata(obj.adaptive_atlas)
        project.region_state_json = candidate.to_json()
        project.region_state_version = 1
        project.last_pack_success = False
        project.last_pack_message = (
            "Allocations freed; pack again to rebuild the layout"
        )
        self.report({"INFO"}, f"Freed {len(selected)} allocation(s)")
        return {"FINISHED"}


ALLOCATION_OPERATOR_CLASSES = (
    ADAPTIVEATLAS_OT_pack_allocations,
    ADAPTIVEATLAS_OT_repack_unlocked,
    ADAPTIVEATLAS_OT_lock_selected,
    ADAPTIVEATLAS_OT_unlock_selected,
    ADAPTIVEATLAS_OT_free_selected,
)
