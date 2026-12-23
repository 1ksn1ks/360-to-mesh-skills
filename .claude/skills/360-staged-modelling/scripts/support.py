"""support.py - a detail part needs two photos (mesh_check.py --support --evidence).

A window, a door, an opening or a part with the role `detail` fails with evidence in fewer than two photos, and so does an
opening that the model fills in two photos. Evidence is a detection box (opening_dets.json) that overlaps the part in a
photo, or the part's name in the photo index.

numpy only: mesh_check.py runs it inside Blender. What holds a part is mesh_check.py's contact check, and what the photos
show that the model does not have is sil_ref.py's coverage (docs/research/022-universal-contact-region.md).
"""
import json
import os
import re

import numpy as np

OPEN_FILL = 0.85
OPEN_MIN_PX = 16

SKIP_RX = re.compile(r"ground|terrain|floor|pavement|paving|lawn|grass", re.I)
ROOF_SKIP_RX = re.compile(r"gutter|fascia|trim|flash|vent|chimney|downpipe|pipe|rib|seam|batten", re.I)


def _role(props):
    return str((props or {}).get("part_role") or "").lower()


def is_skipped(name, props=None):
    if _role(props) in ("roof", "wall", "post", "base", "window", "door", "opening", "detail"):
        return False
    return bool(SKIP_RX.search(name or ""))


def detail_kind(name, props=None):
    """window, door, opening, or detail. Gutters, fascia, ridges and trim are not details."""
    role = _role(props)
    if role in ("window", "door", "opening"):
        return role
    n = name or ""
    if ROOF_SKIP_RX.search(n) and role != "detail":
        return None
    if re.search(r"window|shutter|skylight|dormer", n, re.I):
        return "window"
    if re.search(r"(^|_)(doors?|gates?)(_|$|\d)", n, re.I):
        return "door"
    if re.search(r"opening", n, re.I):
        return "opening"
    if role == "detail":
        return "detail"
    return None


def _as_verts(verts):
    return np.asarray(verts, float).reshape(-1, 3)


def iter_tris(verts, polys):
    v = _as_verts(verts)
    out = []
    for poly in polys or []:
        if len(poly) < 3:
            continue
        a = v[poly[0]]
        for k in range(1, len(poly) - 1):
            b, c = v[poly[k]], v[poly[k + 1]]
            n = np.cross(b - a, c - a)
            if float(np.dot(n, n)) < 1e-16:
                continue
            out.append((a, b, c))
    return out


def project(frame, xyz):
    """World points -> pixels and depth. OpenCV pinhole, the same convention as pflib.proj."""
    x = np.asarray(xyz, float)
    single = x.ndim == 1
    if single:
        x = x.reshape(1, 3)
    w2c = np.asarray(frame["w2c"], float)
    pc = x @ w2c[:3, :3].T + w2c[:3, 3]
    z = pc[:, 2]
    zs = np.maximum(z, 1e-6)
    pix = np.stack((float(frame["fx"]) * pc[:, 0] / zs + float(frame["cx"]),
                    float(frame["fy"]) * pc[:, 1] / zs + float(frame["cy"])), 1)
    if single:
        return pix[0], float(z[0])
    return pix, z


