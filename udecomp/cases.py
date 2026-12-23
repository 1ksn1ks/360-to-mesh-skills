"""The synthetic cases of section 10 of docs/research/universal-decomposition.md, with fixed seeds.

    from udecomp import cases
    cloud = cases.make("G5")             # default sigma 1 cm
    cloud = cases.make("G5", sigma=0.02)

CASES maps each id to its title, maker, the test that owns its assertions and the stage that can assert it.
Stages 3 (Spec 011), 4 and 5 (Spec 012), 2 and 8 (Spec 013) and 6 (Spec 014, build) are asserted now;
Spec 015 adds O1 (views), V1 and W2 (repair); Spec 016 adds W3 (curved recess) and V2 (unpointed cylinder). Cases
owned by stage 7 (gate) are generated and sanity-checked by tests/test_udecomp_synth.py and listed as pending.
"""
import math

import numpy as np

from . import synth as S


def _rng(seed):
    return np.random.default_rng(seed)


# ----------------------------------------------------------------------------- known-good

def g1(sigma=S.SIGMA, seed=101, h=S.H, skip=(), smooth_w=0.0, src="mvs"):
    rng = _rng(seed)
    p = S.Parts()
    yaw = math.radians(17.0)
    S.sample_box(p, (4.0, 3.0, 2.5), h, rng, yaw=yaw, skip=skip, smooth_w=smooth_w)
    return S.finalize(p, rng, sigma=sigma, src=src,
                      gt={"family": "prism", "size": [4.0, 3.0, 2.5], "yaw": yaw, "faces": "0..5 = +x -x +y -y +z -z",
                          "unobserved": list(skip)})


GABLE = [(-4.0, 0.0), (4.0, 0.0), (4.0, 3.5), (0.0, 6.0), (-4.0, 3.5)]


