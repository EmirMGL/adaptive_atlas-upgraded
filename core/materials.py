"""Read-only Principled material analysis.

The analyzer discovers only deterministic Image Texture paths that the V1
transfer pipeline can consume later. It never creates nodes or images and it
does not evaluate procedural, constant-only, vertex-color, or arbitrary shader
graphs. Tangent Normal discovery additionally recognizes four explicit
image-backed paths, while rejecting Bump Height processing
that direct image transfer cannot reproduce. The implementation is duck typed
so graph decisions can be tested in ordinary Python as well as exercised
against Blender data-blocks.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from math import isfinite
from typing import Iterable

from .runtime_cache import runtime_identity, runtime_revision


_MATERIAL_ANALYSIS_CACHE_LIMIT = 256
_MATERIAL_ANALYSIS_CACHE = OrderedDict()

from ..utils.blender_compat import material_has_node_tree

from .uv import (
    active_uv_layer_name,
    available_uv_layer_names,
    render_uv_layer_name,
)


MATERIAL_CHANNELS = (
    "BASE_COLOR",
    "ROUGHNESS",
    "METALLIC",
    "NORMAL",
    "AO",
    "EMISSION",
    "ALPHA",
)

NORMAL_SOURCE_PRIORITY = (
    "NORMAL_MAP",
    "DIRECT_IMAGE",
    "DIRECT_IMAGE_VIA_BUMP",
    "NORMAL_MAP_VIA_BUMP",
)

CHANNEL_LABELS = {
    "BASE_COLOR": "Base Color",
    "ROUGHNESS": "Roughness",
    "METALLIC": "Metallic",
    "NORMAL": "Normal",
    "AO": "Ambient Occlusion",
    "EMISSION": "Emission",
    "ALPHA": "Alpha",
}

_CHANNEL_SOCKET_NAMES = {
    "BASE_COLOR": ("Base Color",),
    "ROUGHNESS": ("Roughness",),
    "METALLIC": ("Metallic",),
    "NORMAL": ("Normal",),
    # Blender 4.2+ uses Emission Color. The fallback keeps older compatible
    # saved node trees inspectable without guessing by socket index.
    "EMISSION": ("Emission Color", "Emission"),
    "ALPHA": ("Alpha",),
}

_DATA_INTERPRETATION = {
    "BASE_COLOR": "COLOR",
    "ROUGHNESS": "SCALAR_DATA",
    "METALLIC": "SCALAR_DATA",
    "NORMAL": "TANGENT_NORMAL_DATA",
    "AO": "SCALAR_DATA",
    "EMISSION": "COLOR",
    "ALPHA": "ALPHA_DATA",
}


@dataclass(frozen=True, slots=True)
class MaterialAnalysisIssue:
    severity: str
    code: str
    message: str
    object_name: str
    material_name: str | None
    channel: str | None


@dataclass(frozen=True, slots=True)
class MaterialChannelAnalysis:
    """One material-slot/channel diagnostic record."""

    object_name: str
    material_slot: int
    material_name: str | None
    channel: str
    supported: bool
    status: str
    image: object | None
    image_name: str | None
    image_source: str | None
    image_filepath: str | None
    image_size: tuple[int, int] | None
    source_uv_layer: str | None
    uv_source: str | None
    color_space: str | None
    is_data: bool | None
    data_interpretation: str
    source_output: str | None
    connection_path: tuple[str, ...]
    normal_space: str | None
    normal_convention: str | None
    normal_path: str | None
    constant_value: float | None
    value_inverted: bool
    issues: tuple[MaterialAnalysisIssue, ...]

    @property
    def channel_label(self) -> str:
        return CHANNEL_LABELS[self.channel]


@dataclass(frozen=True, slots=True)
class ObjectMaterialAnalysis:
    object_name: str
    material_names: tuple[str, ...]
    channels: tuple[MaterialChannelAnalysis, ...]
    issues: tuple[MaterialAnalysisIssue, ...]

    @property
    def supported_channels(self) -> tuple[str, ...]:
        return tuple(
            channel
            for channel in MATERIAL_CHANNELS
            if any(
                record.channel == channel and record.supported
                for record in self.channels
            )
        )

    def records_for_channel(self, channel: str) -> tuple[MaterialChannelAnalysis, ...]:
        return tuple(record for record in self.channels if record.channel == channel)


def _node_type(node) -> str:
    value = str(getattr(node, "type", ""))
    if value:
        return value
    return {
        "ShaderNodeOutputMaterial": "OUTPUT_MATERIAL",
        "ShaderNodeBsdfPrincipled": "BSDF_PRINCIPLED",
        "ShaderNodeTexImage": "TEX_IMAGE",
        "ShaderNodeUVMap": "UVMAP",
        "ShaderNodeTexCoord": "TEX_COORD",
        "ShaderNodeNormalMap": "NORMAL_MAP",
        "ShaderNodeBump": "BUMP",
        "ShaderNodeAmbientOcclusion": "AMBIENT_OCCLUSION",
        "ShaderNodeBsdfTransparent": "BSDF_TRANSPARENT",
        "ShaderNodeMixShader": "MIX_SHADER",
    }.get(str(getattr(node, "bl_idname", "")), "")


def _node_name(node) -> str:
    return str(getattr(node, "name", "")).strip() or _node_type(node) or "Node"


def _socket_name(socket) -> str:
    return str(getattr(socket, "name", "")).strip()


def _find_socket(sockets: Iterable, names: tuple[str, ...]):
    getter = getattr(sockets, "get", None)
    if callable(getter):
        for name in names:
            socket = getter(name)
            if socket is not None:
                return socket
    expected = {name.casefold() for name in names}
    return next(
        (socket for socket in sockets or () if _socket_name(socket).casefold() in expected),
        None,
    )


def _active_links(socket) -> tuple:
    if socket is None:
        return ()
    return tuple(
        link
        for link in getattr(socket, "links", ())
        if bool(getattr(link, "is_valid", True))
        and not bool(getattr(link, "is_muted", False))
    )


def _issue(
    *,
    severity: str,
    code: str,
    message: str,
    object_name: str,
    material_name: str | None,
    channel: str | None,
) -> MaterialAnalysisIssue:
    return MaterialAnalysisIssue(
        severity, code, message, object_name, material_name, channel
    )


def _base_record(
    *,
    object_name: str,
    material_slot: int,
    material_name: str | None,
    channel: str,
    issues: tuple[MaterialAnalysisIssue, ...],
    connection_path: tuple[str, ...] = (),
    constant_value: float | None = None,
) -> MaterialChannelAnalysis:
    return MaterialChannelAnalysis(
        object_name=object_name,
        material_slot=material_slot,
        material_name=material_name,
        channel=channel,
        supported=False,
        status=issues[0].code if issues else "UNSUPPORTED",
        image=None,
        image_name=None,
        image_source=None,
        image_filepath=None,
        image_size=None,
        source_uv_layer=None,
        uv_source=None,
        color_space=None,
        is_data=None,
        data_interpretation=_DATA_INTERPRETATION[channel],
        source_output=None,
        connection_path=connection_path,
        normal_space=None,
        normal_convention=None,
        normal_path=None,
        constant_value=constant_value,
        value_inverted=False,
        issues=issues,
    )


def _safe_scalar_default(socket) -> float | None:
    """Return a finite normalized scalar socket default, when representable."""
    try:
        value = float(getattr(socket, "default_value"))
    except (AttributeError, TypeError, ValueError):
        return None
    return value if isfinite(value) and 0.0 <= value <= 1.0 else None


def _default_uv_layer(obj) -> str | None:
    mesh = getattr(obj, "data", None)
    return (
        render_uv_layer_name(mesh)
        or active_uv_layer_name(mesh)
        or next(iter(available_uv_layer_names(mesh)), None)
    )


def _resolve_image_uv(obj, image_node):
    """Resolve only direct object UV routes supported by V1 transfer."""
    object_name = str(getattr(obj, "name", "<unnamed>"))
    vector = _find_socket(getattr(image_node, "inputs", ()), ("Vector",))
    links = _active_links(vector)
    image_name = _node_name(image_node)
    if not links:
        return _default_uv_layer(obj), "ACTIVE_RENDER_UV", None, (
            f"Active Render UV -> {image_name}.Vector",
        )
    if len(links) != 1:
        return None, None, _issue(
            severity="ERROR",
            code="AMBIGUOUS_UV_PATH",
            message="Image Texture Vector has multiple active links.",
            object_name=object_name,
            material_name=None,
            channel=None,
        ), ()

    link = links[0]
    source_node = getattr(link, "from_node", None)
    source_socket = getattr(link, "from_socket", None)
    source_type = _node_type(source_node)
    output_name = _socket_name(source_socket)
    source_name = _node_name(source_node)
    if source_type == "UVMAP" and output_name == "UV":
        if bool(getattr(source_node, "from_instancer", False)):
            return None, None, _issue(
                severity="ERROR",
                code="INSTANCER_UV_UNSUPPORTED",
                message="UV coordinates sourced from an instancer are unsupported.",
                object_name=object_name,
                material_name=None,
                channel=None,
            ), ()
        uv_layer = str(getattr(source_node, "uv_map", "")).strip() or _default_uv_layer(obj)
        return uv_layer, "UV_MAP_NODE", None, (
            f"{source_name}.UV -> {image_name}.Vector",
        )
    if source_type == "TEX_COORD" and output_name == "UV":
        if bool(getattr(source_node, "from_instancer", False)):
            return None, None, _issue(
                severity="ERROR",
                code="INSTANCER_UV_UNSUPPORTED",
                message="Texture Coordinate UV from an instancer is unsupported.",
                object_name=object_name,
                material_name=None,
                channel=None,
            ), ()
        return _default_uv_layer(obj), "TEXTURE_COORDINATE_UV", None, (
            f"{source_name}.UV -> {image_name}.Vector",
        )
    return None, None, _issue(
        severity="ERROR",
        code="UNSUPPORTED_UV_PATH",
        message=(
            "Image Texture must use an unlinked Vector, a direct UV Map node, "
            "or the Texture Coordinate UV output."
        ),
        object_name=object_name,
        material_name=None,
        channel=None,
    ), ()


def _image_details(image):
    if image is None:
        return None, None, None, None, None, None
    name = str(getattr(image, "name", "")).strip() or None
    source = str(getattr(image, "source", "")).strip() or None
    filepath = str(getattr(image, "filepath", "")).strip() or None
    raw_size = tuple(getattr(image, "size", ()))
    size = (
        (int(raw_size[0]), int(raw_size[1]))
        if len(raw_size) >= 2
        else None
    )
    settings = getattr(image, "colorspace_settings", None)
    color_space = str(getattr(settings, "name", "")).strip() or None
    is_data = None if settings is None else bool(getattr(settings, "is_data", False))
    return name, source, filepath, size, color_space, is_data


def _analyze_image_source(
    obj,
    *,
    material_slot: int,
    material_name: str,
    channel: str,
    image_node,
    source_socket,
    connection_path: tuple[str, ...],
    normal_node=None,
    normal_path: str | None = None,
    value_inverted: bool = False,
) -> MaterialChannelAnalysis:
    object_name = str(getattr(obj, "name", "<unnamed>"))
    issues: list[MaterialAnalysisIssue] = []

    image = getattr(image_node, "image", None)
    (
        image_name,
        image_source,
        image_filepath,
        image_size,
        color_space,
        is_data,
    ) = _image_details(image)
    source_output = _socket_name(source_socket) or None
    if image is None:
        issues.append(_issue(
            severity="ERROR",
            code="MISSING_IMAGE",
            message="Image Texture has no source image.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))
    elif image_size is None or image_size[0] <= 0 or image_size[1] <= 0:
        issues.append(_issue(
            severity="ERROR",
            code="EMPTY_IMAGE",
            message=f"Source image '{image_name or '<unnamed>'}' has no readable dimensions.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))

    if bool(getattr(image_node, "mute", False)):
        issues.append(_issue(
            severity="ERROR",
            code="MUTED_IMAGE_NODE",
            message="Muted Image Texture nodes are unsupported.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))
    if str(getattr(image_node, "projection", "FLAT")) != "FLAT":
        issues.append(_issue(
            severity="ERROR",
            code="NON_FLAT_PROJECTION",
            message="Image Texture projection must be Flat for source UV transfer.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))

    uv_layer, uv_source, uv_issue, uv_path = _resolve_image_uv(obj, image_node)
    if uv_issue is not None:
        issues.append(MaterialAnalysisIssue(
            uv_issue.severity,
            uv_issue.code,
            uv_issue.message,
            object_name,
            material_name,
            channel,
        ))
    available_layers = available_uv_layer_names(getattr(obj, "data", None))
    if uv_issue is None and (uv_layer is None or uv_layer not in available_layers):
        issues.append(_issue(
            severity="ERROR",
            code="UV_LAYER_MISSING",
            message="The Image Texture source UV layer cannot be resolved on this mesh.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))

    allocation = getattr(obj, "adaptive_atlas", None)
    designated_source = str(getattr(allocation, "source_uv_layer", "")).strip() or None
    if designated_source is None:
        issues.append(_issue(
            severity="ERROR",
            code="SOURCE_UV_NOT_DESIGNATED",
            message="Choose an explicit Adaptive Atlas Source UV layer.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))
    elif uv_layer is not None and uv_layer != designated_source:
        issues.append(_issue(
            severity="ERROR",
            code="SOURCE_UV_MISMATCH",
            message=(
                f"Image Texture uses UV layer '{uv_layer}', but Adaptive Atlas "
                f"Source UV is '{designated_source}'."
            ),
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))

    if source_output not in {"Color", "Alpha"}:
        issues.append(_issue(
            severity="ERROR",
            code="UNSUPPORTED_IMAGE_OUTPUT",
            message="The channel must use the Image Texture Color or Alpha output.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))
    if channel in {"BASE_COLOR", "EMISSION", "NORMAL"} and source_output != "Color":
        issues.append(_issue(
            severity="ERROR",
            code="COLOR_OUTPUT_REQUIRED",
            message=f"{CHANNEL_LABELS[channel]} requires the Image Texture Color output.",
            object_name=object_name,
            material_name=material_name,
            channel=channel,
        ))

    # Alpha sockets carry data independently of RGB color transforms. RGB
    # masks and normal maps, however, must be explicitly marked as data.
    if source_output == "Color":
        expects_data = channel in {"ROUGHNESS", "METALLIC", "NORMAL", "AO", "ALPHA"}
        if is_data is not None and is_data != expects_data:
            expected = "Non-Color" if expects_data else "color"
            issues.append(_issue(
                severity="ERROR",
                code="COLOR_SPACE_MISMATCH",
                message=(
                    f"{CHANNEL_LABELS[channel]} Image Texture must use {expected} "
                    "interpretation."
                ),
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            ))

    normal_space = None
    normal_convention = None
    if normal_node is not None:
        normal_space = str(getattr(normal_node, "space", "")).strip() or None
        normal_convention = str(getattr(normal_node, "convention", "OPENGL")).strip() or None
        if bool(getattr(normal_node, "mute", False)):
            issues.append(_issue(
                severity="ERROR",
                code="MUTED_NORMAL_MAP",
                message="Muted Normal Map nodes are unsupported.",
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            ))
        if normal_space != "TANGENT":
            issues.append(_issue(
                severity="ERROR",
                code="NORMAL_SPACE_UNSUPPORTED",
                message="Only tangent-space Image Texture normal maps are supported.",
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            ))
        if normal_convention not in {"OPENGL", "DIRECTX"}:
            issues.append(_issue(
                severity="ERROR",
                code="NORMAL_CONVENTION_UNSUPPORTED",
                message="Normal Map convention must be OpenGL or DirectX.",
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            ))
        strength_socket = _find_socket(
            getattr(normal_node, "inputs", ()), ("Strength",)
        )
        strength_links = _active_links(strength_socket)
        if strength_links:
            issues.append(_issue(
                severity="ERROR",
                code="NORMAL_STRENGTH_LINK_UNSUPPORTED",
                message="Linked Normal Map Strength is unsupported for image transfer.",
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            ))
        else:
            try:
                normal_strength = float(getattr(strength_socket, "default_value", 1.0))
            except (TypeError, ValueError):
                normal_strength = 1.0
            if abs(normal_strength - 1.0) > 1.0e-6:
                issues.append(_issue(
                    severity="ERROR",
                    code="NORMAL_STRENGTH_UNSUPPORTED",
                    message=(
                        "Normal Map Strength must be 1.0 for deterministic "
                        "tangent-space image transfer."
                    ),
                    object_name=object_name,
                    material_name=material_name,
                    channel=channel,
                ))
        normal_uv = str(getattr(normal_node, "uv_map", "")).strip() or _default_uv_layer(obj)
        if uv_layer is not None and normal_uv != uv_layer:
            issues.append(_issue(
                severity="ERROR",
                code="NORMAL_UV_MISMATCH",
                message=(
                    f"Normal Map tangent UV '{normal_uv}' does not match Image "
                    f"Texture UV '{uv_layer}'."
                ),
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            ))

    full_path = uv_path + connection_path
    supported = not any(issue.severity == "ERROR" for issue in issues)
    return MaterialChannelAnalysis(
        object_name=object_name,
        material_slot=material_slot,
        material_name=material_name,
        channel=channel,
        supported=supported,
        status="SUPPORTED" if supported else issues[0].code,
        image=image,
        image_name=image_name,
        image_source=image_source,
        image_filepath=image_filepath,
        image_size=image_size,
        source_uv_layer=uv_layer,
        uv_source=uv_source,
        color_space=color_space,
        is_data=is_data,
        data_interpretation=_DATA_INTERPRETATION[channel],
        source_output=source_output,
        connection_path=full_path,
        normal_space=normal_space,
        normal_convention=normal_convention,
        normal_path=normal_path,
        constant_value=None,
        value_inverted=bool(value_inverted),
        issues=tuple(issues),
    )


def _material_principled(material, object_name: str):
    """Resolve a direct Principled surface or the supported simple alpha mix.

    The optional alpha-source tuple is ``(image_node, image_socket, path,
    inverted)``.  A Mix Shader factor is opacity when Transparent is its first
    shader input; it is transparency (and therefore inverted) when Principled
    is first.
    """
    material_name = str(getattr(material, "name", "<unnamed>"))
    if not material_has_node_tree(material):
        return None, (), None, _issue(
            severity="ERROR",
            code="NODES_DISABLED",
            message="Material does not use shader nodes.",
            object_name=object_name,
            material_name=material_name,
            channel=None,
        )
    nodes = tuple(getattr(material.node_tree, "nodes", ()))
    outputs = tuple(node for node in nodes if _node_type(node) == "OUTPUT_MATERIAL")
    active_outputs = tuple(
        node for node in outputs if bool(getattr(node, "is_active_output", True))
    )
    if len(active_outputs) != 1:
        return None, (), None, _issue(
            severity="ERROR",
            code="MATERIAL_OUTPUT_UNRESOLVED",
            message="Material must have exactly one active Material Output node.",
            object_name=object_name,
            material_name=material_name,
            channel=None,
        )
    output = active_outputs[0]
    surface = _find_socket(getattr(output, "inputs", ()), ("Surface",))
    links = _active_links(surface)
    if len(links) != 1:
        return None, (), None, _issue(
            severity="ERROR",
            code="SURFACE_PATH_UNRESOLVED",
            message="Material Output Surface must have one direct Principled BSDF link.",
            object_name=object_name,
            material_name=material_name,
            channel=None,
        )
    link = links[0]
    surface_node = getattr(link, "from_node", None)
    surface_socket = getattr(link, "from_socket", None)
    if (
        _node_type(surface_node) == "BSDF_PRINCIPLED"
        and not bool(getattr(surface_node, "mute", False))
    ):
        path = (
            f"{_node_name(surface_node)}.{_socket_name(surface_socket) or 'BSDF'} "
            f"-> {_node_name(output)}.Surface",
        )
        return surface_node, path, None, None

    if (
        _node_type(surface_node) != "MIX_SHADER"
        or _socket_name(surface_socket) != "Shader"
        or bool(getattr(surface_node, "mute", False))
    ):
        return None, (), None, _issue(
            severity="ERROR",
            code="PRINCIPLED_PATH_UNSUPPORTED",
            message=(
                "Active Material Output must use a direct Principled BSDF or a "
                "simple Image Texture-driven Transparent/Principled Mix Shader."
            ),
            object_name=object_name,
            material_name=material_name,
            channel=None,
        )

    mix_inputs = tuple(getattr(surface_node, "inputs", ()))
    factor = _find_socket(mix_inputs, ("Fac", "Factor"))
    factor_links = _active_links(factor)
    shader_sockets = tuple(
        socket for socket in mix_inputs if _socket_name(socket) == "Shader"
    )
    shader_links = tuple(_active_links(socket) for socket in shader_sockets)
    if (
        len(factor_links) != 1
        or len(shader_sockets) != 2
        or any(len(items) != 1 for items in shader_links)
    ):
        return None, (), None, _issue(
            severity="ERROR",
            code="TRANSPARENCY_CHAIN_UNSUPPORTED",
            message=(
                "The simple transparency chain needs one Image Texture factor "
                "and exactly one Transparent plus one Principled shader."
            ),
            object_name=object_name,
            material_name=material_name,
            channel="ALPHA",
        )

    factor_link = factor_links[0]
    image_node = getattr(factor_link, "from_node", None)
    image_socket = getattr(factor_link, "from_socket", None)
    if (
        _node_type(image_node) != "TEX_IMAGE"
        or _socket_name(image_socket) not in {"Color", "Alpha"}
    ):
        return None, (), None, _issue(
            severity="ERROR",
            code="TRANSPARENCY_FACTOR_UNSUPPORTED",
            message="Mix Shader transparency must be driven directly by Image Texture Color or Alpha.",
            object_name=object_name,
            material_name=material_name,
            channel="ALPHA",
        )

    shader_nodes = tuple(getattr(items[0], "from_node", None) for items in shader_links)
    shader_types = tuple(_node_type(node) for node in shader_nodes)
    if sorted(shader_types) != ["BSDF_PRINCIPLED", "BSDF_TRANSPARENT"] or any(
        bool(getattr(node, "mute", False)) for node in shader_nodes
    ):
        return None, (), None, _issue(
            severity="ERROR",
            code="TRANSPARENCY_SHADER_UNSUPPORTED",
            message="Mix Shader transparency must combine exactly one Principled and one Transparent BSDF.",
            object_name=object_name,
            material_name=material_name,
            channel="ALPHA",
        )

    principled_index = shader_types.index("BSDF_PRINCIPLED")
    principled = shader_nodes[principled_index]
    principled_link = shader_links[principled_index][0]
    surface_path = (
        f"{_node_name(principled)}.{_socket_name(getattr(principled_link, 'from_socket', None)) or 'BSDF'} "
        f"-> {_node_name(surface_node)}.Shader",
        f"{_node_name(surface_node)}.Shader -> {_node_name(output)}.Surface",
    )
    alpha_path = (
        f"{_node_name(image_node)}.{_socket_name(image_socket)} -> "
        f"{_node_name(surface_node)}.Fac",
    ) + surface_path
    return principled, surface_path, (
        image_node,
        image_socket,
        alpha_path,
        principled_index == 0,
    ), None


def _analyze_ao_source(obj, material, material_slot: int) -> MaterialChannelAnalysis:
    """Recognize only a deliberate Image Texture -> AO Color connection."""
    object_name = str(getattr(obj, "name", "<unnamed>"))
    material_name = str(getattr(material, "name", "<unnamed>"))
    nodes = tuple(getattr(getattr(material, "node_tree", None), "nodes", ()))
    candidates = []
    for ao_node in nodes:
        if _node_type(ao_node) != "AMBIENT_OCCLUSION" or bool(getattr(ao_node, "mute", False)):
            continue
        color_socket = _find_socket(getattr(ao_node, "inputs", ()), ("Color",))
        links = _active_links(color_socket)
        if len(links) != 1:
            continue
        source_link = links[0]
        image_node = getattr(source_link, "from_node", None)
        image_socket = getattr(source_link, "from_socket", None)
        if _node_type(image_node) != "TEX_IMAGE":
            continue
        candidates.append((ao_node, image_node, image_socket))

    if len(candidates) != 1:
        code = "AO_SOURCE_MISSING" if not candidates else "AO_SOURCE_AMBIGUOUS"
        message = (
            "Ambient Occlusion requires a deliberate Image Texture connection to an Ambient Occlusion node Color input."
            if not candidates
            else "Multiple Image Textures are deliberately connected to Ambient Occlusion nodes; the AO source is ambiguous."
        )
        return _base_record(
            object_name=object_name,
            material_slot=material_slot,
            material_name=material_name,
            channel="AO",
            constant_value=1.0 if not candidates else None,
            issues=(_issue(
                severity="ERROR",
                code=code,
                message=message,
                object_name=object_name,
                material_name=material_name,
                channel="AO",
            ),),
        )

    ao_node, image_node, image_socket = candidates[0]
    path = (
        f"{_node_name(image_node)}.{_socket_name(image_socket)} -> "
        f"{_node_name(ao_node)}.Color",
    )
    return _analyze_image_source(
        obj,
        material_slot=material_slot,
        material_name=material_name,
        channel="AO",
        image_node=image_node,
        source_socket=image_socket,
        connection_path=path,
    )


def _normal_issue(
    *,
    code: str,
    message: str,
    object_name: str,
    material_name: str,
):
    return _issue(
        severity="ERROR",
        code=code,
        message=message,
        object_name=object_name,
        material_name=material_name,
        channel="NORMAL",
    )


def _normal_map_image_source(normal_node, *, object_name: str, material_name: str):
    """Resolve the one Image Texture feeding a Normal Map Color input."""
    color_socket = _find_socket(getattr(normal_node, "inputs", ()), ("Color",))
    links = _active_links(color_socket)
    if len(links) != 1:
        return None, None, (), _normal_issue(
            code="NORMAL_IMAGE_PATH_UNSUPPORTED",
            message="Normal Map Color must have exactly one active Image Texture link.",
            object_name=object_name,
            material_name=material_name,
        )
    link = links[0]
    image_node = getattr(link, "from_node", None)
    image_socket = getattr(link, "from_socket", None)
    if _node_type(image_node) != "TEX_IMAGE":
        return None, None, (), _normal_issue(
            code="NORMAL_IMAGE_PATH_UNSUPPORTED",
            message="Normal Map Color must be linked directly from an Image Texture.",
            object_name=object_name,
            material_name=material_name,
        )
    path = (
        f"{_node_name(image_node)}.{_socket_name(image_socket)} -> "
        f"{_node_name(normal_node)}.Color",
    )
    return image_node, image_socket, path, None


def _resolve_floating_normal_image_source(material, *, object_name: str):
    """Resolve an intentionally marked floating Normal source.

    Connected Principled paths are handled first by the existing hierarchy.
    For floating markers, a Normal Map outranks a pass-through Bump Normal
    input. Multiple candidates at the winning priority remain ambiguous.
    """
    material_name = str(getattr(material, "name", "<unnamed>"))
    nodes = tuple(getattr(getattr(material, "node_tree", None), "nodes", ()))
    normal_map_candidates = []
    bump_candidates = []
    for node in nodes:
        node_type = _node_type(node)
        if node_type == "NORMAL_MAP":
            image_node, image_socket, path, issue = _normal_map_image_source(
                node,
                object_name=object_name,
                material_name=material_name,
            )
            if issue is None:
                normal_map_candidates.append(
                    (image_node, image_socket, node, "FLOATING_NORMAL_MAP", path)
                )
            continue
        if node_type != "BUMP" or bool(getattr(node, "mute", False)):
            continue
        height_socket = _find_socket(getattr(node, "inputs", ()), ("Height",))
        normal_socket = _find_socket(getattr(node, "inputs", ()), ("Normal",))
        if _active_links(height_socket):
            continue
        normal_links = _active_links(normal_socket)
        if len(normal_links) != 1:
            continue
        link = normal_links[0]
        image_node = getattr(link, "from_node", None)
        image_socket = getattr(link, "from_socket", None)
        if _node_type(image_node) != "TEX_IMAGE":
            continue
        path = (
            f"{_node_name(image_node)}.{_socket_name(image_socket)} -> "
            f"{_node_name(node)}.Normal",
        )
        bump_candidates.append(
            (image_node, image_socket, None, "FLOATING_IMAGE_VIA_BUMP", path)
        )

    candidates = normal_map_candidates or bump_candidates
    if len(candidates) > 1:
        marker = "Normal Map" if normal_map_candidates else "Bump"
        return None, _normal_issue(
            code="FLOATING_NORMAL_SOURCE_AMBIGUOUS",
            message=(
                f"Multiple floating image-backed {marker} Normal sources were found; "
                "keep exactly one at the selected priority."
            ),
            object_name=object_name,
            material_name=material_name,
        )
    return (candidates[0], None) if candidates else (None, None)


def _resolve_normal_image_source(
    *,
    source_node,
    source_socket,
    principled,
    principled_socket,
    surface_path: tuple[str, ...],
    object_name: str,
    material_name: str,
):
    """Resolve the supported Normal graph hierarchy without shader evaluation.

    A Bump node is safe for image transfer only as a no-op pass-through: Blender
    passes its Normal input through when Height is unlinked. Any linked Height
    requires derivative-based processing that this image-transfer backend does
    not reproduce.
    """
    direct_path = (
        f"{_node_name(source_node)}.{_socket_name(source_socket)} -> "
        f"{_node_name(principled)}.{_socket_name(principled_socket)}",
    ) + surface_path
    source_type = _node_type(source_node)
    source_output = _socket_name(source_socket)

    # Priority 1: Image Texture -> Normal Map -> Principled Normal.
    if source_type == "NORMAL_MAP" and source_output == "Normal":
        image_node, image_socket, image_path, issue = _normal_map_image_source(
            source_node,
            object_name=object_name,
            material_name=material_name,
        )
        return (
            image_node,
            image_socket,
            source_node,
            "NORMAL_MAP",
            image_path + direct_path,
            issue,
        )

    # Priority 2: Image Texture -> Principled Normal. This is treated as an
    # already encoded OpenGL tangent-space normal image.
    if source_type == "TEX_IMAGE":
        return source_node, source_socket, None, "DIRECT_IMAGE", direct_path, None

    if source_type != "BUMP" or source_output != "Normal":
        return None, None, None, None, direct_path, _normal_issue(
            code="NORMAL_PATH_UNSUPPORTED",
            message=(
                "Normal requires a supported Image Texture, Normal Map, or "
                "pass-through Bump path."
            ),
            object_name=object_name,
            material_name=material_name,
        )
    if bool(getattr(source_node, "mute", False)):
        return None, None, None, None, direct_path, _normal_issue(
            code="MUTED_BUMP_UNSUPPORTED",
            message="A muted Bump node cannot provide a deterministic Normal source.",
            object_name=object_name,
            material_name=material_name,
        )

    height_socket = _find_socket(getattr(source_node, "inputs", ()), ("Height",))
    normal_socket = _find_socket(getattr(source_node, "inputs", ()), ("Normal",))
    height_links = _active_links(height_socket)
    normal_links = _active_links(normal_socket)
    if len(height_links) > 1 or len(normal_links) > 1:
        return None, None, None, None, direct_path, _normal_issue(
            code="AMBIGUOUS_BUMP_PATH",
            message="Bump Height and Normal inputs must each have at most one active link.",
            object_name=object_name,
            material_name=material_name,
        )

    if height_links:
        if normal_links:
            message = (
                "Bump combines linked Height processing with a Normal input; the "
                "existing image-transfer backend cannot reproduce the combined result."
            )
        else:
            message = (
                "A linked Bump Height source requires derivative-based height-to-normal "
                "processing that the existing image-transfer backend cannot reproduce."
            )
        return None, None, None, None, direct_path, _normal_issue(
            code="BUMP_HEIGHT_PROCESSING_UNSUPPORTED",
            message=message,
            object_name=object_name,
            material_name=material_name,
        )

    if len(normal_links) != 1:
        return None, None, None, None, direct_path, _normal_issue(
            code="BUMP_NORMAL_SOURCE_MISSING",
            message="Bump has no linked Height processing and needs one Normal input source.",
            object_name=object_name,
            material_name=material_name,
        )

    bump_link = normal_links[0]
    bump_source = getattr(bump_link, "from_node", None)
    bump_socket = getattr(bump_link, "from_socket", None)
    bump_path = (
        f"{_node_name(bump_source)}.{_socket_name(bump_socket)} -> "
        f"{_node_name(source_node)}.Normal",
    ) + direct_path

    # Priority 3: Image Texture -> Bump Normal -> Principled Normal.
    if _node_type(bump_source) == "TEX_IMAGE":
        return (
            bump_source,
            bump_socket,
            None,
            "DIRECT_IMAGE_VIA_BUMP",
            bump_path,
            None,
        )

    # Priority 4: Image Texture -> Normal Map -> Bump Normal -> Principled.
    if _node_type(bump_source) == "NORMAL_MAP" and _socket_name(bump_socket) == "Normal":
        image_node, image_socket, image_path, issue = _normal_map_image_source(
            bump_source,
            object_name=object_name,
            material_name=material_name,
        )
        return (
            image_node,
            image_socket,
            bump_source,
            "NORMAL_MAP_VIA_BUMP",
            image_path + bump_path,
            issue,
        )

    return None, None, None, None, bump_path, _normal_issue(
        code="BUMP_NORMAL_PATH_UNSUPPORTED",
        message=(
            "Bump Normal must be linked directly from an Image Texture or from "
            "an image-backed Normal Map node."
        ),
        object_name=object_name,
        material_name=material_name,
    )


def analyze_material_slot(obj, material, material_slot: int = 0):
    """Analyze all intended V1 channels for one object material slot."""
    object_name = str(getattr(obj, "name", "<unnamed>"))
    material_name = None if material is None else str(getattr(material, "name", "<unnamed>"))
    if material is None:
        issue = _issue(
            severity="ERROR",
            code="MATERIAL_MISSING",
            message="Material slot has no material.",
            object_name=object_name,
            material_name=None,
            channel=None,
        )
        return tuple(
            _base_record(
                object_name=object_name,
                material_slot=material_slot,
                material_name=None,
                channel=channel,
                constant_value={
                    "AO": 1.0,
                    "ROUGHNESS": 1.0,
                    "METALLIC": 0.0,
                }.get(channel),
                issues=(MaterialAnalysisIssue(
                    issue.severity, issue.code, issue.message,
                    object_name, None, channel,
                ),),
            )
            for channel in MATERIAL_CHANNELS
        )

    principled, surface_path, alpha_chain, common_issue = _material_principled(
        material, object_name
    )
    if common_issue is not None:
        ao_record = _analyze_ao_source(obj, material, material_slot)
        return tuple(
            ao_record if channel == "AO" else _base_record(
                object_name=object_name,
                material_slot=material_slot,
                material_name=material_name,
                channel=channel,
                issues=(MaterialAnalysisIssue(
                    common_issue.severity, common_issue.code, common_issue.message,
                    object_name, material_name, channel,
                ),),
            )
            for channel in MATERIAL_CHANNELS
        )

    records = []
    for channel in MATERIAL_CHANNELS:
        if channel == "AO":
            records.append(_analyze_ao_source(obj, material, material_slot))
            continue
        principled_socket = _find_socket(
            getattr(principled, "inputs", ()), _CHANNEL_SOCKET_NAMES[channel]
        )
        links = _active_links(principled_socket)
        if principled_socket is None:
            issue = _issue(
                severity="ERROR",
                code="CHANNEL_SOCKET_MISSING",
                message=f"Principled BSDF has no {CHANNEL_LABELS[channel]} input.",
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            )
            records.append(_base_record(
                object_name=object_name,
                material_slot=material_slot,
                material_name=material_name,
                channel=channel,
                issues=(issue,),
                connection_path=surface_path,
            ))
            continue
        if channel == "ALPHA" and not links and alpha_chain is not None:
            image_node, source_socket, channel_path, value_inverted = alpha_chain
            records.append(_analyze_image_source(
                obj,
                material_slot=material_slot,
                material_name=material_name,
                channel=channel,
                image_node=image_node,
                source_socket=source_socket,
                connection_path=channel_path,
                value_inverted=value_inverted,
            ))
            continue
        if channel == "NORMAL" and not links:
            floating_source, floating_issue = _resolve_floating_normal_image_source(
                material,
                object_name=object_name,
            )
            if floating_issue is not None:
                records.append(_base_record(
                    object_name=object_name,
                    material_slot=material_slot,
                    material_name=material_name,
                    channel=channel,
                    issues=(floating_issue,),
                ))
                continue
            if floating_source is not None:
                (
                    image_node,
                    source_socket,
                    normal_node,
                    normal_path,
                    channel_path,
                ) = floating_source
                records.append(_analyze_image_source(
                    obj,
                    material_slot=material_slot,
                    material_name=material_name,
                    channel=channel,
                    image_node=image_node,
                    source_socket=source_socket,
                    connection_path=channel_path,
                    normal_node=normal_node,
                    normal_path=normal_path,
                ))
                continue
        if len(links) != 1:
            code = "CONSTANT_INPUT_UNSUPPORTED" if not links else "AMBIGUOUS_CHANNEL_PATH"
            message = (
                f"{CHANNEL_LABELS[channel]} is not backed by an Image Texture."
                if not links
                else f"{CHANNEL_LABELS[channel]} has multiple active links."
            )
            issue = _issue(
                severity="ERROR",
                code=code,
                message=message,
                object_name=object_name,
                material_name=material_name,
                channel=channel,
            )
            records.append(_base_record(
                object_name=object_name,
                material_slot=material_slot,
                material_name=material_name,
                channel=channel,
                issues=(issue,),
                connection_path=surface_path,
                constant_value=(
                    _safe_scalar_default(principled_socket)
                    if not links and channel in {"ROUGHNESS", "METALLIC"}
                    else None
                ),
            ))
            continue

        channel_link = links[0]
        source_node = getattr(channel_link, "from_node", None)
        source_socket = getattr(channel_link, "from_socket", None)
        channel_path = (
            f"{_node_name(source_node)}.{_socket_name(source_socket)} -> "
            f"{_node_name(principled)}.{_socket_name(principled_socket)}",
        ) + surface_path
        normal_node = None
        normal_path = None
        if channel == "NORMAL":
            (
                image_node,
                source_socket,
                normal_node,
                normal_path,
                channel_path,
                issue,
            ) = _resolve_normal_image_source(
                source_node=source_node,
                source_socket=source_socket,
                principled=principled,
                principled_socket=principled_socket,
                surface_path=surface_path,
                object_name=object_name,
                material_name=material_name,
            )
            if issue is not None:
                records.append(_base_record(
                    object_name=object_name,
                    material_slot=material_slot,
                    material_name=material_name,
                    channel=channel,
                    issues=(issue,),
                    connection_path=channel_path,
                ))
                continue
        else:
            if _node_type(source_node) != "TEX_IMAGE":
                issue = _issue(
                    severity="ERROR",
                    code="PROCEDURAL_PATH_UNSUPPORTED",
                    message=(
                        f"{CHANNEL_LABELS[channel]} must be linked directly from "
                        "an Image Texture."
                    ),
                    object_name=object_name,
                    material_name=material_name,
                    channel=channel,
                )
                records.append(_base_record(
                    object_name=object_name,
                    material_slot=material_slot,
                    material_name=material_name,
                    channel=channel,
                    issues=(issue,),
                    connection_path=channel_path,
                ))
                continue
            image_node = source_node

        records.append(_analyze_image_source(
            obj,
            material_slot=material_slot,
            material_name=material_name,
            channel=channel,
            image_node=image_node,
            source_socket=source_socket,
            connection_path=channel_path,
            normal_node=normal_node,
            normal_path=normal_path,
        ))
    return tuple(records)


def _material_slots(obj):
    slots = tuple(getattr(obj, "material_slots", ()))
    if slots:
        polygons = tuple(getattr(getattr(obj, "data", None), "polygons", ()))
        used_indices = {
            int(getattr(polygon, "material_index", 0)) for polygon in polygons
        }
        indices = tuple(
            index for index in range(len(slots))
            if not polygons or index in used_indices
        )
        return tuple((index, getattr(slots[index], "material", None)) for index in indices)
    materials = tuple(getattr(getattr(obj, "data", None), "materials", ()))
    if materials:
        return tuple(enumerate(materials))
    return ((0, None),)


def analyze_object_materials(obj) -> ObjectMaterialAnalysis:
    """Generate immutable diagnostics for all used material slots on one mesh."""
    object_name = str(getattr(obj, "name", "<unnamed>"))
    slot_materials = _material_slots(obj)
    records = tuple(
        record
        for slot_index, material in slot_materials
        for record in analyze_material_slot(obj, material, slot_index)
    )
    material_names = tuple(
        str(getattr(material, "name", "<unnamed>"))
        for _slot_index, material in slot_materials
        if material is not None
    )
    issues = tuple(issue for record in records for issue in record.issues)
    if len(slot_materials) > 1:
        issues += (_issue(
            severity="WARNING",
            code="MULTIPLE_MATERIAL_SLOTS",
            message=(
                "Multiple used material slots were analyzed independently; "
                "per-material Atlas ownership is outside V1."
            ),
            object_name=object_name,
            material_name=None,
            channel=None,
        ),)
    return ObjectMaterialAnalysis(object_name, material_names, records, issues)


def _material_cache_dependencies(obj, analysis=None) -> tuple:
    """Return Blender IDs whose depsgraph revisions govern cached analysis."""
    dependencies = [obj, getattr(obj, "data", None)]
    for slot in getattr(obj, "material_slots", ()):
        material = getattr(slot, "material", None)
        dependencies.extend((material, getattr(material, "node_tree", None)))
    if analysis is not None:
        dependencies.extend(
            record.image for record in analysis.channels if record.image is not None
        )
    unique = {}
    for value in dependencies:
        identity = runtime_identity(value)
        if identity:
            unique.setdefault(identity, value)
    return tuple(unique.values())


def _material_cache_signature(obj, dependencies: tuple) -> tuple:
    allocation = getattr(obj, "adaptive_atlas", None)
    return (
        str(getattr(obj, "name", "")),
        str(getattr(allocation, "source_uv_layer", "") or ""),
        tuple(runtime_revision(value) for value in dependencies),
        tuple(
            runtime_identity(getattr(slot, "material", None))
            for slot in getattr(obj, "material_slots", ())
        ),
    )


def cached_analyze_object_materials(obj) -> ObjectMaterialAnalysis:
    """Return depsgraph-invalidated read-only analysis for a Blender object.

    Duck-typed test objects have no Blender pointer and deliberately bypass the
    cross-call cache, so callers outside Blender never receive stale fixtures.
    """
    identity = runtime_identity(obj)
    if not identity:
        return analyze_object_materials(obj)
    cached = _MATERIAL_ANALYSIS_CACHE.get(identity)
    if cached is not None:
        signature, dependencies, analysis = cached
        try:
            current = _material_cache_signature(obj, dependencies)
        except (AttributeError, ReferenceError, RuntimeError, TypeError):
            current = None
        if current == signature:
            _MATERIAL_ANALYSIS_CACHE.move_to_end(identity)
            return analysis

    analysis = analyze_object_materials(obj)
    dependencies = _material_cache_dependencies(obj, analysis)
    signature = _material_cache_signature(obj, dependencies)
    _MATERIAL_ANALYSIS_CACHE[identity] = (signature, dependencies, analysis)
    _MATERIAL_ANALYSIS_CACHE.move_to_end(identity)
    while len(_MATERIAL_ANALYSIS_CACHE) > _MATERIAL_ANALYSIS_CACHE_LIMIT:
        _MATERIAL_ANALYSIS_CACHE.popitem(last=False)
    return analysis


def clear_material_analysis_cache() -> None:
    """Release all non-persistent material-analysis cache entries."""
    _MATERIAL_ANALYSIS_CACHE.clear()


def analyze_participating_materials(scene) -> tuple[ObjectMaterialAnalysis, ...]:
    """Analyze participating mesh objects in Scene order without mutation."""
    return tuple(
        cached_analyze_object_materials(obj)
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
    )
