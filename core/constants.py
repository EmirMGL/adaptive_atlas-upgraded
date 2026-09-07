"""Shared project and allocation values expressed in pixel dimensions."""

ATLAS_SIZE_OPTIONS = (512, 1024, 2048, 4096, 8192)
MINIMUM_REGION_SIZE_OPTIONS = (16, 32, 64, 128)
REQUESTED_RESOLUTION_OPTIONS = (32, 64, 128, 256, 512, 1024, 2048, 4096, 8192)
CELL_SIZE_OPTIONS = (16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192)

DEFAULT_ATLAS_SIZE = 2048
DEFAULT_CELL_SIZE = 256
DEFAULT_MINIMUM_REGION_SIZE = 32
DEFAULT_PADDING_PIXELS = 4
# Schema 1/2 compatibility sentinel only. Resolution AUTO is not a production
# option from project-data schema 3 onward.
LEGACY_AUTO_RESOLUTION = 0
MAX_DEFAULT_FRONTIER_AXIS = 16


def minimum_default_cell_size(atlas_size: int) -> int:
    """Return the floor that caps the default frontier at 16 cells per axis."""
    return max(1, atlas_size // MAX_DEFAULT_FRONTIER_AXIS)


def available_requested_resolutions(
    atlas_size: int,
    minimum_region_size: int,
) -> tuple[int, ...]:
    """Return supported manual resolutions valid for the current project."""
    return tuple(
        size
        for size in REQUESTED_RESOLUTION_OPTIONS
        if minimum_region_size <= size <= atlas_size
    )


def available_default_cell_sizes(
    atlas_size: int,
    minimum_cell_size: int,
) -> tuple[int, ...]:
    default_floor = minimum_default_cell_size(atlas_size)
    return tuple(
        size
        for size in CELL_SIZE_OPTIONS
        if max(minimum_cell_size, default_floor) <= size <= atlas_size
        and atlas_size % size == 0
    )


def available_minimum_cell_sizes(default_cell_size: int) -> tuple[int, ...]:
    return tuple(
        size
        for size in CELL_SIZE_OPTIONS
        if size <= default_cell_size and default_cell_size % size == 0
    )
