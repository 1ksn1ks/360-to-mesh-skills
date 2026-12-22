"""Card families as geometric models (research note sections 1, 6 and 14).

Every model gives what the description length of section 6 needs, and nothing else:

- residual(P): unsigned distance from points to the surface (m), for the 3D data term;
- sample(h, rng): surface points and outward normals at spacing about h, for silhouettes and free space;
- creases(h): crease samples (dihedral angle > 20 deg) with the normals of both adjacent faces;
- area(): surface area (m^2), which prices the position of an inlier along the surface;
- cost(): parameter counts (lengths, angles, integers with their range, raw bits, mesh vertices);
- moved(Rm, t): the same model after x -> Rm x + t (array members);
- anchor(), axis(), signature(): what the array search compares;
- params(): JSON-ready parameters for card.json.

Families (section 1): prism, extrusion, sweep, ngon_revolve, loft, superquadric, array, mesh. superquadric
has no model here yet (section 14.5). numpy + scipy only.
"""
import math

import numpy as np
from scipy.spatial import cKDTree

FAMILIES = ("prism", "extrusion", "sweep", "ngon_revolve", "loft", "superquadric", "array", "mesh")
CREASE_DEG = 20.0                 # section 6: creases are model edges with a dihedral angle > 20 deg
N_SIDES = 15                      # N in {3 ... 16, inf}: 15 values
MAX_VERTS = 64                    # outline vertices, loft sections and loft columns are coded up to 64
MAX_COUNT = 256                   # array members
_TAN_CREASE = math.radians(CREASE_DEG)


def unit(v):
    v = np.asarray(v, float)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n == 0, 1.0, n)


def basis(d):
    d = unit(d)
    a = np.array([1.0, 0, 0]) if abs(d[0]) < 0.9 else np.array([0, 1.0, 0])
    e1 = unit(a - (a @ d) * d)
    return e1, np.cross(d, e1)


def rotation(axis, angle):
    """Rodrigues rotation matrix about a unit axis."""
    k = unit(axis)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(angle) * K + (1 - math.cos(angle)) * (K @ K)


def _count(area, h):
    return max(1, int(math.ceil(area / (h * h))))


def _empty3():
    return np.zeros((0, 3))


def _seg_dist2(Q, A, B, chunk=4096):
    """Squared distance from 2D points Q (n, 2) to the nearest of the segments A[i] -> B[i]."""
    out = np.empty(len(Q))
    AB = B - A
    L2 = np.maximum((AB ** 2).sum(1), 1e-18)
    for s in range(0, len(Q), chunk):
        q = Q[s:s + chunk]
        t = np.clip(((q[:, None, :] - A[None]) * AB[None]).sum(-1) / L2[None], 0.0, 1.0)
        d = q[:, None, :] - (A[None] + t[..., None] * AB[None])
        out[s:s + chunk] = (d ** 2).sum(-1).min(1)
    return out


def _inside_polygon(Q, V):
    """Even-odd rule, vectorised over the edges."""
    A, B = V, np.roll(V, -1, axis=0)
    y = Q[:, 1:2]
    cond = (A[None, :, 1] > y) != (B[None, :, 1] > y)
    dy = np.where(np.abs(B[:, 1] - A[:, 1]) < 1e-18, 1e-18, B[:, 1] - A[:, 1])
    xint = A[None, :, 0] + (y - A[None, :, 1]) * (B[None, :, 0] - A[None, :, 0]) / dy[None]
    return (np.sum(cond & (Q[:, 0:1] < xint), axis=1) % 2) == 1