def load_frames(path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    rows = doc.get("frames") if isinstance(doc, dict) else doc
    out = []
    for f in rows or []:
        if not isinstance(f, dict) or "c2w" not in f:
            continue
        c2w = np.asarray(f["c2w"], float)
        item = dict(f)
        item["w2c"] = np.linalg.inv(c2w)
        item["W"] = int(f.get("width") or f.get("w") or 0)
        item["H"] = int(f.get("height") or f.get("h") or 0)
        out.append(item)
    return out


def load_openings(path):
    """opening_dets.json (frames -> openings) or a photo-index-shaped opening_index.json."""
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        return {}
    frames = doc.get("frames")
    if isinstance(frames, dict):
        out = {}
        for key, rec in frames.items():
            if isinstance(rec, dict):
                out[str(key)] = list(rec.get("openings") or [])
        return out
    out = {}
    for key, parts in doc.items():
        if not isinstance(parts, dict):
            continue
        dets = []
        for name, box in parts.items():
            kind = str(name).split("_", 1)[0]
            if isinstance(box, (list, tuple)) and len(box) >= 4:
                dets.append({"type": kind, "box": list(box)[:4]})
        if dets:
            out[str(key)] = dets
    return out


def load_index(path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    return doc if isinstance(doc, dict) else {}


def frame_by_key(frames, key):
    base = os.path.basename(str(key)).lower()
    stem = os.path.splitext(base)[0]
    for f in frames or []:
        name = str(f.get("name") or "").lower()
        file_ = os.path.basename(str(f.get("file") or "")).lower()
        if base in (name, file_) or stem in (name, os.path.splitext(name)[0], os.path.splitext(file_)[0]):
            return f
    return None


def _percent_box(frame, box):
    left, top, right, bot = (float(v) for v in box[:4])
    return (left / 100.0 * frame["W"], top / 100.0 * frame["H"],
            right / 100.0 * frame["W"], bot / 100.0 * frame["H"])


def _overlap(a, b):
    if a is None or b is None:
        return False
    il, it = max(a[0], b[0]), max(a[1], b[1])
    ir, ib = min(a[2], b[2]), min(a[3], b[3])
    return ir - il > 1.0 and ib - it > 1.0


def _part_box(frame, verts):
    pix, depth = project(frame, verts)
    ok = depth > 0.0
    if not np.any(ok):
        return None
    p = pix[ok]
    return (float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max()))


def _compatible(kind, det_type):
    det = str(det_type or "").lower()
    if kind == "detail":
        return det in ("window", "door", "opening", "arch", "detail")
    if kind == "window":
        return det == "window"
    if kind == "door":
        return det == "door"
    if kind == "opening":
        return det in ("opening", "arch")
    return False


def _index_matches(name, key):
    a = re.sub(r"\.\d{3}$", "", str(name).lower())
    b = str(key).lower().split("/")[-1].replace("-", "_")
    return a == b or a.endswith("_" + b) or b.endswith("_" + a)


def _box_fraction(frame, tris, box):
    width, height = box[2] - box[0], box[3] - box[1]
    if width < 1.0 or height < 1.0:
        return 0.0
    n = 24
    xs = np.linspace(box[0] + 0.5 * width / n, box[2] - 0.5 * width / n, n)
    ys = np.linspace(box[1] + 0.5 * height / n, box[3] - 0.5 * height / n, n)
    uu, vv = np.meshgrid(xs, ys)
    mask = np.zeros(uu.shape, dtype=bool)
    for a, b, c in tris:
        pix, depth = project(frame, np.stack((a, b, c)))
        if np.any(depth <= 0.0):
            continue
        den = ((pix[1, 1] - pix[2, 1]) * (pix[0, 0] - pix[2, 0])
               + (pix[2, 0] - pix[1, 0]) * (pix[0, 1] - pix[2, 1]))
        if abs(float(den)) < 1e-6:
            continue
        u = ((pix[1, 1] - pix[2, 1]) * (uu - pix[2, 0]) + (pix[2, 0] - pix[1, 0]) * (vv - pix[2, 1])) / den
        v = ((pix[2, 1] - pix[0, 1]) * (uu - pix[2, 0]) + (pix[0, 0] - pix[2, 0]) * (vv - pix[2, 1])) / den
        mask |= (u >= -1e-4) & (v >= -1e-4) & (u + v <= 1.0 + 1e-4)
    return float(mask.mean()) if mask.size else 0.0


def evidence_failures(parts, frames, openings, photo_index):
    """A detail needs two photos. An 'opening' the model fills in two photos is a closed front.

    A door or a gate is modelled closed, so a door detection that overlaps the door is evidence, not a failure.
    """
    failures = []
    model_tris = []
    for part in parts:
        if not is_skipped(part["name"], part.get("props")):
            model_tris.extend(iter_tris(part["verts"], part["polys"]))
    for part in parts:
        kind = detail_kind(part["name"], part.get("props"))
        if not kind:
            continue
        hits = set()
        for key, dets in (openings or {}).items():
            fr = frame_by_key(frames, key)
            if fr is None:
                continue
            pbox = _part_box(fr, part["verts"])
            for det in dets or []:
                box = det.get("box")
                if not box or not _compatible(kind, det.get("type")):
                    continue
                if _overlap(pbox, _percent_box(fr, box)):
                    hits.add(key)
                    break
        for key, named in (photo_index or {}).items():
            if key in hits or not isinstance(named, dict):
                continue
            if any(_index_matches(part["name"], nk) for nk in named):
                hits.add(key)
        if len(hits) < 2:
            failures.append("support: {} has evidence in {} photo(s); need 2".format(part["name"], len(hits)))
    filled = 0
    for key, dets in (openings or {}).items():
        fr = frame_by_key(frames, key)
        if fr is None:
            continue
        for det in dets or []:
            if str(det.get("type") or "").lower() != "opening" or not det.get("box"):
                continue
            box = _percent_box(fr, det["box"])
            if (box[2] - box[0]) * (box[3] - box[1]) < OPEN_MIN_PX:
                continue
            if _box_fraction(fr, model_tris, box) >= OPEN_FILL:
                filled += 1
                break
    if filled >= 2:
        failures.append("support: open front filled by the model in {} photos".format(filled))
    return failures


def evidence(parts, frames=None, openings=None, index=None):
    """'support: ...' lines. parts: [{"name", "verts", "polys", "props"}]; the others are files, None when there is none."""
    use = [p for p in parts or [] if not is_skipped(p["name"], p.get("props"))]
    return evidence_failures(use, load_frames(frames) if frames else [], load_openings(openings) if openings else {},
                             load_index(index) if index else {})
