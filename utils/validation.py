"""Pure-Python validation helpers used by the project shell."""

from ..core.constants import ATLAS_SIZE_OPTIONS, minimum_default_cell_size


def is_power_of_two(value: int) -> bool:
    """Return whether *value* is a positive power of two."""
    return value > 0 and (value & (value - 1)) == 0


def validate_project_settings(
    atlas_size: int,
    default_cell_size: int,
    minimum_cell_size: int | None = None,
) -> list[str]:
    """Return project-grid errors without silently correcting any setting.

    The two-argument form is retained for the 0.2.0 API and treats the atlas
    root as the default cell size.
    """
    if minimum_cell_size is None:
        minimum_cell_size = default_cell_size
        default_cell_size = atlas_size

    errors: list[str] = []

    if atlas_size not in ATLAS_SIZE_OPTIONS:
        errors.append(f"Unsupported atlas size: {atlas_size}")
    elif not is_power_of_two(atlas_size):
        errors.append("Atlas size must be a power of two")

    if not is_power_of_two(default_cell_size):
        errors.append("Default cell size must be a power of two")
    if not is_power_of_two(minimum_cell_size):
        errors.append("Minimum cell size must be a power of two")

    default_floor = minimum_default_cell_size(atlas_size)
    if default_cell_size < default_floor:
        errors.append(
            f"Default cell size must be at least {default_floor} "
            f"for a {atlas_size}px atlas"
        )

    if default_cell_size > atlas_size:
        errors.append("Default cell size cannot exceed the atlas size")
    elif default_cell_size > 0 and atlas_size % default_cell_size != 0:
        errors.append("Atlas size must be evenly divisible by default cell size")

    if minimum_cell_size > default_cell_size:
        errors.append("Minimum cell size cannot exceed default cell size")
    elif minimum_cell_size > 0 and default_cell_size % minimum_cell_size != 0:
        errors.append(
            "Default cell size must be recursively divisible to minimum cell size"
        )
    elif minimum_cell_size > 0:
        ratio = default_cell_size // minimum_cell_size
        if not is_power_of_two(ratio):
            errors.append(
                "Default cell size must reach minimum cell size by recursive halving"
            )

    return errors
