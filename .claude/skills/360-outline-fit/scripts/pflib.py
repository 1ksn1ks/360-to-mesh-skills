"""pflib.py - shared helpers for the outline-fit scripts (ground.py, bld_sections.py, pf_fit.py,
split_frames.py) and the critic sheet in sbs.py. Library only. numpy (+ the starter toolkit's frame.py for cameras).

Conventions (same as the toolkit): world = Z up, metres; frames.json c2w = camera->world, OpenCV (x right, y down,
z forward); nerfstudio transforms.json is converted by frame.py.
"""
import importlib.util
import json
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLKIT = os.path.normpath(os.path.join(HERE, "..", "..", "360-metric-grid", "scripts"))
if TOOLKIT not in sys.path:
    sys.path.insert(0, TOOLKIT)
from frame import load_frames as _load_frames  # noqa: E402


# ----------------------------------------------------------------------------- cameras
def load_frames(path):
    """{name: frame} with w2c and the image size/intrinsics as plain floats."""
    out = _load_frames(path)
    for f in out.values():
        f["w2c"] = np.linalg.inv(f["c2w"])
        f["W"], f["H"] = int(f["width"]), int(f["height"])
    return out


def proj(f, X):
    """World points (..., 3) -> pixels (..., 2) and depth (...). Pinhole, OpenCV, no distortion."""
    X = np.asarray(X, float)
    pc = X @ f["w2c"][:3, :3].T + f["w2c"][:3, 3]
    z = pc[..., 2]
    zs = np.maximum(z, 1e-6)
    return np.stack([f["fx"] * pc[..., 0] / zs + f["cx"], f["fy"] * pc[..., 1] / zs + f["cy"]], -1), z


# ----------------------------------------------------------------------------- point clouds
def read_ply(path):
    """x, y, z of a PLY point cloud (ascii or binary, any extra vertex properties)."""
    types = {"char": "i1", "uchar": "u1", "int8": "i1", "uint8": "u1", "short": "i2", "ushort": "u2", "int16": "i2",
             "uint16": "u2", "int": "i4", "uint": "u4", "int32": "i4", "uint32": "u4", "float": "f4", "float32": "f4",
             "double": "f8", "float64": "f8"}
    with open(path, "rb") as fh:
        if fh.readline().strip() != b"ply":
            raise ValueError(f"{path}: not a PLY file")
        fmt, n, props, in_vertex = None, 0, [], False
        while True:
            ln = fh.readline().decode("ascii", "replace")
            if not ln:
                raise ValueError(f"{path}: the file ends inside the PLY header")
            ln = ln.strip()
            if ln.startswith("format"):
                fmt = ln.split()[1]
            elif ln.startswith("element"):
                _, name, cnt = ln.split()
                in_vertex = name == "vertex"
                if in_vertex:
                    n = int(cnt)
            elif ln.startswith("property") and in_vertex:
                t = ln.split()
                if t[1] == "list":
                    raise ValueError(f"{path}: list properties in the vertex element are not supported")
                props.append((t[2], types[t[1]]))
            elif ln == "end_header":
                break
        if fmt == "ascii":
            a = np.loadtxt(fh, max_rows=n, ndmin=2)
            idx = [p[0] for p in props]
            return np.stack([a[:, idx.index(k)] for k in "xyz"], 1).astype(float)
        end = "<" if fmt == "binary_little_endian" else ">"
        dt = np.dtype([(nm, end + t) for nm, t in props])
        a = np.frombuffer(fh.read(dt.itemsize * n), dtype=dt, count=n)
        return np.stack([a["x"], a["y"], a["z"]], 1).astype(float)