def _polygon_area(V):
    x, y = V[:, 0], V[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _turn_creases(V, closed=True):
    """Indices of polyline vertices whose turning angle exceeds CREASE_DEG."""
    n = len(V)
    idx = range(n) if closed else range(1, n - 1)
    out = []
    for i in idx:
        a = V[i] - V[i - 1]
        b = V[(i + 1) % n] - V[i]
        if np.linalg.norm(a) < 1e-12 or np.linalg.norm(b) < 1e-12:
            continue
        c = float(np.clip(unit(a) @ unit(b), -1, 1))
        if math.acos(c) > _TAN_CREASE:
            out.append(i)
    return out


class Model:
    family = None

    def creases(self, h):
        return _empty3(), _empty3(), _empty3()

    def n_params(self):
        c = self.cost()
        return int(c.get("lengths", 0) + c.get("angles", 0) + len(c.get("ints", [])) + 3 * c.get("vertices", 0))

    def axis(self):
        return None

    def signature(self):
        return np.zeros(0)

    def extent(self):
        """Interval of the model along its axis (absolute coordinate a . d), or None."""
        return None

    def with_extent(self, s0, s1):
        return self


# ----------------------------------------------------------------------------- prism (box)

class Prism(Model):
    """Box: centre, size (3), axes (3 x 3, columns = local x, y, z). Section 6 scale check: 9 parameters."""
    family = "prism"

    def __init__(self, center, size, axes):
        self.c = np.asarray(center, float)
        self.size = np.abs(np.asarray(size, float))
        self.A = np.asarray(axes, float)
        self.half = self.size / 2

    def sdf(self, P):
        """Exact signed distance (negative inside)."""
        q = np.abs((np.asarray(P, float) - self.c) @ self.A) - self.half
        out = np.linalg.norm(np.maximum(q, 0.0), axis=1)
        ins = np.minimum(q.max(1), 0.0)
        return out + ins

    def residual(self, P):
        return np.abs(self.sdf(P))

    def sample(self, h, rng):
        Ps, Ns = [], []
        for ax in range(3):
            u, v = [i for i in range(3) if i != ax]
            for sgn in (1.0, -1.0):
                n = _count(self.size[u] * self.size[v], h)
                L = np.zeros((n, 3))
                L[:, u] = rng.uniform(-self.half[u], self.half[u], n)
                L[:, v] = rng.uniform(-self.half[v], self.half[v], n)
                L[:, ax] = sgn * self.half[ax]
                Ps.append(L @ self.A.T + self.c)
                Ns.append(np.tile(sgn * self.A[:, ax], (n, 1)))
        return np.concatenate(Ps), np.concatenate(Ns)

    def creases(self, h):
        X, N1, N2 = [], [], []
        for ax in range(3):
            b, c = [i for i in range(3) if i != ax]
            m = max(2, int(math.ceil(self.size[ax] / h)) + 1)
            s = np.linspace(-self.half[ax], self.half[ax], m)
            for sb in (1.0, -1.0):
                for sc in (1.0, -1.0):
                    L = np.zeros((m, 3))
                    L[:, ax] = s
                    L[:, b] = sb * self.half[b]
                    L[:, c] = sc * self.half[c]
                    X.append(L @ self.A.T + self.c)
                    N1.append(np.tile(sb * self.A[:, b], (m, 1)))
                    N2.append(np.tile(sc * self.A[:, c], (m, 1)))
        return np.concatenate(X), np.concatenate(N1), np.concatenate(N2)

    def area(self):
        a, b, c = self.size
        return 2 * (a * b + b * c + c * a)

    def cost(self):
        return {"lengths": 6, "angles": 3, "ints": []}

    def moved(self, Rm, t):
        return Prism(Rm @ self.c + t, self.size, Rm @ self.A)

    def anchor(self):
        return self.c

    def signature(self):
        return np.sort(self.size)

    def params(self):
        yaw = math.atan2(self.A[1, 0], self.A[0, 0])
        return {"center": self.c, "size": self.size, "axes": self.A.T, "yaw": yaw}


# ----------------------------------------------------------------------------- extrusion

class Extrusion(Model):
    """2D outline in the plane (u, v) through origin, extruded along t over [0, length].

    kind 'polygon' (outline = (V, 2) vertices, made counter-clockwise), 'circle' (outline = radius, centred on
    the origin) or 'ellipse' (outline = (a, b) along u and v). Flat caps at both ends."""
    family = "extrusion"
    ELLIPSE_VERTS = 256

    def __init__(self, origin, t, u, length, kind, outline, unobserved_edges=()):
        self.o = np.asarray(origin, float)
        self.t = unit(t)
        u = np.asarray(u, float)
        self.u = unit(u - (u @ self.t) * self.t)
        self.v = np.cross(self.t, self.u)
        self.L = float(length)
        self.kind = kind
        self.unobserved_edges = list(unobserved_edges)
        if kind == "polygon":
            V = np.asarray(outline, float)
            if _polygon_area(V) < 0:
                V = V[::-1]
                n = len(V)
                self.unobserved_edges = [(n - 2 - e) % n for e in self.unobserved_edges]
            self.outline = V
        elif kind == "circle":
            self.outline = float(outline)
        elif kind == "ellipse":
            self.outline = (float(outline[0]), float(outline[1]))
        else:
            raise ValueError(kind)

    # -- 2D outline
    def boundary(self, h=None):
        """Closed boundary polyline (counter-clockwise) at spacing about h for curved outlines."""
        if self.kind == "polygon":
            return self.outline
        if self.kind == "circle":
            r = self.outline
            m = max(64, int(math.ceil(2 * math.pi * r / h))) if h else 256
            th = np.linspace(0, 2 * math.pi, m, endpoint=False)
            return np.column_stack([r * np.cos(th), r * np.sin(th)])
        a, b = self.outline
        m = max(self.ELLIPSE_VERTS, int(math.ceil(2 * math.pi * max(a, b) / h))) if h else self.ELLIPSE_VERTS
        th = np.linspace(0, 2 * math.pi, m, endpoint=False)
        return np.column_stack([a * np.cos(th), b * np.sin(th)])

    def _sd2(self, Q):
        if self.kind == "circle":
            return np.linalg.norm(Q, axis=1) - self.outline
        V = self.boundary()
        d = np.sqrt(_seg_dist2(Q, V, np.roll(V, -1, axis=0)))
        return np.where(_inside_polygon(Q, V), -d, d)

    def _local(self, P):
        q = np.asarray(P, float) - self.o
        return np.column_stack([q @ self.u, q @ self.v]), q @ self.t

    def sdf(self, P):
        """Exact signed distance (negative inside)."""
        Q, s = self._local(P)
        w0 = self._sd2(Q)
        w1 = np.abs(s - self.L / 2) - self.L / 2
        return np.minimum(np.maximum(w0, w1), 0.0) + np.hypot(np.maximum(w0, 0.0), np.maximum(w1, 0.0))

    def residual(self, P):
        return np.abs(self.sdf(P))

    def outline_area(self):
        if self.kind == "circle":
            return math.pi * self.outline ** 2
        if self.kind == "ellipse":
            return math.pi * self.outline[0] * self.outline[1]
        return abs(_polygon_area(self.outline))

    def perimeter(self):
        V = self.boundary()
        return float(np.linalg.norm(np.roll(V, -1, axis=0) - V, axis=1).sum())

    def _world(self, Q, s):
        return self.o + Q[:, :1] * self.u + Q[:, 1:2] * self.v + s[:, None] * self.t

    def sample(self, h, rng):
        V = self.boundary(h)
        E = np.roll(V, -1, axis=0) - V
        el = np.linalg.norm(E, axis=1)
        n_side = _count(el.sum() * self.L, h)
        k = rng.choice(len(V), n_side, p=el / el.sum())
        a = rng.uniform(size=n_side)
        Q = V[k] + a[:, None] * E[k]
        nrm2 = unit(np.column_stack([E[k, 1], -E[k, 0]]))
        s = rng.uniform(0, self.L, n_side)
        Ps = [self._world(Q, s)]
        Ns = [nrm2[:, :1] * self.u + nrm2[:, 1:2] * self.v]
        lo, hi = V.min(0), V.max(0)
        box = float(np.prod(hi - lo))
        n_cap = _count(self.outline_area(), h)
        for s0, sgn in ((0.0, -1.0), (self.L, 1.0)):
            m = int(n_cap * box / max(self.outline_area(), 1e-12) * 1.2) + 8
            q = rng.uniform(lo, hi, size=(m, 2))
            q = q[self._sd2(q) <= 0][:n_cap]
            Ps.append(self._world(q, np.full(len(q), s0)))
            Ns.append(np.tile(sgn * self.t, (len(q), 1)))
        return np.concatenate(Ps), np.concatenate(Ns)

    def creases(self, h):
        V = self.boundary(h)
        E = np.roll(V, -1, axis=0) - V
        nrm2 = unit(np.column_stack([E[:, 1], -E[:, 0]]))
        n3 = nrm2[:, :1] * self.u + nrm2[:, 1:2] * self.v
        X, N1, N2 = [], [], []
        m = max(2, int(math.ceil(self.L / h)) + 1)
        s = np.linspace(0, self.L, m)
        for i in _turn_creases(V):                                  # vertical edges at outline corners
            X.append(self._world(np.tile(V[i], (m, 1)), s))
            N1.append(np.tile(n3[i - 1], (m, 1)))
            N2.append(np.tile(n3[i], (m, 1)))
        for i in range(len(V)):                                     # cap rims
            k = max(1, int(math.ceil(np.linalg.norm(E[i]) / h)))
            a = (np.arange(k) + 0.5) / k
            Q = V[i] + a[:, None] * E[i]
            for s0, sgn in ((0.0, -1.0), (self.L, 1.0)):
                X.append(self._world(Q, np.full(k, s0)))
                N1.append(np.tile(n3[i], (k, 1)))
                N2.append(np.tile(sgn * self.t, (k, 1)))
        return np.concatenate(X), np.concatenate(N1), np.concatenate(N2)

    def area(self):
        return self.perimeter() * self.L + 2 * self.outline_area()

    def cost(self):
        # direction 2 angles and the base offset along t; the outline carries the in-plane position
        if self.kind == "circle":
            return {"lengths": 5, "angles": 2, "ints": []}            # offset, centre (2), radius, length
        if self.kind == "ellipse":
            return {"lengths": 6, "angles": 3, "ints": []}            # + second semi-axis, + in-plane rotation
        return {"lengths": 2 * len(self.outline) + 2, "angles": 2, "ints": [MAX_VERTS]}

    def moved(self, Rm, t):
        return Extrusion(Rm @ self.o + t, Rm @ self.t, Rm @ self.u, self.L, self.kind, self.outline,
                         self.unobserved_edges)

    def centroid2(self):
        if self.kind != "polygon":
            return np.zeros(2)
        return self.outline.mean(0)

    def anchor(self):
        c = self.centroid2()
        return self.o + c[0] * self.u + c[1] * self.v + 0.5 * self.L * self.t

    def axis(self):
        return self.t

    def signature(self):
        if self.kind == "circle":
            return np.array([self.outline])
        if self.kind == "ellipse":
            return np.array(sorted(self.outline))
        return np.array([self.perimeter(), math.sqrt(self.outline_area())])

    def extent(self):
        s0 = float(self.o @ self.t)
        return s0, s0 + self.L

    def with_extent(self, s0, s1):
        o = self.o + (s0 - float(self.o @ self.t)) * self.t
        return Extrusion(o, self.t, self.u, s1 - s0, self.kind, self.outline, self.unobserved_edges)

    def params(self):
        p = {"origin": self.o, "direction": self.t, "u": self.u, "length": self.L, "outline_type": self.kind}
        if self.kind == "polygon":
            p["outline"] = self.outline
            p["unobserved_edges"] = self.unobserved_edges
        elif self.kind == "circle":
            p["radius"] = self.outline
        else:
            p["semi_axes"] = list(self.outline)
        return p


# ----------------------------------------------------------------------------- ngon_revolve

class Revolve(Model):
    """Surface of revolution about the line (axis_point, axis_dir). Profile nodes (z, R): z along the axis from
    axis_point, R the radius (N = 0, smooth) or the circumradius of a regular N-gon slice whose first corner is
    at theta0 in the frame (e1, e2). The closed path (z0, 0) -> nodes -> (zK, 0) adds flat caps."""
    family = "ngon_revolve"

    def __init__(self, axis_point, axis_dir, z, R, N=0, theta0=0.0, frame=None, profile_params=None,
                 segments=None):
        self.a = np.asarray(axis_point, float)
        self.d = unit(axis_dir)
        z, R = np.asarray(z, float), np.asarray(R, float)
        ok = np.isfinite(z) & np.isfinite(R)
        o = np.argsort(z[ok])
        self.z, self.R = z[ok][o], np.maximum(R[ok][o], 0.0)
        self.N = 0 if (N is None or not np.isfinite(N)) else int(N)
        self.theta0 = float(theta0 or 0.0) if self.N else 0.0
        if frame is None:
            e1, _ = basis(self.d)
        else:
            e1 = unit(np.asarray(frame[0], float) - (np.asarray(frame[0], float) @ self.d) * self.d)
        self.e1, self.e2 = e1, np.cross(self.d, e1)
        self.c = math.cos(math.pi / self.N) if self.N else 1.0
        self.A = self.R * self.c
        self.profile_params = profile_params
        self.segments = segments
        zs = np.concatenate([[self.z[0]], self.z, [self.z[-1]]])
        ss = np.concatenate([[0.0], self.A, [0.0]])
        self.path = np.column_stack([zs, ss])

    def _facets(self):
        k = np.arange(self.N)
        beta = self.theta0 + math.pi / self.N + 2 * math.pi * k / self.N
        return beta

    def _zs(self, P):
        q = np.asarray(P, float) - self.a
        z = q @ self.d
        x, y = q @ self.e1, q @ self.e2
        if self.N:
            b = self._facets()
            s = (x[:, None] * np.cos(b)[None] + y[:, None] * np.sin(b)[None]).max(1)
        else:
            s = np.hypot(x, y)
        return z, s

    def residual(self, P):
        z, s = self._zs(P)
        return np.sqrt(_seg_dist2(np.column_stack([z, s]), self.path[:-1], self.path[1:]))

    def sdf(self, P):
        """Signed distance: the profile path closed along the axis is the meridian section."""
        z, s = self._zs(P)
        Q = np.column_stack([z, s])
        d = np.sqrt(_seg_dist2(Q, self.path[:-1], self.path[1:]))
        return np.where(_inside_polygon(Q, self.path), -d, d)

    def lateral_residual(self, P):
        """Distance to the profile alone, without the closing caps."""
        z, s = self._zs(P)
        if len(self.z) < 2:
            return np.full(len(z), np.inf)
        return np.sqrt(_seg_dist2(np.column_stack([z, s]), self.path[1:-2], self.path[2:-1]))

    def _radial(self, phi):
        """Point direction at azimuth phi and the facet normal it lies on (N-gon) or itself (smooth)."""
        r = np.cos(phi)[:, None] * self.e1 + np.sin(phi)[:, None] * self.e2
        if not self.N:
            return r, r, np.ones(len(phi))
        w = 2 * math.pi / self.N
        k = np.floor((phi - self.theta0) / w)
        beta = self.theta0 + w * k + math.pi / self.N
        nf = np.cos(beta)[:, None] * self.e1 + np.sin(beta)[:, None] * self.e2
        scale = 1.0 / np.cos(phi - beta)
        return r, nf, scale

    def _seg_area(self, s0, s1, length):
        per = 2 * math.pi if not self.N else 2 * self.N * math.tan(math.pi / self.N)
        return per * 0.5 * (s0 + s1) * length

    def sample(self, h, rng):
        Ps, Ns = [], []
        for (z0, s0), (z1, s1) in zip(self.path[:-1], self.path[1:]):
            ln = math.hypot(z1 - z0, s1 - s0)
            if ln < 1e-12:
                continue
            n = _count(self._seg_area(s0, s1, ln), h)
            u = rng.uniform(size=n)
            if abs(s1 - s0) < 1e-9 * max(1.0, s0):
                t = u
            else:                                    # density proportional to the radius along the segment
                t = (-s0 + np.sqrt(s0 * s0 + (s1 - s0) * u * (s0 + s1))) / (s1 - s0)
            z = z0 + t * (z1 - z0)
            s = s0 + t * (s1 - s0)
            phi = rng.uniform(0, 2 * math.pi, n)
            r, nf, scale = self._radial(phi)
            Ps.append(self.a + z[:, None] * self.d + (s * scale)[:, None] * r)
            Ns.append(unit((z1 - z0) / ln * nf - (s1 - s0) / ln * self.d))
        return np.concatenate(Ps), np.concatenate(Ns)

    def creases(self, h):
        X, N1, N2 = [], [], []
        P = self.path
        segs = [(P[i], P[i + 1]) for i in range(len(P) - 1) if np.linalg.norm(P[i + 1] - P[i]) > 1e-12]

        def seg_normal(a, b, nf):
            dz, ds = (b - a) / np.linalg.norm(b - a)
            return unit(dz * nf - ds * self.d)

        for (a0, b0), (a1, b1) in zip(segs[:-1], segs[1:]):       # rings where the profile turns > 20 deg
            t0, t1 = unit(b0 - a0), unit(b1 - a1)
            if math.acos(float(np.clip(t0 @ t1, -1, 1))) <= _TAN_CREASE or b0[1] < 1e-6:
                continue
            per = 2 * math.pi * b0[1] / self.c
            m = max(8, int(math.ceil(per / h)))
            phi = np.linspace(0, 2 * math.pi, m, endpoint=False)
            r, nf, scale = self._radial(phi)
            X.append(self.a + b0[0] * self.d + (b0[1] * scale)[:, None] * r)
            N1.append(seg_normal(a0, b0, nf))
            N2.append(seg_normal(a1, b1, nf))
        if self.N and 360.0 / self.N > CREASE_DEG:                  # facet corners
            w = 2 * math.pi / self.N
            for k in range(self.N):
                g = self.theta0 + w * k
                rdir = math.cos(g) * self.e1 + math.sin(g) * self.e2
                bl, br = g - math.pi / self.N, g + math.pi / self.N
                nl = math.cos(bl) * self.e1 + math.sin(bl) * self.e2
                nr = math.cos(br) * self.e1 + math.sin(br) * self.e2
                for (z0, s0), (z1, s1) in zip(P[1:-2], P[2:-1]):
                    ln = math.hypot(z1 - z0, (s1 - s0) / self.c)
                    m = max(1, int(math.ceil(ln / h)))
                    tt = (np.arange(m) + 0.5) / m
                    z = z0 + tt * (z1 - z0)
                    Rr = (s0 + tt * (s1 - s0)) / self.c
                    X.append(self.a + z[:, None] * self.d + Rr[:, None] * rdir)
                    dz, ds = z1 - z0, s1 - s0
                    N1.append(np.tile(unit(dz * nl - ds * self.d), (m, 1)))
                    N2.append(np.tile(unit(dz * nr - ds * self.d), (m, 1)))
        if not X:
            return _empty3(), _empty3(), _empty3()
        return np.concatenate(X), np.concatenate(N1), np.concatenate(N2)

    def area(self):
        return float(sum(self._seg_area(a[1], b[1], np.linalg.norm(b - a)) for a, b in zip(self.path[:-1],
                                                                                          self.path[1:])))

    def cost(self):
        prof = self.profile_params if self.profile_params is not None else 2 * len(self.z)
        return {"lengths": 2 + int(prof), "angles": 2 + (1 if self.N else 0), "ints": [N_SIDES]}

    def moved(self, Rm, t):
        return Revolve(Rm @ self.a + t, Rm @ self.d, self.z, self.R, self.N, self.theta0, (Rm @ self.e1, None),
                       self.profile_params, self.segments)

    def anchor(self):
        return self.a + 0.5 * (self.z[0] + self.z[-1]) * self.d

    def axis(self):
        return self.d

    def signature(self):
        return np.array([float(np.median(self.R))])

    def extent(self):
        s = float(self.a @ self.d)
        return s + self.z[0], s + self.z[-1]

    def with_extent(self, s0, s1):
        base = float(self.a @ self.d)
        z0, z1 = s0 - base, s1 - base
        zz = np.concatenate([[z0], self.z[(self.z > z0) & (self.z < z1)], [z1]])
        RR = np.interp(zz, self.z, self.R)
        return Revolve(self.a, self.d, zz, RR, self.N, self.theta0, (self.e1, None), self.profile_params,
                       self.segments)

    def params(self):
        p = {"axis_point": self.a, "axis_dir": self.d, "frame_e1": self.e1,
             "N": self.N if self.N else "inf",
             "profile": [{"z": float(z), "R": float(r)} for z, r in zip(self.z, self.R)]}
        if self.N:
            p["theta0"] = self.theta0
        if self.segments:
            p["profile_segments"] = [{"type": s["type"], "z0": float(s["z0"]), "z1": float(s["z1"])}
                                     for s in self.segments]
        return p


# ----------------------------------------------------------------------------- sweep (helix tube)

class Sweep(Model):
    """Tube of radius `tube` along a helix about (axis_point, axis_dir): radius Rh, pitch per turn, phase,
    from z0 to z1 along the axis."""
    family = "sweep"

    def __init__(self, axis_point, axis_dir, radius, pitch, phase, z0, z1, tube, frame=None):
        self.a = np.asarray(axis_point, float)
        self.d = unit(axis_dir)
        e1 = basis(self.d)[0] if frame is None else unit(np.asarray(frame[0], float))
        self.e1, self.e2 = e1, np.cross(self.d, e1)
        self.Rh, self.pitch, self.phase = float(radius), float(pitch), float(phase)
        self.z0, self.z1, self.tube = float(z0), float(z1), float(tube)
        self._tree = None

    def _curve(self, h):
        p = self.pitch / (2 * math.pi)
        S = (self.z1 - self.z0) / p if abs(p) > 1e-12 else 0.0
        L = abs(S) * math.hypot(self.Rh, p)
        m = max(2, int(math.ceil(L / h)) + 1)
        s = np.linspace(0, S, m)
        ang = s + self.phase
        C = (self.a + self.Rh * (np.cos(ang)[:, None] * self.e1 + np.sin(ang)[:, None] * self.e2)
             + (self.z0 + p * s)[:, None] * self.d)
        T = unit(self.Rh * (-np.sin(ang)[:, None] * self.e1 + np.cos(ang)[:, None] * self.e2) + p * self.d)
        return C, T, L

    def residual(self, P):
        if self._tree is None:
            C, _, _ = self._curve(max(1e-3, min(self.tube / 2, 0.005)))
            self._tree = cKDTree(C)
        dist, _ = self._tree.query(np.asarray(P, float))
        return np.abs(dist - self.tube)

    def sample(self, h, rng):
        C, T, L = self._curve(h / 4)
        n = _count(2 * math.pi * self.tube * L, h)
        k = rng.integers(0, len(C), n)
        a = unit(np.cross(T[k], self.d) + 1e-9)
        b = np.cross(T[k], a)
        v = rng.uniform(0, 2 * math.pi, n)
        nrm = np.cos(v)[:, None] * a + np.sin(v)[:, None] * b
        return C[k] + self.tube * nrm, nrm

    def area(self):
        return 2 * math.pi * self.tube * self._curve(0.01)[2]

    def cost(self):
        return {"lengths": 7, "angles": 3, "ints": []}

    def moved(self, Rm, t):
        return Sweep(Rm @ self.a + t, Rm @ self.d, self.Rh, self.pitch, self.phase, self.z0, self.z1, self.tube,
                     (Rm @ self.e1, None))

    def anchor(self):
        return self.a + 0.5 * (self.z0 + self.z1) * self.d

    def axis(self):
        return self.d

    def signature(self):
        return np.array([self.Rh, abs(self.pitch), self.tube])

    def params(self):
        return {"axis_point": self.a, "axis_dir": self.d, "frame_e1": self.e1, "curve": "helix",
                "radius": self.Rh, "pitch": self.pitch, "phase": self.phase, "z0": self.z0, "z1": self.z1,
                "profile": {"type": "circle", "radius": self.tube}}


# ----------------------------------------------------------------------------- loft

class Loft(Model):
    """Star-shaped sections stacked along an axis: radii (K, M) at heights z (K) and azimuths 2 pi j / M,
    bilinear between them, flat caps at both ends."""
    family = "loft"

    def __init__(self, axis_point, axis_dir, z, radii, frame=None):
        self.a = np.asarray(axis_point, float)
        self.d = unit(axis_dir)
        e1 = basis(self.d)[0] if frame is None else unit(np.asarray(frame[0], float))
        self.e1, self.e2 = e1, np.cross(self.d, e1)
        self.z = np.asarray(z, float)
        self.r = np.maximum(np.asarray(radii, float), 0.0)
        self.K, self.M = self.r.shape

    def _r(self, z, phi):
        j = np.mod(phi, 2 * math.pi) / (2 * math.pi) * self.M
        j0 = np.floor(j).astype(int) % self.M
        j1 = (j0 + 1) % self.M
        f = j - np.floor(j)
        zc = np.clip(z, self.z[0], self.z[-1])
        c0 = np.array([np.interp(zc, self.z, self.r[:, i]) for i in range(self.M)])   # (M, n)
        n = np.arange(len(z))
        return (1 - f) * c0[j0, n] + f * c0[j1, n]

    def _cyl(self, P):
        q = np.asarray(P, float) - self.a
        z = q @ self.d
        x, y = q @ self.e1, q @ self.e2
        return z, np.hypot(x, y), np.arctan2(y, x)

    def residual(self, P):
        z, rho, phi = self._cyl(P)
        eps = 1e-3
        r = self._r(z, phi)
        rz = (self._r(z + eps, phi) - self._r(z - eps, phi)) / (2 * eps)
        rp = (self._r(z, phi + eps) - self._r(z, phi - eps)) / (2 * eps) / np.maximum(rho, 1e-6)
        out = np.maximum.reduce([self.z[0] - z, z - self.z[-1], np.zeros(len(z))])
        lat = np.hypot((rho - r) / np.sqrt(1 + rz ** 2 + rp ** 2), out)
        best = lat
        for ze in (self.z[0], self.z[-1]):
            re = self._r(np.full(len(z), ze), phi)
            cap = np.where(rho <= re, np.abs(z - ze), np.hypot(z - ze, rho - re))
            best = np.minimum(best, cap)
        return best

    def sample(self, h, rng):
        zr = self.z[-1] - self.z[0]
        rmax = float(self.r.max())
        n = _count(2 * math.pi * float(self.r.mean()) * zr, h)
        z = rng.uniform(self.z[0], self.z[-1], n)
        phi = rng.uniform(0, 2 * math.pi, n)
        r = self._r(z, phi)
        eps = 1e-3
        rz = (self._r(z + eps, phi) - self._r(z - eps, phi)) / (2 * eps)
        rp = (self._r(z, phi + eps) - self._r(z, phi - eps)) / (2 * eps)
        radial = np.cos(phi)[:, None] * self.e1 + np.sin(phi)[:, None] * self.e2
        tang = -np.sin(phi)[:, None] * self.e1 + np.cos(phi)[:, None] * self.e2
        Ps = [self.a + z[:, None] * self.d + r[:, None] * radial]
        Ns = [unit(radial - rz[:, None] * self.d - (rp / np.maximum(r, 1e-6))[:, None] * tang)]
        for ze, sgn in ((self.z[0], -1.0), (self.z[-1], 1.0)):
            m = _count(math.pi * rmax ** 2, h)
            phi = rng.uniform(0, 2 * math.pi, m)
            rr = rmax * np.sqrt(rng.uniform(size=m))
            keep = rr <= self._r(np.full(m, ze), phi)
            radial = np.cos(phi[keep])[:, None] * self.e1 + np.sin(phi[keep])[:, None] * self.e2
            Ps.append(self.a + ze * self.d + rr[keep][:, None] * radial)
            Ns.append(np.tile(sgn * self.d, (int(keep.sum()), 1)))
        return np.concatenate(Ps), np.concatenate(Ns)

    def area(self):
        lat = 2 * math.pi * float(self.r.mean()) * (self.z[-1] - self.z[0])
        caps = sum(0.5 * float(np.sum(self.r[k] ** 2)) * 2 * math.pi / self.M for k in (0, -1))
        return lat + caps

    def cost(self):
        return {"lengths": 2 + self.K + self.K * self.M, "angles": 2, "ints": [MAX_VERTS, MAX_VERTS]}

    def moved(self, Rm, t):
        return Loft(Rm @ self.a + t, Rm @ self.d, self.z, self.r, (Rm @ self.e1, None))

    def anchor(self):
        return self.a + 0.5 * (self.z[0] + self.z[-1]) * self.d

    def axis(self):
        return self.d

    def signature(self):
        return np.array([float(self.r.mean())])

    def params(self):
        return {"axis_point": self.a, "axis_dir": self.d, "frame_e1": self.e1, "z": self.z,
                "sections": self.r, "azimuths": self.M}


# ----------------------------------------------------------------------------- array

class Array(Model):
    """Base part repeated `count` times: translation by j * generator, or rotation by j * angle about an axis.
    present[j] is False for missing members (section 5: one bit each)."""
    family = "array"

    def __init__(self, base, count, generator=None, axis_point=None, axis_dir=None, angle=None, present=None,
                 start=0):
        self.base = base
        self.count = int(count)
        self.kind = "translate" if generator is not None else "rotate"
        self.g = None if generator is None else np.asarray(generator, float)
        self.ra = None if axis_point is None else np.asarray(axis_point, float)
        self.rd = None if axis_dir is None else unit(axis_dir)
        self.angle = None if angle is None else float(angle)
        self.present = np.ones(self.count, bool) if present is None else np.asarray(present, bool)
        self.start = int(start)

    def member(self, j):
        j = j + self.start
        if self.kind == "translate":
            return self.base.moved(np.eye(3), j * self.g)
        Rm = rotation(self.rd, j * self.angle)
        return self.base.moved(Rm, self.ra - Rm @ self.ra)

    def members(self):
        return [self.member(j) for j in range(self.count) if self.present[j]]

    @property
    def missing(self):
        return [int(j) for j in np.flatnonzero(~self.present)]

    def residual(self, P):
        return np.min([m.residual(P) for m in self.members()], axis=0)

    def sample(self, h, rng):
        out = [m.sample(h, rng) for m in self.members()]
        return np.concatenate([o[0] for o in out]), np.concatenate([o[1] for o in out])

    def creases(self, h):
        out = [m.creases(h) for m in self.members()]
        return tuple(np.concatenate([o[i] for o in out]) for i in range(3))

    def area(self):
        return self.base.area() * int(self.present.sum())

    def full_ring(self):
        return self.kind == "rotate" and abs(abs(self.angle) * self.count - 2 * math.pi) < 1e-6

    def cost(self):
        c = dict(self.base.cost())
        c = {"lengths": c.get("lengths", 0), "angles": c.get("angles", 0), "ints": list(c.get("ints", [])),
             "bits": c.get("bits", 0.0), "vertices": c.get("vertices", 0)}
        if self.kind == "translate":
            c["lengths"] += 3
        else:
            c["lengths"] += 2
            c["angles"] += 2 + (0 if self.full_ring() else 1)
        c["ints"].append(MAX_COUNT)
        c["bits"] += 1 + (self.count if not self.present.all() else 0)    # flag, then one bit per member
        return c

    def moved(self, Rm, t):
        if self.kind == "translate":
            return Array(self.base.moved(Rm, t), self.count, generator=Rm @ self.g, present=self.present,
                         start=self.start)
        return Array(self.base.moved(Rm, t), self.count, axis_point=Rm @ self.ra + t, axis_dir=Rm @ self.rd,
                     angle=self.angle, present=self.present, start=self.start)

    def anchor(self):
        return np.mean([self.member(j).anchor() for j in range(self.count)], axis=0)

    def params(self):
        p = {"base": {"family": self.base.family, "params": self.base.params()}, "kind": self.kind,
             "count": self.count, "missing": self.missing}
        if self.kind == "translate":
            p["generator"] = self.g
            p["start"] = self.start
        else:
            p.update(axis_point=self.ra, axis_dir=self.rd, angle=self.angle, start=self.start)
        return p


# ----------------------------------------------------------------------------- mesh fallback

class Mesh(Model):
    """Mesh fallback. Priced by its vertex count V (section 6: lambda V 17 bits). Either the same surface as
    another model (`Mesh.of_model`, used for the B13 price check) or the adaptive-octree proxy of a cloud
    (`Mesh.proxy`), which stands in for the watertight wrap until stage 6 builds the real mesh."""
    family = "mesh"

    def __init__(self, V, residual_fn, sample_fn, area, creases_fn=None, info=None):
        self.V = int(V)
        self._res, self._sample, self._area, self._creases = residual_fn, sample_fn, float(area), creases_fn
        self.info = dict(info or {})

    @classmethod
    def of_model(cls, model, V):
        return cls(V, model.residual, model.sample, model.area(), model.creases,
                   {"source": "same surface as " + model.family})

    @classmethod
    def proxy(cls, P, sigma_bar, h, tol=1.5, min_leaf=8):
        """Adaptive octree: a cell is a planar leaf when the robust spread of its points about their best plane
        is <= tol sigma_bar and its points span >= 6 sigma_bar in both in-plane directions (a plane through a
        strand thinner than the noise band fits any orientation, so it is no surface evidence); otherwise it
        splits, down to cells of max(4 sigma_bar, 2 h). Cells that never get planar, or hold fewer than
        min_leaf points, stay unexplained (their points code as outliers). With F planar leaves as the faces
        of a square quad grid, V = (sqrt(F) + 1)^2."""
        P = np.asarray(P, float)
        n = len(P)
        lo = P.min(0)
        size0 = float(np.ptp(P, axis=0).max()) + 1e-9
        min_cell = max(4 * sigma_bar, 2 * h)
        res = np.full(n, np.inf)
        leaf_area = 0.0
        foot = P.copy()
        nrm = np.zeros((n, 3))
        planar = np.zeros(n, bool)
        leaves = 0
        stack = [(np.arange(n), lo, size0)]
        while stack:
            idx, c0, s = stack.pop()
            if len(idx) < min_leaf:
                continue
            X = P[idx]
            mu = np.median(X, 0)
            _, _, Vt = np.linalg.svd(X - mu, full_matrices=False)
            nv = Vt[2]
            r = (X - mu) @ nv
            spread = 1.4826 * float(np.median(np.abs(r - np.median(r))))
            w1, w2 = float(np.ptp((X - mu) @ Vt[0])), float(np.ptp((X - mu) @ Vt[1]))
            if spread <= tol * sigma_bar and min(w1, w2) >= 6 * sigma_bar:
                leaves += 1
                leaf_area += w1 * w2
                res[idx] = np.abs(r - np.median(r))
                foot[idx] = X - np.outer(r - np.median(r), nv)
                nrm[idx] = nv
                planar[idx] = True
                continue
            if s / 2 < min_cell:
                continue
            half = s / 2
            key = ((X - c0) >= half).astype(int)
            code = key[:, 0] * 4 + key[:, 1] * 2 + key[:, 2]
            for k in range(8):
                sel = code == k
                if sel.any():
                    off = np.array([(k >> 2) & 1, (k >> 1) & 1, k & 1]) * half
                    stack.append((idx[sel], c0 + off, half))
        tree = cKDTree(P)
        plane_pts = foot[planar]
        plane_nrm = nrm[planar]

        def residual_fn(Q):
            Q = np.asarray(Q, float)
            if Q.shape == P.shape and np.array_equal(Q, P):
                return res.copy()
            dist, j = tree.query(Q)
            ok = planar[j]
            out = np.full(len(Q), np.inf)
            out[ok] = np.abs(((Q[ok] - foot[j[ok]]) * nrm[j[ok]]).sum(1)) + np.maximum(dist[ok] - 2 * h, 0.0)
            return out

        def sample_fn(hh, rng):
            return plane_pts, plane_nrm

        V = int(math.ceil((math.sqrt(leaves) + 1) ** 2)) if leaves else 0
        return cls(V, residual_fn, sample_fn, max(leaf_area, h * h),
                   info={"source": "octree proxy", "leaves": leaves, "explained": float(planar.mean())})

    def residual(self, P):
        return self._res(P)

    def sample(self, h, rng):
        return self._sample(h, rng)

    def creases(self, h):
        return self._creases(h) if self._creases else super().creases(h)

    def area(self):
        return self._area

    def cost(self):
        return {"lengths": 0, "angles": 0, "ints": [], "vertices": self.V}

    def moved(self, Rm, t):
        raise NotImplementedError("a mesh proxy is not an array base")

    def anchor(self):
        return np.zeros(3)

    def params(self):
        return {"vertices": self.V, **self.info}


# ----------------------------------------------------------------------------- signed distance, difference

SIGN_SAMPLES = 40000              # generic sign: about this many surface samples (spacing sqrt(area / n))


def signed_distance(model, P):
    """Signed distance (negative inside). Exact for prism, extrusion and revolve; for an array the minimum over
    members; otherwise |residual| with the sign of (P - x) . n at the nearest surface sample x."""
    P = np.asarray(P, float)
    if hasattr(model, "sdf"):
        return model.sdf(P)
    if isinstance(model, Array):
        return np.min([signed_distance(m, P) for m in model.members()], axis=0)
    cache = getattr(model, "_sign_cache", None)
    if cache is None:
        h = math.sqrt(max(model.area(), 1e-12) / SIGN_SAMPLES)
        X, N = model.sample(h, np.random.default_rng(0))
        cache = (cKDTree(X), X, N)
        try:
            model._sign_cache = cache
        except AttributeError:
            pass
    tree, X, N = cache
    _, j = tree.query(P)
    s = np.sign(((P - X[j]) * N[j]).sum(1))
    return np.where(s < 0, -1.0, 1.0) * model.residual(P)


def has_oriented_surface(model):
    """True when signed_distance is meaningful: every family but the mesh proxy (its leaf normals are not
    oriented)."""
    if isinstance(model, Difference):
        return has_oriented_surface(model.base)
    return not isinstance(model, Mesh)


class Difference(Model):
    """A base model minus cutter extrusions (repair-internal; research note section 17.3). The card writes it as
    the base part, one extrusion part per cutter and a subtract join each."""

    def __init__(self, base, cutters):
        self.base = base
        self.cutters = list(cutters)
        self.family = base.family
        self.n_parts = getattr(base, "n_parts", 1) + len(self.cutters)
        self._area = None

    def _cut_sd(self, P):
        return np.min([c.sdf(P) for c in self.cutters], axis=0)

    def sdf(self, P):
        P = np.asarray(P, float)
        return np.maximum(signed_distance(self.base, P), -self._cut_sd(P))

    def residual(self, P):
        return np.abs(self.sdf(P))

    def _parts(self, h, rng):
        Xb, Nb = self.base.sample(h, rng)
        keep = self._cut_sd(Xb) > 0
        Xs, Ns = [Xb[keep]], [Nb[keep]]
        nb_all, nb_kept = len(Xb), int(keep.sum())
        nc_all = nc_kept = 0
        for k, c in enumerate(self.cutters):
            Xc, Nc = c.sample(h, rng)
            ok = signed_distance(self.base, Xc) < 0
            others = [o for i, o in enumerate(self.cutters) if i != k]
            if others:
                ok &= np.min([o.sdf(Xc) for o in others], axis=0) > 0
            Xs.append(Xc[ok])
            Ns.append(-Nc[ok])
            nc_all += len(Xc)
            nc_kept += int(ok.sum())
        return np.concatenate(Xs), np.concatenate(Ns), (nb_all, nb_kept, nc_all, nc_kept)

    def sample(self, h, rng):
        X, N, _ = self._parts(h, rng)
        return X, N

    def _rim(self, c, h):
        """Mouth rim of cutter c: where its side first enters the base (bisection along the cutter axis)."""
        V = c.boundary(h)
        E = np.roll(V, -1, axis=0) - V
        Q, nrm = [], []
        for i in range(len(V)):
            k = max(1, int(math.ceil(np.linalg.norm(E[i]) / h)))
            a = (np.arange(k) + 0.5) / k
            Q.append(V[i] + a[:, None] * E[i])
            nrm.append(np.tile(unit(np.array([E[i, 1], -E[i, 0]])), (k, 1)))
        Q, nrm = np.concatenate(Q), np.concatenate(nrm)
        lo, hi = np.zeros(len(Q)), np.full(len(Q), c.L)
        inside_hi = signed_distance(self.base, c._world(Q, hi)) < 0
        for _ in range(40):
            mid = 0.5 * (lo + hi)
            ins = signed_distance(self.base, c._world(Q, mid)) < 0
            hi = np.where(ins, mid, hi)
            lo = np.where(ins, lo, mid)
        X = c._world(Q, hi)[inside_hi]
        n_side = (nrm[:, :1] * c.u + nrm[:, 1:2] * c.v)[inside_hi]
        return X, np.tile(-c.t, (len(X), 1)), -n_side

    def creases(self, h):
        X, N1, N2 = self.base.creases(h)
        out = [(X, N1, N2)]
        if len(X):
            ok = self._cut_sd(X) > 0
            out = [(X[ok], N1[ok], N2[ok])]
        for c in self.cutters:
            Xc, A, B = c.creases(h)
            if len(Xc):
                ok = signed_distance(self.base, Xc) < 0
                out.append((Xc[ok], -A[ok], -B[ok]))
            out.append(self._rim(c, h))
        return tuple(np.concatenate([o[i] for o in out]) for i in range(3))

    def area(self):
        if self._area is None:
            h = math.sqrt(max(self.base.area(), 1e-12) / SIGN_SAMPLES)
            _, _, (nb, kb, nc, kc) = self._parts(h, np.random.default_rng(0))
            ca = sum(c.area() for c in self.cutters)
            self._area = self.base.area() * kb / max(nb, 1) + (ca * kc / nc if nc else 0.0)
        return self._area

    def cost(self):
        out = {"lengths": 0, "angles": 0, "ints": [], "bits": 0.0, "vertices": 0}
        for m in [self.base] + self.cutters:
            c = m.cost()
            for k in ("lengths", "angles", "vertices"):
                out[k] += c.get(k, 0)
            out["bits"] += c.get("bits", 0.0)
            out["ints"] += list(c.get("ints", []))
        out["bits"] += 2.0 * len(self.cutters)      # one subtract join per cutter: op and seam, one bit each
        return out

    def moved(self, Rm, t):
        return Difference(self.base.moved(Rm, t), [c.moved(Rm, t) for c in self.cutters])

    def anchor(self):
        return self.base.anchor()

    def axis(self):
        return self.base.axis()

    def signature(self):
        return self.base.signature()

    def extent(self):
        return self.base.extent()

    def params(self):
        return self.base.params()

