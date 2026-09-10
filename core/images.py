"""Destination-image planning and creation through Adaptive Atlas 0.7.2.

This module plans and creates channel-aware destination image data-blocks and
tracks whether a current-layout destination has completed pixel generation.
Texture transfer and saving live in the separate transfer module; final
material creation consumes this module's exact ownership/current-layout
metadata. ORM is planned as an independently selected packed destination.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
import re


MANAGED_IMAGE_KEY = "adaptive_atlas_managed"
PROJECT_IMAGE_KEY = "adaptive_atlas_project"
OUTPUT_IMAGE_KEY = "adaptive_atlas_output"
LAYOUT_IMAGE_KEY = "adaptive_atlas_layout"
STANDALONE_IMAGE_KEY = "adaptive_atlas_standalone"
PACKED_IMAGE_KEY = "adaptive_atlas_packed"
GENERATED_IMAGE_KEY = "adaptive_atlas_generated"
FILE_FORMAT_IMAGE_KEY = "adaptive_atlas_file_format"
SAVED_IMAGE_KEY = "adaptive_atlas_saved"
SAVED_PATH_IMAGE_KEY = "adaptive_atlas_saved_path"
SAVED_FORMAT_IMAGE_KEY = "adaptive_atlas_saved_format"

FILE_FORMAT_EXTENSIONS = {
    "PNG": ".png",
    "TIFF": ".tif",
}


@dataclass(frozen=True, slots=True)
class ChannelDefinition:
    channel: str
    label: str
    property_name: str
    suffix: str
    is_data: bool
    default_fill: tuple[float, float, float, float]

    @property
    def filename_property(self) -> str:
        return f"output_{self.channel.lower()}_filename"

    @property
    def file_format_property(self) -> str:
        return f"output_{self.channel.lower()}_format"


CHANNEL_DEFINITIONS = (
    ChannelDefinition(
        "BASE_COLOR", "Base Color", "output_base_color", "BaseColor", False,
        (0.0, 0.0, 0.0, 1.0),
    ),
    ChannelDefinition(
        "ROUGHNESS", "Roughness", "output_roughness", "Roughness", True,
        (1.0, 1.0, 1.0, 1.0),
    ),
    ChannelDefinition(
        "METALLIC", "Metallic", "output_metallic", "Metallic", True,
        (0.0, 0.0, 0.0, 1.0),
    ),
    ChannelDefinition(
        "NORMAL", "Normal", "output_normal", "Normal", True,
        (0.5, 0.5, 1.0, 1.0),
    ),
    ChannelDefinition(
        "AO", "Ambient Occlusion", "output_ao", "AO", True,
        (1.0, 1.0, 1.0, 1.0),
    ),
    ChannelDefinition(
        "EMISSION", "Emission", "output_emission", "Emission", False,
        (0.0, 0.0, 0.0, 1.0),
    ),
    ChannelDefinition(
        "ALPHA", "Alpha", "output_alpha", "Alpha", True,
        (1.0, 1.0, 1.0, 1.0),
    ),
)

CHANNEL_PROPERTY_BY_ID = {
    definition.channel: definition.property_name
    for definition in CHANNEL_DEFINITIONS
}
ORM_SOURCE_CHANNELS = ("AO", "ROUGHNESS", "METALLIC")
PACKED_MAP_PROPERTY_BY_ID = {"ORM": "packed_orm"}


@dataclass(frozen=True, slots=True)
class ChannelMetadata:
    """Resolved channel intent; internal dependency state stays out of the UI."""

    channel: str
    label: str
    enabled: bool
    generated: bool
    standalone_export: bool
    is_data: bool
    default_fill: tuple[float, float, float, float]
    file_format: str
    filename: str
    save_path: str
    packed_maps: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ImageDestination:
    """One required empty Blender image using the single project layout."""

    output_id: str
    image_name: str
    file_format: str
    filename: str
    save_path: str
    width: int
    height: int
    is_data: bool
    default_fill: tuple[float, float, float, float]
    standalone_export: bool
    packed: bool
    source_channels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AtlasImagePlan:
    atlas_name: str
    atlas_size: int
    layout_identity: str
    channels: tuple[ChannelMetadata, ...]
    destinations: tuple[ImageDestination, ...]


@dataclass(frozen=True, slots=True)
class ImageCreationResult:
    success: bool
    message: str
    plan: AtlasImagePlan
    created_names: tuple[str, ...] = ()
    reused_names: tuple[str, ...] = ()


def safe_atlas_name(value: object) -> str:
    """Return a predictable Blender/image filename stem without path syntax."""
    name = str(value or "").strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "AdaptiveAtlas"


_WINDOWS_RESERVED_FILENAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def _channel_file_format(project, definition: ChannelDefinition) -> str:
    file_format = str(
        getattr(project, definition.file_format_property, "PNG") or "PNG"
    ).upper()
    if file_format not in FILE_FORMAT_EXTENSIONS:
        raise ValueError(
            f"{definition.label} uses an unsupported output format: {file_format}"
        )
    return file_format


def _channel_filename(
    project,
    definition: ChannelDefinition,
    atlas_name: str,
    file_format: str,
) -> str:
    """Resolve one explicit filename without accepting path traversal."""
    filename = str(
        getattr(project, definition.filename_property, "") or ""
    ).strip()
    extension = FILE_FORMAT_EXTENSIONS[file_format]
    if not filename:
        return f"{atlas_name}_{definition.suffix}{extension}"
    if filename in {".", ".."} or os.path.basename(filename) != filename:
        raise ValueError(
            f"{definition.label} Filename must be a file name, not a path."
        )
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', filename) or filename.endswith((" ", ".")):
        raise ValueError(f"{definition.label} Filename contains invalid characters.")
    stem, supplied_extension = os.path.splitext(filename)
    if not stem:
        raise ValueError(f"{definition.label} Filename needs a name before its extension.")
    if stem.split(".", 1)[0].upper() in _WINDOWS_RESERVED_FILENAMES:
        raise ValueError(f"{definition.label} Filename is reserved by Windows.")
    if not supplied_extension:
        return f"{filename}{extension}"
    if supplied_extension.lower() != extension:
        raise ValueError(
            f"{definition.label} Filename must end in {extension} for {file_format}."
        )
    return filename


def scoped_atlas_resource_name(
    prefix: str,
    atlas_name: object,
    *,
    separator: str = "_",
    maximum_length: int = 63,
) -> str:
    """Return a deterministic Blender ID name visibly scoped to one Atlas.

    Blender ID names are bounded. Long Atlas names retain a readable prefix
    and receive a stable digest so truncation cannot silently merge resources.
    """
    clean_name = safe_atlas_name(atlas_name)
    candidate = f"{prefix}{separator}{clean_name}"
    if len(candidate) <= maximum_length:
        return candidate
    digest = hashlib.sha256(clean_name.encode("utf-8")).hexdigest()[:10]
    readable_length = maximum_length - len(prefix) - len(separator) - len(digest) - 1
    if readable_length < 1:
        raise ValueError("Generated Atlas resource prefix is too long.")
    return (
        f"{prefix}{separator}{clean_name[:readable_length]}_{digest}"
    )


def _output_path(directory: object, filename: str) -> str:
    directory = str(directory or "").strip()
    if directory.startswith("//"):
        relative = directory[2:].strip("/\\")
        return f"//{relative + '/' if relative else ''}{filename}"
    return os.path.join(directory, filename) if directory else filename


def _layout_identity(project) -> str:
    """Describe the one authoritative layout without creating another layout."""
    region_state = str(getattr(project, "region_state_json", "") or "")
    digest = hashlib.sha256(region_state.encode("utf-8")).hexdigest()
    return (
        f"region-v{int(getattr(project, 'region_state_version', 1))}:"
        f"sha256:{digest}"
    )


def build_atlas_image_plan(project) -> AtlasImagePlan:
    """Resolve user choices into standalone and packed destination metadata."""
    atlas_name = safe_atlas_name(getattr(project, "atlas_name", ""))
    atlas_size = int(getattr(project, "atlas_size", 0))
    if atlas_size <= 0:
        raise ValueError("Atlas Size must be greater than zero.")
    directory = getattr(project, "output_directory", "")
    orm_enabled = bool(getattr(project, "packed_orm", False))

    channels = []
    destinations = []
    for definition in CHANNEL_DEFINITIONS:
        standalone = bool(getattr(project, definition.property_name, False))
        packed_maps = (
            ("ORM",)
            if orm_enabled and definition.channel in ORM_SOURCE_CHANNELS
            else ()
        )
        if standalone:
            file_format = _channel_file_format(project, definition)
            filename = _channel_filename(
                project,
                definition,
                atlas_name,
                file_format,
            )
        else:
            # Disabled standalone settings are dormant and must not block
            # unrelated enabled outputs or packed-map dependencies.
            file_format = "PNG"
            filename = f"{atlas_name}_{definition.suffix}.png"
        channels.append(
            ChannelMetadata(
                channel=definition.channel,
                label=definition.label,
                enabled=standalone,
                generated=standalone or bool(packed_maps),
                standalone_export=standalone,
                is_data=definition.is_data,
                default_fill=definition.default_fill,
                file_format=file_format,
                filename=filename,
                save_path=_output_path(directory, filename),
                packed_maps=packed_maps,
            )
        )
        if standalone:
            destinations.append(
                ImageDestination(
                    output_id=definition.channel,
                    image_name=f"{atlas_name}_{definition.suffix}",
                    file_format=file_format,
                    filename=filename,
                    save_path=_output_path(directory, filename),
                    width=atlas_size,
                    height=atlas_size,
                    is_data=definition.is_data,
                    default_fill=definition.default_fill,
                    standalone_export=True,
                    packed=False,
                    source_channels=(definition.channel,),
                )
            )

    if orm_enabled:
        orm_filename = f"{atlas_name}_ORM.png"
        destinations.append(
            ImageDestination(
                output_id="ORM",
                image_name=f"{atlas_name}_ORM",
                file_format="PNG",
                filename=orm_filename,
                save_path=_output_path(directory, orm_filename),
                width=atlas_size,
                height=atlas_size,
                is_data=True,
                default_fill=(1.0, 1.0, 0.0, 1.0),
                standalone_export=False,
                packed=True,
                source_channels=ORM_SOURCE_CHANNELS,
            )
        )

    normalized_filenames = tuple(
        os.path.normcase(destination.filename) for destination in destinations
    )
    if len(set(normalized_filenames)) != len(normalized_filenames):
        raise ValueError("Enabled Atlas outputs must use unique filenames.")

    return AtlasImagePlan(
        atlas_name=atlas_name,
        atlas_size=atlas_size,
        layout_identity=_layout_identity(project),
        channels=tuple(channels),
        destinations=tuple(destinations),
    )


def _get_custom(image, key: str, default=None):
    getter = getattr(image, "get", None)
    if callable(getter):
        return getter(key, default)
    return getattr(image, key, default)


def _set_custom(image, key: str, value) -> None:
    try:
        image[key] = value
    except (TypeError, AttributeError):
        setattr(image, key, value)


def _is_managed_destination(image, plan: AtlasImagePlan, destination) -> bool:
    return bool(_get_custom(image, MANAGED_IMAGE_KEY, False)) and (
        _get_custom(image, PROJECT_IMAGE_KEY, "") == plan.atlas_name
        and _get_custom(image, OUTPUT_IMAGE_KEY, "") == destination.output_id
    )


def is_current_generated_destination(
    image,
    plan: AtlasImagePlan,
    destination: ImageDestination,
) -> bool:
    """Return whether *image* is the latest generated current-project output."""
    return current_generated_destination_issue(image, plan, destination) is None


def current_generated_destination_issue(
    image,
    plan: AtlasImagePlan,
    destination: ImageDestination,
) -> str | None:
    """Explain why an image is not a saveable current generated destination."""
    if image is None:
        return "is unavailable"
    if not _is_managed_destination(image, plan, destination):
        return "does not belong to the current Atlas/output set"
    if tuple(int(value) for value in getattr(image, "size", ())[:2]) != (
        destination.width,
        destination.height,
    ):
        return "has the wrong Atlas dimensions"
    if _get_custom(image, LAYOUT_IMAGE_KEY, "") != plan.layout_identity:
        return "is stale for the current Atlas layout"
    if not bool(_get_custom(image, GENERATED_IMAGE_KEY, False)):
        return "has not been generated for the current Atlas layout"
    return None


def mark_destination_generated(image, generated: bool = True) -> None:
    """Mark pixel transfer completion without changing persistent project data."""
    _set_custom(image, GENERATED_IMAGE_KEY, bool(generated))
    if generated:
        _set_custom(image, SAVED_IMAGE_KEY, False)
        _set_custom(image, SAVED_PATH_IMAGE_KEY, "")
        _set_custom(image, SAVED_FORMAT_IMAGE_KEY, "")


def mark_destination_saved(
    image,
    destination: ImageDestination,
    filepath: str,
) -> None:
    """Record the exact path/settings written for unsaved-output detection."""
    _set_custom(image, SAVED_IMAGE_KEY, True)
    _set_custom(image, SAVED_PATH_IMAGE_KEY, os.path.normcase(os.path.abspath(filepath)))
    _set_custom(image, SAVED_FORMAT_IMAGE_KEY, destination.file_format)


def current_destination_unsaved_issue(
    image,
    plan: AtlasImagePlan,
    destination: ImageDestination,
    *,
    filepath: str = "",
    path_exists=os.path.exists,
) -> str | None:
    """Return why current generated pixels are not saved at their planned path."""
    current_issue = current_generated_destination_issue(image, plan, destination)
    if current_issue is not None:
        return current_issue
    if not bool(_get_custom(image, SAVED_IMAGE_KEY, False)):
        return "has unsaved generated pixels"
    expected_path = os.path.normcase(os.path.abspath(filepath)) if filepath else ""
    saved_path = str(_get_custom(image, SAVED_PATH_IMAGE_KEY, "") or "")
    if expected_path and saved_path != expected_path:
        return "has not been saved to the current output path"
    if _get_custom(image, SAVED_FORMAT_IMAGE_KEY, "") != destination.file_format:
        return "has not been saved with the current channel format"
    if expected_path and not path_exists(expected_path):
        return "has no file at the current output path"
    if bool(getattr(image, "is_dirty", False)):
        return "contains unsaved image edits"
    return None


def _configure_image(image, plan: AtlasImagePlan, destination) -> None:
    remains_generated = bool(_get_custom(image, GENERATED_IMAGE_KEY, False)) and (
        _get_custom(image, LAYOUT_IMAGE_KEY, "") == plan.layout_identity
    )
    if hasattr(image, "use_fake_user"):
        image.use_fake_user = True
    image.generated_type = "BLANK"
    image.generated_color = destination.default_fill
    image.filepath_raw = destination.save_path
    if hasattr(image, "file_format"):
        image.file_format = destination.file_format
    settings = getattr(image, "colorspace_settings", None)
    if settings is not None:
        settings.is_data = destination.is_data
    _set_custom(image, MANAGED_IMAGE_KEY, True)
    _set_custom(image, PROJECT_IMAGE_KEY, plan.atlas_name)
    _set_custom(image, OUTPUT_IMAGE_KEY, destination.output_id)
    _set_custom(image, LAYOUT_IMAGE_KEY, plan.layout_identity)
    _set_custom(image, STANDALONE_IMAGE_KEY, destination.standalone_export)
    _set_custom(image, PACKED_IMAGE_KEY, destination.packed)
    _set_custom(image, FILE_FORMAT_IMAGE_KEY, destination.file_format)
    _set_custom(image, GENERATED_IMAGE_KEY, remains_generated)


_IMAGE_METADATA_KEYS = (
    MANAGED_IMAGE_KEY,
    PROJECT_IMAGE_KEY,
    OUTPUT_IMAGE_KEY,
    LAYOUT_IMAGE_KEY,
    STANDALONE_IMAGE_KEY,
    PACKED_IMAGE_KEY,
    GENERATED_IMAGE_KEY,
    FILE_FORMAT_IMAGE_KEY,
    SAVED_IMAGE_KEY,
    SAVED_PATH_IMAGE_KEY,
    SAVED_FORMAT_IMAGE_KEY,
)
_MISSING = object()


def _snapshot_image_configuration(image) -> tuple:
    settings = getattr(image, "colorspace_settings", None)
    return (
        getattr(image, "use_fake_user", None),
        image.generated_type,
        tuple(image.generated_color),
        image.filepath_raw,
        getattr(image, "file_format", None),
        None if settings is None else bool(settings.is_data),
        tuple(_get_custom(image, key, _MISSING) for key in _IMAGE_METADATA_KEYS),
    )


def _restore_image_configuration(image, snapshot: tuple) -> None:
    (
        use_fake_user,
        generated_type,
        generated_color,
        filepath_raw,
        file_format,
        is_data,
        metadata,
    ) = snapshot
    if use_fake_user is not None and hasattr(image, "use_fake_user"):
        image.use_fake_user = use_fake_user
    image.generated_type = generated_type
    image.generated_color = generated_color
    image.filepath_raw = filepath_raw
    if file_format is not None and hasattr(image, "file_format"):
        image.file_format = file_format
    settings = getattr(image, "colorspace_settings", None)
    if settings is not None and is_data is not None:
        settings.is_data = is_data
    for key, value in zip(_IMAGE_METADATA_KEYS, metadata):
        if value is _MISSING:
            try:
                del image[key]
            except (KeyError, TypeError, AttributeError):
                if hasattr(image, key):
                    delattr(image, key)
        else:
            _set_custom(image, key, value)


def create_destination_images(
    project,
    images,
    *,
    destination_ids: tuple[str, ...] | None = None,
) -> ImageCreationResult:
    """Create/reuse only selected empty destinations, with clean rollback.

    Existing images are reused only when they are Adaptive Atlas destinations
    for the same project/output and already match the master Atlas Size. A
    foreign same-name image is never overwritten or silently renamed.
    """
    plan = build_atlas_image_plan(project)
    destinations = plan.destinations
    if destination_ids is not None:
        selected = frozenset(destination_ids)
        destinations = tuple(
            destination
            for destination in destinations
            if destination.output_id in selected
        )
    if not destinations:
        return ImageCreationResult(
            False,
            "Select at least one Output Map or Packed Map first.",
            plan,
        )

    existing_by_name = {}
    for destination in destinations:
        existing = images.get(destination.image_name)
        if existing is None:
            continue
        if not _is_managed_destination(existing, plan, destination):
            return ImageCreationResult(
                False,
                f"Image name is already in use: {destination.image_name}",
                plan,
            )
        if tuple(int(value) for value in existing.size[:2]) != (
            destination.width,
            destination.height,
        ):
            return ImageCreationResult(
                False,
                f"Existing destination has the wrong size: {destination.image_name}",
                plan,
            )
        existing_by_name[destination.image_name] = existing

    created = []
    reused = []
    reused_snapshots = []
    try:
        for destination in destinations:
            image = existing_by_name.get(destination.image_name)
            if image is None:
                image = images.new(
                    destination.image_name,
                    width=destination.width,
                    height=destination.height,
                    alpha=True,
                    float_buffer=False,
                    is_data=destination.is_data,
                    tiled=False,
                )
                created.append(image)
            else:
                reused.append(image)
                reused_snapshots.append(
                    (image, _snapshot_image_configuration(image))
                )
            _configure_image(image, plan, destination)
    except Exception as error:
        for image, snapshot in reversed(reused_snapshots):
            try:
                _restore_image_configuration(image, snapshot)
            except Exception:
                pass
        for image in reversed(created):
            try:
                images.remove(image)
            except Exception:
                pass
        return ImageCreationResult(
            False,
            f"Could not create Atlas destination images safely: {error}",
            plan,
        )

    created_names = tuple(image.name for image in created)
    reused_names = tuple(image.name for image in reused)
    return ImageCreationResult(
        True,
        (
            f"Atlas destinations ready: {len(destinations)} "
            f"({len(created_names)} created, {len(reused_names)} reused)."
        ),
        plan,
        created_names,
        reused_names,
    )
