"""Transactional non-destructive Atlas output copies for milestone 0.6.2.

The source objects are only read.  A complete hidden collection is staged
before it is linked into the scene or an existing managed output set is
replaced.
"""

from __future__ import annotations

from dataclasses import dataclass

from .final_material import (
    LAYOUT_MATERIAL_KEY,
    MANAGED_MATERIAL_KEY,
    PROJECT_MATERIAL_KEY,
    UV_MATERIAL_KEY,
    final_material_name,
)
from .images import build_atlas_image_plan, scoped_atlas_resource_name
from .uv_generation import ADAPTIVE_ATLAS_UV_NAME
from ..utils.blender_compat import material_has_node_tree


OUTPUT_COLLECTION_NAME = "Adaptive Atlas Output"
MANAGED_OUTPUT_KEY = "adaptive_atlas_output_managed"
PROJECT_OUTPUT_KEY = "adaptive_atlas_output_project"
LAYOUT_OUTPUT_KEY = "adaptive_atlas_output_layout"
SOURCE_OWNER_OUTPUT_KEY = "adaptive_atlas_source_owner"
SOURCE_OBJECT_OUTPUT_KEY = "adaptive_atlas_source_object"


class OutputObjectError(RuntimeError):
    """A clean failure while validating or creating output objects."""


@dataclass(frozen=True, slots=True)
class OutputObjectPlan:
    atlas_name: str
    collection_name: str
    material_name: str
    layout_identity: str
    material: object
    source_objects: tuple[object, ...]
    existing_collection: object | None
    existing_objects: tuple[object, ...]

    @property
    def has_existing_output(self) -> bool:
        return self.existing_collection is not None or bool(self.existing_objects)


@dataclass(frozen=True, slots=True)
class OutputObjectResult:
    success: bool
    message: str
    collection: object | None = None
    created_names: tuple[str, ...] = ()
    replaced: bool = False


def _get_custom(data, key: str, default=None):
    getter = getattr(data, "get", None)
    if callable(getter):
        return getter(key, default)
    return getattr(data, key, default)


def _set_custom(data, key: str, value) -> None:
    try:
        data[key] = value
    except (TypeError, AttributeError):
        setattr(data, key, value)


def _has_uv_layer(mesh, name: str) -> bool:
    layers = getattr(mesh, "uv_layers", ())
    getter = getattr(layers, "get", None)
    if callable(getter):
        try:
            return getter(name) is not None
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            return False
    return any(str(getattr(layer, "name", "")) == name for layer in layers)


def output_collection_name(atlas_name: object) -> str:
    """Return the deterministic generated-output collection for one Atlas."""
    return scoped_atlas_resource_name(
        OUTPUT_COLLECTION_NAME,
        atlas_name,
        separator=" - ",
    )


def _material_issue(
    material,
    material_name: str,
    atlas_name: str,
    layout_identity: str,
) -> str | None:
    if material is None:
        return f"Create {material_name} before creating output objects."
    if not bool(_get_custom(material, MANAGED_MATERIAL_KEY, False)):
        return f"{material_name} is not an Adaptive Atlas material."
    if _get_custom(material, PROJECT_MATERIAL_KEY, "") != atlas_name:
        return f"{material_name} belongs to another Adaptive Atlas project."
    if _get_custom(material, LAYOUT_MATERIAL_KEY, "") != layout_identity:
        return f"{material_name} is stale for the current Atlas layout."
    if _get_custom(material, UV_MATERIAL_KEY, "") != ADAPTIVE_ATLAS_UV_NAME:
        return f"{material_name} does not use {ADAPTIVE_ATLAS_UV_NAME}."
    if not material_has_node_tree(material):
        return f"{material_name} has no usable node graph."
    tree = getattr(material, "node_tree", None)
    if tree is None:
        return f"{material_name} has no usable node graph."
    nodes = tuple(getattr(tree, "nodes", ()))
    has_uv = any(
        getattr(node, "bl_idname", "") == "ShaderNodeUVMap"
        and getattr(node, "uv_map", "") == ADAPTIVE_ATLAS_UV_NAME
        for node in nodes
    )
    if not has_uv:
        return f"{material_name} has no valid {ADAPTIVE_ATLAS_UV_NAME} node."
    if not any(
        getattr(node, "bl_idname", "") == "ShaderNodeBsdfPrincipled"
        for node in nodes
    ):
        return f"{material_name} has no Principled BSDF node."
    if not any(
        getattr(node, "bl_idname", "") == "ShaderNodeOutputMaterial"
        for node in nodes
    ):
        return f"{material_name} has no Material Output node."
    return None


