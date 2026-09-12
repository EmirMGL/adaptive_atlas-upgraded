"""Transient Blender state preservation for production operations.

Adaptive Atlas backends own rollback for the data they intentionally create or
replace (UV coordinates, generated pixels, materials, and output objects).
This module owns the surrounding artist context that those transactions must
not disturb: selection, active object/material, render engine, active UV roles,
and shader-editor node selection.

The implementation is deliberately duck-typed so its recovery rules can be
tested outside Blender without importing :mod:`bpy`.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator


class BlenderStateRecoveryError(RuntimeError):
    """Raised when an operation completed but artist context could not restore."""


def _safe_tuple(value) -> tuple:
    try:
        return tuple(value)
    except (ReferenceError, RuntimeError, TypeError):
        return ()


def _layer_name(layer) -> str:
    try:
        return str(getattr(layer, "name", "") or "")
    except (ReferenceError, RuntimeError, TypeError):
        return ""


def _find_named(values, name: str):
    if not name:
        return None
    index = _named_index(values, name)
    if index is not None:
        try:
            return values[index]
        except (IndexError, ReferenceError, RuntimeError, TypeError):
            pass
    getter = getattr(values, "get", None)
    if callable(getter):
        try:
            found = getter(name)
            if found is not None:
                return found
        except (ReferenceError, RuntimeError, TypeError):
            pass
    return next((value for value in _safe_tuple(values) if _layer_name(value) == name), None)


def _identity(value) -> int:
    pointer = getattr(value, "as_pointer", None)
    if callable(pointer):
        try:
            return int(pointer())
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    return id(value)


def _same_identity(first, second) -> bool:
    if first is None or second is None:
        return first is second
    return _identity(first) == _identity(second)


@dataclass(frozen=True, slots=True)
class _SelectionState:
    obj: object
    selected: bool


@dataclass(frozen=True, slots=True)
class _ObjectUIState:
    obj: object
    active_material_index: int | None


@dataclass(frozen=True, slots=True)
class _UVRoleState:
    mesh: object
    active_name: str
    active_index: int | None
    render_name: str
    render_index: int | None
    selection: tuple[tuple[str, tuple[tuple[tuple[str, bool], ...], ...]], ...]


@dataclass(frozen=True, slots=True)
class _NodeUIState:
    nodes: object
    active_node: object | None
    selected: tuple[tuple[object, bool], ...]


@dataclass(frozen=True, slots=True)
class _OwningContextState:
    window: object | None
    window_scene: object | None
    window_view_layer: object | None
    area: object | None
    region: object | None
    area_type: str | None
    area_ui_type: str | None


@dataclass(frozen=True, slots=True)
class BlenderStateSnapshot:
    """Artist-context state captured before one production operation."""

    context: object
    scene: object | None
    view_layer: object | None
    render_engine: str | None
    active_object: object | None
    object_mode: str | None
    selection: tuple[_SelectionState, ...]
    object_ui: tuple[_ObjectUIState, ...]
    uv_roles: tuple[_UVRoleState, ...]
    node_ui: tuple[_NodeUIState, ...]
    owning_context: _OwningContextState


def _selected(obj, view_layer) -> bool:
    getter = getattr(obj, "select_get", None)
    if not callable(getter):
        return bool(getattr(obj, "select", False))
    try:
        return bool(getter(view_layer=view_layer))
    except TypeError:
        return bool(getter())


def _set_selected(obj, selected: bool, view_layer) -> None:
    setter = getattr(obj, "select_set", None)
    if callable(setter):
        try:
            setter(bool(selected), view_layer=view_layer)
        except TypeError:
            setter(bool(selected))
        return
    if hasattr(obj, "select"):
        obj.select = bool(selected)


def _active_render_name(layers) -> str:
    direct = _layer_name(getattr(layers, "active_render", None))
    if direct:
        return direct
    return next(
        (
            _layer_name(layer)
            for layer in _safe_tuple(layers)
            if bool(getattr(layer, "active_render", False))
        ),
        "",
    )


def _named_index(values, name: str) -> int | None:
    if not name:
        return None
    finder = getattr(values, "find", None)
    if callable(finder):
        try:
            index = int(finder(name))
            if index >= 0:
                return index
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    return next(
        (
            index
            for index, value in enumerate(_safe_tuple(values))
            if _layer_name(value) == name
        ),
        None,
    )


def _capture_uv_role(mesh) -> _UVRoleState | None:
    layers = getattr(mesh, "uv_layers", None)
    if layers is None:
        return None
    active_index = getattr(layers, "active_index", None)
    render_index = getattr(layers, "active_render_index", None)
    selection = []
    for layer in _safe_tuple(layers):
        items = getattr(layer, "uv", None)
        if items is None:
            items = getattr(layer, "data", ())
        selection.append((
            _layer_name(layer),
            tuple(
                tuple(
                    (attribute, bool(getattr(item, attribute)))
                    for attribute in ("select", "select_edge", "select_vert", "pin_uv")
                    if hasattr(item, attribute)
                )
                for item in _safe_tuple(items)
            ),
        ))
    return _UVRoleState(
        mesh=mesh,
        active_name=_layer_name(getattr(layers, "active", None)),
        active_index=None if active_index is None else int(active_index),
        render_name=_active_render_name(layers),
        render_index=None if render_index is None else int(render_index),
        selection=tuple(selection),
    )


def capture_blender_state(context) -> BlenderStateSnapshot:
    """Capture transient state before a state-changing production action."""
    scene = getattr(context, "scene", None)
    view_layer = getattr(context, "view_layer", None)
    view_objects = _safe_tuple(getattr(view_layer, "objects", ()))
    scene_objects = _safe_tuple(getattr(scene, "objects", ()))
    objects = scene_objects or view_objects

    render = getattr(scene, "render", None)
    render_engine = getattr(render, "engine", None)
    active_object = getattr(getattr(view_layer, "objects", None), "active", None)
    object_mode = getattr(active_object, "mode", None)
    selection = tuple(
        _SelectionState(obj, _selected(obj, view_layer)) for obj in view_objects
    )
    object_ui = tuple(
        _ObjectUIState(
            obj,
            (
                int(getattr(obj, "active_material_index"))
                if hasattr(obj, "active_material_index")
                else None
            ),
        )
        for obj in objects
    )

    meshes = {}
    materials = {}
    for obj in objects:
        mesh = getattr(obj, "data", None)
        if mesh is not None and getattr(mesh, "uv_layers", None) is not None:
            meshes.setdefault(_identity(mesh), mesh)
        for slot in _safe_tuple(getattr(obj, "material_slots", ())):
            material = getattr(slot, "material", None)
            if material is not None:
                materials.setdefault(_identity(material), material)

    uv_roles = tuple(
        state for state in (_capture_uv_role(mesh) for mesh in meshes.values())
        if state is not None
    )
    node_ui = []
    node_collections = set()
    for material in materials.values():
        tree = getattr(material, "node_tree", None)
        nodes = getattr(tree, "nodes", None)
        if nodes is None:
            continue
        node_collections.add(_identity(nodes))
        node_ui.append(_NodeUIState(
            nodes=nodes,
            active_node=getattr(nodes, "active", None),
            selected=tuple(
                (node, bool(getattr(node, "select", False)))
                for node in _safe_tuple(nodes)
            ),
        ))

    # A pinned Shader Editor can own a node tree that is not assigned to any
    # object in the scene. Preserve it independently without duplicating a
    # material collection already captured above.
    space_data = getattr(context, "space_data", None)
    edit_tree = getattr(space_data, "edit_tree", None)
    editor_nodes = getattr(edit_tree, "nodes", None)
    if editor_nodes is not None and _identity(editor_nodes) not in node_collections:
        node_ui.append(_NodeUIState(
            nodes=editor_nodes,
            active_node=getattr(editor_nodes, "active", None),
            selected=tuple(
                (node, bool(getattr(node, "select", False)))
                for node in _safe_tuple(editor_nodes)
            ),
        ))

    window = getattr(context, "window", None)
    area = getattr(context, "area", None)
    owning_context = _OwningContextState(
        window=window,
        window_scene=getattr(window, "scene", None),
        window_view_layer=getattr(window, "view_layer", None),
        area=area,
        region=getattr(context, "region", None),
        area_type=(
            None if area is None else str(getattr(area, "type", "") or "")
        ),
        area_ui_type=(
            None if area is None or not hasattr(area, "ui_type")
            else str(getattr(area, "ui_type", "") or "")
        ),
    )

    return BlenderStateSnapshot(
        context=context,
        scene=scene,
        view_layer=view_layer,
        render_engine=None if render_engine is None else str(render_engine),
        active_object=active_object,
        object_mode=None if object_mode is None else str(object_mode),
        selection=selection,
        object_ui=object_ui,
        uv_roles=uv_roles,
        node_ui=tuple(node_ui),
        owning_context=owning_context,
    )


def _restore_uv_role(state: _UVRoleState) -> None:
    layers = getattr(state.mesh, "uv_layers", None)
    if layers is None or not len(layers):
        return
    active = _find_named(layers, state.active_name)
    if active is not None:
        index = _named_index(layers, state.active_name)
        if index is not None and hasattr(layers, "active_index"):
            layers.active_index = index
    elif state.active_index is not None and hasattr(layers, "active_index"):
        layers.active_index = min(state.active_index, len(layers) - 1)

    render = _find_named(layers, state.render_name)
    if render is not None:
        index = _named_index(layers, state.render_name)
        if index is not None and hasattr(layers, "active_render_index"):
            layers.active_render_index = index
        elif hasattr(render, "active_render"):
            render.active_render = True
    elif state.render_index is not None and hasattr(layers, "active_render_index"):
        layers.active_render_index = min(state.render_index, len(layers) - 1)

    for layer_name, item_states in state.selection:
        layer = _find_named(layers, layer_name)
        if layer is None:
            continue
        items = getattr(layer, "uv", None)
        if items is None:
            items = getattr(layer, "data", ())
        items = _safe_tuple(items)
        for item, attributes in zip(items, item_states):
            for attribute, value in attributes:
                if hasattr(item, attribute):
                    setattr(item, attribute, value)


def _set_object_mode(
    snapshot: BlenderStateSnapshot,
    mode: str,
    *,
    active_object=None,
) -> None:
    active = active_object
    if active is None:
        active = getattr(
            getattr(snapshot.view_layer, "objects", None), "active", None
        )
    if active is None or str(getattr(active, "mode", "")) == mode:
        return
    test_setter = getattr(active, "mode_set", None)
    if callable(test_setter):
        test_setter(mode)
        return

    # Blender exposes Object.mode as read-only. Import lazily so this module and
    # its recovery logic remain unit-testable without BPY.
    import bpy

    context = snapshot.context
    owning = snapshot.owning_context
    override = {}
    for name, value in (
        ("window", owning.window),
        ("area", owning.area),
        ("region", owning.region),
        ("scene", snapshot.scene),
        ("view_layer", snapshot.view_layer),
        ("active_object", active),
        ("object", active),
    ):
        if value is not None:
            override[name] = value
    selected = tuple(
        obj
        for obj in _safe_tuple(getattr(snapshot.view_layer, "objects", ()))
        if _selected(obj, snapshot.view_layer)
    )
    override["selected_objects"] = selected
    override["selected_editable_objects"] = selected
    temp_override = getattr(context, "temp_override", None)
    if callable(temp_override) and override:
        with temp_override(**override):
            result = bpy.ops.object.mode_set(mode=mode)
    else:
        result = bpy.ops.object.mode_set(mode=mode)
    if "FINISHED" not in result:
        raise BlenderStateRecoveryError(f"Blender rejected mode restoration to {mode}.")


def _restore_owning_context(state: _OwningContextState) -> None:
    window = state.window
    if window is not None:
        if state.window_scene is not None and not _same_identity(
            getattr(window, "scene", None), state.window_scene
        ):
            window.scene = state.window_scene
        if (
            state.window_view_layer is not None
            and not _same_identity(
                getattr(window, "view_layer", None), state.window_view_layer
            )
        ):
            window.view_layer = state.window_view_layer

    area = state.area
    if area is not None and state.area_type is not None:
        if str(getattr(area, "type", "") or "") != state.area_type:
            area.type = state.area_type
        if (
            state.area_ui_type is not None
            and hasattr(area, "ui_type")
            and str(getattr(area, "ui_type", "") or "") != state.area_ui_type
        ):
            area.ui_type = state.area_ui_type

def restore_blender_state(snapshot: BlenderStateSnapshot) -> None:
    """Restore a snapshot and report every cleanup problem together."""
    errors = []

    try:
        _restore_owning_context(snapshot.owning_context)
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError) as error:
        errors.append(f"owning editor/context: {error}")

    render = getattr(snapshot.scene, "render", None)
    if render is not None and snapshot.render_engine is not None:
        try:
            render.engine = snapshot.render_engine
        except (AttributeError, ReferenceError, RuntimeError, TypeError) as error:
            errors.append(f"render engine: {error}")

    # Selection must be repaired in Object mode. Restore the saved active
    # object before its material/UV UI roles, then return to the saved mode only
    # after all object-data restoration is complete.
    current = _safe_tuple(getattr(snapshot.view_layer, "objects", ()))
    try:
        current_active = getattr(
            getattr(snapshot.view_layer, "objects", None), "active", None
        )
        if str(getattr(current_active, "mode", "OBJECT")) != "OBJECT":
            _set_object_mode(
                snapshot,
                "OBJECT",
                active_object=current_active,
            )
        for obj in current:
            _set_selected(obj, False, snapshot.view_layer)
        current_ids = {_identity(obj) for obj in current}
        for state in snapshot.selection:
            if _identity(state.obj) in current_ids:
                _set_selected(state.obj, state.selected, snapshot.view_layer)
        active = snapshot.active_object
        if active is not None and _identity(active) not in current_ids:
            active = None
        view_objects = getattr(snapshot.view_layer, "objects", None)
        if view_objects is not None and hasattr(view_objects, "active"):
            view_objects.active = active
    except (AttributeError, ImportError, ReferenceError, RuntimeError, TypeError, ValueError) as error:
        errors.append(f"object selection/active object: {error}")

    for state in snapshot.object_ui:
        if state.active_material_index is None:
            continue
        try:
            state.obj.active_material_index = state.active_material_index
        except ReferenceError:
            pass
        except (AttributeError, RuntimeError, TypeError, ValueError) as error:
            errors.append(f"active material: {error}")

    for state in snapshot.uv_roles:
        try:
            _restore_uv_role(state)
        except ReferenceError:
            pass
        except (AttributeError, RuntimeError, TypeError, ValueError) as error:
            errors.append(f"active UV: {error}")

    for state in snapshot.node_ui:
        try:
            current_nodes = _safe_tuple(state.nodes)
            current_by_id = {
                _identity(node): node for node in current_nodes
            }
            active = (
                None
                if state.active_node is None
                else current_by_id.get(_identity(state.active_node))
            )
            if (state.active_node is None or active is not None) and hasattr(
                state.nodes, "active"
            ):
                state.nodes.active = active
            for node, selected in state.selected:
                current_node = current_by_id.get(_identity(node))
                if current_node is not None and hasattr(current_node, "select"):
                    current_node.select = selected
        except ReferenceError:
            pass
        except (AttributeError, RuntimeError, TypeError, ValueError) as error:
            errors.append(f"active image/node state: {error}")

    if snapshot.object_mode is not None:
        try:
            _set_object_mode(snapshot, snapshot.object_mode)
        except (AttributeError, ImportError, ReferenceError, RuntimeError, TypeError, ValueError) as error:
            errors.append(f"object mode: {error}")

    if errors:
        raise BlenderStateRecoveryError(
            "Adaptive Atlas could not fully restore Blender state: " + "; ".join(errors)
        )


@contextmanager
def preserve_blender_state(context) -> Iterator[BlenderStateSnapshot]:
    """Always restore transient artist context, on success or failure."""
    snapshot = capture_blender_state(context)
    operation_error = None
    try:
        yield snapshot
    except BaseException as error:
        operation_error = error
        raise
    finally:
        try:
            restore_blender_state(snapshot)
        except BlenderStateRecoveryError as cleanup_error:
            if operation_error is None:
                raise
            raise BlenderStateRecoveryError(
                f"The operation failed and Blender state recovery also failed: "
                f"{cleanup_error}"
            ) from operation_error
