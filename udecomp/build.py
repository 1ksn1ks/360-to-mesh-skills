"""Stage 6: card.json -> closed, 2-manifold, outward solids (research note section 16.3).

    res = build_card(card, points={"p3": P3})   # points only for `mesh` parts (part_points.npz from the CLI)
    res = build_card(card, points, remesher=blender_quadriflow(blender))   # optional QuadriFlow of the wraps
    res["solids"]      # [{"name", "parts", "V", "F", "face_part", "report"}], world coordinates, float64
    res["joins"]       # what every join did: overlap / welded (moved_m) / not welded (gap_m) / subtract
    files = export(res, out_dir)                # model.obj + .mtl, model.glb, model.ply, build.json

Every solid comes from manifold3d (Apache-2.0), which is imported here lazily: `import udecomp.build` works
with numpy + scipy alone, and only building needs `pip install manifold3d`. Tolerances come from the card (sigma_bar,
the 3 sigma_bar contact rule of card.TOUCH_K) or from the points (spacing); the grid cap is a compute budget.
Every emitted solid passes meshio.mesh_report (0 boundary edges, 0 non-manifold edges, every shell's volume > 0),
or the build stops with BuildError and nothing is written.
"""
import json
import math
import time
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from . import card as CD
from . import meshio
from .models import Array, Extrusion, Loft, Prism, Revolve, Sweep, basis, rotation, signed_distance, unit

MIN_SEGMENTS = 6               # a round part never collapses into a sheet (section 16.3)
MAX_SEGMENTS = 1024
WRAP_DILATE = 3.0              # r_out = 3 e: gaps up to 6 point spacings are bridged
GRID_BUDGET = 8_000_000        # wrap grid nodes (compute budget; e grows above it and is reported)
SAMPLE_BUDGET = 400_000        # surface samples for a fallback wrap of an analytic part (compute budget)
PAIR_BUDGET = 40_000_000       # vertex x triangle pairs for the weld direction (compute budget)
DEFAULT_MATERIAL = {"base_color_srgb": [0.8, 0.8, 0.8], "roughness": 0.5, "metallic": 0.0,
                    "colour_source": "none (no point colours)", "pbr_source": "default, not measured"}


class BuildError(Exception):
    pass


def _m3d():
    try:
        import manifold3d
    except ImportError as e:
        raise BuildError("manifold3d is not installed; the builder needs it: pip install manifold3d "
                         "(Apache-2.0, optional dependency of udecomp)") from e
    return manifold3d


# ----------------------------------------------------------------------------- card -> models

def _finite(x, path="params"):
    if isinstance(x, dict):
        for k, v in x.items():
            _finite(v, f"{path}.{k}")
    elif isinstance(x, (list, tuple)):
        for i, v in enumerate(x):
            _finite(v, f"{path}[{i}]")
    elif isinstance(x, bool) or x is None or isinstance(x, str):
        return
    elif isinstance(x, (int, float)):
        if not math.isfinite(x):
            raise BuildError(f"{path} is not finite")
    else:
        raise BuildError(f"{path} has an unexpected value {x!r}")


def _vec(p, key, n=3):
    try:
        v = np.asarray(p[key], float)
    except (KeyError, TypeError, ValueError) as e:
        raise BuildError(f"missing or bad '{key}'") from e
    if v.shape[-1:] != (n,) or not np.all(np.isfinite(v)):
        raise BuildError(f"'{key}' must hold finite {n}-vectors")
    return v


