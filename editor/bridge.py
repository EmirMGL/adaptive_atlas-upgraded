"""Blender-facing controller for the persistent atlas region hierarchy.

The controller returns immutable presentation records instead of allocator
nodes. Queries reload the canonical serialized hierarchy and never alter scene
or object data. Explicit actions delegate structural changes to the proven
allocator, then commit Blender metadata only after the candidate succeeds.
"""

from __future__ import annotations

from dataclasses import dataclass
import uuid

from ..core.allocation_models import NodeState, RegionStatus
from ..core.allocator import (
    REGION_STATE_VERSION,
    AtlasNode,
    HierarchicalAtlasAllocator,
)
from ..core.constants import available_requested_resolutions
from ..utils.property_sync import set_locked_without_callback


_MISSING = object()


class RegionBridgeError(ValueError):
    """Raised when persistent project hierarchy cannot be queried safely."""


@dataclass(frozen=True, slots=True)
class RegionRecord:
    """Immutable Blender/UI-facing snapshot of one canonical region."""

    region_id: str
    parent_region_id: str
    x: int
    y: int
    size: int
    structural_state: NodeState
    propagated_status: RegionStatus
    owner_uuid: str = ""
    owner_label: str = ""
    locked: bool = False
    error_message: str = ""
    is_leaf: bool = True
    cell_number: int = 0
    row: int = 0
    column: int = 0


@dataclass(frozen=True, slots=True)
class BreadcrumbItem:
    """One stable, artist-facing hierarchy breadcrumb."""

    region_id: str
    label: str
    size: int


@dataclass(frozen=True, slots=True)
class BridgeActionResult:
    """Uniform result returned by every controlled bridge action."""

    success: bool
    message: str
    region_id: str = ""
    affected_region_ids: tuple[str, ...] = ()


