"""Small, non-persistent invalidation registry for derived runtime caches.

Blender's dependency graph tells the extension which ID data-blocks changed.
Consumers can therefore cache expensive read-only analysis without adding any
project properties or treating cached results as authoritative state.
"""

from __future__ import annotations

try:
    from bpy.app.handlers import persistent as _persistent
except (ImportError, AttributeError):
    def _persistent(callback):
        return callback


_DATA_REVISIONS: dict[int, int] = {}
_CACHE_EPOCH = 0
_CACHE_TOKEN = 0
_HANDLERS_REGISTERED = False


def runtime_identity(value) -> int:
    """Return a stable live-session identity, or zero for non-Blender fakes."""
    pointer = getattr(value, "as_pointer", None)
    if not callable(pointer):
        return 0
    try:
        return int(pointer())
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        return 0


def runtime_revision(value) -> tuple[int, int, int]:
    """Return identity, cache epoch, and dependency-graph revision."""
    identity = runtime_identity(value)
    return identity, _CACHE_EPOCH, _DATA_REVISIONS.get(identity, 0)


def runtime_cache_epoch() -> int:
    """Return a conservative token for any live-session data invalidation."""
    return _CACHE_TOKEN


def mark_runtime_data_changed(value) -> None:
    """Invalidate cache entries depending on one Blender ID data-block."""
    global _CACHE_TOKEN
    identity = runtime_identity(value)
    if identity:
        _DATA_REVISIONS[identity] = _DATA_REVISIONS.get(identity, 0) + 1
        _CACHE_TOKEN += 1


@_persistent
def clear_runtime_caches(*_args) -> None:
    """Invalidate every derived cache without touching Blender project data."""
    global _CACHE_EPOCH, _CACHE_TOKEN
    _CACHE_EPOCH += 1
    _CACHE_TOKEN += 1
    _DATA_REVISIONS.clear()

    # Lazy imports avoid a dependency cycle during pure-Python test loading.
    try:
        from .materials import clear_material_analysis_cache

        clear_material_analysis_cache()
    except (ImportError, AttributeError):
        pass
    try:
        from .uv import clear_source_uv_analysis_cache

        clear_source_uv_analysis_cache()
    except (ImportError, AttributeError):
        pass


@_persistent
def _depsgraph_update_post(_scene, depsgraph) -> None:
    """Record Blender 5.2 dependency-graph ID updates; never mutate data."""
    try:
        updates = tuple(depsgraph.updates)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        clear_runtime_caches()
        return
    for update in updates:
        try:
            value = update.id
        except (AttributeError, ReferenceError, RuntimeError):
            continue
        if value is not None:
            mark_runtime_data_changed(value)


def register_runtime_cache_handlers() -> None:
    """Install read-only invalidation handlers when running inside Blender."""
    global _HANDLERS_REGISTERED
    if _HANDLERS_REGISTERED:
        return
    try:
        import bpy
    except ImportError:
        return
    app = getattr(bpy, "app", None)
    handlers = getattr(app, "handlers", None)
    if handlers is None:
        return
    for name, callback in (
        ("depsgraph_update_post", _depsgraph_update_post),
        ("load_post", clear_runtime_caches),
        ("undo_post", clear_runtime_caches),
        ("redo_post", clear_runtime_caches),
    ):
        collection = getattr(handlers, name, None)
        if collection is None:
            continue
        if callback not in collection:
            collection.append(callback)
    _HANDLERS_REGISTERED = True


def unregister_runtime_cache_handlers() -> None:
    """Remove handlers and release all cached analysis references."""
    global _HANDLERS_REGISTERED
    try:
        import bpy
    except ImportError:
        clear_runtime_caches()
        _HANDLERS_REGISTERED = False
        return
    app = getattr(bpy, "app", None)
    handlers = getattr(app, "handlers", None)
    if handlers is None:
        clear_runtime_caches()
        _HANDLERS_REGISTERED = False
        return
    for name, callback in (
        ("depsgraph_update_post", _depsgraph_update_post),
        ("load_post", clear_runtime_caches),
        ("undo_post", clear_runtime_caches),
        ("redo_post", clear_runtime_caches),
    ):
        collection = getattr(handlers, name, None)
        if collection is None:
            continue
        if callback in collection:
            collection.remove(callback)
    clear_runtime_caches()
    _HANDLERS_REGISTERED = False