def model_from_params(family, p):
    """The model a card part describes: the exact inverse of models.*.params(). None for `mesh`."""
    if not isinstance(p, dict):
        raise BuildError("params must be an object")
    p = {k: v for k, v in p.items()}
    if p.get("N") == "inf":
        p["N"] = 0
    _finite({k: v for k, v in p.items() if k not in ("source", "outline_type", "kind", "curve")})
    if family == "prism":
        size = _vec(p, "size")
        return Prism(_vec(p, "center"), size, np.asarray(p["axes"], float).T)
    if family == "extrusion":
        kind = p.get("outline_type")
        if kind == "polygon":
            outline = np.asarray(p.get("outline"), float)
            if outline.ndim != 2 or outline.shape[1] != 2 or len(outline) < 3:
                raise BuildError("polygon outline needs >= 3 (u, v) vertices")
        elif kind == "circle":
            outline = float(p.get("radius"))
        elif kind == "ellipse":
            outline = tuple(float(x) for x in p.get("semi_axes"))
        else:
            raise BuildError(f"unknown outline_type {kind!r}")
        return Extrusion(_vec(p, "origin"), _vec(p, "direction"), _vec(p, "u"), float(p["length"]), kind, outline,
                         p.get("unobserved_edges", ()))
    if family == "ngon_revolve":
        prof = p.get("profile") or []
        if len(prof) < 2:
            raise BuildError("revolve profile needs >= 2 nodes")
        z = [float(q["z"]) for q in prof]
        R = [float(q["R"]) for q in prof]
        return Revolve(_vec(p, "axis_point"), _vec(p, "axis_dir"), z, R, int(p.get("N", 0)), p.get("theta0", 0.0),
                       frame=(_vec(p, "frame_e1"), None) if "frame_e1" in p else None,
                       segments=p.get("profile_segments"))
    if family == "sweep":
        if p.get("curve", "helix") != "helix":
            raise BuildError(f"sweep curve {p.get('curve')!r} is not built yet")
        return Sweep(_vec(p, "axis_point"), _vec(p, "axis_dir"), float(p["radius"]), float(p["pitch"]),
                     float(p["phase"]), float(p["z0"]), float(p["z1"]), float(p["profile"]["radius"]),
                     frame=(_vec(p, "frame_e1"), None) if "frame_e1" in p else None)
    if family == "loft":
        r = np.asarray(p["sections"], float)
        if r.ndim != 2 or r.shape[0] < 2 or r.shape[1] < 3:
            raise BuildError("loft needs >= 2 sections of >= 3 azimuths")
        return Loft(_vec(p, "axis_point"), _vec(p, "axis_dir"), np.asarray(p["z"], float), r,
                    frame=(_vec(p, "frame_e1"), None) if "frame_e1" in p else None)
    if family == "array":
        base = p.get("base") or {}
        if base.get("family") in (None, "array", "mesh"):
            raise BuildError("array base must be an analytic family")
        bm = model_from_params(base["family"], base.get("params"))
        count = int(p["count"])
        present = np.ones(count, bool)
        for j in p.get("missing", []):
            present[int(j)] = False
        if p.get("kind") == "translate":
            return Array(bm, count, generator=_vec(p, "generator"), present=present, start=int(p.get("start", 0)))
        return Array(bm, count, axis_point=_vec(p, "axis_point"), axis_dir=_vec(p, "axis_dir"),
                     angle=float(p["angle"]), present=present, start=int(p.get("start", 0)))
    if family == "mesh":
        return None
    raise BuildError(f"family {family!r} cannot be built (no model)")


# ----------------------------------------------------------------------------- tessellation

def n_segments(radius, tol):
    """Segments of a full circle so that the chord leaves the circle by at most tol: n >= pi / acos(1 - tol / R)."""
    if not radius > tol:
        return MIN_SEGMENTS
    return int(min(MAX_SEGMENTS, max(MIN_SEGMENTS, math.ceil(math.pi / math.acos(1.0 - tol / radius)))))


def _affine(cols, t):
    M = np.zeros((3, 4))
    M[:, :3] = np.asarray(cols, float)
    M[:, 3] = np.asarray(t, float)
    return M


def _from_arrays(m3d, V, F):
    """Manifold from a closed triangle mesh (float64); flipped when its signed volume is negative."""
    V = np.ascontiguousarray(V, np.float64)
    F = np.ascontiguousarray(F, np.uint64)
    sol = m3d.Manifold(m3d.Mesh64(vert_properties=V, tri_verts=F))
    if sol.volume() < 0:
        sol = m3d.Manifold(m3d.Mesh64(vert_properties=V, tri_verts=np.ascontiguousarray(F[:, ::-1])))
    return sol


def _tube_mesh(C, T, d, rad, m):
    """Closed tube along the polyline C (tangents T): rings of m vertices, both ends capped."""
    n = len(C)
    a = np.cross(T, d)
    bad = np.linalg.norm(a, axis=1) < 1e-9
    if bad.any():
        a[bad] = np.array([basis(t)[0] for t in T[bad]])
    a = unit(a)
    b = np.cross(T, a)
    ph = 2 * math.pi * np.arange(m) / m
    ring = C[:, None, :] + rad * (np.cos(ph)[None, :, None] * a[:, None, :] + np.sin(ph)[None, :, None] * b[:, None, :])
    V = np.concatenate([ring.reshape(-1, 3), C[:1], C[-1:]])
    F = []
    i = np.arange(n - 1)[:, None]
    j = np.arange(m)[None, :]
    v00, v01 = i * m + j, i * m + (j + 1) % m
    v10, v11 = v00 + m, v01 + m
    F.append(np.stack([v00, v11, v10], -1).reshape(-1, 3))     # ring turns counter-clockwise about T (a x b = T)
    F.append(np.stack([v00, v01, v11], -1).reshape(-1, 3))
    c0, c1 = n * m, n * m + 1
    jj = np.arange(m)
    F.append(np.stack([np.full(m, c0), (jj + 1) % m, jj], -1))
    F.append(np.stack([np.full(m, c1), (n - 1) * m + jj, (n - 1) * m + (jj + 1) % m], -1))
    return V, np.concatenate(F)


