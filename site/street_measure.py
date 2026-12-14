#!/usr/bin/env python3
"""Measure a low wall, a sign, a bollard, a bench or a kerb ramp.

Drone points, original frames and rays only. Detectors are imported inside
perceive_frame. Planes and outliers are Open3D calls. Thresholds are the ones
in docs/research/street-measure.md. Nothing here is named for one place.
"""
from __future__ import annotations

import math
import os

import numpy as np
import open3d as o3d

SCHEMA = "structure-card/1"

# Method 2.9, applied to signs, bollards and benches by the street-objects note.
MARK_FRAMES = 3
MARK_BASELINE_M = 5.0
MARK_SHARE = 0.60
# site/site_card.py:474 on site-objects: a kerb mask in at least 2 frames.
CURB_FRAMES = 2
# Method 2.2. The 1.5 m band in site_card.py is a later fixture calibration.
CURB_STEP_MIN = 0.06
CURB_STEP_MAX = 0.30
CURB_BAND_M = 1.0
SECTION_M = 0.5
BRIDGE_M = 3.0
# Method step 6. A gap is part_base_z - support_z, and only when it is positive.
GAP_M = 0.05
# Method 2.7.
WALL_H_MIN = 0.4
WALL_H_MAX = 2.5
# Same 0.05 m. Open3D segment_plane distance. A point past the support tolerance
# is not on the face. ransac_n is Fischler and Bolles. 1000 is the Open3D default.
PLANE_BAND_M = 0.05
RANSAC_N = 3
RANSAC_ITER = 1000
# site_card.py POLE_HEAD_MIN_POINTS. structure_card.py max_planes.
MIN_PLANE_POINTS = 25
MAX_PLANES = 12
# structure_card.py max_slope_deg. Steeper than this from horizontal is a facade.
FACADE_SLOPE_DEG = 70.0
# Open3D outlier tutorial. Detection only; sizes use the full cloud.
SOR_K = 20
SOR_STD = 2.0
# Grounding DINO README demo and predict_with_caption defaults.
BOX_THRESHOLD = 0.35
TEXT_THRESHOLD = 0.25
PROMPT = "low wall . traffic sign . bollard . bench . kerb ramp ."
_FACE_OK = frozenset({
    "cc0", "cc0-1.0", "cc0 1.0",
    "public domain", "public-domain", "pd", "pd-self",
})
_KITS = (
    ("low wall", "site.wall"),
    ("traffic sign", "site.sign"),
    ("bollard", "site.bollard"),
    ("bench", "site.bench"),
    ("kerb ramp", "site.ramp"),
)


def face_licence_ok(licence):
    """True only for a public-domain or CC0 string. CC-BY, CC-BY-SA and NC fail."""
    if licence is None:
        return False
    text = " ".join(str(licence).lower().split())
    if not text or "by" in text or "nc" in text:
        return False
    return text in _FACE_OK


def support_gap(part_base_z, support_z):
    """Metres by which a part sits above the support that holds it. None if either is missing."""
    if part_base_z is None or support_z is None:
        return None
    return float(part_base_z) - float(support_z)


def triangulate_rays(origins, directions):
    """Linear N-view ray solution (Hartley and Sturm 1997). Not their two-view polynomial."""
    origin = np.asarray(origins, dtype=np.float64)
    direction = np.asarray(directions, dtype=np.float64)
    if len(origin) < 2:
        raise ValueError("a point needs at least 2 rays")
    length = np.linalg.norm(direction, axis=1, keepdims=True)
    direction = direction / length
    system = np.zeros((3, 3), dtype=np.float64)
    rhs = np.zeros(3, dtype=np.float64)
    eye = np.eye(3)
    for one_origin, one_dir in zip(origin, direction):
        proj = eye - np.outer(one_dir, one_dir)
        system += proj
        rhs += proj @ one_origin
    point, *_ = np.linalg.lstsq(system, rhs, rcond=None)
    return point