def load_points(path):
    """N x 3 world points from .npz (xyz / points / first array), .npy (N x >=3), .ply, or .xyz/.txt/.csv."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".npz":
        d = np.load(path)
        key = next((k for k in ("xyz", "points", "pts") if k in d.files), d.files[0])
        a = d[key]
    elif ext == ".npy":
        a = np.load(path, mmap_mode="r")
    elif ext == ".ply":
        a = read_ply(path)
    else:
        a = np.loadtxt(path, delimiter="," if ext == ".csv" else None, usecols=(0, 1, 2), ndmin=2)
    a = np.asarray(a[:, :3], dtype=float)
    return a[np.isfinite(a).all(1)]


# ----------------------------------------------------------------------------- ground
def load_ground(path):
    if not path:
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def ground_z(G, x, y):
    """Local ground plane from ground.json (ground.py): z = a + bx (x - cx) + by (y - cy). G None -> 0."""
    if G is None:
        return np.zeros(np.broadcast(np.asarray(x), np.asarray(y)).shape) if np.ndim(x) else 0.0
    cx, cy = G["center"]
    return G["a"] + G["bx"] * (np.asarray(x) - cx) + G["by"] * (np.asarray(y) - cy)


class Terrain:
    """Height of the ground at x, y (arrays) from terrain/dem.npz (terrain_dtm.py; NaN outside its data), a ground.json
    plane (ground.py), or one height."""

    def __init__(self, source):
        self.cell = self.dem = None
        if isinstance(source, (int, float)):
            self.plane = {"center": (0.0, 0.0), "a": float(source), "bx": 0.0, "by": 0.0}
        elif str(source).lower().endswith(".json"):
            self.plane = load_ground(source)
        else:
            with np.load(source) as z:
                self.dem = np.asarray(z["dem"], float)
                self.cell, self.x0, self.y0 = (float(z[k]) for k in ("G", "x0", "y0"))

    def __call__(self, x, y):
        if self.dem is None:
            return ground_z(self.plane, x, y)
        u, v = (x - self.x0) / self.cell - 0.5, (y - self.y0) / self.cell - 0.5          # cell centres
        ny, nx = self.dem.shape
        i, j = np.clip(np.floor(u), 0, nx - 2).astype(int), np.clip(np.floor(v), 0, ny - 2).astype(int)
        r, s, d = u - i, v - j, self.dem
        z = (1 - s) * ((1 - r) * d[j, i] + r * d[j, i + 1]) + s * ((1 - r) * d[j + 1, i] + r * d[j + 1, i + 1])
        return np.where((u >= 0) & (v >= 0) & (u <= nx - 1) & (v <= ny - 1), z, np.nan)


# ----------------------------------------------------------------------------- parametric models
class ModelError(ValueError):
    """A parametric model file that does not follow model-format.md. A normal exception, so a caller's
    `except Exception` guard catches it; script entry points turn it into exit status 1 with the same message
    (docs/research/detail-levels-systemexit.md)."""


CURVE_SEP = "~"          # pieces of a curved edge: <edge name>~000, ~001, ...


def curve_of(name):
    """the edge a piece belongs to; a straight edge is its own."""
    return str(name).split(CURVE_SEP, 1)[0]


def expand_edges(E):
    """Edges as straight pieces (name, group, A, B). A curved edge is given as (name, group, N x 3 points)."""
    if all(len(e) == 4 for e in E):
        return E
    out = []
    for e in E:
        if len(e) == 4:
            out.append(e)
            continue
        if len(e) != 3:
            raise ModelError(f"edge {e[0] if e else '?'}: give (name, group, A, B) or (name, group, N x 3 points)")
        p = np.asarray(e[2], float)
        if p.ndim != 2 or p.shape[1] != 3 or len(p) < 2 or not np.isfinite(p).all():
            raise ModelError(f"curved edge '{e[0]}': needs at least 2 finite 3D points, got shape {p.shape}")
        out += [(f"{e[0]}{CURVE_SEP}{k:03d}", e[1], p[k], p[k + 1]) for k in range(len(p) - 1)]
    return out


def _wrap_curves(M):
    """build, view_edges and part_of as every script here reads them: straight pieces, parts by the edge's name."""
    build, part_of = M.build, M.part_of

    def build_(P):
        F, E = build(P)
        return F, expand_edges(E)
    M.build, M.part_of = build_, lambda name: part_of(curve_of(name))
    if hasattr(M, "view_edges"):
        view = M.view_edges
        M.view_edges = lambda P, C, f: expand_edges(view(P, C, f))


