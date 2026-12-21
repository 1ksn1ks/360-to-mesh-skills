"""Synthetic point clouds for the universal decomposition suite (docs/research/universal-decomposition.md, section 10).

Every case is a surface sampled at spacing h, then degraded the same way:
  * Gaussian noise along the true normal (sigma, metres), normal noise sigma_n per tangent axis (radians);
  * underside removed: true normals within 60 degrees of -Z (n_z < -0.5) are never seen by a drone;
  * one occlusion cap: the 20 % of points furthest along a random horizontal direction are removed;
  * 2 % uniform outliers in the padded bounding box, label -1, random normals.
Seeds are fixed per case, so every run gives the same arrays.

A cloud is a dict: points, normals, normals_true, labels, sigma, sigma_n, src, crease_dist, noise_offset, gt.
Only numpy. No place names, no real buildings: every shape is a parametric primitive.
"""
import math

import numpy as np

SIGMA = 0.01                    # m, noise along the normal (section 10)
SIGMA_N = math.radians(3.0)     # rad, normal noise per tangent axis
H = 0.02                        # m, sampling spacing
OUTLIERS = 0.02
CAP = 0.20
UNDERSIDE_NZ = -0.5             # normals within 60 deg of -Z are unseen
CLUTTER = 99                    # label of clutter points (wires, cables)

_trapz = getattr(np, "trapezoid", None) or getattr(np, "trapz")   # numpy 2 renamed trapz


# ----------------------------------------------------------------------------- small helpers

def unit(v):
    v = np.asarray(v, float)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n == 0, 1.0, n)


def rot_z(yaw):
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def _count(area, h):
    return max(1, int(round(area / (h * h))))


def _tri_sample(a, b, c, n, rng):
    r1 = np.sqrt(rng.uniform(size=n))[:, None]
    r2 = rng.uniform(size=n)[:, None]
    return (1 - r1) * a + r1 * (1 - r2) * b + r1 * r2 * c


def _seg_dist2d(q, a, b):
    ab = b - a
    t = np.clip(((q - a) @ ab) / max(ab @ ab, 1e-12), 0.0, 1.0)
    return np.linalg.norm(q - (a + t[:, None] * ab), axis=1)


def _inv_cdf(zz, dens, n, rng):
    cdf = np.concatenate([[0.0], np.cumsum(0.5 * (dens[1:] + dens[:-1]) * np.diff(zz))])
    total = cdf[-1]
    return np.interp(rng.uniform(size=n) * total, cdf, zz), total


class Parts:
    """Collects sampled surface pieces: points, true normals, labels, crease distances."""

    def __init__(self):
        self.P, self.N, self.L, self.C = [], [], [], []

    def add(self, P, N, label, crease=None):
        P = np.asarray(P, float).reshape(-1, 3)
        self.P.append(P)
        self.N.append(unit(np.asarray(N, float).reshape(-1, 3)))
        lab = np.asarray(label)
        self.L.append(np.full(len(P), int(lab)) if lab.ndim == 0 else lab.astype(int))
        self.C.append(np.full(len(P), np.inf) if crease is None else np.asarray(crease, float))

    def arrays(self):
        return (np.concatenate(self.P), np.concatenate(self.N), np.concatenate(self.L), np.concatenate(self.C))


# ----------------------------------------------------------------------------- primitives