def _is_current_output(data, atlas_name: str) -> bool:
    return bool(_get_custom(data, MANAGED_OUTPUT_KEY, False)) and (
        _get_custom(data, PROJECT_OUTPUT_KEY, "") == atlas_name
    )


def _collection_direct_objects(collection) -> tuple:
    try:
        return tuple(collection.objects)
    except (AttributeError, ReferenceError, RuntimeError, TypeError):
        return ()


def build_output_object_plan(scene, materials, collections, objects) -> OutputObjectPlan:
    """Preflight current layout, final material, source meshes, and old outputs."""
    project = scene.adaptive_atlas
    if not bool(getattr(project, "initialized", False)) or not str(
        getattr(project, "region_state_json", "") or ""
    ):
        raise OutputObjectError("Initialize the Atlas layout first.")

    image_plan = build_atlas_image_plan(project)
    atlas_name = image_plan.atlas_name
    collection_name = output_collection_name(atlas_name)
    material_name = final_material_name(atlas_name)
    layout_identity = image_plan.layout_identity
    material = materials.get(material_name)
    issue = _material_issue(
        material,
        material_name,
        atlas_name,
        layout_identity,
    )
    if issue is not None:
        raise OutputObjectError(issue)

    sources = tuple(
        obj
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
        and str(getattr(obj.adaptive_atlas, "allocation_state", "")) == "ALLOCATED"
    )
    if not sources:
        raise OutputObjectError("No allocated participating mesh objects are available.")

    for obj in sources:
        name = str(getattr(obj, "name", "<unnamed>"))
        mesh = getattr(obj, "data", None)
        if mesh is None or not callable(getattr(obj, "copy", None)) or not callable(
            getattr(mesh, "copy", None)
        ):
            raise OutputObjectError(f"Object '{name}' cannot be copied safely.")
        if not _has_uv_layer(mesh, ADAPTIVE_ATLAS_UV_NAME):
            raise OutputObjectError(
                f"Object '{name}' is missing {ADAPTIVE_ATLAS_UV_NAME}."
            )

    current_collections = tuple(
        collection
        for collection in collections
        if _is_current_output(collection, atlas_name)
    )
    if len(current_collections) > 1:
        raise OutputObjectError(
            "Multiple managed output collections exist for the current Atlas."
        )
    existing_collection = current_collections[0] if current_collections else None
    named_collection = collections.get(collection_name)
    if named_collection is not None and named_collection is not existing_collection:
        raise OutputObjectError(
            f"Collection name is already in use: {collection_name}"
        )

    existing_objects = tuple(
        obj for obj in objects if _is_current_output(obj, atlas_name)
    )
    if existing_collection is not None:
        unrelated = tuple(
            obj
            for obj in _collection_direct_objects(existing_collection)
            if obj not in existing_objects
        )
        children = tuple(getattr(existing_collection, "children", ()))
        if unrelated or children:
            raise OutputObjectError(
                f"{existing_collection.name} contains unrelated data; move it "
                "out before replacing the output set."
            )

    return OutputObjectPlan(
        atlas_name,
        collection_name,
        material_name,
        layout_identity,
        material,
        sources,
        existing_collection,
        existing_objects,
    )


def _configure_output_allocation(output, source) -> None:
    allocation = getattr(output, "adaptive_atlas", None)
    if allocation is None:
        return
    source_allocation = getattr(source, "adaptive_atlas", None)
    source_owner = str(getattr(source_allocation, "allocation_id", "") or "")
    allocation.enabled = False
    allocation.allocation_id = ""
    allocation.locked = False
    allocation.assigned_x = -1
    allocation.assigned_y = -1
    allocation.assigned_width = 0
    allocation.assigned_height = 0
    allocation.assigned_region_id = ""
    allocation.allocation_state = "UNALLOCATED"
    allocation.allocation_message = "Derived Adaptive Atlas output copy"
    _set_custom(output, SOURCE_OWNER_OUTPUT_KEY, source_owner)