PIN = 0.005              # half width of a pinned parameter's bounds (model-format.md: 1-2 % apart)


def _apply_thin_widths(M, path):
    """THIN_WIDTHS = {param: ("<part>.thin.json", "radius" or "width")}: sizes measured by thin_width.py. The start
    value becomes the measurement. With pin_width the bounds close to +-0.5 %, whatever the model file says, so the
    fit moves only the axis (docs/research/thin-curved-tools.md). M.PINNED = {param: value}."""
    M.PINNED = {}
    want = getattr(M, "THIN_WIDTHS", None) or {}
    if not want:
        return
    M.X0, M.LO, M.HI = (np.array(v, float) for v in (M.X0, M.LO, M.HI))
    for name, spec in want.items():
        if name not in list(M.NAMES):
            raise ModelError(f"{path}: THIN_WIDTHS names '{name}', which is not a parameter")
        if not isinstance(spec, (tuple, list)) or len(spec) != 2 or spec[1] not in ("radius", "width"):
            raise ModelError(f"{path}: THIN_WIDTHS['{name}'] must be (json file, 'radius' or 'width')")
        fp = os.path.join(os.path.dirname(os.path.abspath(path)), spec[0])
        try:
            with open(fp, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ModelError(f"{path}: THIN_WIDTHS['{name}']: cannot read {fp} ({exc}); run thin_width.py first")
        v = doc.get(spec[1] + "_m")
        if doc.get("status") != "ok" or not isinstance(v, (int, float)) or not v > 0:
            raise ModelError(f"{path}: THIN_WIDTHS['{name}']: {fp} holds no valid measurement (status "
                             f"{doc.get('status')!r}); a thin width is measured, never fitted from a guess")
        i = list(M.NAMES).index(name)
        M.X0[i] = v
        if doc.get("pin_width", True):
            M.LO[i], M.HI[i] = v * (1 - PIN), v * (1 + PIN)
            M.PINNED[name] = float(v)
        elif not M.LO[i] <= v <= M.HI[i]:
            raise ModelError(f"{path}: the measured {spec[1]} {v:.4f} m of '{name}' is outside its bounds "
                             f"{M.LO[i]:g}..{M.HI[i]:g}; correct the bounds")


def load_model(path):
    """Import a parametric outline model (see 360-outline-fit/references/model-format.md) and fill optional defaults."""
    spec = importlib.util.spec_from_file_location("pf_model", os.path.abspath(path))
    M = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(M)
    if hasattr(M, "PARAMS") and not hasattr(M, "NAMES"):
        M.NAMES = [p[0] for p in M.PARAMS]
        M.X0 = np.array([p[1] for p in M.PARAMS], float)
        M.LO = np.array([p[2] for p in M.PARAMS], float)
        M.HI = np.array([p[3] for p in M.PARAMS], float)
    for k in ("NAMES", "X0", "LO", "HI", "build", "pose"):
        if not hasattr(M, k):
            raise ModelError(f"{path}: the model must define {k} (or PARAMS = [(name, init, lo, hi), ...])")
    if not hasattr(M, "todict"):
        M.todict = lambda x: dict(zip(M.NAMES, x))
    if not hasattr(M, "part_of"):
        M.part_of = lambda name: name.split("_")[0]
    defaults = {"GROUP_W": {}, "NO_SCORE_GROUPS": {"ground"}, "EVIDENCE_ONLY": (), "PRIORS": [], "VIEW_PREFIXES": (),
                "OCCLUDERS": []}
    for k, v in defaults.items():
        if not hasattr(M, k):
            setattr(M, k, v)
    M.EVIDENCE_ONLY = tuple(M.EVIDENCE_ONLY)
    _wrap_curves(M)
    _apply_thin_widths(M, path)
    return M


_TILT_RX = re.compile(r"(^|_)(tilt|roll|lean|skew|tip)(_|\d|$)", re.I)
_SIDES = ({"s", "n"}, {"e", "w"}, {"l", "r"}, {"left", "right"}, {"front", "back"})
_SIDE_RX = re.compile(r"^(.+?)_?(s|n|e|w|l|r|left|right|front|back)$", re.I)


def model_lint(M):
    """Problems that make a fit build what no builder builds, or [] (pf_fit.py refuses to fit until they are gone).

    * a FREE tilt / roll / lean / skew parameter: walls are plumb and ridges level; ground slope comes from ground.py
    * two FREE parameters that differ only by a side (ov_S / ov_N, pitch_l / pitch_r, hv_front / hv_back): fitted
      apart, they drift and the roof comes out lopsided; tie them into one parameter
    A real exception, seen in the photos, is declared in the model: ASYMMETRIC = {"ov_N": "lower over the open bay,
    frames 18 and 77"} (key = the parameter, or its name without the side). Pinned parameters (lo/hi within 2 %) are
    measured values, not free, and never count (a pin at
    zero: lo/hi within 0.01).
    """
    allow = {str(k).lower() for k in getattr(M, "ASYMMETRIC", {}) or {}}
    span = np.asarray(M.HI, float) - np.asarray(M.LO, float)
    ref = np.maximum(np.maximum(np.abs(M.LO), np.abs(M.HI)), 1e-3)
    free = {n for n, sp, r in zip(M.NAMES, span, ref) if sp > max(0.02 * r, 0.01)}   # 0.01: a pin at zero
    out = []
    for n in M.NAMES:
        if n in free and _TILT_RX.search(n) and n.lower() not in allow:
            out.append(f"free parameter '{n}': walls are plumb and ridges level, so a building has no tilt/roll/lean; "
                       f"pin it to 0 (ground slope belongs in ground.json), or declare ASYMMETRIC['{n}'] with the photo "
                       f"reason")
    groups = {}
    for n in free:
        m = _SIDE_RX.match(n)
        if m:
            groups.setdefault(m.group(1).rstrip("_").lower(), {})[m.group(2).lower()] = n
    for base, sides in sorted(groups.items()):
        for pair in _SIDES:
            if pair <= set(sides):
                a, b = (sides[k] for k in sorted(pair))
                if not ({a.lower(), b.lower(), base} & allow):
                    out.append(f"'{a}' and '{b}' are fitted apart: one value for both sides (a symmetric roof has one "
                               f"pitch and one overhang), or declare ASYMMETRIC['{base}'] with the photo reason")
    return out


def model_world(M, P):
    """faces [(name, Nx3 world)], edges {name: (group, A world, B world)}, R, T."""
    F, E = M.build(P)
    R, T = M.pose(P)
    Fw = [(nm, np.asarray(v, float) @ R.T + T) for nm, v in F]
    Ew = {nm: (g, np.asarray(A, float) @ R.T + T, np.asarray(B, float) @ R.T + T) for nm, g, A, B in E}
    return Fw, Ew, R, T


def load_params(M, path):
    """params.json written by pf_fit.py -> full parameter dict (model defaults for missing names)."""
    P = M.todict(M.X0)
    if path:
        with open(path, "r", encoding="utf-8") as fh:
            P.update(json.load(fh)["P"])
    return P


def convex_hull_2d(pts):
    """Counter-clockwise convex hull (monotone chain) of N x 2 points."""
    p = sorted(set(map(tuple, np.round(np.asarray(pts, float), 6))))
    if len(p) < 3:
        return np.array(p)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, hi = [], []
    for q in p:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], q) <= 0:
            lo.pop()
        lo.append(q)
    for q in reversed(p):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], q) <= 0:
            hi.pop()
        hi.append(q)
    return np.array(lo[:-1] + hi[:-1])


def in_convex(hull, xy, grow=0.0):
    """points xy (N x 2) inside the CCW convex polygon hull, grown outward by `grow` metres."""
    xy = np.asarray(xy, float)
    ok = np.ones(len(xy), bool)
    for i in range(len(hull)):
        a, b = hull[i], hull[(i + 1) % len(hull)]
        e = b - a
        n = np.array([e[1], -e[0]]) / (np.linalg.norm(e) + 1e-12)          # outward normal of a CCW polygon
        ok &= (xy - a) @ n <= grow
    return ok