def sample_box(parts, size, h, rng, center=(0.0, 0.0, 0.0), yaw=0.0, label0=0, skip=(), smooth_w=0.0):
    """Six faces of a box (labels label0 + 0..5 = +x, -x, +y, -y, +z, -z), base at center z.

    smooth_w > 0 blends normals within smooth_w of an edge towards the neighbour face, like 2DGS surfaces
    (s = 0.5 (1 - d / smooth_w), so the normal is the edge bisector at the crease)."""
    size = np.asarray(size, float)
    half = size / 2
    R = rot_z(yaw)
    off = np.asarray(center, float) + np.array([0.0, 0.0, half[2]])
    for axis in range(3):
        u, v = [i for i in range(3) if i != axis]
        for j, sgn in enumerate((1.0, -1.0)):
            lab = label0 + 2 * axis + j
            if lab - label0 in skip:
                continue
            n = _count(size[u] * size[v], h)
            P = np.zeros((n, 3))
            P[:, u] = rng.uniform(-half[u], half[u], n)
            P[:, v] = rng.uniform(-half[v], half[v], n)
            P[:, axis] = sgn * half[axis]
            N = np.zeros((n, 3))
            N[:, axis] = sgn
            du = half[u] - np.abs(P[:, u])
            dv = half[v] - np.abs(P[:, v])
            crease = np.minimum(du, dv)
            if smooth_w > 0:
                near_u = du <= dv
                s = np.clip(0.5 * (1 - crease / smooth_w), 0.0, 0.5)
                nb = np.zeros((n, 3))
                nb[near_u, u] = np.sign(P[near_u, u])
                nb[~near_u, v] = np.sign(P[~near_u, v])
                N = unit((1 - s)[:, None] * N + s[:, None] * nb)
            parts.add(P @ R.T + off, N @ R.T, lab, crease)


def sample_extrusion(parts, poly, length, h, rng, frame=np.eye(3), origin=(0.0, 0.0, 0.0), label0=0, caps=True):
    """Convex CCW polygon in the local (u, v) plane, extruded along w over [0, length].

    frame columns are (u, v, w). Labels: sides label0 + i (edge i -> i+1), caps label0 + k and + k + 1."""
    poly = np.asarray(poly, float)
    k = len(poly)
    F = np.asarray(frame, float)
    O = np.asarray(origin, float)

    def world(uvw):
        return uvw @ F.T + O

    for i in range(k):
        a, b = poly[i], poly[(i + 1) % k]
        e = b - a
        le = float(np.linalg.norm(e))
        n = _count(le * length, h)
        s = rng.uniform(0, le, n)
        w = rng.uniform(0, length, n)
        uv = a + np.outer(s / le, e)
        nrm = np.array([e[1], -e[0], 0.0]) / le
        crease = np.minimum.reduce([s, le - s, w, length - w])
        parts.add(world(np.column_stack([uv, w])), np.tile(nrm @ F.T, (n, 1)), label0 + i, crease)
    if caps:
        for j, (w0, sgn) in enumerate(((0.0, -1.0), (length, 1.0))):
            pts = []
            for t in range(1, k - 1):
                a, b, c = poly[0], poly[t], poly[t + 1]
                area = 0.5 * abs((b - a)[0] * (c - a)[1] - (b - a)[1] * (c - a)[0])
                pts.append(_tri_sample(a, b, c, _count(area, h), rng))
            uv = np.concatenate(pts)
            crease = np.min([_seg_dist2d(uv, poly[i], poly[(i + 1) % k]) for i in range(k)], axis=0)
            P = world(np.column_stack([uv, np.full(len(uv), w0)]))
            parts.add(P, np.tile(np.array([0.0, 0.0, sgn]) @ F.T, (len(uv), 1)), label0 + k + j, crease)