def _loft_mesh(model, tol):
    """Rings at the K section heights, azimuths upsampled so chords stay within tol (bilinear radii, as in the
    model); an end ring of zero radius becomes an apex."""
    M = model.M
    rmax = float(model.r.max())
    up = max(1, int(math.ceil(n_segments(rmax, tol) / M)))
    Mu = M * up
    ph = 2 * math.pi * np.arange(Mu) / Mu
    cols = np.arange(Mu) / up
    j0 = np.floor(cols).astype(int) % M
    f = cols - np.floor(cols)
    r = (1 - f)[None, :] * model.r[:, j0] + f[None, :] * model.r[:, (j0 + 1) % M]
    radial = np.cos(ph)[:, None] * model.e1 + np.sin(ph)[:, None] * model.e2
    K = len(model.z)
    eps = 1e-9 * max(1.0, rmax)
    V, rings = [], []
    for k in range(K):
        ctr = model.a + model.z[k] * model.d
        if (k in (0, K - 1)) and r[k].max() <= eps:
            rings.append(("apex", len(V)))
            V.append(ctr)
        else:
            rings.append(("ring", len(V)))
            V.extend(ctr + r[k][:, None] * radial)
    F = []
    jj = np.arange(Mu)
    for k in range(K - 1):
        (ta, a0), (tb, b0) = rings[k], rings[k + 1]
        j1 = (jj + 1) % Mu                                # counter-clockwise about d, so (j, j+1, up) faces out
        if ta == "ring" and tb == "ring":
            F.append(np.stack([a0 + jj, a0 + j1, b0 + j1], -1))
            F.append(np.stack([a0 + jj, b0 + j1, b0 + jj], -1))
        elif ta == "apex" and tb == "ring":
            F.append(np.stack([np.full(Mu, a0), b0 + j1, b0 + jj], -1))
        elif ta == "ring" and tb == "apex":
            F.append(np.stack([a0 + jj, a0 + j1, np.full(Mu, b0)], -1))
        else:
            raise BuildError("loft collapses to a line")
    for k, sgn in ((0, -1), (K - 1, 1)):
        t, s0 = rings[k]
        if t == "ring":
            c = len(V)
            V.append(model.a + model.z[k] * model.d)
            if sgn < 0:
                F.append(np.stack([np.full(Mu, c), s0 + (jj + 1) % Mu, s0 + jj], -1))
            else:
                F.append(np.stack([np.full(Mu, c), s0 + jj, s0 + (jj + 1) % Mu], -1))
    return np.asarray(V, float), np.concatenate(F)


def analytic_solid(m3d, model, tol):
    """manifold3d solid of an analytic model, meshed at the geometric tolerance tol (the card's sigma_bar)."""
    M = m3d.Manifold
    if isinstance(model, Prism):
        A = np.array(model.A, float)
        if np.linalg.det(A) < 0:
            A[:, 2] *= -1                        # a box is symmetric: a right-handed frame builds the same box
        return M.cube(model.size.tolist(), True).transform(_affine(A, model.c))
    if isinstance(model, Extrusion):
        if model.kind == "polygon":
            V2 = np.asarray(model.outline, float)
        else:
            a, b = (model.outline, model.outline) if model.kind == "circle" else model.outline
            n = n_segments(max(a, b), tol)
            th = 2 * math.pi * np.arange(n) / n
            V2 = np.column_stack([a * np.cos(th), b * np.sin(th)])
        cs = m3d.CrossSection([V2])
        return M.extrude(cs, float(model.L)).transform(_affine(np.column_stack([model.u, model.v, model.t]), model.o))
    if isinstance(model, Revolve):
        prof = [(0.0, model.z[0])] + [(float(r), float(z)) for z, r in zip(model.z, model.R)] + [(0.0, model.z[-1])]
        clean = [prof[0]]
        for q in prof[1:]:
            if abs(q[0] - clean[-1][0]) > 1e-12 or abs(q[1] - clean[-1][1]) > 1e-12:
                clean.append(q)
        segs = model.N if model.N else n_segments(float(model.R.max()), tol)
        sol = M.revolve(m3d.CrossSection([np.asarray(clean, float)]), int(segs))
        th = model.theta0
        c1 = math.cos(th) * model.e1 + math.sin(th) * model.e2
        c2 = -math.sin(th) * model.e1 + math.cos(th) * model.e2
        return sol.transform(_affine(np.column_stack([c1, c2, model.d]), model.a))
    if isinstance(model, Sweep):
        # the ring polygon and the centreline step each get half the tolerance; the step is measured on the outer
        # fibre (radius rho + tube), where the two errors add (section 16.5)
        p = model.pitch / (2 * math.pi)
        rho = (model.Rh ** 2 + p ** 2) / max(model.Rh, 1e-12)            # helix radius of curvature
        outer = rho + model.tube
        ds = 2 * rho * math.acos(1.0 - 0.5 * tol / outer) if outer > 0.5 * tol else 0.5 * tol
        L = model._curve(1.0)[2]
        C, T, _ = model._curve(max(min(ds, L / 2), 1e-6))
        V, F = _tube_mesh(C, T, model.d, model.tube, n_segments(model.tube, 0.5 * tol))
        return _from_arrays(m3d, V, F)
    if isinstance(model, Loft):
        V, F = _loft_mesh(model, tol)
        return _from_arrays(m3d, V, F)
    if isinstance(model, Array):
        base = analytic_solid(m3d, model.base, tol)
        members = []
        for j in range(model.count):
            if not model.present[j]:
                continue
            k = j + model.start
            if model.kind == "translate":
                members.append(base.transform(_affine(np.eye(3), k * model.g)))
            else:
                Rm = rotation(model.rd, k * model.angle)
                members.append(base.transform(_affine(Rm, model.ra - Rm @ model.ra)))
        return M.batch_boolean(members, m3d.OpType.Add)
    raise BuildError(f"no solid for {type(model).__name__}")