def perceive_frame(image_path):
    """Boxes and masks on one original frame. Raises if the packages or weights are missing."""
    try:
        from groundingdino.util.inference import load_image, load_model, predict
    except ImportError as exc:
        raise RuntimeError(
            "groundingdino is not installed (Apache-2.0). This repo does not download it."
        ) from exc
    try:
        from sam2.build_sam import build_sam2
        from sam2.sam2_image_predictor import SAM2ImagePredictor
    except ImportError as exc:
        raise RuntimeError(
            "sam2 is not installed (Apache-2.0). This repo does not download it."
        ) from exc
    names = (
        "GROUNDING_DINO_CONFIG",
        "GROUNDING_DINO_CHECKPOINT",
        "SAM2_CONFIG",
        "SAM2_CHECKPOINT",
    )
    paths = [os.environ.get(name) for name in names]
    if not all(paths):
        missing = [name for name, path in zip(names, paths) if not path]
        raise RuntimeError("missing weight path: " + ", ".join(missing))
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = load_model(paths[0], paths[1], device=device)
    image_source, image = load_image(image_path)
    boxes, _logits, phrases = predict(
        model=model,
        image=image,
        caption=PROMPT,
        box_threshold=BOX_THRESHOLD,
        text_threshold=TEXT_THRESHOLD,
        device=device,
    )
    predictor = SAM2ImagePredictor(build_sam2(paths[2], paths[3]))
    predictor.set_image(image_source)
    height, width = image_source.shape[:2]
    xyxy = _boxes_xyxy(boxes, width, height)
    found = []
    for box, phrase in zip(xyxy, phrases):
        masks, _scores, _low = predictor.predict(box=box, multimask_output=False)
        found.append({
            "phrase": phrase,
            "kit": _kit_for(phrase),
            "box": [float(v) for v in box],
            "mask": np.asarray(masks[0]),
        })
    return found


def fit_wall(points, support_z=None, frames=None, share=None, rays=None):
    pts = _collect(points, rays)
    reasons = _evidence(frames, share, "wall")
    planes = _planes(pts)
    pair = _best_pair(planes)
    if pair is None:
        faces = [p for p in planes if _facade(p["n"])]
        reasons.append("one face" if faces else "points")
        normal = faces[0]["n"] if faces else np.array([0.0, 0.0, 1.0])
        used = faces[0]["pts"] if faces else pts
        thickness = None
        residual = faces[0]["residual"] if faces else None
    else:
        _score, thickness, face_a, face_b = pair
        normal = face_a["n"]
        used = np.vstack([face_a["pts"], face_b["pts"]])
        residual = float(np.median([face_a["residual"], face_b["residual"]]))
    sections, yaw = _wall_sections(used, normal)
    height = None if not sections else float(np.median([s["height"] for s in sections]))
    if height is None:
        reasons.append("points")
    elif height < WALL_H_MIN or height > WALL_H_MAX:
        reasons.append("height")
    base_z = None if len(used) == 0 else float(used[:, 2].min())
    gap = support_gap(base_z, support_z)
    if gap is not None and gap > GAP_M:
        reasons.append("gap")
    coping = _coping(planes, normal, thickness)
    position = _position(sections, base_z, used)
    return _card("site.wall", {
        "position": position,
        "footprint": [s["xy"] for s in sections],
        "height": _round(height),
        "yaw": _round(yaw),
        "thickness": _round(thickness),
        "sections": sections,
        "coping": coping,
        "residual": _round(residual),
        "gap": _round(gap),
    }, frames, share, reasons)


def fit_sign(points, support_z=None, frames=None, share=None, rays=None, face=None):
    pts = _collect(points, rays)
    reasons = _evidence(frames, share, "sign")
    if not face or not face_licence_ok(face.get("licence")):
        reasons.append("licence")
    planes = _planes(pts)
    if not planes:
        reasons.append("points")
        width = height = yaw = residual = None
        position = None
        base_z = None
    else:
        plane = max(planes, key=lambda p: len(p["pts"]))
        width, height = _face_size(plane["pts"], plane["n"])
        yaw = _yaw_of(plane["n"][:2])
        residual = plane["residual"]
        base_z = float(plane["pts"][:, 2].min())
        centre = plane["centroid"]
        position = _xyz(centre[0], centre[1], base_z)
    gap = support_gap(base_z, support_z)
    if gap is not None and gap > GAP_M:
        reasons.append("gap")
    file_id = face.get("file") if face and face_licence_ok(face.get("licence")) else None
    return _card("site.sign", {
        "position": position,
        "footprint": {"width": _round(width), "height": _round(height)},
        "height": _round(height),
        "yaw": _round(yaw),
        "face_width": _round(width),
        "face_height": _round(height),
        "face_file": file_id,
        "residual": _round(residual),
        "gap": _round(gap),
    }, frames, share, reasons)