def sample_revolve(parts, rfun, z0, z1, h, rng, N=0, theta0=0.0, center=(0.0, 0.0, 0.0), label0=0, missing=()):
    """Surface of revolution about +Z through center. rfun(z) is the radius (N = 0) or the circumradius of a
    regular N-gon slice whose first corner is at azimuth theta0. Facet k (label label0 + k) spans corners k..k+1;
    facets listed in missing are not sampled. No caps."""
    zz = np.linspace(z0, z1, 4001)
    r = np.maximum(rfun(zz), 0.0)
    dr = np.gradient(r, zz)
    c0 = np.asarray(center, float)
    if not N:
        dens = r * np.sqrt(1 + dr ** 2)
        total = _trapz(dens, zz) * 2 * math.pi
        n = _count(total, h)
        z, _ = _inv_cdf(zz, dens, n, rng)
        phi = rng.uniform(0, 2 * math.pi, n)
        rr = np.interp(z, zz, r)
        d = np.interp(z, zz, dr)
        P = np.column_stack([rr * np.cos(phi), rr * np.sin(phi), z]) + c0
        Nn = np.column_stack([np.cos(phi), np.sin(phi), -d])
        parts.add(P, Nn, label0)
        return
    ca, sa = math.cos(math.pi / N), math.sin(math.pi / N)
    da, w = dr * ca, r * sa
    dens = 2 * w * np.sqrt(1 + da ** 2)
    total = _trapz(dens, zz)
    for k in range(N):
        if k in missing:
            continue
        n = _count(total, h)
        z, _ = _inv_cdf(zz, dens, n, rng)
        rz = np.maximum(rfun(z), 0.0)                      # exact radius at each sample (not the grid)
        eps = 1e-6
        drz = (rfun(z + eps) - rfun(z - eps)) / (2 * eps)
        beta = theta0 + math.pi / N + 2 * math.pi * k / N
        nv = np.array([math.cos(beta), math.sin(beta), 0.0])
        ev = np.array([-math.sin(beta), math.cos(beta), 0.0])
        t = rng.uniform(-1, 1, n) * rz * sa
        P = (rz * ca)[:, None] * nv + t[:, None] * ev + z[:, None] * np.array([0, 0, 1.0]) + c0
        Nn = nv[None, :] - (drz * ca)[:, None] * np.array([0, 0, 1.0])
        parts.add(P, Nn, label0 + k)


def ngon_rho(phi, R, N, theta0):
    """Polar equation of a regular N-gon with circumradius R and first corner at theta0 (section 5)."""
    psi = np.mod(phi - theta0, 2 * math.pi / N)
    return R * math.cos(math.pi / N) / np.cos(psi - math.pi / N)


def sample_helix_tube(parts, Rh, pitch_turn, turns, rt, h, rng, label0=0):
    """Tube of radius rt swept along a helix x = (Rh cos s, Rh sin s, p s), p = pitch_turn / 2 pi."""
    p = pitch_turn / (2 * math.pi)
    L = math.hypot(Rh, p)
    smax = 2 * math.pi * turns
    n = _count(2 * math.pi * rt * L * smax, h)
    s = rng.uniform(0, smax, n)
    v = rng.uniform(0, 2 * math.pi, n)
    c = np.column_stack([Rh * np.cos(s), Rh * np.sin(s), p * s])
    T = np.column_stack([-Rh * np.sin(s), Rh * np.cos(s), np.full(n, p)]) / L
    Nf = np.column_stack([-np.cos(s), -np.sin(s), np.zeros(n)])
    B = np.cross(T, Nf)
    nrm = np.cos(v)[:, None] * Nf + np.sin(v)[:, None] * B
    parts.add(c + rt * nrm, nrm, label0)


def sample_ellipse_cylinder(parts, a, b, height, h, rng, label0=0, cap=True):
    tt = np.linspace(0, 2 * math.pi, 4001)
    dens = np.sqrt((a * np.sin(tt)) ** 2 + (b * np.cos(tt)) ** 2)
    perim = _trapz(dens, tt)
    n = _count(perim * height, h)
    t, _ = _inv_cdf(tt, dens, n, rng)
    z = rng.uniform(0, height, n)
    P = np.column_stack([a * np.cos(t), b * np.sin(t), z])
    Nn = np.column_stack([b * np.cos(t), a * np.sin(t), np.zeros(n)])
    parts.add(P, Nn, label0)
    if cap:
        m = _count(math.pi * a * b, h)
        rr = np.sqrt(rng.uniform(size=m))
        th = rng.uniform(0, 2 * math.pi, m)
        parts.add(np.column_stack([a * rr * np.cos(th), b * rr * np.sin(th), np.full(m, height)]),
                  np.tile([0.0, 0.0, 1.0], (m, 1)), label0 + 1)


