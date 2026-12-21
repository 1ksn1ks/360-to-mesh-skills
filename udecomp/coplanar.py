"""Stage 4b: lock a parent plane (or axis) to an array of repeated children (research note section 15.3).

    res = lock_parent(parent_model, part, data, entry, tau)   # entry from group.find_arrays, part = {points, normals}
    res["locked"], res["model"], res["dl_free"], res["dl_locked"], res["support"], res["why"]

A row of windows, arches or frames on a wall is coded once as an array: a pooled base and a lattice generator g.
The base's contact face (the one facing the parent, unseen when it touches the wall) is fitted from every member
at once, so its plane is far better known than a wall seen as a thin noisy band. The lock moves the parent's
observed face onto that plane (GlobFit's relation enforcement, Li et al. 2011, on the regularity of Pauly et al.
2008).

- Parent face: the parent's points whose normals lie within tau of a base face normal (>= 30 points), plane by
  SVD. Contact face: of the base's two faces on that axis, the one nearer the parent face.
- Support plane: the contact face's normal made perpendicular to g (the plane holds the whole row), offset the
  mean over the members' contact faces. It must pass within one member size of the parent face.
- Locked model: the parent's model (any family) moved rigidly so that its observed face lies on the support
  plane: the rotation taking the face normal onto the support normal about the face centroid, then the shift
  along the normal onto the support offset. A locked revolve axis refits the profile on the new axis.

MDL decides (section 15.3): a locked face no longer pays its normal (2 angles) or offset (1 length), which the
array already codes. The lock is kept only if

    DL(parent locked) - (2 log2(2 pi R / sigma_bar) + log2(R / sigma_bar)) <= DL(parent free)

so a support that is not the parent's plane (a fence in front of the wall, a row turned away from it) is refused:
it moves the parent's own points by many sigma and loses far more in L_3D than 3 parameters save. A rotational
array locks a revolve parent's axis the same way (direction: 2 angles; axis point: 2 lengths).
numpy + scipy only.
"""
import math

import numpy as np

from . import fit, mdl
from .models import rotation, unit

MIN_FACE = 30              # section 8: fewer than 30 points is thin evidence
PROX_SIZE = 1.0            # the support plane must pass within one member size (the base's largest side) of the face


def _plane_bits(R, sigma_bar):
    """What a locked plane stops paying: 2 angles and 1 length at section 6 resolution."""
    return 2 * math.log2(max(2 * math.pi * R / sigma_bar, 2.0)) + math.log2(max(R / sigma_bar, 2.0))


def _axis_bits(R, sigma_bar):
    """A locked axis: direction (2 angles) and the point where it crosses its normal plane (2 lengths)."""
    return 2 * math.log2(max(2 * math.pi * R / sigma_bar, 2.0)) + 2 * math.log2(max(R / sigma_bar, 2.0))


def face_plane(P, N, n, tau, sigma=None, sigma_n=None):
    """The parent's observed face with normals within tau of the line n: (unit normal signed like the points'
    normals, centroid, count) or None. The normal comes from whichever is better known: positions (SVD, tilt
    error sigma / (s2 sqrt(m)), s2 the face's smaller in-plane spread) or the mean point normal (sigma_n /
    sqrt(m)). A sliver narrower than its noise cannot fix its normal from positions; its normals still can."""
    P, N = np.asarray(P, float), unit(np.asarray(N, float))
    c = N @ unit(n)
    for sgn in (1.0, -1.0):
        sel = sgn * c >= math.cos(tau)
        if sel.sum() >= MIN_FACE:
            X = P[sel]
            q = X.mean(0)
            _, S, Vt = np.linalg.svd(X - q, full_matrices=False)
            mean_n = unit(N[sel].mean(0))
            m = Vt[2] * np.sign(float(Vt[2] @ mean_n))
            if sigma is not None and sigma_n is not None:
                k = int(sel.sum())
                s2 = S[1] / math.sqrt(k)
                e_pos = float(np.median(np.broadcast_to(sigma, (len(P),))[sel])) / max(s2, 1e-12)
                e_nrm = float(np.median(np.broadcast_to(sigma_n, (len(P),))[sel]))
                if e_nrm < e_pos:
                    m = mean_n
            return m, q, int(sel.sum())
    return None


