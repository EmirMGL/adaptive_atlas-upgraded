"""Blender operators that bridge object metadata to the pure allocator."""

from __future__ import annotations

import uuid

import bpy

from ..core.allocation_models import AllocationRect, AllocationRequest
from ..core.allocator import HierarchicalAtlasAllocator, repack_with_locked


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


def _clear_assignment(data) -> None:
    data.locked = False
    data.assigned_x = -1
    data.assigned_y = -1
    data.assigned_width = 0
    data.assigned_height = 0
    data.assigned_region_id = ""
    data.allocation_state = "UNALLOCATED"
    data.allocation_message = "Allocation freed"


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
        if not selected:
            self.report({"ERROR"}, "Select at least one mesh object")
            return {"CANCELLED"}

        invalid = [
            obj.name
            for obj in selected
            if (
                not obj.adaptive_atlas.enabled
                or obj.adaptive_atlas.allocation_state != "ALLOCATED"
                or obj.adaptive_atlas.assigned_width <= 0
                or obj.adaptive_atlas.assigned_width
                != obj.adaptive_atlas.assigned_height
            )
        ]
        if invalid:
            self.report(
                {"ERROR"},
                "Cannot lock objects without valid allocations: "
                + ", ".join(invalid),
            )
            return {"CANCELLED"}

        project = context.scene.adaptive_atlas
        allocator, error = _load_project_allocator(project, context.scene)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        candidate = allocator.clone()
        for obj in selected:
            node = candidate.find_node(obj.adaptive_atlas.allocation_id)
            if node is None:
                self.report(
                    {"ERROR"},
                    f"Allocation for '{obj.name}' is missing from region state",
                )
                return {"CANCELLED"}
            if (
                obj.adaptive_atlas.assigned_region_id
                and obj.adaptive_atlas.assigned_region_id != node.region_id
            ):
                self.report(
                    {"ERROR"},
                    f"Region identity mismatch for '{obj.name}'",
                )
                return {"CANCELLED"}
            node.locked = True
        invariant_errors = candidate.validate_invariants()
        if invariant_errors:
            self.report({"ERROR"}, invariant_errors[0])
            return {"CANCELLED"}

        for obj in selected:
            obj.adaptive_atlas.locked = True
            obj.adaptive_atlas.allocation_message = "Locked"
        project.region_state_json = candidate.to_json()
        project.region_state_version = 1
        self.report({"INFO"}, f"Locked {len(selected)} allocation(s)")
        return {"FINISHED"}


class ADAPTIVEATLAS_OT_unlock_selected(bpy.types.Operator):
    bl_idname = "adaptive_atlas.unlock_selected"
    bl_label = "Unlock Selected"
    bl_description = "Unlock allocations on selected mesh objects"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        selected = _selected_mesh_objects(context)
        if not selected:
            self.report({"ERROR"}, "Select at least one mesh object")
            return {"CANCELLED"}

        project = context.scene.adaptive_atlas
        allocator, error = _load_project_allocator(project, context.scene)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        candidate = allocator.clone()
        for obj in selected:
            data = obj.adaptive_atlas
            if data.allocation_state != "ALLOCATED":
                continue
            node = candidate.find_node(data.allocation_id)
            if node is None:
                self.report(
                    {"ERROR"},
                    f"Allocation for '{obj.name}' is missing from region state",
                )
                return {"CANCELLED"}
            node.locked = False
        invariant_errors = candidate.validate_invariants()
        if invariant_errors:
            self.report({"ERROR"}, invariant_errors[0])
            return {"CANCELLED"}

        for obj in selected:
            obj.adaptive_atlas.locked = False
            if obj.adaptive_atlas.allocation_state == "ALLOCATED":
                obj.adaptive_atlas.allocation_message = "Packed"
        project.region_state_json = candidate.to_json()
        project.region_state_version = 1
        self.report({"INFO"}, f"Unlocked {len(selected)} allocation(s)")
        return {"FINISHED"}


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
            _clear_assignment(obj.adaptive_atlas)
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