def sample_blob(parts, h, rng, n_bumps=12, radius=1.0, label0=0, center=(0.0, 0.0, 1.2)):
    """Organic shape: a sphere plus n_bumps Gaussian bumps (amplitude 0.25-0.45 R, width 0.25-0.4 rad)."""
    D = unit(rng.normal(size=(n_bumps, 3)))
    amp = rng.uniform(0.25, 0.45, n_bumps)
    wid = rng.uniform(0.25, 0.4, n_bumps)

    def rfun(u):
        d2 = ((u[:, None, :] - D[None, :, :]) ** 2).sum(-1)
        return radius * (1 + (amp * np.exp(-d2 / (2 * wid ** 2))).sum(1))

    def F(x):
        nx = np.linalg.norm(x, axis=1)
        return nx - rfun(x / nx[:, None])

    n = _count(4 * math.pi * (1.25 * radius) ** 2, h)
    u = unit(rng.normal(size=(n, 3)))
    P = rfun(u)[:, None] * u
    eps = 1e-4
    G = np.column_stack([(F(P + eps * e) - F(P - eps * e)) / (2 * eps) for e in np.eye(3)])
    parts.add(P + np.asarray(center, float), G, label0)


# ----------------------------------------------------------------------------- degradation

def perturb_normals(N, sigma_n, rng):
    """Angular noise sigma_n (rad) on each tangent axis."""
    a = np.where(np.abs(N[:, :1]) < 0.9, np.array([[1.0, 0, 0]]), np.array([[0, 1.0, 0]]))
    t1 = unit(np.cross(N, a))
    t2 = np.cross(N, t1)
    g = rng.normal(size=(len(N), 2)) * np.asarray(sigma_n, float).reshape(-1, 1)
    return unit(N + g[:, :1] * t1 + g[:, 1:] * t2)


def finalize(parts, rng, sigma=SIGMA, sigma_n=SIGMA_N, outliers=OUTLIERS, cap=CAP, underside=True, src="mvs",
             gt=None, extra=None, outlier_pad=0.0):
    """Degrade sampled surfaces into a cloud. sigma may be a number or a callable(points_clean) -> array.
    extra: optional (P, N, label) clutter added after the cap and before the noise. outlier_pad: least padding (m)
    of the outlier box on every axis, so a flat scene's floaters fill a volume and not a sheet on the surface."""
    P, N, L, C = parts.arrays()
    keep = np.ones(len(P), bool)
    if underside:
        keep &= N[:, 2] >= UNDERSIDE_NZ
    cap_dir = None
    if cap > 0:
        az = rng.uniform(0, 2 * math.pi)
        cap_dir = np.array([math.cos(az), math.sin(az), 0.0])
        proj = (P - P[keep].mean(0)) @ cap_dir
        keep &= proj < np.quantile(proj[keep], 1 - cap)
    P, N, L, C = P[keep], N[keep], L[keep], C[keep]
    if extra is not None:
        P = np.concatenate([P, extra[0]])
        N = np.concatenate([N, unit(extra[1])])
        L = np.concatenate([L, np.full(len(extra[0]), extra[2])])
        C = np.concatenate([C, np.full(len(extra[0]), np.inf)])
    n = len(P)
    sig = np.broadcast_to(sigma(P) if callable(sigma) else np.asarray(sigma, float), (n,)).astype(float)
    off = rng.normal(size=n) * sig
    Pn = P + off[:, None] * N
    Nn = perturb_normals(N, sigma_n, rng)
    n_out = int(round(outliers * n / (1 - outliers))) if outliers > 0 else 0
    lo, hi = P.min(0), P.max(0)
    pad = np.maximum(0.1 * (hi - lo), outlier_pad) + 1e-3
    Po = rng.uniform(lo - pad, hi + pad, size=(n_out, 3))
    No = unit(rng.normal(size=(n_out, 3)))
    sig_med = float(np.median(sig)) if n else float(np.asarray(sigma if not callable(sigma) else SIGMA))
    return {
        "points": np.concatenate([Pn, Po]),
        "normals": np.concatenate([Nn, No]),
        "normals_true": np.concatenate([N, np.full((n_out, 3), np.nan)]),
        "labels": np.concatenate([L, np.full(n_out, -1)]),
        "sigma": np.concatenate([sig, np.full(n_out, sig_med)]),
        "sigma_n": np.full(n + n_out, float(sigma_n)),
        "src": np.array([src] * (n + n_out)),
        "crease_dist": np.concatenate([C, np.full(n_out, np.inf)]),
        "noise_offset": np.concatenate([off, np.full(n_out, np.nan)]),
        "cap_dir": cap_dir,
        "gt": dict(gt or {}),
    }


