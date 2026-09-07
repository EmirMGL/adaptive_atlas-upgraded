"""Adaptive Texture Atlas Blender Extension.

Feature modules register their own classes and data. Imports stay lazy so the
pure allocator package and its tests can run in ordinary Python without BPY.
"""


def _registration_modules():
    from . import operators, preferences, properties, ui

    return (preferences, properties, operators, ui)


def register() -> None:
    """Register extension modules in dependency order."""
    for module in _registration_modules():
        module.register()


def unregister() -> None:
    """Unregister extension modules in reverse dependency order."""
    for module in reversed(_registration_modules()):
        module.unregister()