# ----------------------------------------------------------------------------- watertight wrap (G10)

def spacing(P):
    d, _ = cKDTree(P).query(P, k=2)
    return float(np.median(d[:, 1]))


def wrap_points(P, sigma_bar, h=None, m3d=None, closers=()):
    """Closed, manifold wrap of points (section 16.3): exact dilation by r_out = 3e, enclosed cavities filled,
    the level half a grid step inside the dilated set (surface r_out - e/2 = 2.5e outside the points), manifold3d
    level set, simplify(sigma_bar). closers: analytic models whose interiors count as occupied for the cavity fill
    (a dome open at its base, closed by the tower it sits on); the caller subtracts them. Returns (solid, info)."""
    m3d = m3d or _m3d()
    P = np.asarray(P, float)
    P = P[np.all(np.isfinite(P), axis=1)]
    if len(P) < 4:
        raise BuildError(f"wrap needs >= 4 finite points, got {len(P)}")
    t0 = time.time()
    h = spacing(P) if h is None else float(h)
    e = max(h, float(sigma_bar))
    ext = np.ptp(P, axis=0)
    while True:
        pad = (WRAP_DILATE + 2) * e
        lo = P.min(0) - pad
        shape = np.ceil((ext + 2 * pad) / e).astype(int) + 1
        if int(np.prod(shape)) <= GRID_BUDGET:
            break
        e *= (np.prod(shape) / GRID_BUDGET) ** (1 / 3) * 1.01
    r_out = WRAP_DILATE * e
    occ = np.zeros(shape, bool)
    idx = np.clip(np.rint((P - lo) / e).astype(int), 0, shape - 1)
    occ[idx[:, 0], idx[:, 1], idx[:, 2]] = True
    near = ndimage.distance_transform_edt(~occ, sampling=e) <= r_out + e      # candidate band (snapped points)
    nodes = np.argwhere(near)
    dist, _ = cKDTree(P).query(lo + nodes * e, distance_upper_bound=r_out + e)
    D = np.zeros(shape, bool)
    D[tuple(nodes[dist <= r_out].T)] = True                                   # exact dilation by r_out
    for m in closers:
        flat = np.zeros(D.size, bool)
        step = 1_000_000
        for s in range(0, D.size, step):
            ijk = np.stack(np.unravel_index(np.arange(s, min(s + step, D.size)), shape), axis=1)
            flat[s:s + len(ijk)] = signed_distance(m, lo + ijk * e) <= 0
        D |= flat.reshape(shape)
    n_dil = int(D.sum())
    D = ndimage.binary_fill_holes(D)
    filled = int(D.sum()) - n_dil
    f = (ndimage.distance_transform_edt(D, sampling=e) - ndimage.distance_transform_edt(~D, sampling=e)
         - 0.5 * e)          # level half a step inside D's boundary nodes: an EDT takes only sqrt(n) e, so no node
                             # lies on the surface (ties made voxel-scale handles, section 16.5)
    nx, ny, nz = shape
    fl = f.ravel()
    sy, sx = nz, ny * nz
    x0, y0, z0 = (float(v) for v in lo)

    def sdf(x, y, z):
        gx, gy, gz = (x - x0) / e, (y - y0) / e, (z - z0) / e
        i, j, k = int(gx), int(gy), int(gz)
        if i < 0 or j < 0 or k < 0 or i >= nx - 1 or j >= ny - 1 or k >= nz - 1:
            return -r_out
        tx, ty, tz = gx - i, gy - j, gz - k
        b = i * sx + j * sy + k
        c00 = fl[b] * (1 - tz) + fl[b + 1] * tz
        c01 = fl[b + sy] * (1 - tz) + fl[b + sy + 1] * tz
        c10 = fl[b + sx] * (1 - tz) + fl[b + sx + 1] * tz
        c11 = fl[b + sx + sy] * (1 - tz) + fl[b + sx + sy + 1] * tz
        return float((c00 * (1 - ty) + c01 * ty) * (1 - tx) + (c10 * (1 - ty) + c11 * ty) * tx)

    hi = lo + (shape - 1) * e
    fl = fl.tolist()                                    # python floats: fast scalar indexing in the callback
    sol = m3d.Manifold.level_set(sdf, [*(lo + e), *(hi - e)], e, 0.0)
    if sol.is_empty():
        raise BuildError("wrap produced an empty solid")
    sol = sol.simplify(float(sigma_bar))
    info = {"spacing_h": h, "grid_e": e, "dilate_m": r_out, "offset_m": r_out - 0.5 * e, "grid_shape": shape.tolist(),
            "cavity_filled": bool(filled > 0), "seconds": round(time.time() - t0, 2), "n_points": int(len(P))}
    return sol, info


# ----------------------------------------------------------------------------- wrap completion (section 8)
SUPPORT_K = 3.0                # a fallback's points deeper than 3 sigma_bar inside a locked neighbour are the
                               # neighbour's surface, not the fallback's support


