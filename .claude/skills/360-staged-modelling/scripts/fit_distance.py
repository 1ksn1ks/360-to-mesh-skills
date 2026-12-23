#!/usr/bin/env python3
"""Is the .blend the model that was fitted? The edges that the photos show, against the .blend.

pf_fit scores model.py in the photos; the gate looks at the .blend. Without this check a part can move in Blender and keep
the fit's PASS. mesh_check.py --fit <folder> runs it inside Blender (numpy only, no bpy here).

Input: params.json, corners.json, faces.json and metrics.json of the fit folders (work/planefit/<id>/, or in the object's
own folder) and of the folders in them (<part>/). Each part is compared with the newest fit that scores it, the one that
parts_gate.py judges.

Only a measured edge counts: the median over the photos that show it is at most EDGE_PX, and two of the photos within that
limit look at it from planes at least MIN_ANGLE_DEG apart. Two of twelve photos agree by luck, and two photos from one place
are one observation: they do not place an edge in space. Where no photo shows an edge, the fit only guessed (the far side of
a building). A part without a measured edge whose outline is measured in the same way (a dome) uses its face corners. A part
that the photos do not measure is not compared, and a note says so.

A measured edge must be an edge of the .blend, within the limit:
  * each fitted face that meets in it is there with its own direction (a wall corner: both walls);
  * where a fitted face ends in it (a roof border), an object with that direction ends there too, unless the fit goes on in
    another face, or the fit hides the place beyond from the photos (a small roof may run on inside a bigger one).
"Near some surface" is not enough: a part built too long still has its surface under the fitted edge.

Limit = 2 % of the object's longest side, at most 0.20 m: the accuracy this repo states for its models. A part fails when
its missing edges add up to the length line_edges.py counts as a real line (1 m, or 10 % of the longest side when that is
longer), capped at half of the part's measured edge length so a small part can fail too. With face corners, more than half
of them off fails. Not found here: extra .blend geometry that no fit contains, and a side that no photo shows.
Research: docs/research/honest-checks.md (B1).
"""
import collections
import json
import os

import numpy as np

import support

LIMIT_FRAC, LIMIT_MAX_M = 0.02, 0.20
MIN_LENGTH_M, LENGTH_FRAC = 1.0, 0.10
EDGE_PX = 4.0                       # pf_fit's edge limit
MIN_ANGLE_DEG = 15.0                # line_edges.PARALLEL_DEG: viewing planes that cross at less do not place a line
SAME_FACE_DEG = 25.0                # line_edges.CREASE_DEG: faces that turn by less make no edge
CURVE_SEP = "~"                     # pflib: a curved edge is stored in pieces <name>~000, <name>~001, ...
FRESH_SLACK_S = 5.0
STAMP = "_written_at"               # metrics_file.STAMP

# edges {part: [(name, a, b, cameras that show it)]}: the measured ones. points {part: [corners of one face]}: parts measured
# without an edge. faces {part: [(name, corners)]}. unseen: parts the photos do not measure. problems: folders not read, why
Fit = collections.namedtuple("Fit", "edges points faces unseen problems")
Folder = collections.namedtuple("Folder", "when scored parts edges points faces problem")   # one fit folder as it was read
Face = collections.namedtuple("Face", "name corners tris normal")


def _json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _measured(frames, kind, name, view):
    """The cameras that place it, None when the photos do not: the median over the photos that show it is at most EDGE_PX,
    and two of the photos within that limit look from MIN_ANGLE_DEG apart. kind "edges" ({name: median px}, view = normal of
    the plane through the camera and the edge) or "parts" ({name: [median px, ...]}, view = direction to the part)."""
    got = [((f.get(kind) or {}).get(name), f["cam"]) for f in frames]
    got = [(float(v[0] if isinstance(v, list) else v), np.asarray(c, float)) for v, c in got if v is not None]
    if not got or np.median([px for px, _c in got]) > EDGE_PX:
        return None
    cams = np.array([c for px, c in got if px <= EDGE_PX])
    N = np.array([view(c) for c in cams])
    N = N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
    cos = N @ N.T if kind == "parts" else np.abs(N @ N.T)
    return cams if cos.min() <= np.cos(np.radians(MIN_ANGLE_DEG)) else None