def fit_bollard(points, support_z=None, frames=None, share=None, rays=None):
    pts = _collect(points, rays)
    reasons = _evidence(frames, share, "bollard")
    if len(pts) < 3:
        reasons.append("points")
        return _card("site.bollard", {
            "position": None, "footprint": None, "height": None, "yaw": None,
            "radius": None, "tilt": None, "gap": None,
        }, frames, share, reasons)
    axis, centre = _axis(pts)
    offset = (pts - centre) @ axis
    base = centre + axis * float(offset.min())
    height = float(offset.max() - offset.min())
    radial = pts - centre - np.outer(offset, axis)
    radius = float(np.median(np.linalg.norm(radial, axis=1)))
    tilt = _tilt_deg(axis)
    gap = support_gap(float(base[2]), support_z)
    if gap is not None and gap > GAP_M:
        reasons.append("gap")
    return _card("site.bollard", {
        "position": _xyz(base[0], base[1], base[2]),
        "footprint": {"radius": _round(radius)},
        "height": _round(height),
        "yaw": None,
        "radius": _round(radius),
        "tilt": _round(tilt),
        "gap": _round(gap),
    }, frames, share, reasons)


def fit_bench(points, support_z=None, frames=None, share=None, rays=None):
    pts = _collect(points, rays)
    reasons = _evidence(frames, share, "bench")
    planes = [p for p in _planes(pts) if not _facade(p["n"])]
    if not planes:
        reasons.append("points")
        return _card("site.bench", {
            "position": None, "footprint": None, "height": None, "yaw": None, "gap": None,
        }, frames, share, reasons)
    seat = max(planes, key=lambda p: len(p["pts"]))
    seat_z = float(seat["centroid"][2])
    base_z = float(pts[:, 2].min())
    height = seat_z - (support_z if support_z is not None else base_z)
    length, width, yaw = _horizontal_size(seat["pts"])
    gap = support_gap(base_z, support_z)
    if gap is not None and gap > GAP_M:
        reasons.append("gap")
    centre = seat["centroid"]
    return _card("site.bench", {
        "position": _xyz(centre[0], centre[1], base_z),
        "footprint": {"length": _round(length), "width": _round(width)},
        "height": _round(height),
        "yaw": _round(yaw),
        "residual": _round(seat["residual"]),
        "gap": _round(gap),
    }, frames, share, reasons)


def fit_ramp(points, support_z=None, frames=None, share=None, rays=None):
    pts = _collect(points, rays)
    reasons = _evidence(frames, share, "ramp")
    sections, yaw = _ramp_sections(pts)
    kerb = [s["s"] for s in sections if s["kind"] == "kerb"]
    drop = [s["s"] for s in sections if s["kind"] == "drop"]
    is_ramp = any(abs(d - k) <= BRIDGE_M for d in drop for k in kerb)
    if not is_ramp:
        reasons.append("drop")
    height = None
    if kerb:
        height = max(s["step"] for s in sections if s["kind"] == "kerb")
    base_z = None if len(pts) == 0 else float(pts[:, 2].min())
    gap = support_gap(base_z, support_z)
    if gap is not None and gap > GAP_M:
        reasons.append("gap")
    position = None
    if sections:
        chosen = next((s for s in sections if s["kind"] == "drop"), sections[0])
        position = [chosen["xy"][0], chosen["xy"][1], _round(base_z)]
    return _card("site.ramp", {
        "position": position,
        "footprint": [s["xy"] for s in sections],
        "height": _round(height),
        "yaw": _round(yaw),
        "sections": sections,
        "gap": _round(gap),
    }, frames, share, reasons)


def _collect(points, rays):
    chunks = []
    if points is not None:
        arr = np.asarray(points, dtype=np.float64)
        if arr.size:
            chunks.append(arr.reshape(-1, 3))
    for origins, directions in rays or ():
        chunks.append(triangulate_rays(origins, directions).reshape(1, 3))
    if not chunks:
        return np.zeros((0, 3), dtype=np.float64)
    return np.ascontiguousarray(np.vstack(chunks))


def _evidence(frames, share, kind):
    frames = list(frames or [])
    reasons = []
    need = CURB_FRAMES if kind == "ramp" else MARK_FRAMES
    if len(frames) < need:
        reasons.append("frames")
    if kind in ("sign", "bollard", "bench"):
        if not _baseline(frames, MARK_BASELINE_M):
            reasons.append("positions")
        if share is None or float(share) < MARK_SHARE:
            reasons.append("share")
    elif kind == "wall":
        if share is None or float(share) < MARK_SHARE:
            reasons.append("share")
    return reasons


def _baseline(frames, distance):
    xyz = []
    for frame in frames:
        if "xyz" not in frame:
            return False
        xyz.append(np.asarray(frame["xyz"], dtype=np.float64))
    if len(xyz) < 2:
        return False
    for i in range(len(xyz)):
        for j in range(i + 1, len(xyz)):
            if float(np.linalg.norm(xyz[i] - xyz[j])) > distance:
                return True
    return False


