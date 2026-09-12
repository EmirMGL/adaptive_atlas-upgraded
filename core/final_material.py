"""Create the shared Adaptive Atlas Principled material through 0.7.2.

The material consumes only current generated core-PBR destinations from the
existing image system.  It never searches by a partial name and never falls
back to another channel, so disabled, missing, foreign, or stale images simply
leave the corresponding Principled input at its defined default.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

from .images import (
    CHANNEL_DEFINITIONS,
    build_atlas_image_plan,
    current_generated_destination_issue,
    scoped_atlas_resource_name,
)
from .uv_generation import ADAPTIVE_ATLAS_UV_NAME
from ..utils.blender_compat import ensure_material_node_tree


FINAL_MATERIAL_NAME = "MAT_AdaptiveAtlas"
MANAGED_MATERIAL_KEY = "adaptive_atlas_managed"
PROJECT_MATERIAL_KEY = "adaptive_atlas_project"
LAYOUT_MATERIAL_KEY = "adaptive_atlas_layout"
CHANNELS_MATERIAL_KEY = "adaptive_atlas_channels"
UV_MATERIAL_KEY = "adaptive_atlas_uv"

CORE_MATERIAL_CHANNELS = (
    "BASE_COLOR",
    "ROUGHNESS",
    "METALLIC",
    "NORMAL",
    "AO",
    "EMISSION",
    "ALPHA",
)

_TEXTURE_NODE_NAMES = {
    "BASE_COLOR": "Adaptive Atlas Base Color",
    "ROUGHNESS": "Adaptive Atlas Roughness",
    "METALLIC": "Adaptive Atlas Metallic",
    "NORMAL": "Atlas Normal Image",
    "AO": "Atlas AO Image",
    "EMISSION": "Adaptive Atlas Emission",
    "ALPHA": "Adaptive Atlas Alpha",
}


class FinalMaterialError(RuntimeError):
    """A clean failure while planning or building the final Atlas material."""


@dataclass(frozen=True, slots=True)
class MaterialChannelBinding:
    channel: str
    label: str
    image: object
    image_name: str
    is_data: bool


@dataclass(frozen=True, slots=True)
class UnavailableMaterialChannel:
    channel: str
    label: str
    reason: str


@dataclass(frozen=True, slots=True)
class FinalMaterialPlan:
    atlas_name: str
    material_name: str
    layout_identity: str
    uv_map_name: str
    bindings: tuple[MaterialChannelBinding, ...]
    unavailable: tuple[UnavailableMaterialChannel, ...]

    @property
    def connected_channels(self) -> tuple[str, ...]:
        return tuple(binding.channel for binding in self.bindings)


@dataclass(frozen=True, slots=True)
class FinalMaterialResult:
    success: bool
    message: str
    material: object | None = None
    created: bool = False
    reused: bool = False
    connected_channels: tuple[str, ...] = ()
    unavailable_channels: tuple[str, ...] = ()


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


def final_material_name(atlas_name: object) -> str:
    """Return the deterministic generated-material name for one Atlas."""
    return scoped_atlas_resource_name(FINAL_MATERIAL_NAME, atlas_name)


def _socket(sockets, name: str):
    getter = getattr(sockets, "get", None)
    socket = getter(name) if callable(getter) else None
    if socket is None:
        socket = next(
            (item for item in sockets if getattr(item, "name", "") == name),
            None,
        )
    if socket is None:
        raise FinalMaterialError(f"Required shader socket is unavailable: {name}")
    return socket


def _socket_any(sockets, *names: str):
    for name in names:
        try:
            return _socket(sockets, name)
        except FinalMaterialError:
            pass
    raise FinalMaterialError(
        f"Required shader socket is unavailable: {' / '.join(names)}"
    )


def build_final_material_plan(project, images) -> FinalMaterialPlan:
    """Resolve exact current generated images for the supported core channels."""
    image_plan = build_atlas_image_plan(project)
    definitions = {item.channel: item for item in CHANNEL_DEFINITIONS}
    destinations = {item.output_id: item for item in image_plan.destinations}
    bindings = []
    unavailable = []

    for channel in CORE_MATERIAL_CHANNELS:
        destination = destinations.get(channel)
        if destination is None:
            continue
        definition = definitions[channel]
        image = images.get(destination.image_name)
        issue = current_generated_destination_issue(
            image,
            image_plan,
            destination,
        )
        if issue is not None:
            unavailable.append(
                UnavailableMaterialChannel(channel, definition.label, issue)
            )
            continue
        settings = getattr(image, "colorspace_settings", None)
        actual_is_data = bool(getattr(settings, "is_data", False))
        if actual_is_data != bool(definition.is_data):
            expected = "Non-Color data" if definition.is_data else "color data"
            raise FinalMaterialError(
                f"The generated {definition.label} Atlas image is not configured "
                f"as {expected}."
            )
        bindings.append(
            MaterialChannelBinding(
                channel,
                definition.label,
                image,
                str(getattr(image, "name", destination.image_name)),
                bool(definition.is_data),
            )
        )

    return FinalMaterialPlan(
        atlas_name=image_plan.atlas_name,
        material_name=final_material_name(image_plan.atlas_name),
        layout_identity=image_plan.layout_identity,
        uv_map_name=ADAPTIVE_ATLAS_UV_NAME,
        bindings=tuple(bindings),
        unavailable=tuple(unavailable),
    )


def _set_principled_defaults(principled) -> None:
    _socket(principled.inputs, "Base Color").default_value = (0.8, 0.8, 0.8, 1.0)
    _socket(principled.inputs, "Roughness").default_value = 0.5
    _socket(principled.inputs, "Metallic").default_value = 0.0


def _configure_material(material, plan: FinalMaterialPlan) -> None:
    tree = ensure_material_node_tree(material)
    if hasattr(material, "use_fake_user"):
        material.use_fake_user = True
    if any(binding.channel == "ALPHA" for binding in plan.bindings) and hasattr(
        material, "surface_render_method"
    ):
        material.surface_render_method = "DITHERED"
    if tree is None:
        raise FinalMaterialError("Blender did not create a shader node tree.")
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    uv_node = nodes.new("ShaderNodeUVMap")
    uv_node.name = ADAPTIVE_ATLAS_UV_NAME
    uv_node.label = ADAPTIVE_ATLAS_UV_NAME
    uv_node.uv_map = ADAPTIVE_ATLAS_UV_NAME
    uv_node.location = (-900.0, 100.0)

    principled = nodes.new("ShaderNodeBsdfPrincipled")
    principled.name = "Principled BSDF"
    principled.location = (300.0, 80.0)
    _set_principled_defaults(principled)

    output = nodes.new("ShaderNodeOutputMaterial")
    output.name = "Material Output"
    output.location = (620.0, 80.0)
    links.new(
        _socket(principled.outputs, "BSDF"),
        _socket(output.inputs, "Surface"),
    )

    y_positions = {
        "AO": 780.0,
        "BASE_COLOR": 520.0,
        "METALLIC": 260.0,
        "ROUGHNESS": 0.0,
        "ALPHA": -260.0,
        "NORMAL": -520.0,
        "EMISSION": -780.0,
    }
    for binding in plan.bindings:
        texture = nodes.new("ShaderNodeTexImage")
        texture.name = _TEXTURE_NODE_NAMES[binding.channel]
        texture.label = binding.label
        texture.image = binding.image
        texture.projection = "FLAT"
        texture.extension = "CLIP"
        texture.interpolation = "Linear"
        texture.location = (-570.0, y_positions[binding.channel])
        links.new(
            _socket(uv_node.outputs, "UV"),
            _socket(texture.inputs, "Vector"),
        )

        if binding.channel == "NORMAL":
            normal_map = nodes.new("ShaderNodeNormalMap")
            normal_map.name = "Normal Map"
            normal_map.label = "Normal Map"
            normal_map.space = "TANGENT"
            normal_map.uv_map = ADAPTIVE_ATLAS_UV_NAME
            if hasattr(normal_map, "convention"):
                normal_map.convention = "OPENGL"
            _socket(normal_map.inputs, "Strength").default_value = 1.0
            normal_map.location = (-110.0, y_positions[binding.channel])
            links.new(
                _socket(texture.outputs, "Color"),
                _socket(normal_map.inputs, "Color"),
            )
            links.new(
                _socket(normal_map.outputs, "Normal"),
                _socket(principled.inputs, "Normal"),
            )
            continue

        if binding.channel == "AO":
            ao_node = nodes.new("ShaderNodeAmbientOcclusion")
            ao_node.name = "Ambient Occlusion"
            ao_node.label = "Ambient Occlusion"
            ao_node.location = (-110.0, y_positions[binding.channel])
            links.new(
                _socket(texture.outputs, "Color"),
                _socket(ao_node.inputs, "Color"),
            )
            continue

        if binding.channel == "EMISSION":
            target_socket = _socket_any(
                principled.inputs, "Emission Color", "Emission"
            )
        else:
            target_socket = _socket(principled.inputs, {
                "BASE_COLOR": "Base Color",
                "ROUGHNESS": "Roughness",
                "METALLIC": "Metallic",
                "ALPHA": "Alpha",
            }[binding.channel])
        links.new(
            _socket(texture.outputs, "Color"),
            target_socket,
        )

    _set_custom(material, MANAGED_MATERIAL_KEY, True)
    _set_custom(material, PROJECT_MATERIAL_KEY, plan.atlas_name)
    _set_custom(material, LAYOUT_MATERIAL_KEY, plan.layout_identity)
    _set_custom(material, CHANNELS_MATERIAL_KEY, json.dumps(plan.connected_channels))
    _set_custom(material, UV_MATERIAL_KEY, plan.uv_map_name)


def _remove_material(materials, material) -> None:
    try:
        materials.remove(material, do_unlink=True)
    except TypeError:
        materials.remove(material)


def _commit_replacement(materials, existing, staged, material_name: str) -> None:
    """Atomically make a built staging material the named managed material."""
    original_name = str(existing.name)
    staged_name = str(staged.name)
    remapped = False
    try:
        existing.name = f"{material_name}__Previous"
        staged.name = material_name
        remap = getattr(existing, "user_remap", None)
        if not callable(remap):
            raise FinalMaterialError("Blender material user remapping is unavailable.")
        remap(staged)
        remapped = True
        _remove_material(materials, existing)
    except Exception:
        if remapped:
            reverse_remap = getattr(staged, "user_remap", None)
            if callable(reverse_remap):
                try:
                    reverse_remap(existing)
                except Exception:
                    pass
        try:
            staged.name = staged_name
            existing.name = original_name
        except Exception:
            pass
        raise


def create_final_atlas_material(project, images, materials) -> FinalMaterialResult:
    """Create or safely replace this Atlas's scoped generated material."""
    try:
        plan = build_final_material_plan(project, images)
    except Exception as error:
        return FinalMaterialResult(False, f"Could not plan the final Atlas material: {error}")

    existing = materials.get(plan.material_name)
    if existing is None:
        legacy = materials.get(FINAL_MATERIAL_NAME)
        if (
            legacy is not None
            and bool(_get_custom(legacy, MANAGED_MATERIAL_KEY, False))
            and _get_custom(legacy, PROJECT_MATERIAL_KEY, "") == plan.atlas_name
        ):
            existing = legacy
    if existing is not None:
        if not bool(_get_custom(existing, MANAGED_MATERIAL_KEY, False)):
            return FinalMaterialResult(
                False,
                f"Material name is already in use: {plan.material_name}",
            )
        if _get_custom(existing, PROJECT_MATERIAL_KEY, "") != plan.atlas_name:
            return FinalMaterialResult(
                False,
                f"{plan.material_name} belongs to another Adaptive Atlas project.",
            )

    material = None
    try:
        build_name = (
            plan.material_name
            if existing is None
            else f"{plan.material_name}__Building"
        )
        material = materials.new(build_name)
        _configure_material(material, plan)
        if existing is not None:
            _commit_replacement(materials, existing, material, plan.material_name)
    except Exception as error:
        if material is not None and material is not existing:
            try:
                if materials.get(getattr(material, "name", "")) is material:
                    _remove_material(materials, material)
            except Exception:
                pass
        return FinalMaterialResult(
            False,
            f"Could not create the final Atlas material safely: {error}",
        )

    unavailable_channels = tuple(item.channel for item in plan.unavailable)
    channel_text = (
        ", ".join(binding.label for binding in plan.bindings)
        if plan.bindings
        else "Principled defaults only"
    )
    unavailable_text = ""
    if plan.unavailable:
        unavailable_text = " Unavailable enabled maps left at defaults: " + ", ".join(
            item.label for item in plan.unavailable
        ) + "."
    return FinalMaterialResult(
        True,
        f"{plan.material_name} ready ({channel_text}).{unavailable_text}",
        material,
        created=existing is None,
        reused=existing is not None,
        connected_channels=plan.connected_channels,
        unavailable_channels=unavailable_channels,
    )
