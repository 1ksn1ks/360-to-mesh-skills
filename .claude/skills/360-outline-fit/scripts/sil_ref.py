#!/usr/bin/env python3
"""sil_ref.py - which cloud points are the object, is the model as large as its photos show, and is every part in it.

    Region(region.json, frames)            the object, from boxes drawn in its photos before any model exists
      .points(pts, ok)                     -> (their indices, the object sets, the `not` sets each is in)
      .against(pts, T, ground)             -> [(True = a failure, line)] for the model's triangles T: size, then coverage
    above_ground(X, ground, base)          -> bool per point: more than CUT_H above the ground
    near(P, T, r)                          -> bool per point: within r of a triangle
    clip_plane(poly, n, c)                 -> the part of a planar polygon on the kept side

docs/research/023-universal-sil-coverage.md (size, `not` boxes) and 022-universal-contact-region.md (region, coverage) have
the source of every number. numpy only: mesh_check.py runs it inside Blender.
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pflib import proj  # noqa: E402

CUT_H = 0.3                                                 # m above the ground: what is lower does not count as the object
PAD, MIN_PHOTOS, AGREE, MIN_APART = 0.05, 4, 0.5, 30.0      # a photo box grows 5 % per side; photos, agreement, degrees
NEAR_M, COVER_FRAC, MIN_POINTS, SAMPLE = 0.5, 0.04, 30, 4000
DRAWN, DRAWN_PHOTO, SIZE_OFF = 0.03, 0.01, 0.10             # a drawn side: share of its box, of the photo; an end: a tenth off
NO_SIZE = "size not run: it takes two photos that show the whole object large enough, each with a box of every object set"


def above_ground(X, ground, base):
    """bool per point of X (... x 3): more than CUT_H above the ground. ground: heights at (x, y), NaN where unknown, or None;
    base: the height that counts where the ground is unknown."""
    low = np.nan if ground is None else ground(X[..., 0], X[..., 1])
    return X[..., 2] > np.where(np.isfinite(low), low, base) + CUT_H


def clip_plane(v, n, c):
    """Sutherland-Hodgman against one plane: the part of polygon v (N x 3) with v . n + c >= 0."""
    v = np.asarray(v, float)
    out, m = [], len(v)
    f = v @ np.asarray(n, float) + c
    for i in range(m):
        a, b, fa, fb = v[i], v[(i + 1) % m], f[i], f[(i + 1) % m]
        if fa >= 0:
            out.append(a)
        if fa * fb < 0:
            out.append(a + (b - a) * (fa / (fa - fb)))
    return np.array(out).reshape(-1, 3)


def _pair_distance(p, t):
    """distance of point p[k] to triangle t[k] (N x 3, N x 3 x 3)."""
    def dot(x, y):
        return np.einsum("ij,ij->i", x, y)
    a, u, v = t[:, 0], t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    w, n = p - a, np.cross(u, v)
    nn = np.maximum(dot(n, n), 1e-18)
    s, r = dot(np.cross(w, v), n) / nn, dot(np.cross(u, w), n) / nn
    best = np.where((s >= 0) & (r >= 0) & (s + r <= 1) & (nn > 1e-16), np.abs(dot(w, n)) / np.sqrt(nn), np.inf)
    for i in range(3):
        b, e = t[:, i], t[:, (i + 1) % 3] - t[:, i]
        k = np.clip(dot(p - b, e) / np.maximum(dot(e, e), 1e-18), 0, 1)
        best = np.minimum(best, np.linalg.norm(p - b - k[:, None] * e, axis=1))
    return best


def near(P, T, r):
    """bool per point: within r of one of the triangles T (k x 3 x 3). r: one number, or one per point."""
    P, T = np.asarray(P, float).reshape(-1, 3), np.asarray(T, float).reshape(-1, 3, 3)
    r, out = np.broadcast_to(np.asarray(r, float), (len(P),)), np.zeros(len(P), bool)
    if not len(P) or not len(T):
        return out
    lo, hi = T.min(1), T.max(1)
    cell = np.floor((P - P.min(0)) / (np.ptp(P, axis=0) / 8 + 1e-9))
    for k in np.array_split(np.lexsort(cell.T), len(P) // 64 + 1):               # neighbours together: few triangles each
        p, q = P[k], r[k][:, None, None]
        t = np.nonzero(((lo <= p.max(0) + q.max()) & (hi >= p.min(0) - q.max())).all(1))[0]
        i, j = np.nonzero(((p[:, None] >= lo[t] - q) & (p[:, None] <= hi[t] + q)).all(2))
        out[k[i[_pair_distance(p[i], T[t[j]]) <= r[k[i]]]]] = True
    return out


def _in_photo(f, T):
    """triangles T as photo f shows them (px, third coordinate 0), without what is behind the camera."""
    C = T @ f["w2c"][:3, :3].T + f["w2c"][:3, 3]
    front = C[..., 2] > 0.1
    out = [C[front.all(1)]]
    for t in C[front.any(1) & ~front.all(1)]:
        q = clip_plane(t, (0, 0, 1), -0.1)
        out.append(np.array([(q[0], q[i], q[i + 1]) for i in range(1, len(q) - 1)]).reshape(-1, 3, 3))
    C = np.concatenate(out)
    return np.stack([f["fx"] * C[..., 0] / C[..., 2] + f["cx"], f["fy"] * C[..., 1] / C[..., 2] + f["cy"],
                     np.zeros(C.shape[:2])], -1)


def _largest_group(P, link):
    """indices of the largest set of points that are joined by steps of at most `link`."""
    left, best = np.ones(len(P), bool), []
    while left.any():
        todo, group = [int(np.argmax(left))], []
        left[todo[0]] = False
        while todo:
            i = todo.pop()
            group.append(i)
            new = np.nonzero(left & (((P - P[i]) ** 2).sum(1) <= link ** 2))[0]
            left[new] = False
            todo.extend(new.tolist())
        best = max(best, group, key=len)
    return np.array(best, int)


def _ends(V):
    """The five ends of a model with the vertices V: +length, +width, top, -length, -width, along the smallest rectangle around
    its plan. -> (outward directions 5 x 3, how far each vertex moves with each end: 1 at that end and 0 at the other,
    extent behind each end, middle of each end)"""
    def axes(a):
        return np.array([(np.cos(a), np.sin(a), 0), (-np.sin(a), np.cos(a), 0), (0, 0, 1)])
    E = axes(min(np.radians(np.arange(90)), key=lambda a: np.ptp(V @ axes(a)[:2].T, axis=0).prod()))
    q = V @ E.T
    lo, size = q.min(0), np.maximum(np.ptp(q, axis=0), 1e-3)
    w, out, L = (q - lo) / size, np.concatenate([E, -E[:2]]), size[[0, 1, 2, 0, 1]]
    return out, np.concatenate([w, 1 - w[:, :2]], 1), L, (lo + size / 2) @ E + out * L[:, None] / 2


class RegionError(ValueError):
    """region.json cannot be used. The text says what to change."""


class Region:
    """The object in its photos: boxes drawn before a model exists (wiki/<id>/region.json).

    {"object": [{"<photo>": [left, top, right, bottom], ... at least 4 photos}, ...], "not": [{...}, ...]}
    Boxes are in % of the photo. One set of boxes is one place; a ring or an L has one set per straight side. `not` holds
    what else stands in the boxes. A side on the photo's edge is open: the object may go on outside the photo.
    frames: pflib.load_frames."""

    def __init__(self, path, frames):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            raise RegionError(f"region: {path} cannot be read ({exc})")
        if not isinstance(doc, dict) or not isinstance(doc.get("object"), list) or not doc["object"]:
            raise RegionError(f"region: {path} has no \"object\" list with a set of photo boxes")
        self.sets = {kind: [self._boxes(f"{kind} set {i}", s, frames) for i, s in enumerate(doc.get(kind) or [], 1)]
                     for kind in ("object", "not")}

    @staticmethod
    def _boxes(where, boxes, frames):
        """[(photo, its frame, left and top, right and bottom, width and height)] of a set, in px; open sides are infinite."""
        if not isinstance(boxes, dict) or len(boxes) < MIN_PHOTOS:
            raise RegionError(f"region: {where} has {len(boxes or ())} photo(s); draw the box in at least {MIN_PHOTOS}")
        out = []
        for photo, box in boxes.items():
            stem = os.path.splitext(os.path.basename(photo))[0]
            hit = [photo] if photo in frames else [n for n, f in frames.items() if stem in
                                                   (n, os.path.splitext(os.path.basename(f.get("file") or ""))[0])]
            if len(hit) != 1:
                raise RegionError(f"region: {where}: photo '{photo}' is {len(hit)} times in raw/frames.json; use its name "
                                  "there")
            b = np.array(box, float) if isinstance(box, (list, tuple)) and len(box) == 4 else np.full(4, np.nan)
            if not np.isfinite(b).all() or b[2] <= b[0] or b[3] <= b[1]:
                raise RegionError(f"region: {where}: the box in '{photo}' is not [left, top, right, bottom] in %")
            f = frames[hit[0]]
            size = np.array([f["W"], f["H"]]) / 100
            out.append((hit[0], f, np.where(b[:2] <= 1, -np.inf, b[:2]) * size, np.where(b[2:] >= 99, np.inf, b[2:]) * size,
                        (b[2:] - b[:2]) * size))
        return out

    @staticmethod
    def _inside(where, boxes, pts):
        """bool per point: in every box of one set, grown by PAD. Refuses a set whose boxes do not show one place."""
        ins = np.zeros((len(boxes), len(pts)), bool)
        for j, (_photo, f, lo, hi, wh) in enumerate(boxes):
            uv, z = proj(f, pts)
            ins[j] = (z > 0.3) & (uv >= lo - PAD * wh).all(1) & (uv <= hi + PAD * wh).all(1)
        every, others = ins.all(0), [int(np.delete(ins, j, 0).all(0).sum()) for j in range(len(ins))]
        share = [every.sum() / o if o >= MIN_POINTS else 1.0 for o in others]
        j = int(np.argmin(share))
        if share[j] < AGREE:
            raise RegionError(f"region: {where}: the box in '{boxes[j][0]}' holds {share[j]:.0%} of what the other boxes "
                              "agree on; draw it again around the same thing")
        if every.any():
            d = np.array([f["c2w"][:3, 3] for _photo, f, *_box in boxes]) - np.median(pts[every], 0)
            d /= np.linalg.norm(d, axis=1)[:, None]
            wide = float(np.degrees(np.arccos(np.clip(d @ d.T, -1, 1))).max())
            if wide < MIN_APART:
                raise RegionError(f"region: {where}: the photos look from one side (within {wide:.0f} degrees); two must be "
                                  f"{MIN_APART:g} degrees apart")
        return every

    def points(self, pts, ok):
        """(indices of the points in the object's boxes, the object sets each is in, the `not` sets each is in).
        ok: bool per point, above the ground cut."""
        idx = np.nonzero(ok)[0]
        own, other = (np.array([self._inside(f"{kind} set {i}", s, pts[idx]) for i, s in enumerate(self.sets[kind], 1)]
                               or [np.zeros(len(idx), bool)]).T for kind in ("object", "not"))
        mine = own.any(1)
        return idx[mine], own[mine], other[mine]

    def against(self, pts, T, ground=None):
        """[(True = a failure, line)] for the model's triangles T: size, then coverage. pts: the cloud. ground: heights at
        (x, y), or None: then the model's lowest point counts as the ground."""
        base = T[..., 2].min()
        tall = T[above_ground(T, ground, base).any(1)]                # a flat step or terrace may be in the boxes or not
        size = min((self.size(t) for t in (T, tall) if len(t)), key=lambda r: ("not run" in r[1], r[0]))
        return [size, self.coverage(pts, above_ground(pts, ground, base), T)]

    def size(self, T):
        """Does the model (triangles T) end where the object's boxes end? -> (True when an end is off, one line).

        Each side of a box must touch the outermost point of the model there, and that point moves with the model's ends: one
        linear equation per side for how far the five ends are off (Mousavian et al. 2017, with the model in place of a box).
        Least squares over all photos gives the five shifts and their standard errors. No photo decides alone."""
        V, shots, rows = T.reshape(-1, 3), {}, []
        out, w, L, at = _ends(V)
        for photo, f, *box in (b for boxes in self.sets["object"] for b in boxes):
            shots.setdefault(photo, (f, []))[1].append(box)
        for photo, (f, boxes) in shots.items():
            (uv, z), px = proj(f, V), np.array([f["W"], f["H"]])
            if len(boxes) < len(self.sets["object"]) or z.min() < 0.3:
                continue                                              # the whole object is not in the boxes or in the photo
            lo, hi, wh = (fn([b[i] for b in boxes], axis=0) for i, fn in enumerate((np.min, np.max, np.max)))
            off = np.maximum(DRAWN * wh, DRAWN_PHOTO * px)
            for side, axis, i in ((lo, 0, uv[:, 0].argmin()), (hi, 0, uv[:, 0].argmax()), (lo, 1, uv[:, 1].argmin())):
                if np.isfinite(side[axis]) and 0 <= uv[i, 1 - axis] <= px[1 - axis]:        # else the photo cuts it off
                    step = proj(f, V[i] + 0.01 * w[i][:, None] * out)[0][:, axis] - uv[i, axis]         # each end by 1 cm
                    rows.append((photo, 100 * step / off[axis], (side[axis] - uv[i, axis]) / off[axis]))
        photos = np.array([r[0] for r in rows])
        if len(set(photos)) < 2:
            return False, NO_SIZE
        A, b = np.array([r[1] for r in rows]), np.array([r[2] for r in rows])

        def solve(k):
            C = np.linalg.inv(A[k].T @ A[k] + np.eye(5) / L.max() ** 2)         # an end that no photo shows stays put
            return C @ (A[k].T @ b[k]), np.sqrt(np.diag(C))

        d, se = solve(slice(None))
        without = {n: solve(photos != n)[0] * np.sign(d) for n in sorted(set(photos))}
        limit = np.maximum(SIZE_OFF * L, 3 * se)
        over, seen = np.abs(d) > limit, limit <= L / 2
        bad = over & (np.min(list(without.values()), axis=0) > limit / 2)
        end = ["its top" if k == 2 else "its end at {:.1f}, {:.1f}".format(*at[k, :2]) for k in range(5)]
        if bad.any():
            words = ["{:.2f} m too {} at {} ({:.0%} of {:.1f} m, see photo {})".format(
                abs(d[k]), ("low" if d[k] > 0 else "high") if k == 2 else ("short" if d[k] > 0 else "long"), end[k],
                abs(d[k]) / L[k], L[k], photos[np.abs(A[:, k]).argmax()]) for k in np.nonzero(bad)[0]]
            return True, (f"size: the model is {' and '.join(words)}, by the object's boxes in {len(without)} photos. Fix the "
                          "model, or draw a wrong box in region.json again")
        if not seen.any():
            return False, NO_SIZE
        more = ["; only photo {} puts {} elsewhere: look at its box".format(min(without, key=lambda n: without[n][k]), end[k])
                for k in np.nonzero(over)[0]] + [f"; {end[k]} is not measured" for k in np.nonzero(~seen)[0]]
        return False, ("size: the model ends where its boxes in {} photos show it: largest difference {:.2f} m, limit {:.2f} "
                       "to {:.2f} m").format(len(without), np.abs(d)[seen].max(), limit[seen].min(),
                                             limit[seen].max()) + "".join(more)

    def coverage(self, pts, ok, T):
        """Does the model (triangles T) cover the object's points? -> (True when a part is missing, one line).

        Covered: within NEAR_M of the model, or inside its outline grown by NEAR_M in every photo of the point's sets.
        What stays open counts as a group: points closer than NEAR_M, or than twice the median distance to the 4th neighbour
        in a thinner cloud. A `not` box leaves out only points that the model does not cover, and a group there that is large
        enough to fail is named: it may be a part of the object."""
        few = "coverage not run: only {} photo points on the object".format
        idx, own, other = self.points(pts, ok)
        step = max(1, -(-len(idx) // SAMPLE))
        P, own, other = pts[idx[::step]], own[::step], other[::step]
        if len(P) < MIN_POINTS:
            return False, few(len(P))
        away, seen = np.nonzero(~near(P, T, NEAR_M))[0], []           # seen: photo, its frame, the points it shows open
        for k, boxes in enumerate(self.sets["object"]):
            m = away[own[away, k]]
            for photo, f, *_box in boxes:
                uv, z = proj(f, P[m])
                r = NEAR_M * f["fx"] / np.maximum(z, 0.3)
                seen.append((photo, f, m[~near(np.column_stack([uv, 0 * z]), _in_photo(f, T), r)]))
        is_open = np.zeros(len(P), bool)
        is_open[np.concatenate([m for _photo, _f, m in seen])] = True
        for i, share in enumerate(other[~is_open].mean(0) if not is_open.all() else (), 1):
            if share > 1 - AGREE:
                raise RegionError(f"region: not set {i} holds {share:.0%} of the points that the model covers: it is drawn "
                                  "around the object, not beside it; draw one set per side")
        left_out = is_open & other.any(1)
        n = int((~left_out).sum())
        if is_open.any():
            d4 = [np.sqrt(np.partition(((p[:, None] - P[None]) ** 2).sum(2), 4, 1)[:, 4])
                  for p in np.array_split(P, len(P) // 500 + 1)]
            link = max(NEAR_M, 2 * float(np.median(np.concatenate(d4))))

        def largest(which):
            """(points in the largest group, its size, place and photo; "" when it is too small to fail)"""
            rows = np.nonzero(which)[0]
            group = rows[_largest_group(P[rows], link)] if len(rows) else rows
            if len(group) < max(5, COVER_FRAC * n):
                return len(group), ""
            photo, f, _m = max(seen, key=lambda s: len(np.intersect1d(s[2], group)))
            uv = proj(f, P[group])[0] / (f["W"] / 100, f["H"] / 100)
            return len(group), "a group of {:.1f} x {:.1f} x {:.1f} m at {:.1f}, {:.1f}, {:.1f}, in photo {} at {} %".format(
                *np.ptp(P[group], axis=0), *np.median(P[group], 0), photo,
                np.clip(np.r_[uv.min(0), uv.max(0)], 0, 100).round().astype(int).tolist())

        (count, missing), (_n, hidden) = largest(is_open & ~left_out), largest(left_out)
        rest = f"; `not` boxes leave out {int(left_out.sum())} points" if left_out.any() else ""
        if hidden:
            rest += f", with {hidden}: look whether it belongs to the object"
        if n < MIN_POINTS:
            return False, few(n) + rest
        if not missing:
            return False, f"coverage: the model covers the object's {n} photo points (largest open group {count / n:.1%}){rest}"
        return True, (f"coverage: {count / n:.0%} of the object's {n} photo points are not in the model: {missing}. Model it; "
                      f"only what is not the object goes under \"not\" in region.json{rest}")
