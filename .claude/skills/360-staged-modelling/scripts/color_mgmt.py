#!/usr/bin/env python3
"""color_mgmt.py - one place for measured colour and for QA colour management.

Photo measurements are sRGB (the JPEG / display encoding). Blender's Principled Base Color is
scene-linear. Putting the sRGB number straight into Base Color, then rendering with Blender 4.x's
default AgX view transform, washes the building out. Call apply_measured_color() with the sRGB
median, or assign_linear() with the "linear" field from sample_materials.py.

The transfer is IEC 61966-2-1, the same sRGB EOTF Blender documents:
https://docs.blender.org/manual/en/4.2/render/color_management/index.html
AgX (the 4.x default) tone-maps and desaturates; "Standard" does not. QA renders set that.

Clean PBR only: these functions set colour / metallic / roughness factors. They never create an
image texture, and they never project or bake a photo onto the mesh.
Stdlib only. apply_* need a Blender material; the conversions do not.
"""
from __future__ import annotations


def srgb_channel_to_linear(u):
    """One sRGB channel in 0..1 -> scene-linear. IEC 61966-2-1."""
    u = float(u)
    if u <= 0.04045:
        return u / 12.92
    return ((u + 0.055) / 1.055) ** 2.4


def linear_channel_to_srgb(u):
    """One scene-linear channel in 0..1 -> sRGB 0..1."""
    u = min(1.0, max(0.0, float(u)))
    if u <= 0.0031308:
        return 12.92 * u
    return 1.055 * (u ** (1.0 / 2.4)) - 0.055


def _as_unit_rgb(rgb):
    """3 numbers. Any channel > 1 is treated as 8-bit sRGB (0..255)."""
    vals = [float(x) for x in list(rgb)[:3]]
    if len(vals) != 3:
        raise ValueError(f"colour needs 3 channels, got {rgb!r}")
    if max(vals) > 1.0:
        vals = [v / 255.0 for v in vals]
    return vals


def srgb_to_linear(rgb):
    """sRGB triple (0..1, or 0..255) -> scene-linear triple in 0..1."""
    return tuple(srgb_channel_to_linear(v) for v in _as_unit_rgb(rgb))


def linear_to_srgb(rgb):
    """scene-linear triple in 0..1 -> sRGB triple in 0..1."""
    vals = [float(x) for x in list(rgb)[:3]]
    if len(vals) != 3:
        raise ValueError(f"colour needs 3 channels, got {rgb!r}")
    return tuple(linear_channel_to_srgb(v) for v in vals)


def assign_linear(mat, rgb_linear, metallic=0.0, roughness=0.7):
    """Write an already-linear RGB onto Principled Base Color and the viewport colour.

    `rgb_linear` is the "linear" field from sample_materials.py, not an sRGB median and not a hex.
    Solid shading shows diffuse_color, so it gets the same triple as the shader.
    """
    lin = tuple(float(x) for x in list(rgb_linear)[:3])
    if len(lin) != 3:
        raise ValueError(f"colour needs 3 channels, got {rgb_linear!r}")
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if getattr(n, "type", None) == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*lin, 1.0)
    bsdf.inputs["Metallic"].default_value = float(metallic)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    mat.diffuse_color = (*lin, 1.0)
    mat.metallic = float(metallic)
    mat.roughness = float(roughness)
    return lin


def apply_measured_color(mat, srgb, metallic=0.0, roughness=0.7):
    """Measured photo colour (sRGB 0..1 or 0..255) -> linear Base Color. Returns the linear triple."""
    return assign_linear(mat, srgb_to_linear(srgb), metallic, roughness)


def apply_qa_view(scene):
    """QA stills: view transform Standard, look None, exposure 0, gamma 1.

    Blender 4.0+ defaults to AgX, which tone-maps bright paint and roof colours toward grey.
    Standard is the display transform without that look (Blender manual, Color Management).
    The display device is left as the scene set it (sRGB on a normal setup).
    """
    vs = scene.view_settings
    vs.view_transform = "Standard"
    for look in ("None", ""):
        try:
            vs.look = look
            break
        except (TypeError, ValueError):
            continue
    vs.exposure = 0.0
    vs.gamma = 1.0
    return scene


def snapshot_view(scene):
    vs = scene.view_settings
    return (vs.view_transform, vs.look, vs.exposure, vs.gamma)


def restore_view(scene, snap):
    """Put back snapshot_view() after a QA render so a live session keeps its viewport look."""
    vs = scene.view_settings
    view_transform, look, exposure, gamma = snap
    try:
        vs.view_transform = view_transform
    except (TypeError, ValueError):
        pass
    try:
        vs.look = look
    except (TypeError, ValueError):
        pass
    vs.exposure = exposure
    vs.gamma = gamma