def two_sided_deviation(V1, F1, V2, F2, rng=None):
    """Largest vertex-to-surface distance either way between two meshes (Hausdorff over vertices)."""
    rng = rng or np.random.default_rng(0)
    _, d12, _, _ = _vertex_to_mesh(V1, V2, F2, rng)
    _, d21, _, _ = _vertex_to_mesh(V2, V1, F1, rng)
    return float(max(d12.max(initial=0.0), d21.max(initial=0.0)))


def wrap_part(P, sigma_bar, neighbours=(), neighbour_models=(), remesher=None, m3d=None):
    """Section 8 fallback, steps 2-4: crop the points to the part's own support (not deeper than 3 sigma_bar inside
    a locked neighbour's analytic surface), wrap, optionally remesh (kept only if closed and within sigma_bar of
    the wrap both ways), then subtract the locked neighbours so the fallback closes against their seams instead
    of overlapping them. Returns (solid, info)."""
    m3d = m3d or _m3d()
    P = np.asarray(P, float)
    keep = np.ones(len(P), bool)
    for m in neighbour_models:
        keep &= signed_distance(m, P) >= -SUPPORT_K * sigma_bar
    if keep.sum() < 4:
        raise BuildError(f"fallback has {int(keep.sum())} points outside its locked neighbours")
    sol, info = wrap_points(P[keep], sigma_bar, m3d=m3d, closers=neighbour_models)
    info["support_points"] = int(keep.sum())
    info["cropped_points"] = int((~keep).sum())
    if remesher is not None:
        V, F, _ = _mesh(sol)
        rinfo = {"tool": getattr(remesher, "name", "remesher"), "kept": False}
        try:
            got = remesher(V, F, sigma_bar)
        except Exception as e:  # noqa: BLE001 - an external tool may fail in any way; the wrap stays
            got, rinfo["reason"] = None, f"{type(e).__name__}: {e}"
        if got is not None:
            V2, F2 = np.asarray(got[0], float), np.asarray(got[1], np.int64)
            rep_ = meshio.mesh_report(V2, F2) if len(F2) else {"ok": False}
            if not rep_["ok"]:
                rinfo["reason"] = "remeshed surface is not closed and manifold"
            else:
                dev = two_sided_deviation(V, F, V2, F2)
                rinfo["deviation_m"] = round(dev, 6)
                if dev > sigma_bar:
                    rinfo["reason"] = f"deviation {dev:.4f} m > sigma_bar {sigma_bar:.4f} m"
                else:
                    sol = _from_arrays(m3d, V2, F2)
                    rinfo.update(kept=True, n_faces=int(len(F2)))
        info["remesh"] = rinfo
    if neighbours:
        cut = sol
        for nb in neighbours:
            cut = cut - nb
        if cut.is_empty() or not cut.volume() > 0:
            raise BuildError("fallback lies entirely inside its locked neighbours")
        info["neighbours_subtracted"] = len(neighbours)
        info["removed_m3"] = round(float(sol.volume() - cut.volume()), 6)
        sol = cut
    return sol, info


