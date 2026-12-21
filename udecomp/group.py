"""Stage 4 grouping (research note sections 5 and 14.4): coaxial revolves, codirectional extrusions, N-gon facets,
and repeated parts as arrays (translation or rotation, with a missing-member mask).

Arrays follow the transformation-voting idea of Mitra et al. 2006 and Pauly et al. 2008: similar parts vote with
their pairwise offsets, mean-shift (Comaniciu and Meer 2002) finds the modes, and each mode is tested as the
generator of a lattice x0 + k g with integer k. Members on the lattice give the count and the mask; the array is
kept only if it codes the parts in fewer bits than the parts on their own (mdl.score). numpy + scipy only.
"""
import math

import numpy as np

from . import fit, mdl, ngon
from .kinematic import TAU_FACTOR
from .models import Array, Extrusion, basis, rotation, unit

MIN_MEMBERS = 3           # a pair is a repeat, not an array: the lattice needs a third member to be tested
SIM_K = 3.0               # parts pair when every signature entry agrees within 3 sigma_bar
LATTICE_K = 3.0           # lattice members lie within 3 sigma_bar of x0 + k g
MAX_MODES = 6
EXPLAINED = 0.8           # a part joins an empty site when >= 80 % of its points lie within 3 sigma of that member


# ----------------------------------------------------------------------------- helpers

class _UnionFind:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, i):
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, i, j):
        self.p[self.find(i)] = self.find(j)

    def groups(self):
        out = {}
        for i in range(len(self.p)):
            out.setdefault(self.find(i), []).append(i)
        return list(out.values())


def _line_gap(a1, d1, a2):
    """Distance from point a2 to the line (a1, d1)."""
    return float(np.linalg.norm(np.cross(np.asarray(a2) - a1, unit(d1))))


def _angle(d1, d2):
    return math.acos(min(1.0, abs(float(unit(d1) @ unit(d2)))))


# ----------------------------------------------------------------------------- coaxial revolves

def coaxial_groups(models, sigma_bar, tau):
    """Revolve-like models (axis + anchor) whose axes agree within tau and whose axis lines are <= 3 sigma_bar
    apart (section 5, other grouping rules). Returns lists of indices, singletons included."""
    idx = [i for i, m in enumerate(models) if m.family in ("ngon_revolve", "sweep", "loft")]
    uf = _UnionFind(len(models))
    for a in range(len(idx)):
        for b in range(a + 1, len(idx)):
            i, j = idx[a], idx[b]
            mi, mj = models[i], models[j]
            if _angle(mi.d, mj.d) <= tau and max(_line_gap(mi.a, mi.d, mj.a), _line_gap(mj.a, mj.d, mi.a)) \
                    <= 3 * sigma_bar:
                uf.union(i, j)
    return [g for g in uf.groups() if all(models[i].family in ("ngon_revolve", "sweep", "loft") for i in g)]


def merge_coaxial(patches, models, group, sigma_bar):
    """One smooth revolve over the union of the group's points, on the point-weighted mean axis."""
    n = np.array([len(patches[i]["points"]) for i in group], float)
    d0 = unit(models[group[0]].d)
    D = np.array([unit(models[i].d) * np.sign(unit(models[i].d) @ d0) for i in group])
    d = unit((n[:, None] * D).sum(0))
    A = np.array([models[i].a - (models[i].a @ d) * d for i in group])
    a = (n[:, None] * A).sum(0) / n.sum()
    P = np.concatenate([patches[i]["points"] for i in group])
    N = np.concatenate([patches[i]["normals"] for i in group])
    return fit.fit_revolve(P, N, a, d, sigma_bar)


# ----------------------------------------------------------------------------- codirectional extrusions

def _plane_of(patch, tau):
    Nn = unit(np.asarray(patch["normals"], float))
    n = unit(Nn.mean(0))
    spread = math.sqrt(float(np.mean(np.linalg.norm(np.cross(Nn, n), axis=1) ** 2)))
    return n, spread <= tau


