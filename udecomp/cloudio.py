"""Real point clouds for the pipeline (research note section 16.3, "Real-cloud CLI"). numpy + scipy only.

    cl = load_cloud("scan.ply")          # points, normals (estimated when absent), rgb, sigma, sigma_n, info
    cams = load_frames("frames.json")    # [{"C", "R", "fx", "fy", "cx", "cy", "w", "h"}] (OpenCV c2w)
    lines = load_lines("lines.json")     # (L, 2, 3) 3D segments (LIMAP export)

Nothing here is tuned to a case: sigma is the local-plane residual with its degrees-of-freedom correction,
sigma_n a Rayleigh scale or the plane-fit slope error, normals are PCA (Hoppe et al. 1992) oriented along a
minimum spanning tree, seeded where the topmost surface faces the sky (or towards the cameras when given).
"""
import json
import math

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import breadth_first_order, connected_components, minimum_spanning_tree
from scipy.spatial import cKDTree

from . import meshio
from .noise import RAYLEIGH_MEDIAN, poisson_thin

K_NORMAL = 16          # neighbours for PCA normals and the local-plane sigma (Hoppe 1992 uses k of this order)
MIN_POINTS = 50        # segment.MIN_POINTS: fewer points cannot hold one part


class CloudError(ValueError):
    pass


def _unit(v):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n == 0, 1.0, n)


def read_cloud_ply(path):
    """Vertex positions plus optional normals, colour, sigma, sigma_n from an ASCII or binary PLY."""
    try:
        ply = meshio.read_ply(path, only={"vertex"})
    except meshio.PlyError as e:
        raise CloudError(str(e)) from None
    except OSError as e:
        raise CloudError(f"cannot read {path}: {e}") from None
    v = ply["elements"].get("vertex")
    if v is None:
        raise CloudError("PLY has no vertex element")
    for k in ("x", "y", "z"):
        if k not in v:
            raise CloudError(f"PLY vertex element has no '{k}' property")
    P = np.column_stack([np.asarray(v[k], float) for k in ("x", "y", "z")])
    if len(P) < MIN_POINTS:
        raise CloudError(f"cloud has {len(P)} points; at least {MIN_POINTS} are needed")
    if not np.all(np.isfinite(P)):
        raise CloudError(f"cloud has {int((~np.isfinite(P).all(1)).sum())} points with non-finite coordinates")
    if float(np.ptp(P, axis=0).max()) <= 0:
        raise CloudError("all points coincide")
    out = {"points": P, "normals": None, "rgb": None, "sigma": None, "sigma_n": None,
           "info": {"format": ply["format"], "n_read": int(len(P))}}
    if all(k in v for k in ("nx", "ny", "nz")):
        N = np.column_stack([np.asarray(v[k], float) for k in ("nx", "ny", "nz")])
        ok = np.all(np.isfinite(N), axis=1) & (np.linalg.norm(N, axis=1) > 1e-9)
        if ok.mean() > 0.99:
            out["normals"] = _unit(np.where(ok[:, None], N, [0.0, 0.0, 1.0]))
    rgbk = next((ks for ks in (("red", "green", "blue"), ("r", "g", "b"), ("diffuse_red", "diffuse_green",
                                                                          "diffuse_blue")) if all(k in v for k in ks)), None)
    if rgbk:
        C = np.column_stack([np.asarray(v[k], float) for k in rgbk])
        scale = 255.0 if C.max() > 1.0 else 1.0
        if C.max() > 255.0:
            scale = 65535.0
        out["rgb"] = np.clip(C / scale, 0.0, 1.0)
    for k in ("sigma", "sigma_n"):
        if k in v:
            s = np.asarray(v[k], float)
            if np.all(np.isfinite(s)) and np.all(s > 0):
                out[k] = s
    return out


def _knn(P, k):
    k = min(k, len(P))
    tree = cKDTree(P)
    d, nb = tree.query(P, k=k)
    return tree, d, nb


def local_pca(P, nb):
    """Per point: eigenvalues (ascending) and eigenvectors of its neighbourhood covariance (divided by k)."""
    Q = P[nb] - P[nb].mean(1, keepdims=True)
    C = np.einsum("nki,nkj->nij", Q, Q) / nb.shape[1]
    w, V = np.linalg.eigh(C)
    return np.maximum(w, 0.0), V


def orient_normals(P, N, nb, cams=None):
    """Consistent signs. With cameras: towards the nearest camera centre. Without: along the minimum spanning
    tree of the k-NN graph (weight 1 - |n_i . n_j|), seeded per component at its highest point, facing +z."""
    N = N.copy()
    if cams:
        Cc = np.array([c["C"] for c in cams], float)
        _, j = cKDTree(Cc).query(P)
        flip = ((Cc[j] - P) * N).sum(1) < 0
        N[flip] *= -1
        return N, "towards the nearest camera"
    n, k = nb.shape
    I = np.repeat(np.arange(n), k - 1)
    J = nb[:, 1:].reshape(-1)
    w = 1.0 - np.abs((N[I] * N[J]).sum(1)) + 1e-6
    G = coo_matrix((w, (I, J)), shape=(n, n)).tocsr()
    G = G.maximum(G.T)
    T = minimum_spanning_tree(G)
    T = T + T.T
    n_comp, lab = connected_components(T, directed=False)
    for c in range(n_comp):
        idx = np.flatnonzero(lab == c)
        seed = idx[np.argmax(P[idx, 2])]
        if N[seed, 2] < 0:
            N[seed] *= -1
        order, pred = breadth_first_order(T, seed, directed=False, return_predecessors=True)
        for v in order[1:]:
            if N[v] @ N[pred[v]] < 0:
                N[v] *= -1
    return N, "minimum spanning tree, seeded at the top facing +z"