def g2(sigma=S.SIGMA, seed=102, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    frame = np.column_stack([[0, 1.0, 0], [0, 0, 1.0], [1.0, 0, 0]])     # u = Y, v = Z, extrusion along X
    S.sample_extrusion(p, GABLE, 12.0, h, rng, frame=frame, origin=(-6.0, 0, 0))
    return S.finalize(p, rng, sigma=sigma,
                      gt={"family": "extrusion", "outline_yz": GABLE, "length": 12.0, "direction": [1.0, 0, 0],
                          "sides": "0..4 (edge i -> i+1), caps 5, 6"})


def g3(sigma=S.SIGMA, seed=103, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    S.sample_ellipse_cylinder(p, 1.0, 1.0, 3.0, h, rng)
    return S.finalize(p, rng, sigma=sigma,
                      gt={"family": ["extrusion", "ngon_revolve"], "radius": 1.0, "axis_point": [0, 0, 0],
                          "axis_dir": [0, 0, 1.0], "parts": "0 side, 1 top"})


def g4(sigma=S.SIGMA, seed=104, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    S.sample_revolve(p, S.onion_profile, *S.ONION_Z, h, rng)
    return S.finalize(p, rng, sigma=sigma,
                      gt={"family": "ngon_revolve", "N": math.inf, "axis_point": [0, 0, 0], "axis_dir": [0, 0, 1.0],
                          "profile": "synth.onion_profile", "min_segments": 3})


def g5(sigma=S.SIGMA, seed=105, h=S.H, missing=(), extra=None, N=8, theta0_deg=10.0):
    rng = _rng(seed)
    p = S.Parts()
    th = math.radians(theta0_deg)
    S.sample_revolve(p, S.onion_profile, *S.ONION_Z, h, rng, N=N, theta0=th, missing=missing)
    return S.finalize(p, rng, sigma=sigma, extra=extra,
                      gt={"family": "ngon_revolve", "N": N, "theta0": th, "axis_point": [0, 0, 0],
                          "axis_dir": [0, 0, 1.0], "missing_facets": list(missing), "facets": "label k = facet k"})


def g5b(sigma=S.SIGMA, seed=1052, h=S.H):
    return g5(sigma=sigma, seed=seed, h=h, missing=(3, 4, 5))


def g5h(sigma=S.SIGMA, seed=1056, h=S.H):
    """Hexagonal onion dome, theta0 25 deg (the N = 6 row of the section 5 numerical check)."""
    return g5(sigma=sigma, seed=seed, h=h, N=6, theta0_deg=25.0)


GATE_SPACING = 0.12
GATE_BARS = 14


def gate(sigma=S.SIGMA, seed=106, h=S.H, missing=()):
    rng = _rng(seed)
    p = S.Parts()
    x0 = 0.0
    xs = x0 + GATE_SPACING * np.arange(GATE_BARS)
    left, right = xs[0] - 0.06 - 0.2, xs[-1] + 0.06 + 0.2
    S.sample_box(p, (0.4, 0.4, 2.0), h, rng, center=(left, 0, 0), label0=0, skip=(5,))
    S.sample_box(p, (0.4, 0.4, 2.0), h, rng, center=(right, 0, 0), label0=6, skip=(5,))
    rail_len = right - left - 0.4
    S.sample_box(p, (rail_len, 0.06, 0.06), h, rng, center=(0.5 * (left + right), 0, 1.94), label0=12)
    for j, x in enumerate(xs):
        if j in missing:
            continue
        q = S.Parts()
        S.sample_revolve(q, lambda z: np.full_like(z, 0.012), 0.0, 1.94, h, rng, center=(x, 0, 0))
        P, Nn, _, _ = q.arrays()
        p.add(P, Nn, 100 + j)
    return S.finalize(p, rng, sigma=sigma,
                      gt={"family": "array", "count": GATE_BARS, "spacing": GATE_SPACING, "bar_radius": 0.012,
                          "bar_x": xs.tolist(), "missing": list(missing),
                          "parts": "posts 0-5 and 6-11, rail 12-17, bar j = label 100 + j"})


def g6(sigma=S.SIGMA, seed=106, h=S.H):
    return gate(sigma=sigma, seed=seed, h=h)


RING_SLOTS = 12
RING_RADIUS = 3.0


def ring(sigma=S.SIGMA, seed=1061, h=S.H, missing=(3, 7)):
    """Rotational array: 12 square pillars 0.3 x 0.3 x 2 m on a circle of radius 3 m about +Z, each turned with
    its slot (yaw = slot angle + 5 deg), two slots empty. Pillar j = labels 10 j + 0..5."""
    rng = _rng(seed)
    p = S.Parts()
    a0 = math.radians(5.0)
    for j in range(RING_SLOTS):
        if j in missing:
            continue
        a = a0 + 2 * math.pi * j / RING_SLOTS
        S.sample_box(p, (0.3, 0.3, 2.0), h, rng, center=(RING_RADIUS * math.cos(a), RING_RADIUS * math.sin(a), 0.0),
                     yaw=a, label0=10 * j)
    return S.finalize(p, rng, sigma=sigma,
                      gt={"family": "array", "kind": "rotate", "count": RING_SLOTS, "radius": RING_RADIUS,
                          "angle": 2 * math.pi / RING_SLOTS, "missing": list(missing),
                          "parts": "pillar j = labels 10 j + 0..5"})


def g7(sigma=S.SIGMA, seed=107, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    S.sample_helix_tube(p, 1.2, 3.0, 2.0, 0.025, h, rng)
    return S.finalize(p, rng, sigma=sigma,
                      gt={"family": "sweep", "pitch_turn": 3.0, "radius": 1.2, "tube": 0.025,
                          "axis_point": [0, 0, 0], "axis_dir": [0, 0, 1.0]})


def g8(sigma=S.SIGMA, seed=108, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    S.sample_box(p, (5.0, 5.0, 12.0), h, rng, label0=0, skip=(4, 5))
    helm_th = math.radians(22.5)

    def helm(z):
        return 3.6 * (1 - (z - 12.0) / 6.0) + 0.05

    S.sample_revolve(p, helm, 12.0, 18.0, h, rng, N=8, theta0=helm_th, label0=10)
    frame0 = np.array([[0, 1.0, 0], [0, 0, 1.0], [1.0, 0, 0]]).T
    dormer = [(-0.5, 0.0), (0.5, 0.0), (0.5, 0.6), (0.0, 1.0), (-0.5, 0.6)]
    for d in range(4):
        q = S.Parts()
        R = S.rot_z(d * math.pi / 2)
        S.sample_extrusion(q, dormer, 1.6, h, rng, frame=R @ frame0, origin=R @ np.array([2.2, 0, 12.6]),
                           label0=30 + 10 * d, caps=True)
        P, Nn, L, C = q.arrays()
        z = P[:, 2]
        rho = np.hypot(P[:, 0], P[:, 1])
        inside = rho < S.ngon_rho(np.arctan2(P[:, 1], P[:, 0]), helm(z), 8, helm_th) - 1e-6
        keep = ~inside & (L != 30 + 10 * d + 5)       # drop the buried inner cap and the part inside the helm
        p.add(P[keep], Nn[keep], L[keep], C[keep])
    return S.finalize(p, rng, sigma=sigma,
                      gt={"parts": {"tower": "0-3 (prism walls)", "helm": "10-17 (ngon_revolve N=8)",
                                    "dormers": "30+10d+0..6 (extrusion)"},
                          "helm_N": 8, "helm_theta0": helm_th})


def g9(sigma=S.SIGMA, seed=109, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    S.sample_blob(p, h, rng)
    return S.finalize(p, rng, sigma=sigma, gt={"family": ["mesh", "superquadric"]})


def g10(sigma=S.SIGMA, seed=110, h=S.H, radius=1.5):
    """Open patch (section 10): a half-dome shell, hemisphere of radius 1.5 m with no base, seen only from outside.
    Only the outer surface exists, so the wrap must close it as a thin shell, not as a membrane over the base."""
    rng = _rng(seed)
    p = S.Parts()
    n = S._count(2 * math.pi * radius ** 2, h)
    u = S.unit(rng.normal(size=(3 * n, 3)))
    u = u[u[:, 2] >= 0][:n]
    p.add(radius * u, u, 0)
    return S.finalize(p, rng, sigma=sigma, gt={"family": "mesh (watertight wrap)", "radius": radius,
                                              "open": "base (z = 0)"})


# ----------------------------------------------------------------------------- known-bad

def b1(sigma=S.SIGMA, seed=201, h=S.H):
    rng = _rng(seed)
    n = 20000
    P = rng.uniform(-1.5, 1.5, size=(n, 3)) + np.array([0, 0, 1.5])
    N = S.unit(rng.normal(size=(n, 3)))
    return {"points": P, "normals": N, "normals_true": np.full((n, 3), np.nan), "labels": np.full(n, -1),
            "sigma": np.full(n, sigma), "sigma_n": np.full(n, S.SIGMA_N), "src": np.array(["mvs"] * n),
            "crease_dist": np.full(n, np.inf), "noise_offset": np.full(n, np.nan), "cap_dir": None,
            "gt": {"family": None, "must": "no primitive"}}


def b2(sigma=S.SIGMA, seed=202, h=S.H):
    c = g1(sigma=sigma, seed=seed, h=h, skip=(0,))
    c["gt"]["must"] = "prism with face +x flagged unobserved"
    return c


def b3(sigma=S.SIGMA, seed=203, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    S.sample_ellipse_cylinder(p, 1.10, 1.00, 3.0, h, rng)
    return S.finalize(p, rng, sigma=sigma, gt={"family": "extrusion", "semi_axes": [1.10, 1.00],
                                               "must_not": "ngon_revolve"})


def b4(sigma=0.08, seed=204, h=S.H):
    c = b3(sigma=sigma, seed=seed, h=h)
    c["gt"] = {"family": ["extrusion", "ngon_revolve"], "semi_axes": [1.10, 1.00], "must": "low confidence"}
    return c


def wire(h=S.H, seed=2051, offset=0.02, tube=0.003):
    """A wavy cable 2 cm outside the G5 dome surface, loosely around the bulb (z = 2.4 + 0.3 sin 3 phi)."""
    rng = _rng(seed)
    n = 4000
    phi = rng.uniform(0, 2 * math.pi, n)
    z = 2.4 + 0.3 * np.sin(3 * phi)
    rho = S.ngon_rho(phi, S.onion_profile(z), 8, math.radians(10.0)) + offset + tube
    v = rng.uniform(0, 2 * math.pi, n)
    radial = np.column_stack([np.cos(phi), np.sin(phi), np.zeros(n)])
    P = rho[:, None] * radial + z[:, None] * np.array([0, 0, 1.0])
    Nn = np.cos(v)[:, None] * radial + np.sin(v)[:, None] * np.array([0, 0, 1.0])
    return P + tube * (Nn - radial), Nn


def b5(sigma=S.SIGMA, seed=205, h=S.H):
    P, N = wire(h=h)
    c = g5(sigma=sigma, seed=seed, h=h, extra=(P, N, S.CLUTTER))
    c["gt"]["wire"] = P
    c["gt"]["must"] = "wire ignored, theta0 and R(z) unaffected"
    return c


def b6(sigma=S.SIGMA, seed=206, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    gap = 1.5 * sigma
    S.sample_box(p, (2.0, 1.0, 0.2), h, rng, center=(-1.0 - gap / 2, 0, 0), label0=0, skip=(5,))
    S.sample_box(p, (2.0, 1.0, 0.2), h, rng, center=(1.0 + gap / 2, 0, 0), label0=10, skip=(5,))
    return S.finalize(p, rng, sigma=sigma, gt={"gap": gap, "must": "terminates, same result for every seed"})


def b7(sigma=S.SIGMA, seed=207, h=S.H):
    rng = _rng(seed)
    p = S.Parts()
    S.sample_revolve(p, lambda z: 2.0 * (1 - z / 4.0), 0.0, 3.95, h, rng)
    return S.finalize(p, rng, sigma=sigma, gt={"family": "ngon_revolve", "N": math.inf,
                                               "start": "prism", "max_actions": 2})


def b8(sigma=S.SIGMA, seed=208, h=S.H):
    c = gate(sigma=sigma, seed=seed, h=h, missing=(5, 6, 7))
    c["gt"]["must"] = "array of 14 with a missing-member mask"
    return c


def b9(sigma=S.SIGMA, seed=209, h=S.H):
    c = g4(sigma=sigma, seed=seed, h=h)
    c["gt"]["proposal_dR"] = 0.30
    c["gt"]["must"] = "oversized proposal rejected by free space"
    return c


def b13(sigma=S.SIGMA, seed=213, h=S.H):
    """Mesh-pricing check (section 10): the G1 box, to be priced as a prism and as meshes of the same surface."""
    c = g1(sigma=sigma, seed=seed, h=h)
    c["gt"]["must"] = "prism beats a 6-vertex-per-face mesh of the same box (36 vertices) by >= 30 bits"
    c["gt"]["mesh_vertices"] = 36
    return c


def b10(seed=210, f=1000.0, W=1000, H=600, dist=30.0, yaw_deg=20.0, sigma_mvs=0.01, sigma_learned=0.02,
        bow=0.01, scale=1.03, n_anchor=300, anchor_sigma=0.005, ground=5.0, max_depth=60.0):
    """A 20 x 10 m wall 30 m from a pinhole camera, yawed 20 degrees, standing on the ground 5 m below the camera,
    seen by clean MVS and by a learned depth source with a scale error and quadratic bowing in inverse depth
    (1 % of the depth at the wall corners). The ground matters: on one plane, inverse depth is exactly linear in
    the image coordinates, so wall-only anchors cannot tell a bias model from the scene. Returns depth maps (NaN
    on sky), the wall mask and sparse anchors (wall and ground) with their true depth."""
    rng = _rng(seed)
    cx, cy = W / 2.0, H / 2.0
    u, v = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
    d = np.stack([(u - cx) / f, (v - cy) / f, np.ones_like(u)], -1)
    y = math.radians(yaw_deg)
    n = np.array([-math.sin(y), 0.0, -math.cos(y)])
    C = np.array([0.0, 0.0, dist])
    t = (n @ C) / (d @ n)
    X = t[..., None] * d
    e1 = np.array([math.cos(y), 0.0, -math.sin(y)])
    s1 = (X - C) @ e1
    s2 = X[..., 1] - C[1]
    on = (np.abs(s1) <= 10.0) & (np.abs(s2) <= 5.0) & (t > 0)
    tg = np.where(d[..., 1] > 1e-9, ground / np.where(d[..., 1] > 1e-9, d[..., 1], 1.0), np.inf)
    gnd = ~on & (tg <= max_depth)
    z = np.where(on, t, np.where(gnd, tg, np.nan))
    hit = on | gnd
    xh, yh = (u - cx) / cx, (v - cy) / cx
    r2 = xh ** 2 + yh ** 2
    r2c = float(np.nanmax(np.where(on, r2, np.nan)))     # bow measured at the wall corners
    e = (bow / dist) / r2c
    inv = scale / z + 0.0005 - e * r2 + rng.normal(size=z.shape) * sigma_learned / dist ** 2
    learned = 1.0 / inv
    mvs = z + rng.normal(size=z.shape) * sigma_mvs
    idx = np.flatnonzero(hit.ravel())
    pick = rng.choice(idx, n_anchor, replace=False)
    anchors = {"pix": pick, "z": z.ravel()[pick] + rng.normal(size=n_anchor) * anchor_sigma}
    return {"f": f, "cx": cx, "cy": cy, "W": W, "H": H, "xhat": xh, "yhat": yh, "z_true": z, "wall": on,
            "depth": {"mvs": mvs, "learned": learned}, "anchors": anchors,
            "gt": {"normal": n.tolist(), "offset": float(n @ C), "bow": bow, "scale": scale,
                   "must": "bias removed, one plane"}}


def b12(sigma=S.SIGMA, seed=212, h=S.H):
    c = g1(sigma=sigma, seed=seed, h=h, smooth_w=1.5 * h, src="2dgs")
    c["gt"]["must"] = "planes kept (k = 3) despite 2DGS-smoothed normals near creases"
    c["gt"]["smooth_w"] = 1.5 * h
    return c


STRIPE_Z = (1.4, 1.7)     # B11: painted band on the wall, lines at both edges


def b11(sigma=S.SIGMA, seed=211, h=S.H, variant="stripe", width=6.0, height=3.0, fold_deg=25.0, step=0.10):
    """Flat wall (normal -y) with a painted stripe that arrives as two noisy 3D lines and as a chromaticity band.
    variant "fold": the wall above the lower line turns back by fold_deg about that line (a real crease);
    variant "step": the wall above the lower line stands step metres forward, with its riser (a real depth jump).
    Labels: 0 wall below the lower line, 1 wall above it, 2 riser. Extra keys: lines (2, 2, 3), chroma (n, 2)."""
    rng = _rng(seed)
    p = S.Parts()
    z0, z1 = STRIPE_Z
    n = int(round(width * height / (h * h)))
    x = rng.uniform(-width / 2, width / 2, n)
    z = rng.uniform(0.0, height, n)
    P = np.column_stack([x, np.zeros(n), z])
    Nn = np.tile([0.0, -1.0, 0.0], (n, 1))
    up = z >= z0
    if variant == "fold":
        a = math.radians(fold_deg)
        dz = z[up] - z0
        P[up, 1] = dz * math.sin(a)
        P[up, 2] = z0 + dz * math.cos(a)
        Nn[up] = [0.0, -math.cos(a), math.sin(a)]
    elif variant == "step":
        P[up, 1] = -step
        m = int(round(width * step / (h * h)))
        R = np.column_stack([rng.uniform(-width / 2, width / 2, m), -rng.uniform(0, step, m), np.full(m, z0)])
        p.add(R, np.tile([0.0, 0.0, 1.0], (m, 1)), 2)
    p.add(P[~up], Nn[~up], 0)
    p.add(P[up], Nn[up], 1)
    c = S.finalize(p, rng, sigma=sigma, cap=0.0,
                   gt={"variant": variant, "stripe_z": [z0, z1],
                       "must": "one patch" if variant == "stripe" else "cut at the lower line"})
    Pc = c["points"]
    zc = Pc[:, 2] if variant != "fold" else np.where(Pc[:, 1] > 0, z0 + (Pc[:, 2] - z0) / math.cos(math.radians(fold_deg)), Pc[:, 2])
    band = (zc >= z0) & (zc <= z1)
    base = np.array([0.33, 0.33])
    paint = np.array([0.45, 0.30])
    c["chroma"] = np.where(band[:, None], paint, base) + rng.normal(size=(len(Pc), 2)) * 0.01
    lines = []
    for zl in (z0, z1):
        if variant == "fold" and zl > z0:
            a = math.radians(fold_deg)
            y, zz = (zl - z0) * math.sin(a), z0 + (zl - z0) * math.cos(a)
        else:
            y, zz = (-step if (variant == "step" and zl > z0) else 0.0), zl
        seg = np.array([[-width / 2 + 0.2, y, zz], [width / 2 - 0.2, y, zz]]) + rng.normal(size=(2, 3)) * sigma
        lines.append(seg)
    c["lines"] = np.array(lines)
    return c


FRAME_SPACING = 1.2
FRAME_COUNT = 8
FRAME_SIZE = (0.8, 0.12, 1.2)       # width (x), depth (y), height (z)
WALL_BAND = (3.4, 3.7)              # only this band of the wall face is seen
WALL_SIGMA = 0.08
WALL_H = 0.15
OUTLIER_PAD = 1.0                   # floaters fill a 1 m margin around the flat scene, not a sheet on the wall


def wall_frames(sigma=S.SIGMA, seed=301, h=S.H, variant="good", standoff=0.5, tilt_deg=10.0):
    """Parent-plane lock case (section 15.4). A wall face (normal -y through y = 0, 10 m wide) seen only as a thin
    noisy band (sigma 8 cm, spacing 15 cm), and a row of 8 window frames 1.2 m apart whose back faces touch the
    wall (unseen). variant "fence": the frames stand `standoff` in front of the wall; "tilt": the row and each
    frame turn by tilt_deg about the vertical. Labels: wall 0, frame j = 10 + 10 j + face."""
    rng = _rng(seed)
    p = S.Parts()
    m = int(round(10.0 * (WALL_BAND[1] - WALL_BAND[0]) / WALL_H ** 2))
    W = np.column_stack([rng.uniform(-5, 5, m), np.zeros(m), rng.uniform(*WALL_BAND, m)])
    p.add(W, np.tile([0.0, -1.0, 0.0], (m, 1)), 0)
    fw, fd, fh = FRAME_SIZE
    yaw = math.radians(tilt_deg) if variant == "tilt" else 0.0
    y0 = -standoff if variant == "fence" else 0.0
    R = S.rot_z(yaw)
    for j in range(FRAME_COUNT):
        x = (j - (FRAME_COUNT - 1) / 2) * FRAME_SPACING
        c = R @ np.array([x, y0 - fd / 2, 0.0]) + np.array([0, 0, 1.2])
        S.sample_box(p, FRAME_SIZE, h, rng, center=c, yaw=yaw, label0=10 + 10 * j, skip=(2, 5))
    return S.finalize(p, rng, sigma=lambda X: np.where(np.abs(X[:, 1]) < 1e-9, WALL_SIGMA, sigma), cap=0.0,
                      outlier_pad=OUTLIER_PAD,
                      gt={"variant": variant, "wall_normal": [0.0, -1.0, 0.0], "wall_offset": 0.0,
                          "count": FRAME_COUNT, "spacing": FRAME_SPACING,
                          "must": "lock" if variant == "good" else "refuse the lock"})


# ----------------------------------------------------------------------------- Spec 015 scenes (views, repair)

def box_model(size, center=(0.0, 0.0, 0.0), yaw=0.0):
    """The Prism of a synth.sample_box box (base at center z)."""
    from .models import Prism
    size = np.asarray(size, float)
    return Prism(np.asarray(center, float) + np.array([0.0, 0.0, size[2] / 2]), size, S.rot_z(yaw))


def box_models(gt):
    return [box_model(b["size"], b["center"], b["yaw"]) for b in gt["boxes"]]


def _boxes(boxes, sigma, seed, h, pointed=None):
    rng = _rng(seed)
    p = S.Parts()
    for k, b in enumerate(boxes):
        if pointed is None or pointed[k]:
            S.sample_box(p, b["size"], h, rng, center=b["center"], yaw=b["yaw"], label0=10 * k)
    return rng, p


TWO_BOXES = [{"size": [2.0, 2.0, 2.0], "center": [0.0, 0.0, 0.0], "yaw": 0.0, "colour": [0.75, 0.45, 0.35]},
             {"size": [1.6, 1.6, 3.0], "center": [0.9, 3.0, 0.0], "yaw": 0.0, "colour": [0.45, 0.60, 0.35]}]


def two_boxes(sigma=S.SIGMA, seed=401, h=S.H):
    """Occlusion case (section 17.4): a 2 m cube and a taller box behind it along +y, so cameras on the -y side
    see the far box partly hidden. Box k = labels 10 k + face."""
    rng, p = _boxes(TWO_BOXES, sigma, seed, h)
    return S.finalize(p, rng, sigma=sigma, cap=0.0, gt={"boxes": TWO_BOXES, "parts": "box k = labels 10 k + 0..5"})


UNPOINTED = [{"size": [4.0, 3.0, 2.5], "center": [0.0, 0.0, 0.0], "yaw": math.radians(17.0),
              "colour": [0.70, 0.55, 0.40]},
             {"size": [1.2, 1.2, 1.8], "center": [4.0, 0.6, 0.0], "yaw": 0.0, "colour": [0.62, 0.38, 0.30]}]


def unpointed_box(sigma=S.SIGMA, seed=402, h=S.H):
    """Missing-volume case (section 17.4): the G1 box with points and a 1.2 x 1.2 x 1.8 m box beside it that has
    no points at all (too dark or textureless for MVS) but shows in every photograph."""
    rng, p = _boxes(UNPOINTED, sigma, seed, h, pointed=(True, False))
    return S.finalize(p, rng, sigma=sigma, cap=0.0,
                      gt={"boxes": UNPOINTED, "pointed": [True, False], "missing": 1})


UNPOINTED_CYL = {"radius": 0.6, "height": 1.8, "base": [4.0, 0.6, 0.0], "colour": [0.62, 0.38, 0.30]}


def unpointed_cylinder(sigma=S.SIGMA, seed=405, h=S.H):
    """Missing-volume case of another part family (Spec 016): the V1 scene with the box beside G1 replaced by an
    upright cylinder (r 0.6 m, 1.8 m tall) that has no points at all but shows in every photograph."""
    rng, p = _boxes(UNPOINTED[:1], sigma, seed, h)
    return S.finalize(p, rng, sigma=sigma, cap=0.0,
                      gt={"boxes": UNPOINTED[:1], "cylinder": UNPOINTED_CYL, "missing": 1})


def unpointed_models(gt):
    """Truth models and colours of V1 / V2: the pointed G1 box first, then the unpointed volume."""
    from .models import Revolve
    models = box_models(gt)
    colours = [b["colour"] for b in gt["boxes"]]
    cyl = gt.get("cylinder")
    if cyl is not None:
        models.append(Revolve(cyl["base"], [0, 0, 1.0], [0.0, cyl["height"]], [cyl["radius"]] * 2, N=0))
        colours.append(cyl["colour"])
    return models, colours


WALL = {"size": [2.4, 0.6, 3.0], "mouth_x": [-0.6, 0.6], "mouth_z": [0.5, 2.1], "depth": 0.30}
WIDE_WALL = [6.0, 0.6, 3.0]


def _rect(rng, h, x, z, y, normal, label, p, hole=None):
    n = S._count((x[1] - x[0]) * (z[1] - z[0]), h)
    X = np.column_stack([rng.uniform(x[0], x[1], n), np.full(n, y), rng.uniform(z[0], z[1], n)])
    if hole is not None:
        X = X[~((X[:, 0] > hole[0][0]) & (X[:, 0] < hole[0][1]) & (X[:, 2] > hole[1][0]) & (X[:, 2] < hole[1][1]))]
    p.add(X, np.tile(normal, (len(X), 1)), label)


def _side(rng, h, a, b, axis, value, y0, y1, normal, label, p):
    """A recess side wall: axis 0 (x = value, z in [a, b]) or 2 (z = value, x in [a, b]), y in [y0, y1]."""
    n = S._count((b - a) * (y1 - y0), h)
    s, y = rng.uniform(a, b, n), rng.uniform(y0, y1, n)
    X = np.column_stack([np.full(n, value), y, s]) if axis == 0 else np.column_stack([s, y, np.full(n, value)])
    p.add(X, np.tile(normal, (n, 1)), label)


def recess_wall(sigma=S.SIGMA, seed=403, h=S.H, variant="recess"):
    """Recess / opening case (section 17.4). A 2.4 x 0.6 x 3 m pier, front face normal -y at y = -0.3, with a
    1.2 x 1.6 m niche mouth (x in [-0.6, 0.6], z in [0.5, 2.1]). variant "recess": 0.30 m deep with a floor;
    "wide": the same recess in a 6 m wall (section 17 refused it by rule 3 on the whole wall; section 18 cuts
    it); "opening": through the wall; "flat": no mouth; "hole": the mouth has no data and nothing behind it (a data
    hole, not a recess); "floaters": the data hole with MVS floaters behind it (section 18.3: half the surface's
    point density per mouth area, spread through the wall's depth, as reflections fused behind glass; no floor). Labels:
    wall faces 0..5 (sample_box), recess sides 20..23, floor 24, floaters -2."""
    rng = _rng(seed)
    p = S.Parts()
    size = WIDE_WALL if variant == "wide" else WALL["size"]
    sx, sy, sz = size
    mx, mz, dep = WALL["mouth_x"], WALL["mouth_z"], WALL["depth"]
    mouth = (mx, mz) if variant != "flat" else None
    skip = (2, 3) if variant == "opening" else (3,)
    S.sample_box(p, size, h, rng, skip=skip)
    _rect(rng, h, (-sx / 2, sx / 2), (0.0, sz), -sy / 2, [0.0, -1.0, 0.0], 3, p, hole=mouth)
    if variant == "opening":
        _rect(rng, h, (-sx / 2, sx / 2), (0.0, sz), sy / 2, [0.0, 1.0, 0.0], 2, p, hole=mouth)
    if variant in ("recess", "wide", "opening"):
        y1 = -sy / 2 + dep if variant != "opening" else sy / 2
        _side(rng, h, mz[0], mz[1], 0, mx[0], -sy / 2, y1, [1.0, 0.0, 0.0], 20, p)
        _side(rng, h, mz[0], mz[1], 0, mx[1], -sy / 2, y1, [-1.0, 0.0, 0.0], 21, p)
        _side(rng, h, mx[0], mx[1], 2, mz[0], -sy / 2, y1, [0.0, 0.0, 1.0], 22, p)
        _side(rng, h, mx[0], mx[1], 2, mz[1], -sy / 2, y1, [0.0, 0.0, -1.0], 23, p)
    if variant in ("recess", "wide"):
        _rect(rng, h, mx, mz, -sy / 2 + dep, [0.0, -1.0, 0.0], 24, p)
    extra = None
    if variant == "floaters":
        n_f = S._count(0.5 * (mx[1] - mx[0]) * (mz[1] - mz[0]), h)      # half the surface density per mouth area
        Xf = np.column_stack([rng.uniform(mx[0], mx[1], n_f), rng.uniform(-sy / 2 + 0.05, sy / 2 - 0.05, n_f),
                              rng.uniform(mz[0], mz[1], n_f)])
        extra = (Xf, rng.normal(size=(n_f, 3)), -2)
    must = {"recess": "one cutter", "opening": "one cutter (with views)", "wide": "one cutter (section 18)"}
    return S.finalize(p, rng, sigma=sigma, cap=0.0, extra=extra,
                      gt={"variant": variant, **WALL, "size": list(size), "front_y": -sy / 2,
                          "must": must.get(variant, "no cutter")})


def recess_wall_model(gt):
    """The true solid of a W2 variant: the pier minus its niche or opening (models.Difference), for photographs."""
    from .models import Difference, Extrusion, Prism
    sx, sy, sz = gt["size"]
    wall = Prism([0.0, 0.0, sz / 2], [sx, sy, sz], np.eye(3))
    if gt["variant"] in ("flat", "hole", "floaters"):       # a data hole is a solid wall without points
        return wall
    (x0, x1), (z0, z1) = gt["mouth_x"], gt["mouth_z"]
    depth = sy + 0.1 if gt["variant"] == "opening" else gt["depth"] + 0.05
    # outline in (u, v) = (x, -z): v = t x u with t = +y, u = +x
    cut = Extrusion([0.0, -sy / 2 - 0.05, 0.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0], depth, "polygon",
                    [[x0, -z0], [x1, -z0], [x1, -z1], [x0, -z1]])
    return Difference(wall, [cut])


CURVED = {"radius": 1.2, "height": 3.0, "mouth_x": [-0.6, 0.6], "mouth_z": [0.5, 2.1], "depth": 0.30}


def curved_niche(sigma=S.SIGMA, seed=404, h=S.H, variant="recess", radius=CURVED["radius"]):
    """W3, a niche in a curved face (section 18.3 item 7): a solid cylinder tower (axis +z through the origin, radius
    1.2 m, height 3 m) with a box niche cut into it along +y: mouth x in [-0.6, 0.6], z in [0.5, 2.1], a flat floor at
    y = -r + 0.30. On r = 1.2 m the mouth's sagitta is 0.16 m, so the mean of the mouth lies 5 cm inside the face.
    variant "recess", "flat" (no niche) or "hole" (the mouth has no data and nothing behind it). Labels: lateral
    face 0, top 1, floor 24, sides 20 / 21, top and bottom of the niche 22 / 23."""
    rng = _rng(seed)
    p = S.Parts()
    r, hh = float(radius), CURVED["height"]
    (x0, x1), (z0, z1), dep = CURVED["mouth_x"], CURVED["mouth_z"], CURVED["depth"]
    yf = -r + dep
    n = S._count(2 * math.pi * r * hh, h)
    phi, z = rng.uniform(0, 2 * math.pi, n), rng.uniform(0, hh, n)
    X = np.column_stack([r * np.cos(phi), r * np.sin(phi), z])
    N = np.column_stack([np.cos(phi), np.sin(phi), np.zeros(n)])
    if variant != "flat":
        hole = (X[:, 1] < 0) & (X[:, 0] > x0) & (X[:, 0] < x1) & (z > z0) & (z < z1)
        X, N = X[~hole], N[~hole]
    p.add(X, N, 0)
    n = S._count(math.pi * r * r, h)
    rr, th = r * np.sqrt(rng.uniform(0, 1, n)), rng.uniform(0, 2 * math.pi, n)
    p.add(np.column_stack([rr * np.cos(th), rr * np.sin(th), np.full(n, hh)]), np.tile([0, 0, 1.0], (n, 1)), 1)
    if variant == "recess":
        _rect(rng, h, (x0, x1), (z0, z1), yf, [0.0, -1.0, 0.0], 24, p)
        ys = -math.sqrt(r * r - x1 * x1)
        _side(rng, h, z0, z1, 0, x0, ys, yf, [1.0, 0.0, 0.0], 20, p)
        _side(rng, h, z0, z1, 0, x1, ys, yf, [-1.0, 0.0, 0.0], 21, p)
        for zz, nz, lab in ((z0, 1.0, 22), (z1, -1.0, 23)):
            m = S._count((x1 - x0) * dep, h)
            x, y = rng.uniform(x0, x1, m), rng.uniform(-r, yf, m)
            ok = y > -np.sqrt(r * r - x * x)
            k = int(ok.sum())
            p.add(np.column_stack([x[ok], y[ok], np.full(k, zz)]), np.tile([0, 0, nz], (k, 1)), lab)
    must = {"recess": "one cutter opening the whole mouth"}
    return S.finalize(p, rng, sigma=sigma, cap=0.0,
                      gt={"variant": variant, **CURVED, "radius": r, "floor_y": yf,
                          "must": must.get(variant, "no cutter")})


def curved_model(gt):
    """The W3 tower as a smooth revolve (flat caps included)."""
    from .models import Revolve
    return Revolve([0.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, gt["height"]], [gt["radius"], gt["radius"]])


# ----------------------------------------------------------------------------- registry

CASES = {
    "G1": ("box 4 x 3 x 2.5 m, yaw 17 deg", g1, "tests/test_kinematic.py", 3),
    "G2": ("gable house, pentagon 8 m, ridge 6 m, length 12 m", g2, "tests/test_kinematic.py", 3),
    "G3": ("cylinder r 1 m, h 3 m", g3, "tests/test_kinematic.py", 3),
    "G4": ("smooth onion dome (neck, bulb, spire)", g4, "tests/test_kinematic.py + test_ngon_merge.py", 3),
    "G5": ("octagonal onion dome, N 8, theta0 10 deg", g5, "tests/test_ngon_merge.py", 3),
    "G5b": ("G5 with 3 adjacent facets missing", g5b, "tests/test_ngon_merge.py", 3),
    "G5h": ("hexagonal onion dome, N 6, theta0 25 deg", g5h, "tests/test_ngon_merge.py", 3),
    "G6": ("gate: 2 posts, 14 bars r 12 mm at 120 mm, rail", g6, "tests/test_arrays.py (array); test_kinematic.py (bars)", 4),
    "G6r": ("ring of 12 pillars about a vertical axis, 2 missing", ring, "tests/test_arrays.py", 4),
    "G7": ("helical handrail, pitch 3 m, radius 1.2 m, tube 25 mm", g7, "tests/test_kinematic.py", 3),
    "G8": ("box tower + octagonal helm + 4 dormers", g8, "tests/test_arrays.py (card, joins); test_udecomp_build.py (watertight)", 6),
    "G9": ("organic blob, 12 Gaussian bumps", g9, "tests/test_mdl.py (mesh); test_kinematic.py (freeform)", 5),
    "G10": ("open half-dome shell seen only from outside", g10, "tests/test_udecomp_build.py (watertight wrap)", 6),
    "B1": ("uniform noise cloud in a 3 m cube", b1, "tests/test_mdl.py (no primitive); test_kinematic.py", 5),
    "B2": ("G1 with face +x unobserved", b2, "tests/test_mdl.py (prism, face flagged); test_kinematic.py", 5),
    "B3": ("elliptic cylinder 1.10 / 1.00 m, sigma 1 cm", b3, "tests/test_kinematic.py", 3),
    "B4": ("elliptic cylinder, sigma 8 cm", b4, "tests/test_kinematic.py", 3),
    "B5": ("G5 + wavy wire 2 cm off the surface", b5, "tests/test_ngon_merge.py", 3),
    "B6": ("two coplanar slabs, gap 1.5 sigma", b6, "tests/test_repair_e2e.py", 8),
    "B7": ("cone, fit forced to start as prism", b7, "tests/test_repair_e2e.py", 8),
    "B8": ("gate with 3 bars missing", b8, "tests/test_arrays.py", 4),
    "B9": ("G4 + oversized proposal (R + 30 cm)", b9, "tests/test_mdl.py (hard reject); test_ngon_merge.py (rays)", 5),
    "B10": ("wall seen by MVS and by bowed learned depth", b10, "tests/test_noise_model.py", 3),
    "B12": ("G1 with 2DGS-smoothed normals near edges", b12, "tests/test_kinematic.py", 3),
    "B13": ("G1 box vs a 6-vertex-per-face mesh of the same box", b13, "tests/test_mdl.py", 5),
    "B11": ("flat wall, painted stripe reported as 3D lines and a colour band", b11, "tests/test_segment.py", 2),
    "W1": ("noisy wall sliver + row of 8 window frames (parent lock)", wall_frames, "tests/test_parent_lock.py", 4),
    "O1": ("two boxes, the far one partly behind the near one", two_boxes, "tests/test_udecomp_render.py", 5),
    "V1": ("G1 box + a box with no points (missing volume)", unpointed_box, "tests/test_udecomp_volumes.py", 8),
    "V2": ("G1 box + a cylinder with no points (missing volume, another family)", unpointed_cylinder,
           "tests/test_udecomp_volumes.py", 8),
    "W2": ("pier with a 1.2 x 1.6 m niche (variants wide, opening, flat, hole, floaters)", recess_wall,
           "tests/test_udecomp_recess.py", 8),
    "W3": ("cylinder r 1.2 m with a 1.2 x 1.6 m niche (variants flat, hole)", curved_niche,
           "tests/test_udecomp_recess.py", 8),
}


def make(case_id, **kw):
    return CASES[case_id][1](**kw)