def codirectional_extrusion(patches, sigma_bar, tau=None):
    """Plane patches whose normals are perpendicular to one direction t (within tau) and whose extents along t
    overlap form the sides of one extrusion; planes with normals along t are its caps. The outline is the
    polygon of consecutive side lines (convex, sorted by normal angle); where consecutive normals turn by
    >= 180 deg - tau no corner is observed, so the two segment ends close the outline and that edge is listed
    as unobserved (a floor seen from above). Returns {model, sides, caps, direction} or None."""
    if len(patches) < 3:
        return None
    if tau is None:
        tau = TAU_FACTOR * float(np.median(np.concatenate([np.atleast_1d(p["sigma_n"]) for p in patches])))
    planes = []
    for i, p in enumerate(patches):
        n, ok = _plane_of(p, max(tau, 1e-3))
        if ok:
            planes.append((i, n))
    if len(planes) < 3:
        return None
    Ns = np.array([n for _, n in planes])
    best = None
    for a in range(len(planes)):
        for b in range(a + 1, len(planes)):
            c = np.cross(Ns[a], Ns[b])
            if np.linalg.norm(c) < math.sin(2 * tau):
                continue
            t = unit(c)
            side = np.abs(Ns @ t) <= math.sin(tau)
            key = (int(side.sum()), int((np.abs(Ns @ t) >= math.cos(tau)).sum()))
            if best is None or key > best[0]:
                best = (key, t)
    if best is None or best[0][0] < 3:
        return None
    t = best[1]
    side = np.abs(Ns @ t) <= math.sin(tau)
    _, V = np.linalg.eigh((Ns[side].T @ Ns[side]))
    t = V[:, 0] if V[:, 0] @ t >= 0 else -V[:, 0]
    side = np.abs(Ns @ t) <= math.sin(tau)
    caps = [planes[k][0] for k in np.flatnonzero(np.abs(Ns @ t) >= math.cos(tau))]
    sides = [planes[k][0] for k in np.flatnonzero(side)]
    ext = {i: np.quantile(patches[i]["points"] @ t, [0.002, 0.998]) for i in sides}
    lo = float(np.median([e[0] for e in ext.values()]))
    hi = float(np.median([e[1] for e in ext.values()]))
    sides = [i for i in sides if min(ext[i][1], hi) - max(ext[i][0], lo) >= 0.5 * (ext[i][1] - ext[i][0])]
    if len(sides) < 3:
        return None
    lo = min(ext[i][0] for i in sides)                         # the members' union (an oblique cut shortens
    hi = max(ext[i][1] for i in sides)                         # the sides by different amounts)
    u, v = basis(t)
    lines = []
    for i in sides:
        P = np.asarray(patches[i]["points"], float)
        Q = np.column_stack([P @ u, P @ v])
        n3 = unit(np.asarray(patches[i]["normals"], float).mean(0))
        n2 = unit(np.array([n3 @ u, n3 @ v]))
        d = float(np.median(Q @ n2))
        e2 = np.array([-n2[1], n2[0]])                       # edge direction of a counter-clockwise outline
        near = np.abs(Q @ n2 - d) <= 3 * sigma_bar
        s = Q[near] @ e2 if near.sum() >= 10 else Q @ e2
        lines.append({"id": i, "n": n2, "d": d, "e": e2, "s0": float(np.quantile(s, 0.001)),
                      "s1": float(np.quantile(s, 0.999)), "ang": math.atan2(n2[1], n2[0])})
    lines.sort(key=lambda L: L["ang"])
    verts, unobserved = [], []
    for k, L in enumerate(lines):
        M = lines[(k + 1) % len(lines)]
        turn = (M["ang"] - L["ang"]) % (2 * math.pi)
        if turn >= math.pi - tau:
            unobserved.append(len(verts))
            verts.append(L["d"] * L["n"] + L["s1"] * L["e"])
            verts.append(M["d"] * M["n"] + M["s0"] * M["e"])
        else:
            A = np.array([L["n"], M["n"]])
            verts.append(np.linalg.solve(A, np.array([L["d"], M["d"]])))
    verts = np.array(verts)
    if caps:
        offs = sorted(float(np.median(patches[i]["points"] @ t)) for i in caps)
        s0 = offs[0] if len(offs) > 1 or abs(offs[0] - lo) < abs(offs[0] - hi) else lo
        s1 = offs[-1] if len(offs) > 1 or abs(offs[0] - hi) <= abs(offs[0] - lo) else hi
    else:
        s0, s1 = lo, hi
    model = Extrusion(s0 * t, t, u, s1 - s0, "polygon", verts, unobserved)
    return {"model": model, "sides": sides, "caps": caps, "direction": t}


