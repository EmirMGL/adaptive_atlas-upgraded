"""Read-only Principled material analysis for Adaptive Atlas 0.4.1.

The analyzer discovers only deterministic Image Texture paths that the V1
transfer pipeline can consume later. It never creates nodes or images and it
does not evaluate procedural, constant-only, vertex-color, or arbitrary shader
graphs. The implementation is duck typed so graph decisions can be tested in
ordinary Python as well as exercised against Blender data-blocks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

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
    "EMISSION",
    "ALPHA",
)

CHANNEL_LABELS = {
    "BASE_COLOR": "Base Color",
    "ROUGHNESS": "Roughness",
    "METALLIC": "Metallic",
    "NORMAL": "Normal",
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
        issues=issues,
    )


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
        expects_data = channel in {"ROUGHNESS", "METALLIC", "NORMAL", "ALPHA"}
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
        issues=tuple(issues),
    )


def _material_principled(material, object_name: str):
    material_name = str(getattr(material, "name", "<unnamed>"))
    if not bool(getattr(material, "use_nodes", False)) or getattr(material, "node_tree", None) is None:
        return None, (), _issue(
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
        return None, (), _issue(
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
        return None, (), _issue(
            severity="ERROR",
            code="SURFACE_PATH_UNRESOLVED",
            message="Material Output Surface must have one direct Principled BSDF link.",
            object_name=object_name,
            material_name=material_name,
            channel=None,
        )
    link = links[0]
    principled = getattr(link, "from_node", None)
    if _node_type(principled) != "BSDF_PRINCIPLED" or bool(getattr(principled, "mute", False)):
        return None, (), _issue(
            severity="ERROR",
            code="PRINCIPLED_PATH_UNSUPPORTED",
            message="Active Material Output must be linked directly from Principled BSDF.",
            object_name=object_name,
            material_name=material_name,
            channel=None,
        )
    path = (
        f"{_node_name(principled)}.{_socket_name(getattr(link, 'from_socket', None)) or 'BSDF'} "
        f"-> {_node_name(output)}.Surface",
    )
    return principled, path, None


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
                issues=(MaterialAnalysisIssue(
                    issue.severity, issue.code, issue.message,
                    object_name, None, channel,
                ),),
            )
            for channel in MATERIAL_CHANNELS
        )

    principled, surface_path, common_issue = _material_principled(material, object_name)
    if common_issue is not None:
        return tuple(
            _base_record(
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
        if channel == "NORMAL":
            if _node_type(source_node) != "NORMAL_MAP" or _socket_name(source_socket) != "Normal":
                issue = _issue(
                    severity="ERROR",
                    code="NORMAL_PATH_UNSUPPORTED",
                    message="Normal requires Image Texture Color -> tangent Normal Map -> Principled Normal.",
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
            normal_node = source_node
            color_socket = _find_socket(getattr(normal_node, "inputs", ()), ("Color",))
            normal_links = _active_links(color_socket)
            if len(normal_links) != 1 or _node_type(getattr(normal_links[0], "from_node", None)) != "TEX_IMAGE":
                issue = _issue(
                    severity="ERROR",
                    code="NORMAL_IMAGE_PATH_UNSUPPORTED",
                    message="Normal Map Color must be linked directly from one Image Texture.",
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
            image_link = normal_links[0]
            image_node = image_link.from_node
            source_socket = image_link.from_socket
            channel_path = (
                f"{_node_name(image_node)}.{_socket_name(source_socket)} -> "
                f"{_node_name(normal_node)}.Color",
            ) + channel_path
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


def analyze_participating_materials(scene) -> tuple[ObjectMaterialAnalysis, ...]:
    """Analyze participating mesh objects in Scene order without mutation."""
    return tuple(
        analyze_object_materials(obj)
        for obj in getattr(scene, "objects", ())
        if getattr(obj, "type", None) == "MESH"
        and bool(getattr(getattr(obj, "adaptive_atlas", None), "enabled", False))
    )