def _configure_output_copy(output, source, mesh, material, plan: OutputObjectPlan) -> None:
    world = getattr(source, "matrix_world", None)
    world_copy = world.copy() if callable(getattr(world, "copy", None)) else world
    output.data = mesh
    output.name = f"{source.name}_AtlasOutput"
    mesh.name = f"{source.data.name}_AtlasOutput"
    output.parent = None
    if world_copy is not None:
        output.matrix_world = world_copy
    clear_animation = getattr(output, "animation_data_clear", None)
    if callable(clear_animation):
        clear_animation()
    clear_mesh_animation = getattr(mesh, "animation_data_clear", None)
    if callable(clear_mesh_animation):
        clear_mesh_animation()

    mesh.materials.clear()
    mesh.materials.append(material)
    material_slots = tuple(getattr(output, "material_slots", ()))
    if len(material_slots) != 1:
        raise OutputObjectError(
            f"Object '{source.name}' did not create one Atlas material slot."
        )
    material_slots[0].link = "DATA"
    material_slots[0].material = material
    if not _same_data(material_slots[0].material, material):
        raise OutputObjectError(
            f"Object '{source.name}' did not accept {plan.material_name}."
        )
    for polygon in getattr(mesh, "polygons", ()):
        polygon.material_index = 0
    validate_indices = getattr(mesh, "validate_material_indices", None)
    if callable(validate_indices):
        validate_indices()

    _configure_output_allocation(output, source)
    _set_custom(output, MANAGED_OUTPUT_KEY, True)
    _set_custom(output, PROJECT_OUTPUT_KEY, plan.atlas_name)
    _set_custom(output, LAYOUT_OUTPUT_KEY, plan.layout_identity)
    _set_custom(output, SOURCE_OBJECT_OUTPUT_KEY, str(source.name))


def _validate_output_material(output, material, material_name: str) -> None:
    mesh_materials = tuple(getattr(getattr(output, "data", None), "materials", ()))
    material_slots = tuple(getattr(output, "material_slots", ()))
    valid = (
        len(mesh_materials) == 1
        and _same_data(mesh_materials[0], material)
        and len(material_slots) == 1
        and str(getattr(material_slots[0], "link", "")) == "DATA"
        and _same_data(getattr(material_slots[0], "material", None), material)
    )
    if not valid:
        raise OutputObjectError(
            f"Output object '{getattr(output, 'name', '<unnamed>')}' does not use "
            f"the current {material_name}."
        )


def _remove_object(objects, meshes, obj) -> None:
    mesh = getattr(obj, "data", None)
    try:
        objects.remove(obj, do_unlink=True)
    except TypeError:
        objects.remove(obj)
    if mesh is not None and int(getattr(mesh, "users", 0)) == 0:
        try:
            meshes.remove(mesh)
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass


def _remove_collection(collections, collection) -> None:
    try:
        collections.remove(collection, do_unlink=True)
    except TypeError:
        collections.remove(collection)


def _cleanup_staging(
    collections, objects, meshes, collection, created_objects, created_meshes
) -> None:
    for output in reversed(created_objects):
        try:
            _remove_object(objects, meshes, output)
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    for mesh in reversed(created_meshes):
        try:
            if int(getattr(mesh, "users", 0)) != 0:
                continue
            meshes.remove(mesh)
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    if collection is not None:
        try:
            _remove_collection(collections, collection)
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass


def _same_data(left, right) -> bool:
    if left is None or right is None:
        return left is right
    left_pointer = getattr(left, "as_pointer", None)
    right_pointer = getattr(right, "as_pointer", None)
    if callable(left_pointer) and callable(right_pointer):
        try:
            return int(left_pointer()) == int(right_pointer())
        except (ReferenceError, RuntimeError, TypeError, ValueError):
            pass
    try:
        return bool(left == right)
    except Exception:
        return False