def _read(folder):
    """The Folder, None when no fit is there. Part names are in lower case."""
    params = os.path.join(folder, "params.json")
    if not any(os.path.isfile(os.path.join(folder, n)) for n in ("params.json", "metrics.json")):
        return None
    docs = {}
    for name in ("params.json", "corners.json", "faces.json", "metrics.json"):
        path = os.path.join(folder, name)
        docs[name] = _json(path)
        if not isinstance(docs[name], dict) or not docs[name]:
            return Folder(0.0, set(), set(), {}, {}, {}, f"no readable {name} in {folder}")
        if os.path.getmtime(path) < os.path.getmtime(params) - FRESH_SLACK_S:
            return Folder(0.0, set(), set(), {}, {}, {}, f"{path} is older than params.json")
    corners = docs["corners.json"]
    frames = [f for f in docs["metrics.json"].values() if isinstance(f, dict) and "pass" in f]
    if not all("part" in e for e in corners.values()) or not all("cam" in f for f in frames):
        return Folder(0.0, set(), set(), {}, {}, {}, f"the fit in {folder} was scored by an older pf_fit")
    edges, points, faces, names = {}, {}, {}, {}
    for name, e in corners.items():
        base, part, a, b = name.split(CURVE_SEP)[0], str(e["part"]), np.asarray(e["a"], float), np.asarray(e["b"], float)
        names[part] = part.lower()
        cams = _measured(frames, "edges", base, lambda cam: np.cross(a - cam, b - cam))
        if cams is not None:
            edges.setdefault(part.lower(), []).append((base, a, b, cams))
    for name, part, verts in docs["faces.json"].get("faces") or []:
        names[str(part)] = str(part).lower()
        faces.setdefault(str(part).lower(), []).append((str(name), np.asarray(verts, float).reshape(-1, 3)))
    for part, low in names.items():
        if low in faces and low not in edges:
            centre = np.vstack([v for _n, v in faces[low]]).mean(0)
            if _measured(frames, "parts", part, lambda cam: centre - cam) is not None:
                points[low] = [v for _n, v in faces[low]]
    when = docs["metrics.json"].get(STAMP) or os.path.getmtime(os.path.join(folder, "metrics.json"))
    scored = {str(part).lower() for f in frames for part in f.get("parts") or {}}
    return Folder(float(when), scored, set(names.values()), edges, points, faces, None)


def load(folders):
    """The Fit of the fit folders and the folders in them, each part from the newest one that scores it. Empty without one."""
    every = []
    for d in map(os.path.abspath, folders):
        every += [d] + [os.path.join(d, n) for n in sorted(os.listdir(d))] if os.path.isdir(d) else []
    got = [f for f in map(_read, sorted({d for d in every if os.path.isdir(d)})) if f is not None]
    best = {}
    for f in sorted(got, key=lambda f: f.when):
        for part in sorted(f.parts):
            if part in f.scored or part not in best or part not in best[part].scored:
                best[part] = f
    edges, points, faces = ({p: getattr(f, kind)[p] for p, f in best.items() if p in getattr(f, kind)}
                            for kind in ("edges", "points", "faces"))
    return Fit(edges, points, faces, sorted(set(best) - set(edges) - set(points)), [f.problem for f in got if f.problem])


def _normals(T):
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def _face(name, V):
    n = np.cross(V, np.roll(V, -1, axis=0)).sum(0)                       # Newell: outward sides follow the corner order
    return Face(name, V, np.array([V[[0, i, i + 1]] for i in range(1, len(V) - 1)]).reshape(-1, 3, 3),
                n / max(np.linalg.norm(n), 1e-12))


def _side(face, mid, d, tol):
    """The direction out of the face at the side that holds the point mid of an edge along d, None inside the face."""
    for u, v in zip(face.corners, np.roll(face.corners, -1, axis=0)):
        size = np.linalg.norm(v - u)
        w = (v - u) / max(size, 1e-12)
        t = (mid - u) @ w
        if abs(w @ d) >= np.cos(np.radians(SAME_FACE_DEG)) and 0 <= t <= size and np.linalg.norm(mid - u - t * w) <= tol:
            return np.cross(w, face.normal)
    return None


def _hidden(cam, q, T):
    """True when one of the triangles T lies between the camera and the point q."""
    d, e1, e2, w = q - cam, T[:, 1] - T[:, 0], T[:, 2] - T[:, 0], cam - T[:, 0]
    h, g = np.cross(d, e2), np.cross(w, e1)
    det = np.einsum("ij,ij->i", e1, h)
    det = np.where(np.abs(det) < 1e-12, np.inf, det)                     # seen edge-on: it hides nothing
    u, v, t = np.einsum("ij,ij->i", w, h) / det, g @ d / det, np.einsum("ij,ij->i", e2, g) / det
    return bool(((u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0) & (t < 1)).any())