def blender_quadriflow(blender, script=None, timeout=1800, faces_div=2):
    """A remesher for wrap_part: QuadriFlow (BSD-3-Clause) inside Blender 4.2 LTS, over OBJ files (section 8).
    Blender is an external install; nothing of it is imported or copied."""
    import subprocess
    import tempfile
    script = Path(script) if script else Path(__file__).resolve().parents[1] / "scripts" / "udecomp_quadriflow.py"

    def remesh(V, F, sigma_bar):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "in.obj", Path(d) / "out.obj"
            with open(src, "w", encoding="ascii") as fh:
                fh.write("o wrap\ng wrap\n")
                fh.writelines(f"v {x:.9g} {y:.9g} {z:.9g}\n" for x, y, z in V)
                fh.writelines(f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in F)
            cmd = [str(blender), "--background", "--factory-startup", "--python", str(script), "--",
                   "--in", str(src), "--out", str(dst), "--faces", str(max(len(F) // faces_div, 8))]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if r.returncode != 0 or not dst.exists():
                raise BuildError(f"QuadriFlow failed (exit {r.returncode}): {r.stderr[-400:]}")
            solids, _ = meshio.read_obj(dst)
            if not solids:
                return None
            return solids[0]["V"], solids[0]["F"]

    remesh.name = "quadriflow (Blender)"
    return remesh


# ----------------------------------------------------------------------------- weld

def _closest_on_tris(Q, A, B, C):
    """Closest points on triangles (A, B, C) (m, 3) for each query in Q (n, 3) -> distances (n, m), points."""
    ab, ac = B - A, C - A
    ap = Q[:, None, :] - A[None]
    d1, d2 = (ap * ab).sum(-1), (ap * ac).sum(-1)
    bp = Q[:, None, :] - B[None]
    d3, d4 = (bp * ab).sum(-1), (bp * ac).sum(-1)
    cp = Q[:, None, :] - C[None]
    d5, d6 = (cp * ab).sum(-1), (cp * ac).sum(-1)
    va = d3 * d6 - d5 * d4
    vb = d5 * d2 - d1 * d6
    vc = d1 * d4 - d3 * d2
    den = np.where(np.abs(va + vb + vc) < 1e-300, 1e-300, va + vb + vc)
    v = vb / den
    w = vc / den
    X = A[None] + v[..., None] * ab[None] + w[..., None] * ac[None]
    sel = [(d1 <= 0) & (d2 <= 0), (d3 >= 0) & (d4 <= d3), (d6 >= 0) & (d5 <= d6)]
    X = np.where(sel[0][..., None], A[None], X)
    X = np.where((sel[1] & ~sel[0])[..., None], B[None], X)
    X = np.where((sel[2] & ~sel[0] & ~sel[1])[..., None], C[None], X)
    e_ab = (vc <= 0) & (d1 >= 0) & (d3 <= 0) & ~sel[0] & ~sel[1] & ~sel[2]
    t = d1 / np.where(np.abs(d1 - d3) < 1e-300, 1e-300, d1 - d3)
    X = np.where(e_ab[..., None], A[None] + t[..., None] * ab[None], X)
    e_ac = (vb <= 0) & (d2 >= 0) & (d6 <= 0) & ~sel[0] & ~sel[1] & ~sel[2] & ~e_ab
    t = d2 / np.where(np.abs(d2 - d6) < 1e-300, 1e-300, d2 - d6)
    X = np.where(e_ac[..., None], A[None] + t[..., None] * ac[None], X)
    e_bc = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0) & ~sel[0] & ~sel[1] & ~sel[2] & ~e_ab & ~e_ac
    t = (d4 - d3) / np.where(np.abs((d4 - d3) + (d5 - d6)) < 1e-300, 1e-300, (d4 - d3) + (d5 - d6))
    X = np.where(e_bc[..., None], B[None] + t[..., None] * (C - B)[None], X)
    return np.linalg.norm(X - Q[:, None, :], axis=-1), X


def _vertex_to_mesh(Q, V, F, rng, Qpts=None):
    """Closest points on the surface (V, F) for points Q (or, when Q is an index array, for Qpts[Q]):
    (Q kept, distances, closest points, normals of the closest triangles)."""
    if len(Q) * len(F) > PAIR_BUDGET:
        Q = Q[np.sort(rng.choice(len(Q), max(1, PAIR_BUDGET // len(F)), replace=False))]
    Q = np.asarray(Q)
    QP = Qpts[Q] if Qpts is not None else Q
    A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    dist = np.empty(len(Q))
    X = np.empty((len(Q), 3))
    tri = np.empty(len(Q), np.int64)
    step = max(1, 2_000_000 // max(len(F), 1))
    for s in range(0, len(Q), step):
        d, Xs = _closest_on_tris(QP[s:s + step], A, B, C)
        k = d.argmin(1)
        dist[s:s + step] = d[np.arange(len(k)), k]
        X[s:s + step] = Xs[np.arange(len(k)), k]
        tri[s:s + step] = k
    nrm = unit(np.cross(B - A, C - A))[tri]
    return Q, dist, X, nrm


def _mesh(sol):
    mg = sol.to_mesh64()
    V = np.asarray(mg.vert_properties, float)[:, :3]
    F = np.asarray(mg.tri_verts, np.int64).reshape(-1, 3)
    mf, mt = np.asarray(mg.merge_from_vert, np.int64), np.asarray(mg.merge_to_vert, np.int64)
    if len(mf):
        remap = np.arange(len(V))
        remap[mf] = mt
        F = remap[F]
    return V, F, mg


def weld_bridge(m3d, Asol, Bsol, reach, depth=None):
    """Seam band between two solids a gap apart (section 16.5): the points within `reach` of both solids,
    (A + ball) n (B + ball) by Minkowski dilation, with both clipped first to their common box (grown by 2 reach)
    so the band stays local. reach = gap + depth overlaps each solid by depth (sigma_bar). No part moves, so a part
    held by two parents keeps both seams. Returns (bridge solid or None, info)."""
    M = m3d.Manifold
    a = np.asarray(Asol.bounding_box(), float)
    b = np.asarray(Bsol.bounding_box(), float)
    lo = np.maximum(a[:3], b[:3]) - 2 * reach
    hi = np.minimum(a[3:], b[3:]) + 2 * reach
    if np.any(hi <= lo):
        return None, {"reach_m": round(reach, 6)}
    box = M.cube((hi - lo).tolist()).translate(lo.tolist())
    ball = M.sphere(reach, 8)
    H = (Asol ^ box).minkowski_sum(ball) ^ (Bsol ^ box).minkowski_sum(ball)
    if H.is_empty() or not H.volume() > 0:
        return None, {"reach_m": round(reach, 6)}
    return H, {"reach_m": round(reach, 6), "bridge_m3": round(float(H.volume()), 6)}


# ----------------------------------------------------------------------------- build

def _shells(sol):
    return len(sol.decompose())


def _origin(models, points):
    anchors = [m.anchor() for m in models if m is not None]
    anchors += [np.asarray(P, float).mean(0) for P in points]
    return np.floor(np.median(np.asarray(anchors, float), axis=0)) if anchors else np.zeros(3)


def _shift_params_points(P, O):
    return None if P is None else np.asarray(P, float) - O


def build_card(card, points=None, m3d=None, remesher=None):
    """Build every part, run the joins in build order, check every solid. points: {part id: (n, 3)} for mesh
    parts, which are wrapped after the analytic parts and closed against the analytic parts they are joined to
    (wrap_part); remesher: optional (V, F, sigma_bar) -> (V, F), e.g. blender_quadriflow. Raises BuildError for an
    invalid or unbuildable card, or for a solid that is not watertight."""
    errs = CD.validate_card(card) if isinstance(card, dict) else ["card must be a JSON object"]
    if errs:
        raise BuildError("invalid card: " + "; ".join(errs[:6]))
    m3d = m3d or _m3d()
    points = points or {}
    sb = float(card["sigma_bar"])
    entries = {p["id"]: p for p in card["parts"]}
    order = list(card["build_order"])
    rank = {pid: k for k, pid in enumerate(order)}
    models = {}
    for pid in order:
        p = entries[pid]
        try:
            models[pid] = model_from_params(p["family"], p["params"])
        except BuildError as e:
            raise BuildError(f"part {pid} ({p['family']}): {e}") from None
        except (KeyError, TypeError, ValueError, IndexError) as e:
            raise BuildError(f"part {pid} ({p['family']}): bad params ({e})") from None
        if models[pid] is None and pid not in points:
            raise BuildError(f"part {pid} is a mesh fallback with no points to wrap "
                             "(pass part_points.npz from the CLI)")
    O = _origin(list(models.values()), [points[k] for k in points if k in entries])
    joins = list(card.get("joins", []))
    cutters = {j["b"] for j in joins if j["op"] == "subtract"}
    in_union = {x for j in joins if j["op"] == "union" for x in (j["a"], j["b"])}
    if cutters & in_union:
        raise BuildError(f"cutter part(s) {sorted(cutters & in_union)} also appear in a union join")

    solids, id_of, part_info = {}, {}, {}
    analytic_first = [pid for pid in order if models[pid] is not None] + [pid for pid in order if models[pid] is None]
    for pid in analytic_first:
        mdl = models[pid]
        info = {"family": entries[pid]["family"], "fallback": None}
        if mdl is None:
            nbs = sorted({j["b"] if j["a"] == pid else j["a"] for j in joins
                          if j["op"] == "union" and pid in (j["a"], j["b"])})
            nbs = [q for q in nbs if models[q] is not None and q in solids]
            sol, winfo = wrap_part(_shift_params_points(points[pid], O), sb, [solids[q] for q in nbs],
                                   [models[q].moved(np.eye(3), -O) for q in nbs], remesher=remesher, m3d=m3d)
            winfo["neighbours"] = nbs
            info["wrap"] = winfo
        else:
            mdl = mdl.moved(np.eye(3), -O)
            if not mdl.area() > sb * sb:
                raise BuildError(f"part {pid} is degenerate (area {mdl.area():.3g} m^2 <= sigma_bar^2)")
            sol, why = None, None
            try:
                sol = analytic_solid(m3d, mdl, sb)
                if sol.status() != m3d.Error.NoError or sol.is_empty() or not sol.volume() > 0:
                    why = f"status {sol.status()}, volume {sol.volume():.3g}"
                    sol = None
            except Exception as e:  # noqa: BLE001 - manifold3d raises its own error types; any failure -> wrap
                why = f"{type(e).__name__}: {e}"
                sol = None
            if sol is None:
                h = max(sb, math.sqrt(mdl.area() / SAMPLE_BUDGET))
                X, _ = mdl.sample(h, np.random.default_rng(0))
                sol, winfo = wrap_points(X, sb, h=h, m3d=m3d)
                info.update(fallback="wrap", reason=why, wrap=winfo)
        sol = sol.as_original()
        id_of[sol.original_id()] = pid
        solids[pid] = sol
        part_info[pid] = info

    group_of = {pid: pid for pid in order if pid not in cutters}
    groups = {pid: {"parts": [pid], "solid": solids[pid]} for pid in group_of}
    log = []
    tol_rule = CD.TOUCH_K
    for j in sorted(joins, key=lambda j: (rank[j["b"]], rank[j["a"]])):
        a, b = j["a"], j["b"]
        rec = {"a": a, "b": b, "op": j["op"], "seam": j.get("seam"), "locked": j.get("locked", False)}
        if j["op"] == "subtract":
            ga = group_of[a]
            before = groups[ga]["solid"].volume()
            groups[ga]["solid"] = groups[ga]["solid"] - solids[b]
            rec.update(result="subtract", removed_m3=round(before - groups[ga]["solid"].volume(), 6), joined=True)
            log.append(rec)
            continue
        ga, gb = group_of[a], group_of[b]
        if ga == gb:
            rec.update(result="already joined", joined=True)
            log.append(rec)
            continue
        A, B = groups[ga]["solid"], groups[gb]["solid"]
        tol = float(j.get("tolerance_m") or sb)
        limit = tol_rule * tol
        inter = (A ^ B).volume()
        gap = 0.0 if inter > 0 else A.min_gap(B, 10 * limit)
        rec["gap_m"] = round(gap, 6)
        U, joined = None, False
        if gap == 0:                                     # overlapping or touching: one shell if the union says so
            U = A + B
            joined = _shells(U) < _shells(A) + _shells(B)
            rec.update(result="overlap" if inter > 0 else "touching", overlap_m3=round(inter, 6))
        if not joined and j.get("seam") != "weld":
            rec.update(result="union (no weld)")
        elif not joined:
            if gap > limit:
                rec.update(result="not welded",
                           reason=f"gap {gap:.4f} m > {tol_rule:g} x tolerance {tol:.4f} m (the contact rule)")
            else:
                H, binfo = weld_bridge(m3d, A, B, gap + tol)
                rec.update(binfo)
                if H is None:
                    rec.update(result="not welded", reason="no contact band to bridge")
                else:
                    H = H.as_original()
                    id_of[H.original_id()] = b              # the seam band belongs to the child's faces
                    U2 = A + B + H
                    if _shells(U2) < _shells(A) + _shells(B):
                        U, joined = U2, True
                        rec.update(result="welded")
                    else:
                        rec.update(result="not welded", reason="seam band does not connect the two solids")
        rec["joined"] = bool(joined)
        log.append(rec)
        if joined:
            groups[ga]["solid"] = U
            groups[ga]["parts"] += groups[gb]["parts"]
            for q in groups[gb]["parts"]:
                group_of[q] = ga
            del groups[gb]

    part_names = [pid for pid in order if pid not in cutters]
    pindex = {pid: k for k, pid in enumerate(part_names)}
    out_solids = []
    for k, (gid, g) in enumerate(sorted(groups.items(), key=lambda kv: rank[kv[0]])):
        sol = g["solid"]
        if sol.status() != m3d.Error.NoError or sol.is_empty():
            raise BuildError(f"solid of {g['parts']} is empty or failed ({sol.status()})")
        V, F, mg = _mesh(sol)
        runs = np.asarray(mg.run_index, np.int64) // 3
        rid = np.asarray(mg.run_original_id, np.int64)
        fp = np.full(len(F), -1, np.int64)
        for r in range(len(rid)):
            pid = id_of.get(int(rid[r]))
            fp[runs[r]:runs[r + 1]] = pindex[pid] if pid in pindex else pindex[g["parts"][0]]
        fp[fp < 0] = pindex[g["parts"][0]]
        rep = meshio.mesh_report(V, F)
        if not rep["ok"]:
            raise BuildError(f"solid of {g['parts']} is not watertight and outward: {rep}")
        out_solids.append({"name": f"solid{k}", "parts": list(g["parts"]), "V": V + O, "F": F, "face_part": fp,
                           "report": rep})
    materials = {}
    for pid in part_names:
        m = dict(DEFAULT_MATERIAL)
        m.update(entries[pid].get("material") or {})
        materials[pid] = m
    joins_ok = all(r["joined"] for r in log)
    return {"solids": out_solids, "part_names": part_names, "materials": materials, "parts": part_info,
            "joins": log, "joins_ok": joins_ok, "origin": O.tolist(), "sigma_bar": sb, "cutters": sorted(cutters),
            "ok": all(s["report"]["ok"] for s in out_solids)}


def summary(res):
    """JSON-safe build report (no arrays)."""
    mats = {k: dict(v, base_color_linear=[round(float(x), 6) for x in meshio.srgb_to_linear(
        v.get("base_color_srgb", [0.8] * 3)[:3])]) for k, v in res["materials"].items()}
    return CD.jsonable({
        "schema": "udecomp.build/1", "ok": res["ok"], "joins_ok": res["joins_ok"], "sigma_bar": res["sigma_bar"],
        "origin": res["origin"], "part_names": res["part_names"], "materials": mats, "parts": res["parts"],
        "joins": res["joins"], "cutters": res["cutters"],
        "solids": [{"name": s["name"], "parts": s["parts"], "report": s["report"]} for s in res["solids"]]})


def export(res, out_dir, stem="model", formats=("obj", "glb", "ply")):
    """Write the solids and build.json; every file is written only after every solid passed the check."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    names, mats = res["part_names"], res["materials"]
    if "obj" in formats:
        p, m = meshio.write_obj(out / f"{stem}.obj", res["solids"], names, mats)
        files.update(obj=str(p), mtl=str(m))
    if "glb" in formats:
        meshio.write_glb(out / f"{stem}.glb", res["solids"], names, mats, extras={"udecomp": "build"})
        files["glb"] = str(out / f"{stem}.glb")
    if "ply" in formats:
        meshio.write_ply(out / f"{stem}.ply", res["solids"], names, mats)
        files["ply"] = str(out / f"{stem}.ply")
    rep = summary(res)
    rep["files"] = {k: Path(v).name for k, v in files.items()}
    (out / "build.json").write_text(json.dumps(rep, indent=1, allow_nan=False), encoding="utf-8")
    files["build"] = str(out / "build.json")
    return files