# ----------------------------------------------------------------------------- profiles used by several cases

def onion_profile(z, rmax=2.3):
    """Smooth onion dome radius: neck (z 0-1, r 1.6), bulb (z 1-4.5, widest rmax), spire (z 4.5-6)."""
    z = np.asarray(z, float)
    r = np.empty_like(z)
    neck = z < 1.0
    r[neck] = 1.6
    u = np.clip((z - 1.0) / 3.5, 0.0, 1.0)
    rise = (z >= 1.0) & (u <= 0.3)
    r[rise] = 1.6 + (rmax - 1.6) * np.sin(0.5 * math.pi * u[rise] / 0.3)
    fall = (u > 0.3) & (z < 4.5)
    r[fall] = 0.35 + (rmax - 0.35) * np.cos(0.5 * math.pi * (u[fall] - 0.3) / 0.7) ** 1.5
    sp = z >= 4.5
    r[sp] = 0.35 * (1 - (z[sp] - 4.5) / 1.5) + 0.03 * (z[sp] - 4.5) / 1.5
    return r


ONION_Z = (0.0, 6.0)


def ngon_slice_rays(rfun, N, theta0, z_list, cam_az, cam_dist, sigma_r, rng, clutter=None, slab=0.05):
    """Perspective silhouette rays in horizontal slices (section 5): from each camera position in the slice
    plane, the two tangent lines to the slice outline (the convex hull of the N-gon corners, or of a dense
    circle when N = 0, plus any clutter points within slab of the slice). Each ray: origin o, direction u, unit
    normal nu pointing to free space, slice height z and metric noise sigma_r applied along nu."""
    O, U, NU, Z = [], [], [], []
    for z in z_list:
        R = float(rfun(np.array([z]))[0])
        if R <= 0:
            continue
        if N:
            ang = theta0 + 2 * math.pi * np.arange(N) / N
        else:
            ang = np.linspace(0, 2 * math.pi, 720, endpoint=False)
        V = R * np.column_stack([np.cos(ang), np.sin(ang)])
        if clutter is not None and len(clutter):
            sel = np.abs(clutter[:, 2] - z) < slab
            if sel.any():
                V = np.concatenate([V, clutter[sel, :2]])
        for psi in cam_az:
            c = cam_dist * np.array([math.cos(psi), math.sin(psi)])
            f = -c / np.linalg.norm(c)
            g = V - c
            th = np.arctan2(f[0] * g[:, 1] - f[1] * g[:, 0], g @ f)
            for vstar in (V[np.argmin(th)], V[np.argmax(th)]):
                u = unit(vstar - c)
                nu = np.array([-u[1], u[0]])
                if nu @ (-c) > 0:
                    nu = -nu
                o = c + rng.normal() * sigma_r * nu
                O.append([o[0], o[1], z])
                U.append([u[0], u[1], 0.0])
                NU.append([nu[0], nu[1], 0.0])
                Z.append(z)
    n = len(O)
    return {"o": np.array(O), "u": np.array(U), "nu": np.array(NU), "z": np.array(Z),
            "sigma": np.full(n, float(sigma_r))}