def _missing(edge, faces, fitted, tris, obj, limit):
    """Why the .blend has no such edge within the limit, None when it has one. edge = (name, a, b, cameras); faces: the fitted
    faces around it; fitted: all fitted triangles; tris (n, 3, 3) of the .blend with their object numbers."""
    _name, a, b, cams = edge
    same = np.cos(np.radians(SAME_FACE_DEG))
    near = lambda q, T: support.near_mask(q, list(T), limit)             # noqa: E731
    d = (b - a) / max(np.linalg.norm(b - a), 1e-12)
    n = max(2, int(np.ceil(np.linalg.norm(b - a) / limit)))
    p, mid = a + ((np.arange(n) + 0.5) / n)[:, None] * (b - a), (a + b) / 2
    if near(p, tris).mean() <= 0.5:
        return "no surface there"
    normal, here = _normals(tris), []                                    # here: the fitted faces that meet in the edge
    for f in faces:
        if abs(f.normal @ d) < np.sin(np.radians(SAME_FACE_DEG)) and all(abs(f.normal @ g.normal) < same for g in here) \
                and support.near_mask(mid[None], list(f.tris), limit / 4)[0]:
            here.append(f)
    for f in here:
        alike = np.abs(normal @ f.normal) >= same
        if near(p, tris[alike]).mean() <= 0.5:
            return f"no face like {f.name}"
        out = _side(f, mid, d, limit / 4)
        q = None if out is None else p + 2 * limit * out                 # beyond the limit on either side of the edge
        if q is None or all(_hidden(c, q[n // 2], fitted) for c in cams):
            continue
        fit_ends = ~near(q, [t for g in faces if abs(g.normal @ f.normal) >= same for t in g.tris])
        ends = np.zeros(n, bool)
        for o in np.unique(obj[alike]):
            T = tris[alike & (obj == o)]
            ends |= near(p, T) & ~near(q, T)
        if (fit_ends & ~ends).mean() > 0.5:
            return f"{f.name} goes on past it"
    return None


def check(fit, meshes):
    """(failures, number of parts compared). meshes: {object name: its triangles (n, 3, 3)} of the .blend."""
    used = [np.vstack(e[1:3]) for rows in fit.edges.values() for e in rows] + [v for rows in fit.points.values() for v in rows]
    if not used:
        return [], 0
    P = np.vstack(used)
    longest = float((P.max(0) - P.min(0)).max())
    limit = min(LIMIT_MAX_M, LIMIT_FRAC * longest)
    cut = max(MIN_LENGTH_M, LENGTH_FRAC * longest)
    meshes = [np.asarray(m, float).reshape(-1, 3, 3) for m in meshes.values()]
    tris = np.concatenate([np.zeros((0, 3, 3))] + meshes)
    obj = np.repeat(np.arange(len(meshes)), [len(m) for m in meshes])
    lo, hi = tris.min(1), tris.max(1)
    owner, faces = [], []
    for part, rows in sorted(fit.faces.items()):
        faces += [_face(n, v) for n, v in rows if len(v) >= 3]
        owner += [part] * (len(faces) - len(owner))
    f_lo, f_hi = (np.array([op(f.corners, axis=0) for f in faces]).reshape(-1, 3) for op in (np.min, np.max))
    fitted = np.concatenate([np.zeros((0, 3, 3))] + [f.tris for f in faces])
    fails = []
    for part, rows in sorted(fit.edges.items()):
        size, why = np.array([np.linalg.norm(e[2] - e[1]) for e in rows]), []
        for e in rows:
            p0, p1 = np.minimum(e[1], e[2]) - 3 * limit, np.maximum(e[1], e[2]) + 3 * limit      # all that _missing looks at
            k, m = (np.flatnonzero(np.all((h >= p0) & (g <= p1), axis=1)) for g, h in ((lo, hi), (f_lo, f_hi)))
            m = sorted(m, key=lambda i: owner[i] != part)                # the part's own faces first: the message names them
            why.append(_missing(e, [faces[i] for i in m], fitted, tris[k], obj[k], limit))
        off = np.array([w is not None for w in why])
        if off.any() and size[off].sum() >= min(cut, 0.5 * size.sum()):
            bad = list(collections.OrderedDict((rows[i][0], why[i]) for i in np.flatnonzero(off)).items())
            fails.append(f"fit: part '{part}' of the .blend is not where the photos show it: {size[off].sum():.1f} m of "
                         f"{size.sum():.1f} m measured edges are not there within {limit:.2f} m ("
                         + ", ".join(f"{n}: {w}" for n, w in bad[:4]) + (", ..." if len(bad) > 4 else "")
                         + "). Build it from the fitted numbers (params.json), or fit again")
    for part, rows in sorted(fit.points.items()):
        off = float(np.mean(~support.near_mask(np.vstack(rows), list(tris), limit)))
        if off > 0.5:
            fails.append(f"fit: part '{part}' of the .blend is not where the photos show it: {off:.0%} of its fitted corners "
                         f"are more than {limit:.2f} m from every surface. Build it from the fitted numbers (params.json), "
                         "or fit again")
    return fails, len(set(fit.edges) | set(fit.points))


def report(folders, meshes, early=False):
    """(failures, lines to print) of mesh_check.py. early: a later stage still adds geometry, so a difference is a note."""
    fit = load(folders)
    off, n = check(fit, meshes)
    lines = [f"fit: {n} part(s) compared with the .blend, {len(off)} off"]
    lines += [f"NOTE {x} (the model is not finished)" for x in off if early]
    lines += [f"NOTE fit: .blend against fit not run: {why}: score again with pf_fit.py --eval-only" for why in fit.problems]
    if fit.unseen:
        lines.append(f"NOTE fit: .blend against fit not run for {', '.join(fit.unseen)}: the photos do not place it (most "
                     "photos of an edge within 4 px, from two directions)")
    elif not n and not fit.problems:
        lines.append("NOTE fit: .blend against fit not run: no scored fit")
    return ([] if early else off), lines