def _find_layer_collection(layer_collection, collection):
    if _same_data(getattr(layer_collection, "collection", None), collection):
        return layer_collection
    for child in getattr(layer_collection, "children", ()):
        found = _find_layer_collection(child, collection)
        if found is not None:
            return found
    return None


def _hide_collection_with_outliner_eye(scene, collection) -> None:
    """Hide with per-view-layer eye state, never global disable/exclusion."""
    view_layers = tuple(getattr(scene, "view_layers", ()))
    if not view_layers:
        raise OutputObjectError("The scene has no view layer for output visibility.")
    matched = 0
    for view_layer in view_layers:
        root = getattr(view_layer, "layer_collection", None)
        layer_collection = (
            _find_layer_collection(root, collection) if root is not None else None
        )
        if layer_collection is None:
            raise OutputObjectError(
                "The output collection could not be resolved in every scene view layer."
            )
        layer_collection.exclude = False
        layer_collection.hide_viewport = True
        matched += 1
    if matched != len(view_layers):
        raise OutputObjectError("Could not initialize output visibility safely.")


def create_output_objects(
    scene,
    materials,
    collections,
    objects,
    meshes,
    *,
    replace_existing: bool = False,
) -> OutputObjectResult:
    """Create a complete independent output set, replacing only managed peers."""
    try:
        plan = build_output_object_plan(scene, materials, collections, objects)
    except Exception as error:
        return OutputObjectResult(False, f"Could not plan Atlas output objects: {error}")

    if plan.has_existing_output and not replace_existing:
        return OutputObjectResult(
            False,
            "Output objects already exist for the current Atlas; confirm replacement first.",
        )

    staging = None
    created = []
    created_meshes = []
    existing_original_name = (
        str(plan.existing_collection.name)
        if plan.existing_collection is not None
        else ""
    )
    try:
        staging = collections.new(f"{plan.collection_name}__Building")
        staging.hide_viewport = False
        staging.hide_render = True
        _set_custom(staging, MANAGED_OUTPUT_KEY, True)
        _set_custom(staging, PROJECT_OUTPUT_KEY, plan.atlas_name)
        _set_custom(staging, LAYOUT_OUTPUT_KEY, plan.layout_identity)

        for source in plan.source_objects:
            output = source.copy()
            created.append(output)
            mesh = source.data.copy()
            created_meshes.append(mesh)
            if output is source or mesh is source.data:
                raise OutputObjectError(
                    f"Object '{source.name}' did not produce an independent copy."
                )
            _configure_output_copy(output, source, mesh, plan.material, plan)
            staging.objects.link(output)

        for output in created:
            _validate_output_material(output, plan.material, plan.material_name)

        if plan.existing_collection is not None:
            plan.existing_collection.name = f"{plan.collection_name}__Previous"
        staging.name = plan.collection_name
        scene.collection.children.link(staging)
        _hide_collection_with_outliner_eye(scene, staging)
    except Exception as error:
        _cleanup_staging(
            collections, objects, meshes, staging, created, created_meshes
        )
        if plan.existing_collection is not None:
            try:
                plan.existing_collection.name = existing_original_name
            except (AttributeError, ReferenceError, RuntimeError, TypeError):
                pass
        return OutputObjectResult(
            False,
            f"Could not create Atlas output objects safely: {error}",
        )

    cleanup_errors = []
    for old in reversed(plan.existing_objects):
        try:
            _remove_object(objects, meshes, old)
        except Exception as error:
            cleanup_errors.append(str(error))
    if plan.existing_collection is not None:
        try:
            _remove_collection(collections, plan.existing_collection)
        except Exception as error:
            cleanup_errors.append(str(error))
    if cleanup_errors:
        return OutputObjectResult(
            True,
            f"Created {len(created)} output objects, but old output cleanup reported: "
            + "; ".join(cleanup_errors),
            staging,
            tuple(str(item.name) for item in created),
            replaced=plan.has_existing_output,
        )

    action = "Replaced" if plan.has_existing_output else "Created"
    return OutputObjectResult(
        True,
        f"{action} {len(created)} non-destructive Atlas output objects in {plan.collection_name}.",
        staging,
        tuple(str(item.name) for item in created),
        replaced=plan.has_existing_output,
    )