# ----------------------------------------------------------------------------- N-gon facets

def ngon_from_facets(patches, sigma_bar):
    """Section 5 path: merge facet patches on their rulings, axis point, harmonic (N, theta0), IRLS, profile."""
    m = ngon.merge_facets(patches)
    if m is None:
        return None
    mem = m["members"]
    d = m["axis_dir"]
    a = ngon.axis_point_from_facets(patches, mem, d)
    P = np.concatenate([patches[i]["points"] for i in mem])
    N = np.concatenate([patches[i]["normals"] for i in mem])
    sig = np.concatenate([np.broadcast_to(np.asarray(patches[i].get("sigma", sigma_bar), float),
                                          (len(patches[i]["points"]),)) for i in mem])
    est = ngon.estimate_n_theta0(P, N, a, d)
    if not np.isfinite(est["N"]):
        return {"model": fit.fit_revolve(P, N, a, d, sigma_bar), "members": mem, "N": math.inf}
    model = fit.fit_revolve_ngon(P, N, sig, a, d, est["N"], est["theta0"], sigma_bar)
    return {"model": model, "members": mem, "N": est["N"]}


# ----------------------------------------------------------------------------- arrays

def descriptor(P):
    """Family-free shape descriptor of a part: median anchor, principal axis when elongated (first extent
    >= 3 x the second), robust extents (2-98 %) along the principal directions. The signature is the
    cross-section (two smaller extents) for elongated parts, all three extents otherwise, so a member cut short
    by occlusion still matches."""
    P = np.asarray(P, float)
    c = np.median(P, axis=0)
    X = P - c
    sub = X[:: max(1, len(X) // 5000)]
    _, _, Vt = np.linalg.svd(sub - sub.mean(0), full_matrices=False)
    proj = X @ Vt.T
    ext = np.quantile(proj, 0.98, axis=0) - np.quantile(proj, 0.02, axis=0)
    elongated = bool(ext[0] >= 3 * ext[1])
    return {"anchor": c, "axis": Vt[0] if elongated else None,
            "signature": np.sort(ext[1:]) if elongated else np.sort(ext)}


def _similar(di, dj, sigma_bar, tau):
    if (di["axis"] is None) != (dj["axis"] is None):
        return False
    if np.any(np.abs(di["signature"] - dj["signature"]) > SIM_K * sigma_bar):
        return False
    return di["axis"] is None or _angle(di["axis"], dj["axis"]) <= tau


def _mean_shift(V, bandwidth, iters=30):
    """Flat-kernel mean-shift; returns modes sorted by support (count of votes within the bandwidth)."""
    modes = V.copy()
    for _ in range(iters):
        D = np.linalg.norm(modes[:, None, :] - V[None, :, :], axis=2) <= bandwidth
        new = (D[:, :, None] * V[None]).sum(1) / np.maximum(D.sum(1), 1)[:, None]
        if np.allclose(new, modes, atol=1e-9):
            break
        modes = new
    out = []
    for m in modes:
        if all(np.linalg.norm(m - o[0]) > bandwidth / 2 for o in out):
            out.append((m, int((np.linalg.norm(V - m, axis=1) <= bandwidth).sum())))
    out.sort(key=lambda o: -o[1])
    return out


def _lattice(X, g, sigma_bar, ref):
    """Integer coordinates k of anchors X along generator g from X[ref]; x0, g refined by least squares."""
    x0 = X[ref].copy()
    for _ in range(4):
        k = np.round((X - x0) @ g / (g @ g)).astype(int)
        r = np.linalg.norm(X - x0 - k[:, None] * g, axis=1)
        mem = r <= LATTICE_K * sigma_bar
        if mem.sum() < 2 or len(np.unique(k[mem])) < 2:
            break
        A = np.column_stack([np.ones(mem.sum()), k[mem]])
        sol, *_ = np.linalg.lstsq(A, X[mem], rcond=None)
        x0, g = sol[0], sol[1]
    k = np.round((X - x0) @ g / (g @ g)).astype(int)
    r = np.linalg.norm(X - x0 - k[:, None] * g, axis=1)
    mem = r <= LATTICE_K * sigma_bar
    _, first = np.unique(k[mem], return_index=True)              # one part per lattice site
    keep = np.zeros(len(X), bool)
    keep[np.flatnonzero(mem)[first]] = True
    return x0, g, k, keep


def _project_anchors(D):
    """Anchors of elongated parts projected on the plane through their mean, perpendicular to the mean axis."""
    X = np.array([d["anchor"] for d in D])
    if D[0]["axis"] is None:
        return X, None
    d0 = unit(D[0]["axis"])
    ax = unit(np.sum([unit(d["axis"]) * np.sign(unit(d["axis"]) @ d0) for d in D], axis=0))
    return X - np.outer((X - X.mean(0)) @ ax, ax), ax


def translational_lattice(X, sigma_bar):
    """Votes = pairwise anchor offsets (one sign); each mean-shift mode is tried as the generator. Most members
    wins, then the longer generator (g / 2 fits the same parts with even k and leaves the odd sites empty)."""
    w = np.array([0.5773, 0.5774, 0.5775])
    votes = []
    for a in range(len(X)):
        for b in range(a + 1, len(X)):
            v = X[b] - X[a]
            votes.append(v if v @ w >= 0 else -v)
    best = None
    for g, _ in _mean_shift(np.array(votes), 2 * LATTICE_K * sigma_bar)[:MAX_MODES]:
        if np.linalg.norm(g) < 4 * sigma_bar:
            continue
        x0, g2, k, keep = _lattice(X, g, sigma_bar, 0)
        key = (int(keep.sum()), float(np.linalg.norm(g2)))
        if keep.sum() >= MIN_MEMBERS and (best is None or key > best[0]):
            best = (key, x0, g2, k, keep)
    return None if best is None else best[1:]


def _circle_axis(X):
    """Plane normal and circle centre through 3D anchors."""
    c = X.mean(0)
    _, _, Vt = np.linalg.svd(X - c, full_matrices=False)
    e1, e2 = Vt[0], Vt[1]
    Q = np.column_stack([(X - c) @ e1, (X - c) @ e2])
    sol, *_ = np.linalg.lstsq(np.column_stack([2 * Q, np.ones(len(Q))]), (Q ** 2).sum(1), rcond=None)
    return c + sol[0] * e1 + sol[1] * e2, Vt[2]


def rotational_lattice(X, sigma_bar, axis_point=None, axis_dir=None):
    """Anchors on a circle about an axis (given, or fitted): angle votes, mean-shift, integer multiples of the
    generating angle, snapped to a full ring when count x angle = 2 pi within 3 sigma_bar of arc."""
    if axis_point is None:
        axis_point, axis_dir = _circle_axis(X)
    d = unit(axis_dir)
    e1, e2 = basis(d)
    V = X - axis_point
    rho = np.linalg.norm(V - np.outer(V @ d, d), axis=1)
    if np.ptp(rho) > 2 * LATTICE_K * sigma_bar or np.median(rho) < 4 * sigma_bar:
        return None
    R = float(np.median(rho))
    phi = np.arctan2(V @ e2, V @ e1)
    votes = [abs((phi[b] - phi[a] + math.pi) % (2 * math.pi) - math.pi)
             for a in range(len(X)) for b in range(a + 1, len(X))]
    bw = 2 * LATTICE_K * sigma_bar / R
    best = None
    for dphi, _ in _mean_shift(np.array(votes)[:, None], bw)[:MAX_MODES]:
        dphi = float(dphi[0])
        if dphi < bw:
            continue
        n_ring = 2 * math.pi / dphi
        full = abs(n_ring - round(n_ring)) * dphi * R <= LATTICE_K * sigma_bar
        if full:
            dphi = 2 * math.pi / round(n_ring)
        rel = (phi - phi[0]) % (2 * math.pi)
        k = np.round(rel / dphi).astype(int)
        r = np.abs((rel - k * dphi + math.pi) % (2 * math.pi) - math.pi) * R
        if full:
            k = np.mod(k, int(round(n_ring)))
        mem = r <= LATTICE_K * sigma_bar
        _, first = np.unique(k[mem], return_index=True)
        keep = np.zeros(len(X), bool)
        keep[np.flatnonzero(mem)[first]] = True
        key = (int(keep.sum()), dphi)
        if keep.sum() >= MIN_MEMBERS and (best is None or key > best[0]):
            best = (key, dphi, k, keep, full)
    if best is None:
        return None
    _, dphi, k, keep, full = best
    return axis_point, d, dphi, phi, k, keep, full


def _select_base(P, N, sigma, sigma_n, sigma_bar, R, L_out):
    cand = fit.candidates(P, N, sigma, sigma_n, sigma_bar)
    data = mdl.prepare(P, sigma, sigma_bar=sigma_bar, R=R, L_out=L_out)
    scores = [s for s in mdl.candidate_scores(cand["models"], data, mesh=False, none=False)
              if s["model"] is not None and s["family"] not in ("mesh", "array")]
    return mdl.select(scores)["best"]


def find_arrays(parts, sigma_bar, tau, R=None, L_out=None, min_members=MIN_MEMBERS):
    """parts: [{points, normals, sigma, sigma_n}]. Similar parts (family-free descriptors, cross-sections within
    3 sigma_bar, parallel axes) are grouped; each group with >= min_members tries a translational and a
    rotational lattice (more members wins). The members' points, aligned onto one site by their measured
    offsets, are pooled and the base family is chosen once by MDL on the pool (one 12 mm bar at 1 cm noise
    cannot tell a cylinder from a square bar; fourteen together can). The array is kept only if it codes the
    members' points in fewer bits than separate copies of the base at the measured positions. A part that is
    not similar (cut by occlusion, so its descriptor is smaller) still joins an empty site when the member at
    that site explains >= EXPLAINED of its points: it is a partly observed member, not a missing one.
    Returns [{array, members, k, kind, base_family, dl_array, dl_parts, partial}]."""
    D = [descriptor(p["points"]) for p in parts]
    uf = _UnionFind(len(parts))
    for i in range(len(parts)):
        for j in range(i + 1, len(parts)):
            if _similar(D[i], D[j], sigma_bar, tau):
                uf.union(i, j)
    out = []
    for grp in uf.groups():
        if len(grp) < min_members:
            continue
        X, ax = _project_anchors([D[i] for i in grp])
        tr = translational_lattice(X, sigma_bar)
        ro = rotational_lattice(np.array([D[i]["anchor"] for i in grp]), sigma_bar)
        n_tr = int(tr[3].sum()) if tr is not None else 0
        n_ro = int(ro[5].sum()) if ro is not None else 0
        if max(n_tr, n_ro) < min_members:
            continue
        pts, nrm, sig, sgn = [], [], [], []
        if n_tr >= n_ro:
            x0, g, k, keep = tr
            mem = np.flatnonzero(keep)
            shifts = [X[j] - X[mem[0]] for j in mem]
            for j, s in zip(mem, shifts):
                p = parts[grp[j]]
                pts.append(np.asarray(p["points"], float) - s)
                nrm.append(np.asarray(p["normals"], float))
            kind = "translate"
        else:
            ap, d, dphi, phi, k, keep, full = ro
            mem = np.flatnonzero(keep)
            rots = [rotation(d, -(phi[j] - phi[mem[0]])) for j in mem]
            for j, Rm in zip(mem, rots):
                p = parts[grp[j]]
                pts.append((np.asarray(p["points"], float) - ap) @ Rm.T + ap)
                nrm.append(np.asarray(p["normals"], float) @ Rm.T)
            kind = "rotate"
        for j in mem:
            p = parts[grp[j]]
            n = len(p["points"])
            sig.append(np.broadcast_to(np.asarray(p["sigma"], float), (n,)))
            sgn.append(np.broadcast_to(np.asarray(p["sigma_n"], float), (n,)))
        Pp, Np, Sp, Gp = map(np.concatenate, (pts, nrm, sig, sgn))
        best = _select_base(Pp, Np, Sp, Gp, sigma_bar, R, L_out)
        if best is None:
            continue
        base0 = best["model"]                                       # sits at the site of member mem[0]
        kk = k[mem]
        if kind == "translate":
            kmin = int(kk.min())
            count = int(kk.max()) - kmin + 1
            base = base0.moved(np.eye(3), (kmin - kk[0]) * g + (x0 + kk[0] * g - X[mem[0]]))
            present = np.zeros(count, bool)
            present[kk - kmin] = True
            arr = Array(base, count, generator=g, present=present)
            copies = [base0.moved(np.eye(3), X[j] - X[mem[0]]) for j in mem]
        else:
            kmin = 0 if full else int(kk.min())
            count = int(round(2 * math.pi / dphi)) if full else int(kk.max()) - kmin + 1
            Rm = rotation(d, (kmin - kk[0]) * dphi)
            base = base0.moved(Rm, ap - Rm @ ap)
            present = np.zeros(count, bool)
            present[kk - kmin] = True
            arr = Array(base, count, axis_point=ap, axis_dir=d, angle=dphi, present=present)
            copies = []
            for j in mem:
                Rj = rotation(d, phi[j] - phi[mem[0]])
                copies.append(base0.moved(Rj, ap - Rj @ ap))
        members = [grp[j] for j in mem]
        kout = list(kk - kmin)
        partial = []
        taken = set(members)
        for site in np.flatnonzero(~present):
            mj = arr.member(int(site))
            for i, p in enumerate(parts):
                if i in taken:
                    continue
                s = np.broadcast_to(np.asarray(p["sigma"], float), (len(p["points"]),))
                if np.mean(mj.residual(p["points"]) <= mdl.INLIER_K * s) >= EXPLAINED:
                    present[site] = True
                    members.append(i)
                    kout.append(int(site))
                    partial.append(i)
                    taken.add(i)
                    copies.append(mj)
                    break
        arr.present = present
        Pm = np.concatenate([parts[i]["points"] for i in members])
        Sm = np.concatenate([np.broadcast_to(np.asarray(parts[i]["sigma"], float),
                                             (len(parts[i]["points"]),)) for i in members])
        data = mdl.prepare(Pm, Sm, sigma_bar=sigma_bar, R=R, L_out=L_out)
        dl_a = mdl.score(arr, data)["total"]
        dl_p = mdl.score(Union(copies), data)["total"]
        if dl_a >= dl_p:
            continue
        out.append({"array": arr, "members": members, "k": [int(x) for x in kout], "kind": kind,
                    "base_family": base0.family, "dl_array": dl_a, "dl_parts": dl_p, "partial": partial})
    return out


class Union:
    """Separate parts priced together (the alternative an array must beat)."""
    family = "union"

    def __init__(self, models):
        self.models = list(models)
        self.n_parts = len(self.models)

    def residual(self, P):
        return np.min([m.residual(P) for m in self.models], axis=0)

    def sample(self, h, rng):
        out = [m.sample(h, rng) for m in self.models]
        return np.concatenate([o[0] for o in out]), np.concatenate([o[1] for o in out])

    def creases(self, h):
        out = [m.creases(h) for m in self.models]
        return tuple(np.concatenate([o[i] for o in out]) for i in range(3))

    def area(self):
        return float(sum(m.area() for m in self.models))

    def cost(self):
        c = {"lengths": 0, "angles": 0, "ints": [], "bits": 0.0, "vertices": 0}
        for m in self.models:
            mc = m.cost()
            c["lengths"] += mc.get("lengths", 0)
            c["angles"] += mc.get("angles", 0)
            c["ints"] += list(mc.get("ints", []))
            c["bits"] += mc.get("bits", 0.0)
            c["vertices"] += mc.get("vertices", 0)
        return c

    def n_params(self):
        return sum(m.n_params() for m in self.models)


# ----------------------------------------------------------------------------- stage 2c: patches to parts

VIOL = 0.05               # a join may leave <= 5 % of points outside (the 5 % of the free-space reject, section 6)
CELL_K = 3.0              # outside a member plane: more than 3 sigma_i in front of it


def _patch_info(P, N, idx, tau):
    Nn = unit(N[idx].mean(0))
    spread = math.sqrt(float(np.mean(np.linalg.norm(np.cross(N[idx], Nn), axis=1) ** 2)))
    planar = spread <= tau
    return {"n": Nn, "d": float(np.median(P[idx] @ Nn)), "planar": planar}


def _outside(P, sig, idx, members, info, sigma_bar, h, tau):
    """Points of idx outside the convex cell of the member patches: in front of a member plane by > 3 sigma_i, or
    near a member plane (within 3 h) but beyond that member's extent along the edge they would share (adjacent
    faces of a convex solid share their common edge)."""
    out = np.zeros(len(idx), bool)
    X = P[idx]
    for m in members:
        f = info[m]
        if not f["planar"]:
            continue
        s = X @ f["n"] - f["d"]
        out |= s > CELL_K * sig[idx]
        near = np.abs(s) <= 3 * h
        if near.any():
            e = np.cross(f["n"], unit(np.mean(f["normals_c"], 0)) if "normals_c" in f else f["n"])
            if np.linalg.norm(e) < math.sin(tau):
                continue
            e = unit(e)
            lo, hi = np.quantile(P[f["idx"]] @ e, [0.02, 0.98])
            t = X[near] @ e
            tol = CELL_K * sigma_bar + h
            bad = np.zeros(len(idx), bool)
            bad[np.flatnonzero(near)] = (t < lo - tol) | (t > hi + tol)
            out |= bad
    return out


def _touches(P, info, members, fc, sigma_bar, h, tau):
    """A patch may be split by a part only where the part's faces end on its plane (a flush top over posts and
    a rail): every planar member not parallel to the patch reaches the patch plane, its 5th highest point within
    3 sigma_bar + h of the plane. A face poking through the plane (a tower corner through a roof) fails."""
    from . import segment as SG
    tol = CELL_K * sigma_bar + h
    for m in members:
        f = info[m]
        if not f["planar"] or abs(float(f["n"] @ fc["n"])) >= math.cos(tau):
            continue
        v = np.sort(P[f["idx"]] @ fc["n"] - fc["d"])
        top = float(v[-min(SG.CONTACT_MIN, len(v))])         # the face's 5th highest point: robust, scale-free
        if abs(top) > tol:
            return False
    return True


def merge_collinear_tubes(P, idxs, sigma_bar, tau):
    """Tube pieces of one thin part: axes within tau, each axis line within 3 sigma_bar of the other's centre, and
    the gap between their extents along the axis no longer than the tube PCA window (BAND_WINDOW sigma_bar)."""
    from .kinematic import BAND_WINDOW
    geo = []
    for idx in idxs:
        X = P[idx]
        c = X.mean(0)
        d = np.linalg.eigh((X - c).T @ (X - c))[1][:, 2]
        geo.append((c, d))
    uf = _UnionFind(len(idxs))
    for i in range(len(idxs)):
        for j in range(i + 1, len(idxs)):
            (ci, di), (cj, dj) = geo[i], geo[j]
            if _angle(di, dj) > tau or max(_line_gap(ci, di, cj), _line_gap(cj, dj, ci)) > 3 * sigma_bar:
                continue
            si, sj = P[idxs[i]] @ di, P[idxs[j]] @ di
            gap = max(float(sj.min() - si.max()), float(si.min() - sj.max()), 0.0)
            if gap <= BAND_WINDOW * sigma_bar:
                uf.union(i, j)
    return uf.groups()


def _edge_host(P, sig, tube, groups, info, adj, sigma_bar, h, tau):
    """A tube that is the narrow face of a surface part (a rail face only a few h wide, seen as a line): it
    touches the part in the graph (>= CONTACT_MIN edges), its axis runs along an edge of the part (n_a x n_b of
    two member planes, within tau) and <= 5 % of it lies outside the part's convex cell. A bar ending on the
    rail runs across the rail's edges, so it stays its own part. Returns the group index or None."""
    from . import segment as SG
    idx = np.concatenate([info[k]["idx"] for k in tube])
    X = P[idx]
    d = np.linalg.eigh(np.cov((X - X.mean(0)).T))[1][:, 2]
    for gi, g in enumerate(groups):
        touch = sum(e["edges"] for (a, b), e in adj.items() if (a in tube and b in g) or (b in tube and a in g))
        if touch < SG.CONTACT_MIN:
            continue
        pl = [info[m]["n"] for m in g if info[m]["planar"]]
        along = any(_angle(d, np.cross(a, b)) <= tau for i, a in enumerate(pl) for b in pl[i + 1:]
                    if np.linalg.norm(np.cross(a, b)) >= math.sin(tau))
        if along and _outside(P, sig, idx, g, info, sigma_bar, h, tau).mean() <= VIOL:
            return gi
    return None


def assemble(cloud, seg, tau=None):
    """Stage 2c (section 15.3): patches to parts. Tubes (collinear pieces merged) and clusters are whole parts.
    Surface patches grow into parts from
    the largest unassigned patch: an adjacent patch with a convex junction (LCCP, Stein et al. 2014) joins when
    the part stays one convex cell; a patch only partly inside the cell is split (a flush top spanning a rail and
    two posts). Returns parts [{points, normals, sigma, sigma_n, index, patches, kind}] and the final labels."""
    from . import segment as SG
    P = np.asarray(cloud["points"], float)
    N = unit(np.asarray(cloud["normals"], float))
    n = len(P)
    sig = np.broadcast_to(np.asarray(cloud["sigma"], float), (n,)).astype(float)
    sgn = np.broadcast_to(np.asarray(cloud["sigma_n"], float), (n,)).astype(float)
    if tau is None:
        tau = TAU_FACTOR * float(np.median(sgn))
    labels = seg["labels"].copy()
    kinds = list(seg["kind"])
    I, J = seg["edges"]
    sb, h = seg["sigma_bar"], seg["h"]
    info = {}

    def refresh(k):
        idx = np.flatnonzero(labels == k)
        if len(idx) == 0:
            info.pop(k, None)
            return
        info[k] = dict(_patch_info(P, N, idx, tau), idx=idx)

    for k in range(len(kinds)):
        refresh(k)
    adj = SG.adjacency(P, N, labels, I, J)
    group_of = {}
    groups = []
    while True:
        free = [k for k in info if k not in group_of and kinds[k] == "surface"]
        if not free:
            break
        seed = max(free, key=lambda k: (len(info[k]["idx"]), -k))
        g = [seed]
        group_of[seed] = len(groups)
        while True:
            cands = set()
            for (a, b), e in adj.items():
                if e["convex"] <= 0:
                    continue
                for x, y in ((a, b), (b, a)):
                    if x in g and y in info and y not in group_of and kinds[y] == "surface":
                        cands.add(y)
            added = False
            for c in sorted(cands, key=lambda k: (-len(info[k]["idx"]), k)):
                idx = info[c]["idx"]
                for m in g:
                    info[m]["normals_c"] = N[idx]
                out = _outside(P, sig, idx, g, info, sb, h, tau)
                for m in g:
                    info[m].pop("normals_c", None)
                gidx = np.concatenate([info[m]["idx"] for m in g])
                fc = info[c]
                back = (gidx.size == 0 or not fc["planar"]
                        or np.mean(P[gidx] @ fc["n"] - fc["d"] > CELL_K * sig[gidx]) <= VIOL)
                if not back:
                    continue
                if out.mean() <= VIOL:
                    g.append(c)
                    group_of[c] = group_of[seed]
                    added = True
                    break
                if (~out).sum() >= SG.MIN_POINTS and fc["planar"] and _touches(P, info, g, fc, sb, h, tau):
                    rest = idx[out]
                    if len(rest) >= SG.MIN_POINTS:
                        labels[rest] = len(kinds)
                        kinds.append("surface")
                        refresh(len(kinds) - 1)
                    else:
                        labels[rest] = -1
                    refresh(c)
                    g.append(c)
                    group_of[c] = group_of[seed]
                    adj = SG.adjacency(P, N, labels, I, J)
                    added = True
                    break
            if not added:
                break
        groups.append(g)
    tubes = sorted(k for k in info if kinds[k] == "tube")
    for t in merge_collinear_tubes(P, [info[k]["idx"] for k in tubes], sb, tau):
        t = [tubes[i] for i in t]
        host = _edge_host(P, sig, t, groups, info, adj, sb, h, tau)
        if host is None:
            groups.append(t)
        else:
            groups[host].extend(t)
    for k in sorted(k for k in info if kinds[k] == "cluster"):
        groups.append([k])
    parts = []
    for g in groups:
        idx = np.sort(np.concatenate([info[k]["idx"] for k in g]))
        if len(idx) < SG.MIN_POINTS:
            continue
        pats = [{"points": P[info[k]["idx"]], "normals": N[info[k]["idx"]], "sigma": sig[info[k]["idx"]],
                 "sigma_n": sgn[info[k]["idx"]], "index": info[k]["idx"], "kind": kinds[k],
                 "planar": bool(info[k]["planar"])} for k in g]
        parts.append({"points": P[idx], "normals": N[idx], "sigma": sig[idx], "sigma_n": sgn[idx], "index": idx,
                      "patches": pats, "kind": kinds[g[0]]})
    return parts, labels
