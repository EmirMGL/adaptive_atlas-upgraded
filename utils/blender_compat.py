"""Small Blender-version compatibility helpers.

Blender 5.0 creates material node trees automatically and deprecated
``Material.use_nodes`` ahead of its removal in Blender 6.0.  Blender 4.2,
which remains the extension's minimum version, still needs the property when
enabling nodes on a material.
"""

from __future__ import annotations


def _blender_version() -> tuple[int, ...] | None:
    try:
        import bpy
    except ImportError:
        return None

    version = getattr(getattr(bpy, "app", None), "version", None)
    if version is None:
        return None
    try:
        return tuple(int(part) for part in version)
    except (TypeError, ValueError):
        return None


def ensure_material_node_tree(material):
    """Return a usable material node tree across Blender 4.2 through 6.x.

    On Blender 5 and newer the deprecated ``use_nodes`` property must not be
    touched: new materials already own a node tree.  Older Blender versions
    still require the setter.  The no-Blender fallback preserves duck-typed
    unit-test behavior.
    """
    version = _blender_version()
    if version is None or version < (5, 0, 0):
        if hasattr(material, "use_nodes"):
            material.use_nodes = True
    return getattr(material, "node_tree", None)


def material_has_node_tree(material) -> bool:
    """Report whether a material has an enabled, usable shader node tree."""
    tree = getattr(material, "node_tree", None)
    if tree is None:
        return False

    version = _blender_version()
    if version is not None and version >= (5, 0, 0):
        return True
    return bool(getattr(material, "use_nodes", True))
