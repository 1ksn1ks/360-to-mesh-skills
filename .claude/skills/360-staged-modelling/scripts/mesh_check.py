#!/usr/bin/env python3
"""mesh_check.py - game-ready geometry, what holds every part, and photo coverage. Run INSIDE Blender:

    blender -b FILE.blend --python mesh_check.py -- [--max-tris 15000] [--collection NAME]
                                                     [--open-prefix card_,leaf,decal,plane_] [--json OUT.json]
                                                     [--building-id b04 --other-ids b01,b02,s04] [--outlier-m 15]
                                                     [--helper-pattern '(^|_)qa(_|$)'] [--no-logic]
                                                     [--parts wiki/b04/PARTS.md] [--ground PATH | --ground-z Z]
                                                     [--support [--frames PATH] [--points PATH] [--region region.json]
                                                      [--fit work/planefit/b04] [--early]
                                                      [--evidence [--openings PATH] [--index PATH]]]

Which objects count
  * meshes are checked AFTER modifiers (evaluated depsgraph): booleans, arrays, mirrors, bevels count as rendered
  * helpers are ignored everywhere: hide_render objects (cutters), objects in render-hidden or view-layer-excluded
    collections, and temporary QA meshes whose object or collection name matches --helper-pattern (_qa_ground ...)
  * --collection NAME: check only objects in that collection and its child collections (one building of a merged
    scene); without it every renderable mesh in the file is checked

Geometry rules
  * total triangles of the checked objects <= --max-tris (default 15000)
  * solid meshes: zero non-manifold edges (nm 0) and closed
  * open card/plane meshes (name starts with one of --open-prefix, or custom property "open_card" = 1):
    boundary edges are allowed, but no stray (wire) edges, no edges shared by > 2 faces, no loose verts
  * inside_out: a closed solid mesh with faces whose normal points inward (compared with Blender's own
    Recalculate Outside on a copy), with the object's name and the count. save_new.py turns them outward on save.

Scene bleed (one building per file)
  * --other-ids: FAIL if a mesh anywhere in the file is named after ANOTHER building (b02_wall, B02.roof, b02 ... in
    b04's file; the id must be followed by a non-alphanumeric character or the end of the name), also behind this
    building's own prefix (b04_b02_wall: a merged or renamed copy of b02's part)
  * FAIL if the file holds meshes in a scene other than the one being checked: a shared Blender session that kept
    an earlier building's scene saves it into this file, and a merge that takes the first scene takes the wrong one
  * --outlier-m M (0 = off): FAIL if a checked mesh lies entirely more than M metres from the median centre of the
    checked meshes (a part left over from another building or dropped far away); needs >= 3 meshes

What holds a part, for any object (docs/research/022-universal-contact-region.md; skip these and the next with --no-logic)
  * --parts: every piece of a part sits on a row that its `held by` cell names (parts_gate.py), and every named row is
    reached. FAIL: a gap over 2 cm, a contact at one spot, a part that sinks more than 1/10 into its holder. A part that is
    set into its holder (the cell says `in <row>`) may be as deep as it likes, but something of it must show. An organic row
    counts as one piece.
  * without --parts any neighbour may hold a piece, set in or not, and every piece must be joined to one that stands on the
    ground.
  * --ground (terrain/dem.npz or ground.json) or --ground-z: what the ground holds stands on it to 5 cm, and nothing else
    is more than 1/10 under it. Without them a NOTE says that heights were not checked.

Photos (--support)
  * coverage (sil_ref.Region): the object's cloud points, chosen by --region, that the model does not cover. A NOTE says
    when it did not run; the artifact gate reports that.
  * --evidence (support.py): a detail seen in fewer than two photos.
  * .blend against fit (--fit, fit_distance.py): the fitted edges that the photos place must be edges of the .blend.
  * --early (a later stage still adds geometry): coverage, the fit and a holder that is not built yet are NOTE lines.
Missing textures: an image used in the file that is an external file, not packed, and not on disk.
Exit code 0 = pass, 1 = fail, 2 = usage error (unknown collection). Usable in scripts and CI.
"""
import json
import os
import re
import sys

import numpy as np

_SKILLS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
for _name in ("360-build-factory", "360-outline-fit", "360-staged-modelling"):
    if os.path.join(_SKILLS, _name, "scripts") not in sys.path:
        sys.path.insert(0, os.path.join(_SKILLS, _name, "scripts"))