def support_plane(entry, part, tau):
    """Support plane of a translational prism array for a parent part {points, normals}. Returns {normal,
    offset, contacts, size, face, parent_face: (normal, centroid, count), dist} or None."""
    arr = entry["array"]
    base = arr.base
    if arr.kind != "translate" or base.family != "prism":
        return None
    best = None
    for k in range(3):
        f = face_plane(part["points"], part["normals"], base.A[:, k], tau, part.get("sigma"), part.get("sigma_n"))
        if f is None:
            continue
        fn, fq, _ = f
        for s in (1.0, -1.0):
            pts = np.array([m.c + s * m.half[k] * m.A[:, k] for m in arr.members()])
            dist = float(np.max(np.abs((pts - fq) @ fn)))
            if best is None or dist < best["dist"]:
                best = {"k": k, "s": s, "contacts": pts, "dist": dist, "parent_face": f}
    if best is None:
        return None
    g = arr.g
    n = base.A[:, best["k"]]
    n = unit(n - (n @ g) / max(float(g @ g), 1e-12) * g)
    n = n if float(n @ best["parent_face"][0]) >= 0 else -n           # same side as the parent's face normal
    return {"normal": n, "offset": float(np.mean(best["contacts"] @ n)), "contacts": best["contacts"],
            "size": float(base.size.max()), "face": (best["k"], best["s"]), "parent_face": best["parent_face"],
            "dist": best["dist"]}


def plane_move(sup):
    """Rigid move (Rm, t) putting the parent face on the support plane."""
    fn, fq, _ = sup["parent_face"]
    ns, ds = sup["normal"], sup["offset"]
    axis = np.cross(fn, ns)
    ang = math.atan2(float(np.linalg.norm(axis)), float(fn @ ns))
    Rm = rotation(axis, ang) if np.linalg.norm(axis) > 1e-12 else np.eye(3)
    t = fq - Rm @ fq + (ds - float(ns @ fq)) * ns
    return Rm, t


def axis_move(parent, entry, tau):
    """Rotational array about (axis point, axis dir): the revolve parent moves onto that axis. (Rm, t) or None."""
    arr = entry["array"]
    if arr.kind != "rotate" or parent.family != "ngon_revolve":
        return None
    d = arr.rd if float(arr.rd @ parent.d) >= 0 else -arr.rd
    if math.acos(min(1.0, float(d @ parent.d))) > tau:
        return None
    axis = np.cross(parent.d, d)
    ang = math.atan2(float(np.linalg.norm(axis)), float(parent.d @ d))
    Rm = rotation(axis, ang) if np.linalg.norm(axis) > 1e-12 else np.eye(3)
    a = Rm @ parent.a
    foot = arr.ra + float((a - arr.ra) @ d) * d                     # nearest point of the array axis
    return Rm, foot - a


def lock_parent(parent, part, data, entry, tau, evidence=None):
    """Try the lock and keep it only if MDL says so. parent: the part's selected model (any family with
    moved()); part: {points, normals}; data: mdl.prepare of the part's points in the scene's R and L_out."""
    free = mdl.score(parent, data, evidence)
    res = {"locked": False, "model": parent, "dl_free": free["total"], "dl_locked": None, "saved_bits": 0.0,
           "support": None, "why": ""}
    if entry["array"].kind == "translate":
        sup = support_plane(entry, part, tau)
        if sup is None:
            res["why"] = "no parent face within tau of a base face normal"
            return res
        res["support"] = sup
        if sup["dist"] > PROX_SIZE * sup["size"]:
            res["why"] = f"support {sup['dist']:.2f} m from the parent face (> member size {sup['size']:.2f} m)"
            return res
        Rm, t = plane_move(sup)
        saved = _plane_bits(data["R"], data["sigma_bar"])
    else:
        mv = axis_move(parent, entry, tau)
        if mv is None:
            res["why"] = "no revolve axis within tau of the array axis"
            return res
        Rm, t = mv
        saved = _axis_bits(data["R"], data["sigma_bar"])
    model = parent.moved(Rm, t)
    if parent.family == "ngon_revolve":
        # the profile absorbed the old axis (a tilted cylinder fits larger radii): refit it on the locked axis,
        # the relation enforced and the free parameters re-optimised (GlobFit)
        model = fit.fit_revolve(part["points"], part["normals"], model.a, model.d, data["sigma_bar"],
                                sides=parent.N, theta0=parent.theta0, frame=(model.e1, None))
    for key in ("unobserved", "unobserved_edges"):
        if hasattr(parent, key) and not hasattr(model, key):
            setattr(model, key, getattr(parent, key))
    lk = mdl.score(model, data, evidence)
    res["dl_locked"] = lk["total"] - saved
    res["saved_bits"] = saved
    if lk.get("reject"):
        res["why"] = "locked model hard-rejected by free space"
    elif res["dl_locked"] <= res["dl_free"]:
        res.update(locked=True, model=model, why=f"locked: {res['dl_free'] - res['dl_locked']:.0f} bits saved")
    else:
        res["why"] = f"lock costs {res['dl_locked'] - res['dl_free']:.0f} bits more than the free fit"
    return res
