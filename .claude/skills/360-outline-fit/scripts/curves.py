"""curves.py - polylines for the curved edges of a parametric model (references/model-format.md, "Curved edges").

    from curves import arch, circle, dome_profile, revolve_faces, revolve_outline

Library only, numpy. A model imports it when it is loaded through pflib.load_model (this folder is on sys.path then).
Every function returns the same number of points for every parameter value, so the fitter can follow a point.
  circle(center, radius, normal, start, sweep, n)   a full circle, a partial arc, a segmental arch
  arch(center, half_width, rise, along, up, n)      half ellipse; rise = half_width is the round arch
  dome_profile(radius, height, z0, n)               (r, z) of an elliptic cap, base to top
  revolve_faces(name, profile, center, axis, sides) facets for build(): self-occlusion and the silhouette
  revolve_outline(profile, C, center, axis, n)      what a camera at C sees as the outline of a turned shape: the
                                                    points where the view ray grazes the surface, for view_edges()
Research note: docs/research/thin-curved-tools.md
"""
import math

import numpy as np


def _unit(v):
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    if not np.isfinite(n) or n < 1e-12:
        raise ValueError("curves: a direction of length 0")
    return v / n


def basis(axis, x_dir=None):
    """right-handed (x, y, a) with a along the axis. x_dir: the direction of angle 0 (its part square to the axis);
    default: world x, or world y when the axis is nearly along x."""
    a = _unit(axis)
    x = np.asarray(x_dir if x_dir is not None else ((1.0, 0, 0) if abs(a[0]) < 0.9 else (0, 1.0, 0)), float)
    x = _unit(x - (x @ a) * a)
    return x, np.cross(a, x), a


def circle(center, radius, normal=(0, 0, 1), start=0.0, sweep=360.0, n=48, x_dir=None):
    """n + 1 points on a circle from `start` over `sweep` degrees, counter-clockwise about `normal`."""
    x, y, _ = basis(normal, x_dir)
    t = np.radians(start + np.linspace(0.0, sweep, n + 1))[:, None]
    return np.asarray(center, float) + float(radius) * (np.cos(t) * x + np.sin(t) * y)


def arch(center, half_width, rise=None, along=(1, 0, 0), up=(0, 0, 1), n=32):
    """half ellipse over `center` (middle of the springing line), from -along to +along."""
    u, v = _unit(along), _unit(up)
    t = np.linspace(math.pi, 0.0, n + 1)[:, None]
    h = half_width if rise is None else rise
    return np.asarray(center, float) + float(half_width) * np.cos(t) * u + float(h) * np.sin(t) * v


def dome_profile(radius, height, z0=0.0, n=24):
    """(r, z) rows of an elliptic cap: radius at z0, 0 at z0 + height."""
    t = np.linspace(0.0, math.pi / 2, n + 1)
    return np.stack([float(radius) * np.cos(t), z0 + float(height) * np.sin(t)], 1)


def revolve_faces(name, profile, center=(0, 0, 0), axis=(0, 0, 1), sides=48):
    """[(name_f<i>, polygon)] of the turned profile, facets inscribed in the true surface."""
    x, y, a = basis(axis)
    c, p = np.asarray(center, float), np.array(profile, float)
    p[np.abs(p[:, 0]) < 1e-9, 0] = 0.0                                     # one apex point, not `sides` of them
    ang = [2 * math.pi * (j % sides) / sides for j in range(sides + 1)]     # the last point IS the first: no open seam
    rows = [[c + r * (math.cos(t) * x + math.sin(t) * y) + z * a for t in ang] for r, z in p]
    out = []
    for i in range(len(p) - 1):
        for j in range(sides):
            q = [rows[i][j], rows[i][j + 1], rows[i + 1][j + 1], rows[i + 1][j]]
            if p[i + 1][0] < 1e-9:
                q = q[:3]
            elif p[i][0] < 1e-9:
                q = [q[0], q[2], q[3]]
            out.append(("{}_f{}".format(name, len(out)), np.array(q)))
    return out