def estimate_sigma(lam, k):
    """Point noise from the smallest local covariance eigenvalue: E[lambda_0] = sigma^2 (k - 3) / k on a plane."""
    return float(np.median(np.sqrt(lam[:, 0] * k / max(k - 3, 1))))


def estimate_sigma_n(N, nb, lam=None, sigma=None, supplied=True):
    """Supplied normals: the angle between neighbouring normals is Rayleigh(sigma_n sqrt 2). PCA normals: the
    slope error of a least-squares plane, sigma / sqrt(k sqrt(lambda_1 lambda_2))."""
    if supplied:
        c = np.clip(np.abs((N * N[nb[:, 1]]).sum(1)), -1.0, 1.0)
        return float(np.median(np.arccos(c)) / (RAYLEIGH_MEDIAN * math.sqrt(2)))
    k = nb.shape[1]
    spread = np.sqrt(np.maximum(lam[:, 1] * lam[:, 2], 1e-30))          # geometric mean in-plane variance
    return float(np.median(sigma / np.sqrt(k * spread)))


def load_frames(path):
    """frames.json (sparse_to_frames.py: {"frames": [{c2w, fx, fy, cx, cy, width, height}]}, OpenCV axes)."""
    try:
        doc = json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        raise CloudError(f"cannot read frames {path}: {e}") from None
    recs = doc.get("frames", doc) if isinstance(doc, dict) else doc
    cams = []
    for r in recs if isinstance(recs, list) else []:
        try:
            M = np.asarray(r["c2w"], float)
            cams.append({"C": M[:3, 3], "R": M[:3, :3], "fx": float(r["fx"]), "fy": float(r.get("fy", r["fx"])),
                         "cx": float(r["cx"]), "cy": float(r["cy"]), "w": int(r["width"]), "h": int(r["height"]),
                         "name": r.get("name"), "file": r.get("file") or r.get("file_path")})
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    if not cams:
        raise CloudError(f"no usable frame in {path} (need c2w, fx, cx, cy, width, height)")
    return cams


def frames_seeing(cams, X):
    """Number of frames whose image contains X in front of the camera (no occlusion test)."""
    n = 0
    for c in cams:
        q = c["R"].T @ (np.asarray(X, float) - c["C"])
        if q[2] <= 0:
            continue
        u, v = c["fx"] * q[0] / q[2] + c["cx"], c["fy"] * q[1] / q[2] + c["cy"]
        n += int(0 <= u < c["w"] and 0 <= v < c["h"])
    return n


def load_lines(path):
    """3D line segments: [[[x, y, z], [x, y, z]], ...] or [{"start": [...], "end": [...]}], or {"lines": ...}."""
    try:
        doc = json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        raise CloudError(f"cannot read lines {path}: {e}") from None
    segs = doc.get("lines", doc) if isinstance(doc, dict) else doc
    out = []
    for s in segs if isinstance(segs, list) else []:
        if isinstance(s, dict):
            s = [s.get("start"), s.get("end")]
        a = np.asarray(s, float)
        if a.shape == (2, 3) and np.all(np.isfinite(a)) and np.linalg.norm(a[1] - a[0]) > 0:
            out.append(a)
    if not out:
        raise CloudError(f"no valid 3D segment in {path}")
    return np.asarray(out)


def thin(P, max_points, rng=None):
    """Poisson-disk thinning to at most max_points (compute budget): radius doubled until it fits."""
    if len(P) <= max_points:
        return np.arange(len(P)), None
    rng = np.random.default_rng(0) if rng is None else rng
    area = float(np.prod(np.sort(np.ptp(P, axis=0))[1:]))           # rough surface scale of the bounding box
    r = math.sqrt(max(area, 1e-12) / max_points)
    while True:
        keep = poisson_thin(P, r, rng)
        if len(keep) <= max_points:
            return keep, r
        r *= 1.25


def load_cloud(path, cams=None, max_points=200_000, sigma=None):
    """Read, thin, estimate what is missing. Returns the dict pipeline.run takes, plus rgb and info."""
    cl = read_cloud_ply(path)
    info = cl["info"]
    keep, r = thin(cl["points"], max_points)
    if r is not None:
        info["thinned_to"] = int(len(keep))
        info["thin_radius_m"] = r
        for k in ("points", "normals", "rgb", "sigma", "sigma_n"):
            if cl[k] is not None:
                cl[k] = cl[k][keep]
    P = cl["points"]
    _, _, nb = _knn(P, K_NORMAL)
    k = nb.shape[1]
    lam, V = local_pca(P, nb)
    supplied = cl["normals"] is not None
    if not supplied:
        cl["normals"], how = orient_normals(P, V[:, :, 0], nb, cams)
        info["normals"] = f"estimated: PCA k={k}, oriented {how}"
    else:
        info["normals"] = "from the file"
    if sigma is not None:
        cl["sigma"] = np.full(len(P), float(sigma))
        info["sigma"] = f"given: {float(sigma):.5f} m"
    elif cl["sigma"] is None:
        s = estimate_sigma(lam, k)
        if not s > 0:
            raise CloudError("cannot estimate the point noise (degenerate neighbourhoods)")
        cl["sigma"] = np.full(len(P), s)
        info["sigma"] = f"estimated: local-plane residual {s:.5f} m"
    else:
        info["sigma"] = "from the file"
    if cl["sigma_n"] is None:
        sn = estimate_sigma_n(cl["normals"], nb, lam, float(np.median(cl["sigma"])), supplied)
        cl["sigma_n"] = np.full(len(P), max(sn, 1e-4))
        info["sigma_n"] = f"estimated: {math.degrees(sn):.2f} deg ({'neighbour Rayleigh' if supplied else 'plane slope error'})"
    else:
        info["sigma_n"] = "from the file"
    return cl