def parse(argv):
    args = {"max_tris": 15000, "open": ["card_", "leaf", "decal", "plane_"], "collection": None, "json": None,
            "building_id": None, "other_ids": [], "outlier_m": 0.0, "logic": True, "ground_z": None,
            "helper_pattern": r"(^|_)qa(_|$)", "parts": None, "ground": None,
            "support": False, "frames": None, "points": None, "region": None,
            "openings": None, "index": None, "evidence": False, "fit": [], "early": False}
    if "--" in argv:
        rest = argv[argv.index("--") + 1:]
        i = 0
        while i < len(rest):
            key = rest[i]
            val = rest[i + 1] if i + 1 < len(rest) else None
            if key == "--max-tris":
                args["max_tris"] = int(val); i += 2
            elif key == "--open-prefix":
                args["open"] = [p for p in val.split(",") if p]; i += 2
            elif key == "--collection":
                args["collection"] = val; i += 2
            elif key == "--json":
                args["json"] = val; i += 2
            elif key == "--building-id":
                args["building_id"] = val; i += 2
            elif key == "--other-ids":
                args["other_ids"] = [p.strip() for p in val.split(",") if p.strip()]; i += 2
            elif key == "--outlier-m":
                args["outlier_m"] = float(val); i += 2
            elif key == "--ground-z":
                args["ground_z"] = float(val); i += 2
            elif key == "--ground":
                args["ground"] = val; i += 2
            elif key == "--parts":
                args["parts"] = val; i += 2
            elif key == "--helper-pattern":
                args["helper_pattern"] = val; i += 2
            elif key == "--no-logic":
                args["logic"] = False; i += 1
            elif key == "--support":
                args["support"] = True; i += 1
            elif key == "--frames":
                args["frames"] = val; i += 2
            elif key == "--points":
                args["points"] = val; i += 2
            elif key == "--region":
                args["region"] = val; i += 2
            elif key == "--fit":
                args["fit"].append(val); i += 2
            elif key == "--early":
                args["early"] = True; i += 1
            elif key == "--openings":
                args["openings"] = val; i += 2
            elif key == "--index":
                args["index"] = val; i += 2
            elif key == "--evidence":
                args["evidence"] = True; i += 1
            else:
                i += 1
    return args


def objects_in(coll):
    seen, out = set(), []
    stack = [coll]
    while stack:
        c = stack.pop()
        for ob in c.objects:
            if ob.name not in seen:
                seen.add(ob.name); out.append(ob)
        stack.extend(c.children)
    return out


def named_after(name, bid):
    """True if `name` starts with building id `bid` followed by a non-alphanumeric char or the end (b1 != b10_x)."""
    n, b = name.lower(), bid.lower()
    return n.startswith(b) and (len(n) == len(b) or not n[len(b)].isalnum())


def helper_set(bpy, qa_rx):
    """objects that never render or are temporary QA meshes (by object or collection name)."""
    def is_qa(name):
        return bool(qa_rx.search(re.sub(r"\.\d{3}$", "", name)))

    off = set()

    def walk(lc, hidden):
        hidden = hidden or lc.exclude or lc.collection.hide_render or is_qa(lc.collection.name)
        if hidden:
            off.add(lc.collection.name)
        for ch in lc.children:
            walk(ch, hidden)
    sc = bpy.context.scene
    if sc is not None and len(sc.view_layers):
        walk(sc.view_layers[0].layer_collection, False)
    return {ob.name for ob in bpy.data.objects
            if ob.hide_render or is_qa(ob.name) or any(c.name in off for c in ob.users_collection)}


def missing_images(bpy):
    out = []
    for img in bpy.data.images:
        if img.users == 0 or img.source not in ("FILE", "SEQUENCE", "MOVIE", "TILED"):
            continue
        if img.packed_file is not None or len(getattr(img, "packed_files", [])):
            continue
        raw = img.filepath_raw or img.filepath
        if not raw:
            continue
        path = bpy.path.abspath(raw, library=img.library).replace("<UDIM>", "1001").replace("<UVTILE>", "u1_v1")
        if not os.path.exists(os.path.normpath(path)):
            out.append((img.name, raw))
    return out


# ----------------------------------------------------------------------------- contact: what holds a part
# docs/research/022-universal-contact-region.md has the source of every number. numpy only: this runs in Blender.
GAP, GROUND = 0.02, 0.05                 # m: two surfaces meet; a part stands on the ground
SPOT, REST = 1 / 8, 0.10                 # one spot: contact area at a quarter of the distance; share of a resting part inside
_k = np.arange(32) + 0.5
_a, _z = np.pi * (1 + 5 ** 0.5) * _k + 0.7, 1 - _k / 16
RAYS = np.stack([np.cos(_a) * np.sqrt(1 - _z ** 2), np.sin(_a) * np.sqrt(1 - _z ** 2), _z], 1)    # 32, evenly spread


def triangles(verts, tris):
    """world corners (k x 3 x 3) of the triangles that have an area."""
    T = np.asarray(verts, float)[np.asarray(tris, int).reshape(-1, 3)]
    return T[np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1) > 1e-8]