def resample(pts, n):
    """n + 1 points at equal length steps along a polyline."""
    pts = np.asarray(pts, float)
    s = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    t = np.linspace(0.0, s[-1], n + 1)
    return np.stack([np.interp(t, s, pts[:, k]) for k in range(pts.shape[1])], 1)


def revolve_outline(profile, C, center=(0, 0, 0), axis=(0, 0, 1), n=48, dense=400):
    """[(tag, (n + 1) x 3 points)] of the outline of a turned shape seen from C (same coordinates as center).

    The profile is one SMOOTH piece, (r, z) rows; a crease (shaft to cap, shoulder of a vase) ends a piece: call once
    per piece. At height z with profile normal (nr, nz) the surface point at angle d from the camera's direction
    grazes the view ray when n . (C - X) = 0, i.e. cos d = (r - nz (Cz - z) / nr) / (camera's distance to the axis).
    Tags: `L`, `R` for the two sides, `O` when they join over the top or the bottom; a number follows when a profile
    has more than one such stretch."""
    x, y, a = basis(axis)
    q = np.asarray(C, float) - np.asarray(center, float)
    cz, ch = float(q @ a), float(math.hypot(q @ x, q @ y))
    if ch < 1e-9:
        return []                                      # on the axis: the outline is a circle, a rim edge gives it
    phi = math.atan2(q @ y, q @ x)
    p = np.asarray(profile, float)
    L = np.r_[0.0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
    # smooth tangent at the profile's points, then linear in between
    tan = np.gradient(p, L, axis=0, edge_order=2 if len(p) > 2 else 1)
    s = np.linspace(0, L[-1], dense + 1)
    r, z = np.interp(s, L, p[:, 0]), np.interp(s, L, p[:, 1])
    dr, dz = np.interp(s, L, tan[:, 0]), np.interp(s, L, tan[:, 1])
    nr, nz = np.where(np.abs(dz) < 1e-9, 1e-9, dz), -dr
    cosd = (r - nz * (cz - z) / nr) / ch
    ok = np.abs(cosd) <= 1.0
    out, i = [], 0

    def at(rr, zz, d):
        t = phi + d
        return np.asarray(center, float) + rr * (math.cos(t) * x + math.sin(t) * y) + zz * a

    def closing(i_ok, i_bad):
        """the point where |cos d| reaches 1 between a valid and an invalid step."""
        lim = math.copysign(1.0, cosd[i_bad])
        k = (lim - cosd[i_ok]) / (cosd[i_bad] - cosd[i_ok])
        return at(r[i_ok] + k * (r[i_bad] - r[i_ok]), z[i_ok] + k * (z[i_bad] - z[i_ok]), 0.0 if lim > 0 else math.pi)

    while i <= dense:
        if not ok[i]:
            i += 1
            continue
        j = i
        while j < dense and ok[j + 1]:
            j += 1
        if j - i >= 2:
            d = np.arccos(cosd[i:j + 1])
            left = [at(r[k], z[k], d[k - i]) for k in range(i, j + 1)]
            right = [at(r[k], z[k], -d[k - i]) for k in range(i, j + 1)]
            tag = "" if not out else str(len(out))
            lo = closing(i, i - 1) if i > 0 else None
            hi = closing(j, j + 1) if j < dense else None
            if hi is not None and lo is not None:
                out.append(("O" + tag, resample([lo] + left + [hi] + right[::-1] + [lo], n)))
            elif hi is not None:
                out.append(("O" + tag, resample(left + [hi] + right[::-1], n)))
            elif lo is not None:
                out.append(("O" + tag, resample(left[::-1] + [lo] + right, n)))
            else:
                out.append(("L" + tag, resample(left, n)))
                out.append(("R" + tag, resample(right, n)))
        i = j + 1
    return out