def _sor(pts):
    if len(pts) <= SOR_K:
        return pts
    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(pts)
    _kept, index = cloud.remove_statistical_outlier(nb_neighbors=SOR_K, std_ratio=SOR_STD)
    index = np.asarray(index, dtype=np.int64)
    if len(index) == 0:
        return pts[:0]
    return np.ascontiguousarray(pts[index])


def _planes(pts):
    if len(pts) < MIN_PLANE_POINTS:
        return []
    left = _sor(pts)
    if len(left) < MIN_PLANE_POINTS:
        left = pts
    found = []
    for _ in range(MAX_PLANES):
        if len(left) < MIN_PLANE_POINTS:
            break
        cloud = o3d.geometry.PointCloud()
        cloud.points = o3d.utility.Vector3dVector(np.ascontiguousarray(left))
        try:
            model, inliers = cloud.segment_plane(PLANE_BAND_M, RANSAC_N, RANSAC_ITER)
        except RuntimeError:
            break
        inliers = np.asarray(inliers, dtype=np.int64)
        if len(inliers) < MIN_PLANE_POINTS:
            break
        normal = np.asarray(model[:3], dtype=np.float64)
        scale = float(np.linalg.norm(normal))
        if scale < 1e-12:
            break
        normal = normal / scale
        offset = float(model[3]) / scale
        dist = np.abs(pts @ normal + offset)
        keep = dist <= PLANE_BAND_M
        inl = pts[keep]
        if len(inl) < MIN_PLANE_POINTS:
            break
        mask = np.ones(len(left), dtype=bool)
        mask[inliers] = False
        left = left[mask]
        found.append({
            "n": normal,
            "d": offset,
            "pts": inl,
            "centroid": inl.mean(axis=0),
            "residual": float(np.median(dist[keep])),
        })
    return found


def _tilt_deg(normal):
    return math.degrees(math.acos(min(1.0, abs(float(normal[2])))))


def _facade(normal):
    return _tilt_deg(normal) > FACADE_SLOPE_DEG


def _aligned(normal_a, normal_b):
    limit = 90.0 - FACADE_SLOPE_DEG
    cosine = abs(float(np.clip(np.dot(normal_a, normal_b), -1.0, 1.0)))
    return math.degrees(math.acos(cosine)) <= limit


def _best_pair(planes):
    faces = [p for p in planes if _facade(p["n"])]
    best = None
    for i in range(len(faces)):
        for j in range(i + 1, len(faces)):
            if not _aligned(faces[i]["n"], faces[j]["n"]):
                continue
            normal = faces[i]["n"]
            thick = abs(float(np.dot(faces[j]["centroid"] - faces[i]["centroid"], normal)))
            if thick <= PLANE_BAND_M:
                continue
            score = len(faces[i]["pts"]) + len(faces[j]["pts"])
            if best is None or score > best[0]:
                best = (score, thick, faces[i], faces[j])
    return best


def _wall_sections(pts, normal):
    if len(pts) == 0:
        return [], None
    run = _unit(np.array([-normal[1], normal[0], 0.0]))
    if run is None:
        run = np.array([1.0, 0.0, 0.0])
    origin = pts.mean(axis=0)
    station = (pts - origin) @ run
    sections = []
    for t in _stations(float(station.min()), float(station.max())):
        window = np.abs(station - t) <= SECTION_M / 2.0
        if not np.any(window):
            continue
        block = pts[window]
        z0 = float(block[:, 2].min())
        z1 = float(block[:, 2].max())
        xy = block.mean(axis=0)
        sections.append({
            "s": round(float(t), 3),
            "xy": [round(float(xy[0]), 3), round(float(xy[1]), 3)],
            "z_base": round(z0, 3),
            "z_top": round(z1, 3),
            "height": round(z1 - z0, 3),
        })
    return sections, _yaw_of(run[:2])


def _ramp_sections(pts):
    if len(pts) < 3:
        return [], None
    xy = pts[:, :2]
    centre = xy.mean(axis=0)
    _u, _s, vt = np.linalg.svd(xy - centre, full_matrices=False)
    axis = vt[0]
    along = (xy - centre) @ axis
    lateral = np.linalg.norm((xy - centre) - np.outer(along, axis), axis=1)
    sections = []
    for t in _stations(float(along.min()), float(along.max())):
        window = (np.abs(along - t) <= SECTION_M / 2.0) & (lateral <= CURB_BAND_M)
        if int(window.sum()) < 3:
            continue
        zz = pts[window, 2]
        step = float(zz.max() - zz.min())
        if CURB_STEP_MIN <= step <= CURB_STEP_MAX:
            kind = "kerb"
        elif step < CURB_STEP_MIN:
            kind = "drop"
        else:
            kind = "high"
        spot = xy[window].mean(axis=0)
        sections.append({
            "s": round(float(t), 3),
            "xy": [round(float(spot[0]), 3), round(float(spot[1]), 3)],
            "step": round(step, 3),
            "z_top": round(float(zz.max()), 3),
            "kind": kind,
        })
    return sections, _yaw_of(axis)


