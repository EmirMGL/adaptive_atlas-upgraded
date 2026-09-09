"""Runtime-only transactional Undo/Redo for authoritative Atlas data."""

from __future__ import annotations

from dataclasses import dataclass
import uuid

from ..utils.property_sync import set_locked_without_callback
from .analysis import validate_atlas_project


PROJECT_FIELDS = (
    "atlas_name",
    "atlas_size",
    "default_cell_size",
    "minimum_region_size",
    "padding_pixels",
    "output_directory",
    "initialized",
    "last_pack_success",
    "last_pack_message",
    "region_state_json",
    "region_state_version",
    "project_data_schema_version",
    "project_data_schema_error",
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

OBJECT_FIELDS = (
    "owner_type",
    "enabled",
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

PROJECT_DEFAULTS = {
    "atlas_name": "AdaptiveAtlas",
    "atlas_size": 0,
    "default_cell_size": 0,
    "minimum_region_size": 0,
    "padding_pixels": 0,
    "output_directory": "//",
    "initialized": False,
    "last_pack_success": False,
    "last_pack_message": "",
    "region_state_json": "",
    "region_state_version": 1,
    "project_data_schema_version": 1,
    "project_data_schema_error": "",
    "output_base_color": True,
    "output_roughness": True,
    "output_metallic": False,
    "output_normal": True,
    "output_ao": False,
    "output_emission": False,
    "output_alpha": False,
    "packed_orm": False,
    "output_overwrite_policy": "CONFIRM",
    "output_base_color_filename": "",
    "output_base_color_format": "PNG",
    "output_roughness_filename": "",
    "output_roughness_format": "PNG",
    "output_metallic_filename": "",
    "output_metallic_format": "PNG",
    "output_normal_filename": "",
    "output_normal_format": "PNG",
    "output_ao_filename": "",
    "output_ao_format": "PNG",
    "output_emission_filename": "",
    "output_emission_format": "PNG",
    "output_alpha_filename": "",
    "output_alpha_format": "PNG",
}

OBJECT_DEFAULTS = {
    "owner_type": "OBJECT",
    "enabled": False,
    "requested_resolution": 0,
    "allocation_mode": "AUTO",
    "locked": False,
    "assigned_x": -1,
    "assigned_y": -1,
    "assigned_width": 0,
    "assigned_height": 0,
    "assigned_region_id": "",
    "allocation_state": "UNALLOCATED",
    "allocation_message": "",
}


@dataclass(frozen=True, slots=True)
class AtlasObjectSnapshot:
    """Serializable object state addressed only by its persistent owner UUID."""

    owner_uuid: str
    values: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class AtlasSnapshot:
    """Primitive-only authoritative state; never retains Blender RNA."""

    project_values: tuple[object, ...]
    objects: tuple[AtlasObjectSnapshot, ...]


@dataclass(frozen=True, slots=True)
class AtlasHistoryEntry:
    label: str
    before: AtlasSnapshot
    after: AtlasSnapshot


class AtlasHistoryError(RuntimeError):
    pass


class AtlasHistory:
    """Bounded branch-aware transaction history for one runtime project."""

    def __init__(self, capacity: int = 100) -> None:
        self.capacity = max(1, int(capacity))
        self.undo_entries: list[AtlasHistoryEntry] = []
        self.redo_entries: list[AtlasHistoryEntry] = []

    @property
    def can_undo(self) -> bool:
        return bool(self.undo_entries)

    @property
    def can_redo(self) -> bool:
        return bool(self.redo_entries)

    def record(self, label: str, before: AtlasSnapshot, after: AtlasSnapshot) -> bool:
        if before == after:
            return False
        self.undo_entries.append(AtlasHistoryEntry(str(label), before, after))
        if len(self.undo_entries) > self.capacity:
            del self.undo_entries[0]
        self.redo_entries.clear()
        return True

    def clear(self) -> None:
        self.undo_entries.clear()
        self.redo_entries.clear()


_HISTORIES: dict[int, AtlasHistory] = {}


def _scene_key(scene) -> int:
    pointer = getattr(scene, "as_pointer", None)
    return int(pointer()) if callable(pointer) else id(scene)


def _mesh_objects(scene) -> tuple:
    return tuple(
        obj
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and getattr(obj, "adaptive_atlas", None) is not None
    )


def prepare_history_identities(scene) -> None:
    """Initialize persistent owner UUIDs before a transaction is captured."""
    used: set[str] = set()
    for obj in _mesh_objects(scene):
        data = obj.adaptive_atlas
        owner_uuid = str(getattr(data, "allocation_id", "") or "").strip()
        if not owner_uuid:
            owner_uuid = uuid.uuid4().hex
            data.allocation_id = owner_uuid
        elif owner_uuid in used:
            # Identity repair is prerequisite bookkeeping, not a user mutation.
            # A duplicate UUID cannot address two independent history records.
            owner_uuid = uuid.uuid4().hex
            data.allocation_id = owner_uuid
        used.add(owner_uuid)


def capture_atlas_snapshot(scene) -> AtlasSnapshot:
    project = scene.adaptive_atlas
    objects = []
    for obj in _mesh_objects(scene):
        data = obj.adaptive_atlas
        owner_uuid = str(data.allocation_id or "").strip()
        if not owner_uuid:
            raise AtlasHistoryError("Atlas history requires a stable owner UUID.")
        objects.append(
            AtlasObjectSnapshot(
                owner_uuid,
                tuple(
                    getattr(data, field, OBJECT_DEFAULTS[field])
                    for field in OBJECT_FIELDS
                ),
            )
        )
    objects.sort(key=lambda item: item.owner_uuid)
    return AtlasSnapshot(
        tuple(
            getattr(project, field, PROJECT_DEFAULTS[field])
            for field in PROJECT_FIELDS
        ),
        tuple(objects),
    )


def begin_atlas_transaction(scene) -> AtlasSnapshot | None:
    if getattr(scene, "adaptive_atlas", None) is None:
        return None
    prepare_history_identities(scene)
    return capture_atlas_snapshot(scene)


def get_atlas_history(scene) -> AtlasHistory:
    return _HISTORIES.setdefault(_scene_key(scene), AtlasHistory())


def commit_atlas_transaction(scene, label: str, before: AtlasSnapshot | None) -> bool:
    if before is None:
        return False
    return get_atlas_history(scene).record(label, before, capture_atlas_snapshot(scene))


def _restore_unchecked(scene, snapshot: AtlasSnapshot) -> None:
    project = scene.adaptive_atlas
    current = {
        str(obj.adaptive_atlas.allocation_id or "").strip(): obj
        for obj in _mesh_objects(scene)
    }
    missing = tuple(
        item.owner_uuid
        for item in snapshot.objects
        if item.owner_uuid not in current
    )
    if missing:
        raise AtlasHistoryError(
            "Atlas history owner is no longer available: " + ", ".join(missing)
        )
    for field, value in zip(PROJECT_FIELDS, snapshot.project_values):
        setattr(project, field, value)
    for item in snapshot.objects:
        data = current[item.owner_uuid].adaptive_atlas
        for field, value in zip(OBJECT_FIELDS, item.values):
            if field == "locked":
                set_locked_without_callback(data, value)
            else:
                setattr(data, field, value)


def restore_atlas_snapshot(scene, snapshot: AtlasSnapshot) -> None:
    rollback = capture_atlas_snapshot(scene)
    try:
        _restore_unchecked(scene, snapshot)
        report = validate_atlas_project(scene)
        if not report.valid:
            raise AtlasHistoryError(
                "Restored Atlas state failed validation: " + report.issues[0].message
            )
    except Exception:
        _restore_unchecked(scene, rollback)
        raise


def undo_atlas(scene) -> tuple[bool, str]:
    history = get_atlas_history(scene)
    if not history.undo_entries:
        return False, "Nothing to undo in Atlas history."
    entry = history.undo_entries[-1]
    try:
        restore_atlas_snapshot(scene, entry.before)
    except Exception as error:
        return False, f"Could not undo '{entry.label}' safely: {error}"
    history.undo_entries.pop()
    history.redo_entries.append(entry)
    return True, f"Undid: {entry.label}"


def redo_atlas(scene) -> tuple[bool, str]:
    history = get_atlas_history(scene)
    if not history.redo_entries:
        return False, "Nothing to redo in Atlas history."
    entry = history.redo_entries[-1]
    try:
        restore_atlas_snapshot(scene, entry.after)
    except Exception as error:
        return False, f"Could not redo '{entry.label}' safely: {error}"
    history.redo_entries.pop()
    history.undo_entries.append(entry)
    return True, f"Redid: {entry.label}"


def clear_atlas_history(scene) -> None:
    _HISTORIES.pop(_scene_key(scene), None)


def clear_all_atlas_histories(*_args) -> None:
    _HISTORIES.clear()