class BlenderRegionBridge:
    """Expose one Scene's saved atlas hierarchy without duplicating it."""

    def __init__(self, scene) -> None:
        if scene is None or not hasattr(scene, "adaptive_atlas"):
            raise RegionBridgeError("Scene has no Adaptive Atlas project data.")
        self._scene = scene
        self._cached_serialized = None
        self._cached_allocator = None
        self._owners_by_uuid = None

    @property
    def _project(self):
        return self._scene.adaptive_atlas

    def _load_allocator(self) -> HierarchicalAtlasAllocator:
        project = self._project
        serialized = project.region_state_json
        if not serialized:
            raise RegionBridgeError(
                "Atlas region state is not initialized; initialize or pack first."
            )
        if serialized == self._cached_serialized and self._cached_allocator is not None:
            allocator = self._cached_allocator
        else:
            try:
                allocator = HierarchicalAtlasAllocator.from_json(serialized)
            except (TypeError, ValueError) as error:
                raise RegionBridgeError(
                    f"Stored atlas region state is invalid: {error}"
                ) from error
            self._cached_serialized = serialized
            self._cached_allocator = allocator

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
            raise RegionBridgeError(
                "Project settings do not match the stored atlas region state."
            )
        return allocator

    @staticmethod
    def _record(
        allocator: HierarchicalAtlasAllocator,
        node: AtlasNode,
    ) -> RegionRecord:
        status = allocator.get_descendant_status(node.region_id)
        if status is None:
            raise RegionBridgeError(f"Region '{node.region_id}' is unavailable.")
        grid_dimension = allocator.atlas_size // node.size
        column = (node.x // node.size) + 1
        row = grid_dimension - (node.y // node.size)
        return RegionRecord(
            region_id=node.region_id,
            parent_region_id=node.parent_region_id or "",
            x=node.x,
            y=node.y,
            size=node.size,
            structural_state=node.state,
            propagated_status=status,
            owner_uuid=node.allocation_id or "",
            owner_label=node.owner_label,
            locked=node.locked,
            error_message=node.error_message,
            is_leaf=node.is_leaf,
            cell_number=((row - 1) * grid_dimension) + column,
            row=row,
            column=column,
        )

    @staticmethod
    def _ordered(nodes) -> tuple[AtlasNode, ...]:
        return tuple(sorted(nodes, key=lambda node: (node.y, node.x, node.region_id)))

    def get_atlas_overview_regions(self) -> tuple[RegionRecord, ...]:
        """Return the Default Cell frontier, preserving larger leaf regions."""
        allocator = self._load_allocator()
        visible: list[AtlasNode] = []

        def visit(node: AtlasNode) -> None:
            if (
                node.size > allocator.default_cell_size
                and node.state is NodeState.SPLIT
            ):
                for child in node.children:
                    visit(child)
                return
            visible.append(node)

        visit(allocator.root)
        return tuple(
            self._record(allocator, node) for node in self._ordered(visible)
        )

    def get_visible_regions(
        self,
        parent_region_id: str = "",
    ) -> tuple[RegionRecord, ...]:
        """Return overview regions or only the direct children of a parent."""
        if not parent_region_id:
            return self.get_atlas_overview_regions()
        allocator = self._load_allocator()
        parent = allocator.find_region(parent_region_id)
        if parent is None:
            return ()
        return tuple(
            self._record(allocator, node)
            for node in self._ordered(parent.children)
        )

    def find_region(self, region_id: str) -> RegionRecord | None:
        allocator = self._load_allocator()
        node = allocator.find_region(region_id)
        return None if node is None else self._record(allocator, node)

    def get_parent(self, region_id: str) -> RegionRecord | None:
        allocator = self._load_allocator()
        node = allocator.get_parent(region_id)
        return None if node is None else self._record(allocator, node)

    def get_children(self, region_id: str) -> tuple[RegionRecord, ...]:
        allocator = self._load_allocator()
        return tuple(
            self._record(allocator, node)
            for node in self._ordered(allocator.get_children(region_id))
        )

    def get_owner_uuid(self, region_id: str) -> str:
        region = self.find_region(region_id)
        return "" if region is None else region.owner_uuid

    def resolve_uuid_to_object(self, owner_uuid: str):
        """Resolve one UUID uniquely within the bridge's Scene."""
        owner_uuid = owner_uuid.strip()
        if not owner_uuid:
            return None
        if self._owners_by_uuid is None:
            owners = {}
            for obj in self._scene.objects:
                if getattr(obj, "type", None) != "MESH" or not hasattr(
                    obj, "adaptive_atlas"
                ):
                    continue
                key = str(obj.adaptive_atlas.allocation_id or "").strip()
                if key:
                    owners.setdefault(key, []).append(obj)
            self._owners_by_uuid = owners
        matches = self._owners_by_uuid.get(owner_uuid, ())
        return matches[0] if len(matches) == 1 else None

    def resolve_object_to_region(self, obj) -> RegionRecord | None:
        """Resolve an object's UUID through the canonical hierarchy."""
        if obj is None or not any(item is obj for item in self._scene.objects):
            return None
        data = getattr(obj, "adaptive_atlas", None)
        if data is None or not data.enabled:
            return None
        owner_uuid = data.allocation_id.strip()
        if not owner_uuid:
            return None
        allocator = self._load_allocator()
        nodes = allocator.find_owner_regions(owner_uuid)
        if len(nodes) != 1 or self.resolve_uuid_to_object(owner_uuid) is not obj:
            return None
        return self._record(allocator, nodes[0])

    @staticmethod
    def _is_selected_in_view_layer(obj, view_layer) -> bool:
        try:
            return bool(obj.select_get(view_layer=view_layer))
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            return False

    def activate_owner(
        self,
        owner_uuid: str,
        view_layer,
        *,
        extend: bool = False,
    ) -> BridgeActionResult:
        """Apply normal- or Shift-click selection to one UUID owner."""
        owner = self.resolve_uuid_to_object(owner_uuid)
        if owner is None:
            return self._failure(
                "",
                "Region owner UUID does not resolve to exactly one mesh object.",
            )
        if view_layer is None or not hasattr(view_layer, "objects"):
            return self._failure("", "The owning View Layer is unavailable.")
        if not any(item is owner for item in view_layer.objects):
            return self._failure(
                "",
                "Region owner is not available in the owning View Layer.",
            )
        try:
            owner_is_selected = self._is_selected_in_view_layer(
                owner,
                view_layer,
            )
            if extend and owner_is_selected:
                owner.select_set(False, view_layer=view_layer)
                if view_layer.objects.active is owner:
                    replacement = next(
                        (
                            obj
                            for obj in view_layer.objects
                            if obj is not owner
                            and self._is_selected_in_view_layer(
                                obj,
                                view_layer,
                            )
                        ),
                        None,
                    )
                    view_layer.objects.active = replacement
                return BridgeActionResult(
                    True,
                    f"Deselected owner: {owner.name}",
                )

            if not extend:
                for obj in view_layer.objects:
                    if self._is_selected_in_view_layer(obj, view_layer):
                        obj.select_set(False, view_layer=view_layer)
            owner.select_set(True, view_layer=view_layer)
            view_layer.objects.active = owner
        except (AttributeError, ReferenceError, RuntimeError, TypeError) as error:
            return self._failure(
                "",
                f"Could not select the region owner: {error}",
            )
        return BridgeActionResult(
            True,
            (
                f"Added owner to selection: {owner.name}"
                if extend
                else f"Selected owner: {owner.name}"
            ),
        )

    def visible_region_for_object(
        self,
        obj,
        visible_region_ids,
    ) -> tuple[RegionRecord | None, bool]:
        """Return an exact visible allocation or its nearest visible ancestor."""
        allocated = self.resolve_object_to_region(obj)
        if allocated is None:
            return None, False
        visible_ids = set(visible_region_ids)
        candidate = allocated
        while candidate is not None:
            if candidate.region_id in visible_ids:
                return candidate, candidate.region_id != allocated.region_id
            candidate = self.get_parent(candidate.region_id)
        return None, False

    def get_structural_state(self, region_id: str) -> NodeState | None:
        region = self.find_region(region_id)
        return None if region is None else region.structural_state

    def get_propagated_status(self, region_id: str) -> RegionStatus | None:
        region = self.find_region(region_id)
        return None if region is None else region.propagated_status

    def get_breadcrumb_path(
        self,
        region_id: str = "",
    ) -> tuple[BreadcrumbItem, ...]:
        """Return Atlas plus visible hierarchy levels, omitting setup ancestors."""
        allocator = self._load_allocator()
        breadcrumbs = [
            BreadcrumbItem("", f"Atlas {allocator.atlas_size}", allocator.atlas_size)
        ]
        if not region_id or region_id == allocator.root.region_id:
            return tuple(breadcrumbs)

        node = allocator.find_region(region_id)
        if node is None:
            return ()
        path: list[AtlasNode] = []
        while node is not None and node.region_id != allocator.root.region_id:
            path.append(node)
            node = allocator.get_parent(node.region_id)

        for path_node in reversed(path):
            if (
                path_node.size <= allocator.default_cell_size
                or path_node.region_id == region_id
            ):
                record = self._record(allocator, path_node)
                breadcrumbs.append(
                    BreadcrumbItem(
                        path_node.region_id,
                        f"Cell {record.cell_number} ({path_node.size})",
                        path_node.size,
                    )
                )
        return tuple(breadcrumbs)

    def _commit_allocator(self, allocator: HierarchicalAtlasAllocator) -> None:
        project = self._project
        project.region_state_json = allocator.to_json()
        project.region_state_version = REGION_STATE_VERSION
        self._cached_serialized = project.region_state_json
        self._cached_allocator = allocator
        self._owners_by_uuid = None

    @staticmethod
    def _failure(region_id: str, message: str) -> BridgeActionResult:
        return BridgeActionResult(False, message, region_id)

    @staticmethod
    def _from_operation(result, success_message: str) -> BridgeActionResult:
        if not result.success:
            message = (
                result.failure.message
                if result.failure is not None
                else "Atlas region operation failed."
            )
            return BridgeActionResult(False, message, result.region_id)
        return BridgeActionResult(
            True,
            success_message,
            result.region_id,
            result.affected_region_ids,
        )

    def split_region(self, region_id: str) -> BridgeActionResult:
        allocator = self._load_allocator().clone()
        result = allocator.split_region(region_id)
        outcome = self._from_operation(result, "Region split.")
        if outcome.success:
            self._commit_allocator(allocator)
        return outcome

    def merge_region(self, region_id: str) -> BridgeActionResult:
        allocator = self._load_allocator().clone()
        result = allocator.merge_region(region_id)
        outcome = self._from_operation(result, "Region merged.")
        if outcome.success:
            self._commit_allocator(allocator)
        return outcome

    def _matching_objects(self, owner_uuid: str) -> list:
        return [
            obj
            for obj in self._scene.objects
            if (
                getattr(obj, "type", None) == "MESH"
                and hasattr(obj, "adaptive_atlas")
                and obj.adaptive_atlas.allocation_id.strip() == owner_uuid
            )
        ]

    @staticmethod
    def _object_metadata_error(obj, node: AtlasNode) -> str:
        data = obj.adaptive_atlas
        if (
            data.allocation_state != "ALLOCATED"
            or data.allocation_id.strip() != (node.allocation_id or "")
            or data.assigned_region_id != node.region_id
            or (
                data.assigned_x,
                data.assigned_y,
                data.assigned_width,
                data.assigned_height,
            )
            != (node.x, node.y, node.size, node.size)
            or bool(data.locked) != bool(node.locked)
        ):
            return "Object allocation metadata does not match the hierarchy."
        return ""

    def validate_object_placement(
        self,
        obj,
        target_region_id: str,
        *,
        hint_x: int | None = None,
        hint_y: int | None = None,
    ) -> BridgeActionResult:
        """Validate resolution-aware placement without changing project data."""
        allocator = self._load_allocator().clone()
        target = allocator.find_region(target_region_id)
        if target is None:
            return self._failure(target_region_id, "Target region does not exist.")
        if not target.is_leaf:
            return self._failure(target_region_id, "Target region is not a leaf.")
        if target.state is not NodeState.FREE:
            return self._failure(target_region_id, "Region is already occupied.")
        if target.error_message:
            return self._failure(
                target_region_id,
                "Target region has an unresolved conflict.",
            )
        if obj is None or getattr(obj, "type", None) != "MESH":
            return self._failure(
                target_region_id,
                "Select an atlas-enabled mesh object first.",
            )
        if not any(item is obj for item in self._scene.objects):
            return self._failure(
                target_region_id,
                "Object is not linked to this Scene.",
            )
        data = getattr(obj, "adaptive_atlas", None)
        if data is None or not data.enabled:
            return self._failure(
                target_region_id,
                "Select an atlas-enabled mesh object first.",
            )
        if data.locked:
            return self._failure(target_region_id, "Object allocation is locked.")
        requested_size = int(data.requested_resolution)
        if requested_size not in available_requested_resolutions(
            int(self._project.atlas_size),
            int(self._project.minimum_region_size),
        ):
            return self._failure(
                target_region_id,
                "Object must use a valid explicit numeric resolution.",
            )

        owner_uuid = data.allocation_id.strip()
        if owner_uuid:
            matches = self._matching_objects(owner_uuid)
            if len(matches) != 1 or matches[0] is not obj:
                return self._failure(
                    target_region_id,
                    f"Allocation UUID '{owner_uuid}' is not unique in this Scene.",
                )
            owned_regions = allocator.find_owner_regions(owner_uuid)
            if len(owned_regions) > 1:
                return self._failure(
                    target_region_id,
                    f"Allocation UUID '{owner_uuid}' owns multiple regions.",
                )
            if owned_regions:
                metadata_error = self._object_metadata_error(
                    obj,
                    owned_regions[0],
                )
                if metadata_error:
                    return self._failure(target_region_id, metadata_error)
            elif data.allocation_state == "ALLOCATED" or data.assigned_region_id:
                return self._failure(
                    target_region_id,
                    "Object allocation metadata does not match the hierarchy.",
                )
        elif data.allocation_state == "ALLOCATED" or data.assigned_region_id:
            return self._failure(
                target_region_id,
                "Object allocation metadata does not match the hierarchy.",
            )
        owner_uuid = owner_uuid or uuid.uuid4().hex
        placement = allocator.place_owner_at_region(
            owner_uuid,
            target_region_id,
            requested_size,
            hint_x=hint_x,
            hint_y=hint_y,
            owner_type=data.owner_type,
            owner_label=obj.name,
        )
        if not placement.success:
            return self._from_operation(placement, "Object placement is valid.")
        return BridgeActionResult(
            True,
            "Object placement is valid.",
            placement.region_id,
            placement.affected_region_ids,
        )

    def _place_object(
        self,
        obj,
        target_region_id: str,
        *,
        hint_x: int | None = None,
        hint_y: int | None = None,
    ) -> BridgeActionResult:
        validation = self.validate_object_placement(
            obj,
            target_region_id,
            hint_x=hint_x,
            hint_y=hint_y,
        )
        if not validation.success:
            return validation

        allocator = self._load_allocator().clone()
        data = obj.adaptive_atlas
        owner_uuid = data.allocation_id.strip() or uuid.uuid4().hex
        owned_regions = allocator.find_owner_regions(owner_uuid)
        requested_size = int(data.requested_resolution)
        result = allocator.place_owner_at_region(
            owner_uuid,
            target_region_id,
            requested_size,
            hint_x=hint_x,
            hint_y=hint_y,
            owner_type=data.owner_type,
            owner_label=obj.name,
        )
        action = "Moved" if owned_regions else "Assigned"

        outcome = self._from_operation(result, "Object placement succeeded.")
        if not outcome.success or result.allocation is None:
            return outcome

        rectangle = result.allocation
        project = self._project
        data_fields = (
            "allocation_id",
            "requested_resolution",
            "allocation_mode",
            "assigned_x",
            "assigned_y",
            "assigned_width",
            "assigned_height",
            "assigned_region_id",
            "allocation_state",
            "allocation_message",
        )
        project_fields = (
            "initialized",
            "last_pack_success",
            "last_pack_message",
            "region_state_json",
            "region_state_version",
        )
        data_before = tuple(getattr(data, field) for field in data_fields)
        project_before = tuple(
            getattr(project, field, _MISSING) for field in project_fields
        )
        try:
            data.allocation_id = owner_uuid
            # A deliberate editor Assign/Move is authoritative manual
            # placement.  Change policy only after placement has validated.
            data.allocation_mode = "MANUAL"
            data.assigned_x = rectangle.x
            data.assigned_y = rectangle.y
            data.assigned_width = rectangle.width
            data.assigned_height = rectangle.height
            data.assigned_region_id = rectangle.region_id
            data.allocation_state = "ALLOCATED"
            data.allocation_message = "Manually assigned"

            project.initialized = True
            project.last_pack_success = True
            project.last_pack_message = (
                f"{action} '{obj.name}' to {rectangle.region_id}"
            )
            self._commit_allocator(allocator)
        except Exception as error:
            for field, value in zip(data_fields, data_before):
                setattr(data, field, value)
            for field, value in zip(project_fields, project_before):
                if value is _MISSING:
                    try:
                        delattr(project, field)
                    except AttributeError:
                        pass
                else:
                    setattr(project, field, value)
            return self._failure(
                target_region_id,
                f"Could not commit object placement safely: {error}",
            )
        return BridgeActionResult(
            True,
            project.last_pack_message,
            rectangle.region_id,
            result.affected_region_ids,
        )

    def assign_object(
        self,
        obj,
        target_region_id: str,
        *,
        hint_x: int | None = None,
        hint_y: int | None = None,
    ) -> BridgeActionResult:
        """Assign or move using requested size and the selected location."""
        return self._place_object(
            obj,
            target_region_id,
            hint_x=hint_x,
            hint_y=hint_y,
        )

    def move_object(
        self,
        obj,
        target_region_id: str,
        *,
        hint_x: int | None = None,
        hint_y: int | None = None,
    ) -> BridgeActionResult:
        """Move an allocated object atomically using resolution-aware placement."""
        if self.resolve_object_to_region(obj) is None:
            return self._failure(
                target_region_id,
                "Object does not own a region in the current hierarchy.",
            )
        return self._place_object(
            obj,
            target_region_id,
            hint_x=hint_x,
            hint_y=hint_y,
        )

    def set_region_locked(
        self,
        region_id: str,
        locked: bool,
    ) -> BridgeActionResult:
        allocator = self._load_allocator().clone()
        node = allocator.find_region(region_id)
        owner_uuid = "" if node is None else (node.allocation_id or "")
        owner = self.resolve_uuid_to_object(owner_uuid)
        if owner is None and owner_uuid:
            return self._failure(
                region_id,
                "Region owner UUID does not resolve to exactly one mesh object.",
            )
        if owner is not None:
            metadata_error = self._object_metadata_error(owner, node)
            if metadata_error:
                return self._failure(region_id, metadata_error)

        result = allocator.set_region_locked(region_id, locked)
        outcome = self._from_operation(
            result,
            "Region locked." if locked else "Region unlocked.",
        )
        if not outcome.success or result.allocation is None:
            return outcome
        if owner is None:
            return self._failure(
                region_id,
                "Region owner UUID does not resolve to exactly one mesh object.",
            )
        data = owner.adaptive_atlas
        set_locked_without_callback(data, locked)
        data.allocation_message = "Locked" if locked else "Packed"
        self._commit_allocator(allocator)
        return outcome

    def lock_region(self, region_id: str) -> BridgeActionResult:
        return self.set_region_locked(region_id, True)

    def unlock_region(self, region_id: str) -> BridgeActionResult:
        return self.set_region_locked(region_id, False)

    def free_region(self, region_id: str) -> BridgeActionResult:
        allocator = self._load_allocator().clone()
        node = allocator.find_region(region_id)
        owner_uuid = "" if node is None else (node.allocation_id or "")
        owner = self.resolve_uuid_to_object(owner_uuid)
        if owner is None and owner_uuid:
            return self._failure(
                region_id,
                "Region owner UUID does not resolve to exactly one mesh object.",
            )
        if owner is not None:
            metadata_error = self._object_metadata_error(owner, node)
            if metadata_error:
                return self._failure(region_id, metadata_error)
        result = allocator.free_region(region_id)
        outcome = self._from_operation(result, "Allocation freed.")
        if not outcome.success:
            return outcome
        if owner is None:
            return self._failure(region_id, "Occupied region has no object owner.")

        data = owner.adaptive_atlas
        set_locked_without_callback(data, False)
        data.assigned_x = -1
        data.assigned_y = -1
        data.assigned_width = 0
        data.assigned_height = 0
        data.assigned_region_id = ""
        data.allocation_state = "UNALLOCATED"
        data.allocation_message = "Allocation freed"

        project = self._project
        project.last_pack_success = False
        project.last_pack_message = "Allocation freed"
        self._commit_allocator(allocator)
        return outcome