def _stations(start, stop):
    if stop < start:
        return []
    count = int(math.floor((stop - start) / SECTION_M)) + 1
    return [start + i * SECTION_M for i in range(count)]


def _coping(planes, normal, thickness):
    if thickness is None:
        return None
    best = None
    for plane in planes:
        if _facade(plane["n"]):
            continue
        span = _across(plane["pts"], normal)
        if span > thickness and (best is None or span > best):
            best = span
    if best is None:
        return None
    return {"width": round(best, 3)}


def _across(pts, normal):
    horizontal = _unit(np.array([normal[0], normal[1]], dtype=np.float64))
    if horizontal is None:
        return 0.0
    proj = pts[:, :2] @ horizontal
    return float(proj.max() - proj.min())


def _face_size(pts, normal):
    ref = np.array([0.0, 0.0, 1.0]) if abs(float(normal[2])) < 0.9 else np.array([1.0, 0.0, 0.0])
    tangent_u = _unit(np.cross(normal, ref))
    tangent_v = _unit(np.cross(normal, tangent_u))
    centre = pts.mean(axis=0)
    span_u = (pts - centre) @ tangent_u
    span_v = (pts - centre) @ tangent_v
    if abs(float(tangent_u[2])) >= abs(float(tangent_v[2])):
        height = float(span_u.max() - span_u.min())
        width = float(span_v.max() - span_v.min())
    else:
        height = float(span_v.max() - span_v.min())
        width = float(span_u.max() - span_u.min())
    return width, height


def _horizontal_size(pts):
    xy = pts[:, :2]
    centre = xy.mean(axis=0)
    _u, _s, vt = np.linalg.svd(xy - centre, full_matrices=False)
    major, minor = vt[0], vt[1]
    along = (xy - centre) @ major
    side = (xy - centre) @ minor
    length = float(along.max() - along.min())
    width = float(side.max() - side.min())
    return length, width, _yaw_of(major)


def _axis(pts):
    cleaned = _sor(pts)
    used = cleaned if len(cleaned) >= 3 else pts
    cov = np.cov(used, rowvar=False)
    _vals, vecs = np.linalg.eigh(cov)
    axis = vecs[:, int(np.argmax(_vals))]
    if float(axis[2]) < 0.0:
        axis = -axis
    return axis, pts.mean(axis=0)


def _yaw_of(vector):
    vector = _unit(np.asarray(vector, dtype=np.float64))
    if vector is None:
        return None
    return math.degrees(math.atan2(float(vector[1]), float(vector[0])))


def _unit(vector):
    vector = np.asarray(vector, dtype=np.float64)
    length = float(np.linalg.norm(vector))
    if length < 1e-12:
        return None
    return vector / length


def _position(sections, base_z, pts):
    if sections:
        mid = sections[len(sections) // 2]
        return [mid["xy"][0], mid["xy"][1], _round(base_z)]
    if len(pts) == 0:
        return None
    centre = pts.mean(axis=0)
    return _xyz(centre[0], centre[1], base_z if base_z is not None else centre[2])


def _xyz(x, y, z):
    return [round(float(x), 3), round(float(y), 3), round(float(z), 3)]


def _round(value):
    if value is None:
        return None
    return round(float(value), 3)


def _card(kit, params, frames, share, reasons):
    cleaned = []
    for reason in reasons:
        if reason and reason not in cleaned:
            cleaned.append(reason)
    return {
        "schema": SCHEMA,
        "domain": "site",
        "kit": kit,
        "params": params,
        "evidence": {"frames": len(list(frames or [])), "share": share},
        "needs_review": cleaned or None,
    }


def _boxes_xyxy(boxes, width, height):
    arr = np.asarray(boxes, dtype=np.float64)
    if arr.size == 0:
        return np.zeros((0, 4), dtype=np.float64)
    arr = arr.reshape(-1, 4)
    cx = arr[:, 0] * width
    cy = arr[:, 1] * height
    bw = arr[:, 2] * width
    bh = arr[:, 3] * height
    return np.stack([cx - bw / 2.0, cy - bh / 2.0, cx + bw / 2.0, cy + bh / 2.0], axis=1)


def _kit_for(phrase):
    text = (phrase or "").lower()
    for name, kit in _KITS:
        if name in text:
            return kit
    return None