def cut(X, n, N, d):
    """Convex polygons X (m x k x 3, of each the first n corners count) cut back to N . x <= d. -> (X, n)"""
    k = X.shape[1]
    i = np.arange(k)[None]
    s = np.einsum("ijk,ik->ij", X, N) - d[:, None]
    nxt = (i + 1) % n[:, None]
    Y, t = np.take_along_axis(X, nxt[..., None], 1), np.take_along_axis(s, nxt, 1)
    ok = i < n[:, None]
    cross = ok & ((s <= 0) != (t <= 0))
    r = np.divide(s, s - t, out=np.zeros_like(s), where=cross)
    P = np.stack([X + r[..., None] * (Y - X), Y], 2).reshape(len(X), 2 * k, 3)      # the crossing, the next corner
    use = np.stack([cross, ok & (t <= 0)], 2).reshape(len(X), 2 * k)
    n = use.sum(1)
    order = np.argsort(~use, axis=1, kind="stable")[:, :max(1, n.max())]
    return np.take_along_axis(P, order[..., None], 1), n


def patch(A, B, gap):
    """Corners of the part of surface A (triangles) that lies within gap of surface B. None: they do not meet.
    Every triangle of A is cut by the planes around each near triangle of B, moved out by gap: exact, no samples."""
    lo, hi = B.min(1) - gap, B.max(1) + gap
    A = A[((A.min(1) <= hi.max(0)) & (A.max(1) >= lo.min(0))).all(1)]
    keep = ((lo <= A.max((0, 1))) & (hi >= A.min((0, 1)))).all(1) if len(A) else np.zeros(len(B), bool)
    B, lo, hi = B[keep], lo[keep], hi[keep]
    out, step = [np.zeros((0, 3))], max(1, 400000 // max(1, len(B)))
    for c in range(0, len(A) if len(B) else 0, step):
        a = A[c:c + step]
        i, j = np.nonzero(((a.min(1)[:, None] <= hi) & (a.max(1)[:, None] >= lo)).all(2))
        X, Q, n = a[i], B[j], np.full(len(i), 3)
        N = np.cross(Q[:, 1] - Q[:, 0], Q[:, 2] - Q[:, 0])
        sides = [np.cross(Q[:, (k + 1) % 3] - Q[:, k], N) for k in range(3)]
        box = [np.tile(u, (len(Q), 1)) for u in np.concatenate([np.eye(3), -np.eye(3)])]    # ends the long mitres
        live = np.arange(len(X))
        for u in [N, -N] + sides + box:
            if not len(live):
                break
            u = u[live] / (np.linalg.norm(u[live], axis=1)[:, None] + 1e-15)
            X, n = cut(X, n, u, np.einsum("ijk,ik->ij", Q[live], u).max(1) + gap)
            X, n, live = X[n > 0], n[n > 0], live[n > 0]
        if len(live):
            out.append(X[np.arange(X.shape[1])[None] < n[:, None]])
    return np.concatenate(out)


def area(P):
    """Area (m2) of the outline of a set of points, in the plane in which they spread most."""
    if not len(P):
        return 0.0
    q, a = P - P.mean(0), np.arange(32) * np.pi / 16
    q = q @ np.linalg.eigh(q.T @ q)[1][:, 1:]
    h = (q @ np.array([np.cos(a), np.sin(a)])).max(0)                # 32 tangents around it
    return float(h @ (np.roll(h, 1) + np.roll(h, -1) - 2 * np.cos(a[1]) * h) / (2 * np.sin(a[1])))


def way_out(P, T):
    """For every point the shortest way out of the solid T (m); 0 = in some direction nothing is in the way.
    A ray that leaves the solid counts +1, one that enters -1: shells that overlap are one solid, a hollow wall with a
    hole is open, and the air of a room is not inside its walls."""
    out, e, f = np.zeros(len(P)), T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
    step = max(1, 60000 // max(1, len(T)))
    for c in range(0, len(P), step):
        k = np.arange(c, min(len(P), c + step))
        best = np.full(len(k), np.inf)
        s = P[k][:, None] - T[None, :, 0]
        q = np.cross(s, e[None])
        far = np.einsum("ijk,jk->ij", q, f)
        for d in RAYS:                                               # Moeller-Trumbore
            h = np.cross(d, f)
            a = np.einsum("jk,jk->j", e, h)
            a = np.where(np.abs(a) < 1e-12, np.nan, a)
            with np.errstate(invalid="ignore"):
                u, v, t = np.einsum("ijk,jk->ij", s, h) / a, q @ d / a, far / a
                hit = (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9)
            sign = np.where(hit, -np.sign(np.nan_to_num(a)), 0.0)
            m = sign.sum(1) > 0
            k, best, s, q, far, sign, t, hit = (x[m] for x in (k, best, s, q, far, sign, t, hit))
            if not len(k):
                break
            t = np.where(hit, t, np.inf)
            order = np.argsort(t, 1)[:, :int(hit.sum(1).max())]
            left = sign.sum(1)[:, None] - np.cumsum(np.take_along_axis(sign, order, 1), 1)
            best = np.minimum(best, np.take_along_axis(t, order, 1)[np.arange(len(k)), np.argmax(left <= 0, 1)])
        out[k] = best
    return out


class Solid:
    """one connected piece of a part, or everything a PARTS.md row holds."""
    tol = GAP

    def __init__(self, T):
        self.T, self.V = T, np.unique(T.reshape(-1, 3).round(4), axis=0)
        self.lo, self.hi = self.V.min(0), self.V.max(0)
        w = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
        C = T.mean(1)
        mid = (C * w[:, None]).sum(0) / w.sum()
        X, W = np.concatenate([T.reshape(-1, 3), C]) - mid, np.concatenate([np.repeat(w / 12, 3), w * 0.75])
        self.axes = np.concatenate([np.linalg.eigh((X * W[:, None]).T @ X)[1].T, [[0, 0, 1.0]]])   # its own axes

    def spots(self, n=500):
        """points spread evenly over the surface."""
        k, area = np.arange(n) + 0.5, np.linalg.norm(np.cross(self.T[:, 1] - self.T[:, 0], self.T[:, 2] - self.T[:, 0]), axis=1)
        t = self.T[np.minimum(np.searchsorted(np.cumsum(area), k / n * area.sum()), len(area) - 1)]
        u = np.stack([k * 0.7549 % 1, k * 0.5698 % 1], 1)                               # an even sequence in the unit square
        u = np.where(u.sum(1, keepdims=True) > 1, 1 - u, u)
        return t[:, 0] + u[:, :1] * (t[:, 1] - t[:, 0]) + u[:, 1:] * (t[:, 2] - t[:, 0])

    def deep(self, P):
        """points more than tol inside."""
        out = ((P > self.lo + self.tol) & (P < self.hi - self.tol)).all(1)
        out[out] = way_out(P[out], self.T) > self.tol
        return out


class Ground:
    """the terrain under one part, as its holder: a surface, and everything below it."""
    tol = GROUND

    def __init__(self, z, p):
        n = [2 if not z.cell else int(np.ceil((p.hi[k] - p.lo[k] + 2) / z.cell)) + 1 for k in (0, 1)]
        x, y = np.meshgrid(*(np.linspace(p.lo[k] - 1, p.hi[k] + 1, n[k]) for k in (0, 1)), indexing="ij")
        V = np.stack([x, y, z(x, y)], -1)
        a, b, c, d = V[:-1, :-1], V[1:, :-1], V[1:, 1:], V[:-1, 1:]
        T = np.concatenate([np.stack(t, 2).reshape(-1, 3, 3) for t in ((a, b, c), (a, c, d))])
        self.T, self.z = T[np.isfinite(T).all((1, 2))], z

    def above(self, P):
        return P[:, 2] - self.z(P[:, 0], P[:, 1])

    def deep(self, P):
        return self.above(P) < -self.tol


def hidden(p, h):
    """(length of p that no longer shows outside h, whole length), along the axis of p, or the vertical, that loses the
    largest share."""
    best, inside = (0.0, 1.0), h.deep(p.V)
    if not inside.any():
        return best
    rim = patch(p.T, h.T, 1e-3)                                      # where p goes in
    see = np.concatenate([p.V[~inside], rim[~h.deep(rim)]])
    for u in p.axes:
        own = float(np.ptp(p.V @ u))
        lost = own - float(np.ptp(see @ u)) if len(see) else own
        if own > 1e-6 and lost / own > best[0] / best[1]:
            best = (lost, own)
    return best


def joint(p, h, set_in=False):
    """How p sits on its holder h -> ("ok" | "gap" | "spot" | "sunk" | "gone", where or how deep, length of p). Nobody sees the
    end of a part that is set in, so how deep it goes is free: it is wrong only when it is gone. One spot: at a corner both
    surfaces run away from the contact, so a quarter of the distance leaves 1/16 of the area. It leaves 1/4 at an edge, under a
    ball and at the end of a rod, and all of it on a face."""
    if h.deep(p.V).all() and h.deep(p.spots()).all():
        return "gone", 0.0, 0.0
    lost, own = (0.0, 1.0) if set_in else hidden(p, h)
    if lost > max(h.tol, REST * own):
        return "sunk", lost, own
    a, b = patch(p.T, h.T, h.tol), patch(h.T, p.T, h.tol)
    if not len(a) and not len(b):
        return "gap", 0.0, 0.0
    if all(area(x) < SPOT * area(patch(s, t, 4 * h.tol)) for x, s, t in ((a, p.T, h.T), (b, h.T, p.T))):
        return "spot", np.concatenate([a, b]).mean(0), 0.0
    return "ok", 0.0, 0.0


def apart(p, h):
    """distance between two parts that do not meet (m, to about 1 cm)."""
    a, b = 0.0, 2 * h.tol
    while not len(patch(p.T, h.T, b)) and b < 1000:
        a, b = b, 2 * b
    while b - a > 0.01:
        m = (a + b) / 2
        a, b = (a, m) if len(patch(p.T, h.T, m)) else (m, b)
    return b


def hang(p, g):
    """how far the lowest level of p is above the ground at its worst place (m)."""
    E = np.concatenate([p.T[:, [0, 1]], p.T[:, [1, 2]], p.T[:, [2, 0]]])
    E = E[(E[:, :, 2] <= p.lo[2] + GAP).all(1)]
    w = np.linspace(0, 1, 9)[None, :, None]
    base = (E[:, :1] * (1 - w) + E[:, 1:] * w).reshape(-1, 3) if len(E) else p.V[p.V[:, 2] <= p.lo[2] + GAP]
    up = g.above(base)
    return float(np.nanmax(up)) if np.isfinite(up).any() else 0.0


def joined(items):
    """Group number of every triangle set: sets whose surfaces come within GAP of each other are one group."""
    lo, hi = np.array([t.min((0, 1)) for t in items]), np.array([t.max((0, 1)) for t in items])
    up = np.arange(len(items))

    def root(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    for i in range(len(items)):
        for j in np.nonzero((lo[i + 1:] <= hi[i] + GAP).all(1) & (hi[i + 1:] >= lo[i] - GAP).all(1))[0] + i + 1:
            if root(i) != root(j) and (len(patch(items[i], items[j], GAP)) or len(patch(items[j], items[i], GAP))):
                up[root(j)] = root(i)
    return np.unique([root(i) for i in range(len(items))], return_inverse=True)[1].reshape(-1)


def pieces(T):
    """The separate pieces of one mesh: faces that share a corner (to 1 mm), and shells that touch. A shell that lies inside
    another one is the inner skin of a hollow part: it belongs to that part, and its faces are turned to the hollow."""
    V, F = np.unique(T.reshape(-1, 3).round(3), axis=0, return_inverse=True)
    F = F.reshape(-1, 3)
    lab = np.arange(len(V))
    while True:
        new = lab.copy()
        np.minimum.at(new, F.ravel(), np.repeat(lab[F].min(1), 3))
        new = new[new]
        if (new == lab).all():
            break
        lab = new
    shell = np.unique(lab[F[:, 0]], return_inverse=True)[1].reshape(-1)
    shells = [T[shell == s] for s in range(shell.max() + 1)]
    group, X = joined(shells), [t - t.mean((0, 1)) for t in shells]
    vol = np.array([np.einsum("ij,ij->", x[:, 0], np.cross(x[:, 1], x[:, 2])) for x in X])
    shells = [t if v >= 0 else t[:, ::-1] for t, v in zip(shells, vol)]                         # faces outward
    lo, hi, vol, skins = np.array([t.min((0, 1)) for t in shells]), np.array([t.max((0, 1)) for t in shells]), abs(vol), {}
    for i, t in enumerate(shells):
        near = np.nonzero((lo <= lo[i] + GAP).all(1) & (hi >= hi[i] - GAP).all(1) & (vol > vol[i] * 1.001))[0]
        around = [j for j in near if (way_out(t[::len(t) // 50 + 1].mean(1), shells[j]) > 0).mean() > 0.5]
        if len(around) % 2:
            skins[i] = min(around, key=vol.__getitem__)
    for i, j in skins.items():
        group[group == group[i]] = group[j]
    return [np.concatenate([t[:, ::-1] if k in skins else t for k, t in enumerate(shells) if group[k] == g])
            for g in np.unique(group)]


def faults(who, seats):
    """What is wrong with how one piece sits: seats [(holder, joint(...))]. One good seat excuses the others at one spot."""
    out = [f"contact: nothing of {who} shows: it is inside {holder}" for holder, (what, _a, _b) in seats if what == "gone"]
    out += [f"contact: {a:.2f} m of the {b:.2f} m of {who} is inside {holder}: move it out, or write `in <row>` under `held by` "
            "when the photos show it set in" for holder, (what, a, b) in seats if what == "sunk"]
    if not any(seat[0] == "ok" for _h, seat in seats):
        out += ["contact: {} touches {} at one spot only: {:.2f}, {:.2f}, {:.2f}".format(who, holder, *at)
                for holder, (what, at, _b) in seats if what == "spot"]
    return out


def _who(n, p, alone):
    return f"'{n}'" if alone else "a piece of '{}' ({:.2f} x {:.2f} x {:.2f} m at {:.1f}, {:.1f}, {:.1f})".format(
        n, *(p.hi - p.lo), *((p.lo + p.hi) / 2))


def by_table(parts, held, ground=None, early=False):
    """(failures, notes) with a PARTS.md: every piece sits on one of its holders, and every holder that a row names holds
    one of the row's pieces."""
    fails, notes, solid, table = [], [], {}, {}
    for n, lumps in parts.items():
        if n not in held:
            fails.append(f"contact: '{n}' has no PARTS.md row that says what holds it")
            continue
        (row, named), links, sure = held[n], [], True                # sure: every holder can be measured
        for h, set_in, objs in named:
            have = [p.T for o in objs if o != n for p in parts.get(o, ())]
            holder = "the ground" if h == "ground" else f"'{h}'"
            if have and h not in solid:
                solid[h] = Solid(np.concatenate(have))
            if have or (h == "ground" and ground is not None):
                links.append((holder, solid.get(h), set_in))
                continue
            sure = False
            if h != "ground":
                (notes if early else fails).append(f"contact: '{n}' is held by {holder}, which has no object in the model")
        names, asked, met, off = table.setdefault(row, ([], [], set(), []))
        names.append(n)
        asked += [holder for holder, _h, _s in links if holder not in asked]
        away = []
        for p in lumps:
            who, land = _who(n, p, len(lumps) == 1), Ground(ground, p) if ground is not None else None
            seats = [(holder, joint(p, h or land, set_in)) for holder, h, set_in in links]
            on = {holder for holder, seat in seats if seat[0] != "gap"}
            fails += faults(who, seats)
            met |= on
            if seats and sure and not on:
                away.append(min((apart(p, h or land), holder, who) for holder, h, _s in links))
            if land is None:
                continue
            if "the ground" in on and hang(p, land) > GROUND:
                fails.append(f"contact: {who} hangs: its lowest level is up to {hang(p, land):.2f} m above the ground")
            if all(h for _h, h, _s in links):                        # the ground does not hold it
                lost, own = hidden(p, land)
                if lost > max(GROUND, REST * own):
                    fails += faults(who, [("the ground", ("sunk", lost, own))])
        if away:
            off += away
            fails.append("contact: {2} is {0:.2f} m from {1}, which should hold it".format(*min(away))
                         + (f" ({len(away)} of its {len(lumps)} pieces are loose)" if len(lumps) > 1 else ""))
    for names, asked, met, off in table.values():
        if not off:                                                  # a loose piece explains it already
            (notes if early else fails).extend(
                f"contact: {', '.join(map(repr, names))} should also be held by {holder}, but nothing touches it"
                for holder in asked if holder not in met)
    return fails, notes


def by_neighbour(parts, ground=None):
    """failures without a PARTS.md. Any neighbour may hold a piece, and nothing says whether it is set into that neighbour or
    into the ground, so it may be. Every piece is joined, neighbour by neighbour, to one that stands on the ground (without a
    ground: on the model's lowest level)."""
    every, fails = [(n, p) for n, lumps in parts.items() for p in lumps], []
    if not every:
        return fails
    low, group = min(p.lo[2] for _n, p in every), joined([p.T for _n, p in every])
    stands = [p.lo[2] <= low + GROUND if ground is None else
              bool(np.nanmin(np.append(Ground(ground, p).above(p.V), np.inf)) <= GROUND) for _n, p in every]
    for i, (n, p) in enumerate(every):
        if stands[i] and ground is None:
            continue
        seats = [("the ground", joint(p, Ground(ground, p), True))] if stands[i] else []
        for j in np.nonzero(group == group[i])[0]:
            if seats and seats[-1][1][0] in ("ok", "gone"):
                break
            m, q = every[j]
            if j != i and (q.lo <= p.hi + GAP).all() and (q.hi >= p.lo - GAP).all():
                seats.append((f"'{m}'", joint(p, q, True)))
        if seats and seats[-1][1][0] != "ok":
            fails += faults(_who(n, p, len(parts[n]) == 1), seats)
    for g in range(group.max() + 1):
        mine = np.nonzero(group == g)[0]
        if any(stands[i] for i in mine):
            continue
        lo, hi = np.min([every[i][1].lo for i in mine], 0), np.max([every[i][1].hi for i in mine], 0)
        fails.append("contact: nothing joins {} to the ground: {:.2f} x {:.2f} x {:.2f} m, lowest point {:.1f}, {:.1f}, "
                     "{:.2f}".format(", ".join(f"'{x}'" for x in sorted({every[i][0] for i in mine})), *(hi - lo),
                                     *((lo + hi) / 2)[:2], lo[2])
                     + ("" if ground else " (measured from the model's lowest point: give --ground or a PARTS.md when it "
                        "stands on higher ground)"))
    return fails


def contact(meshes, held=None, whole=(), ground=None, early=False):
    """(failures, notes): what holds every part, measured on the finished mesh.

    meshes  {object: world triangles, k x 3 x 3}
    held    {object: (its row, [(row id or "ground", set in, that row's objects)])} from PARTS.md (parts_gate.joints), or None
    whole   objects that count as one piece: organic rows and leaf cards, whose cards need not touch each other
    ground  Terrain, or None: heights above the ground are then not checked, and a note says so
    early   a later stage still adds parts: a holder that is not built yet is a note"""
    parts = {n: [Solid(t) for t in ([T] if n in whole else pieces(T))] for n, T in meshes.items() if len(T)}
    fails, notes = (by_neighbour(parts, ground), []) if held is None else by_table(parts, held, ground, early)
    if ground is None:
        notes.append("contact: height above the ground not checked: no terrain/dem.npz, ground.json or --ground-z")
    return fails, notes


def inward_faces(bmesh, bm):
    """faces of a closed mesh whose normal disagrees with the outward orientation Blender computes for it."""
    ref = bm.copy()
    try:
        bmesh.ops.recalc_face_normals(ref, faces=ref.faces)
        ref.faces.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        return sum(1 for a, b in zip(bm.faces, ref.faces) if a.normal.dot(b.normal) < 0)
    finally:
        ref.free()


def instance_count(modifiers):
    """Copies one object renders, for the PARTS.md count (360-visual-qa check 6): each render-enabled fixed-count
    Array multiplies by its count, a Mirror by 2 per mirrored axis. None = an Array that is not fixed-count: its count
    is not locked (docs/research/gate-checks-universal-method.md)."""
    n = 1
    for m in modifiers:
        if not getattr(m, "show_render", True):
            continue
        if m.type == "ARRAY":
            if getattr(m, "fit_type", "FIXED_COUNT") != "FIXED_COUNT":
                return None
            n *= max(1, int(m.count))
        elif m.type == "MIRROR":
            n *= 2 ** sum(1 for a in getattr(m, "use_axis", (True, False, False)) if a)
    return n


def coverage(args, meshes, ground):
    """(True = a failure, line): do the photos show a part of the object that the model does not have?"""
    import pflib
    import sil_ref
    missing = [text for key, text in (("frames", "solved photos"), ("points", "point cloud"), ("region", "region.json"))
               if not args[key]]
    if missing:
        return False, f"{sil_ref.NOT_RUN}: no {' and no '.join(missing)}"
    try:
        pts = pflib.load_points(args["points"])
    except Exception as exc:  # noqa: BLE001  a cut-off file fails in many ways, by format
        return True, f"{sil_ref.NOT_RUN}: {args['points']} cannot be read ({exc})"
    T = np.concatenate(list(meshes.values()))
    low = T[..., 2].min() if ground is None else ground(pts[:, 0], pts[:, 1])
    low = np.where(np.isfinite(low), low, T[..., 2].min())           # outside the terrain file: the model's lowest point
    try:
        bad, line = sil_ref.Region(args["region"], pflib.load_frames(args["frames"])).coverage(
            pts, pts[:, 2] > low + sil_ref.CUT_H, T)
    except sil_ref.RegionError as exc:
        return True, str(exc)
    return bad and not args["early"], line


def passed_objects(names, failures):
    """objects this check verified and no failure names. A failure that names no checked object (the
    triangle budget, a missing texture) could be any of them, so then nothing is named as passing."""
    named = set()
    for f in failures:
        hit = {n for n in names if re.search(r"(?<![\w.])" + re.escape(n) + r"(?![\w.])", f)}
        if not hit:
            return []
        named |= hit
    return [n for n in names if n not in named]


def main():
    import bmesh
    import bpy

    args = parse(sys.argv)
    qa_rx = re.compile(args["helper_pattern"], re.I)
    helpers = helper_set(bpy, qa_rx)
    if args["collection"]:
        coll = bpy.data.collections.get(args["collection"])
        if coll is None:
            print(f"mesh_check: collection '{args['collection']}' not found; have: {[c.name for c in bpy.data.collections][:20]}")
            sys.exit(2)
        objs = objects_in(coll)
    else:
        objs = list(bpy.data.objects)
    dg = bpy.context.evaluated_depsgraph_get()
    total_tris, failures, per, meshes, parts, cards = 0, [], {}, {}, [], set()
    for ob in objs:
        if ob.type != "MESH" or ob.name in helpers:
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        bm = bmesh.new()
        bm.from_mesh(me)
        me.calc_loop_triangles()
        mw = ev.matrix_world
        verts = [tuple(mw @ v.co) for v in me.vertices]
        tris = [tuple(t.vertices) for t in me.loop_triangles]
        polys = [tuple(p.vertices) for p in me.polygons]
        ev.to_mesh_clear()
        if tris:
            meshes[ob.name] = triangles(verts, tris)
            parts.append({"name": ob.name, "verts": verts, "polys": polys,
                          "props": {"part_role": ob["part_role"]} if "part_role" in ob.keys() else {}})
        tris_n = sum(len(f.verts) - 2 for f in bm.faces)
        total_tris += tris_n
        is_open = ob.name.lower().startswith(tuple(args["open"])) or bool(ob.get("open_card"))
        if is_open:
            cards.add(ob.name)
        stray = [e for e in bm.edges if len(e.link_faces) == 0]
        over = [e for e in bm.edges if len(e.link_faces) > 2]
        boundary = [e for e in bm.edges if len(e.link_faces) == 1]
        loose = [v for v in bm.verts if not v.link_edges]
        rec = {"tris": tris_n, "open_card": is_open, "stray": len(stray), "over2": len(over), "boundary": len(boundary), "loose": len(loose),
               "instances": instance_count(ob.modifiers)}
        if is_open:
            if stray or over or loose:
                failures.append(f"{ob.name}: open card has stray={len(stray)} >2-face={len(over)} loose_verts={len(loose)}")
        else:
            nm = len(stray) + len(over) + len(boundary)
            if nm or loose:
                failures.append(f"{ob.name}: solid mesh nm={nm} (stray={len(stray)} boundary={len(boundary)} >2-face={len(over)}) loose_verts={len(loose)}")
            elif bm.faces:
                flipped = inward_faces(bmesh, bm)
                rec["inward_faces"] = flipped
                if flipped:
                    failures.append(f"inside_out: '{ob.name}' has {flipped} of {len(bm.faces)} faces pointing inward "
                                    f"(recalculate normals outward: normals.recalc_outward, or Mesh > Normals > "
                                    f"Recalculate Outside)")
        per[ob.name] = rec
        bm.free()
    scope = f"collection '{args['collection']}'" if args["collection"] else "whole file"
    print(f"mesh_check: {scope}, {len(per)} meshes, triangles={total_tris} (max {args['max_tris']}, after modifiers)")
    if total_tris > args["max_tris"]:
        failures.append(f"triangle budget exceeded: {total_tris} > {args['max_tris']}")

    # ---- scene bleed: another building's objects (whole file), outliers (checked meshes)
    own = (args["building_id"] or "").lower()
    others = [i for i in args["other_ids"] if i.lower() != own]
    bleed = []
    for ob in bpy.data.objects:
        if ob.type != "MESH" or ob.name in helpers:
            continue
        rest = ob.name
        if own and named_after(ob.name, own):
            rest = ob.name[len(own):].lstrip("_.- ")                 # b04_b02_wall: b02's part behind our prefix
            if not rest or not any(named_after(rest, i) for i in others):
                continue
        hit = next((i for i in others if named_after(rest, i)), None)
        if hit:
            bleed.append(ob.name)
            failures.append(f"scene bleed: '{ob.name}' is named after building {hit}, not {args['building_id'] or 'this one'}"
                            f" (left over from another building's session?)")
    here = bpy.context.scene
    extra = {}
    for sc in bpy.data.scenes:
        if sc == here:
            continue
        n = [o.name for o in sc.collection.all_objects if o.type == "MESH" and here not in o.users_scene]
        if n:
            extra[sc.name] = n
    for name, objs_ in extra.items():
        bleed.extend(objs_)
        failures.append(f"scene bleed: the file also holds scene '{name}' with {len(objs_)} mesh(es) ({', '.join(objs_[:4])}"
                        f"{' ...' if len(objs_) > 4 else ''}); a kept session scene from another building. Delete it "
                        f"before saving (one building, one scene)")
    outliers = []
    if args["outlier_m"] > 0 and len(meshes) >= 3:
        box = {n: (T.min((0, 1)), T.max((0, 1))) for n, T in meshes.items() if len(T)}
        med = np.median([(lo + hi) / 2 for lo, hi in box.values()], axis=0)
        for name, (lo, hi) in box.items():
            dist = float(np.linalg.norm(np.maximum(0, np.maximum(lo - med, med - hi))))
            if dist > args["outlier_m"]:
                outliers.append(name)
                failures.append(f"outlier: '{name}' lies {dist:.1f} m from the building's median centre "
                                f"(> --outlier-m {args['outlier_m']:g}): another building's part, or dropped far away?")

    # ---- what holds a part, photo coverage, detail evidence, the .blend against the fit
    logic = {"contact": [], "missing_images": []}
    if args["logic"] and meshes:
        from pflib import Terrain
        held, notes = None, []
        ground = Terrain(args["ground"] or args["ground_z"]) if args["ground"] or args["ground_z"] is not None else None
        if args["parts"]:
            import parts_gate
            rows, probs = parts_gate.read_parts(args["parts"])
            failures.extend(probs)
            if rows:
                probs, held, organic = parts_gate.joints(rows, meshes, args["building_id"] or "")
                cards |= organic
                failures.extend(probs)
        logic["contact"], more = contact(meshes, held, cards, ground, args["early"])
        failures.extend(logic["contact"])
        notes += more
        if args["support"]:
            import support
            bad, line = coverage(args, meshes, ground)
            (failures if bad else notes).append(line)
            if args["evidence"]:
                failures.extend(support.evidence(parts, args["frames"], args["openings"], args["index"]))
            import fit_distance
            off, lines = fit_distance.report(args["fit"], meshes, args["early"])
            logic["coverage"], logic["fit_distance"] = line, off
            failures.extend(off)
            notes += lines
        print("\n".join(n if n.startswith("NOTE ") else "NOTE " + n for n in notes))
    for name, raw in missing_images(bpy):
        logic["missing_images"].append({"image": name, "filepath": raw})
        failures.append(f"missing texture: image '{name}' is not packed and not on disk ({raw})")

    for f in failures:
        print("FAIL", f)
    passed = passed_objects(sorted(per), failures)
    print("mesh_check passed objects: " + ", ".join(passed))
    print("mesh_check:", "FAIL" if failures else "PASS")
    if args["json"]:
        with open(args["json"], "w", encoding="utf-8") as fh:
            json.dump({"scope": scope, "triangles": total_tris, "max_tris": args["max_tris"], "failures": failures,
                       "scene_bleed": bleed, "outliers": outliers, "logic": logic, "helpers": sorted(helpers),
                       "objects": per, "passed_objects": passed}, fh, indent=1)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
