"""Stage 8: residual-driven repair tree with relative-gain stopping (research note sections 8 and 15.3).

    out = repair(model, part, sigma_bar, R, L_out)      # part = {points, normals, sigma, sigma_n}
    out["nodes"]     # [{id, model, index, dl, depth, retries, lineage, actions}]  (index into part points)
    out["joins"]     # [(a, b)]: union + weld + locked between nodes made by split or child actions
    out["log"]       # every accepted action with its DL change
    out["total"]     # total DL (strictly decreasing over the log)

A node is diagnosed on the thinned points against its model:
- outliers d_i > 3 sigma_i; a protrusion is a connected component (radius 2 h) of >= 30 outliers;
- two regimes: 2-means on positions, seeded at the extremes of the main axis, both halves >= 30 points;
- noise only: no protrusion and inlier RMS <= 1.5 sigma: the node is finished, never repaired.
Actions, each refitted and priced in the scene's units (all subsets of one thinning, so DLs add up):
- child: candidates on the largest protrusion, the node keeps its model on the rest (a union join);
- split: candidates on each 2-means half (a locked weld);
- family: every family fit.candidates offers, picked by MDL; the ladder only breaks ties, so a cone that
  started as a prism reaches ngon_revolve in one action (B7);
- recess (section 17.3): model-surface samples with no point within 3 sigma_bar and evidence behind them (a point
  with s < -3 sigma under them, or a free pixel seen through them), in components of area > (10 h)^2, become cutter
  extrusions of the component outline, depth median(-s) (or through the part for an opening). Cutters are added
  greedily, each kept only if it saves >= 30 bits; the node model becomes models.Difference;
- mesh: the octree proxy.
Stop rules (section 8): accept only if -dDL >= max(30 bits, 0.02 DL_R), where R is the data the action recodes
(section 18.3: the cutters' inlier band for a recess, the protrusion for a child, the whole node otherwise); total
DL strictly decreasing; depth
<= 3; <= 3 accepted actions per leaf; tabu on (lineage, action); a repeated cycle hash (every node's residual
on the root points quantised to sigma_bar) stops the loop. Ties within 30 bits break child, recess, split, family,
mesh (section 8: child, inset, split, family switch).
Every list is sorted, so the tree is deterministic. DL is bounded below and strictly decreasing over a finite
move set, so the loop ends.
numpy + scipy only.
"""
import hashlib
import math

import numpy as np
from scipy.spatial import cKDTree

from . import fit, mdl
from . import outline as OL
from . import views as VW
from .models import Difference, Extrusion, Mesh, has_oriented_surface, signed_distance, unit
from .segment import _components

GAIN_BITS = 30.0           # section 8 rule 3: -dDL >= max(30 bits, 0.02 DL_node)
GAIN_REL = 0.02
MAX_DEPTH = 3              # section 8 rule 1
MAX_RETRIES = 3            # section 8 rule 2
MIN_POINTS = 30            # thin evidence
NOISE_RMS = 1.5            # section 8: noise only when RMS <= 1.5 sigma
JOIN_BITS = 2.0            # a join: op (union / subtract) and seam (weld / none), one bit each
ORDER = ("child", "recess", "split", "family", "mesh")
RECESS_K = 3.0             # section 8: no data within 3 sigma, data behind at s < -3 sigma
RECESS_AREA_H = 10.0       # component area > (10 h)^2
CUT_MARGIN = 3.0           # a cutter starts 3 sigma_bar outside the surface (the TOUCH_K contact rule)
BEHIND_LATERAL = 1.0       # a point behind flags every sample above it within 1 h laterally
SURF_R, SURF_MIN = 2.0, 3  # data behind must be a surface: >= 3 neighbours within 2 h (render.surface_points);
                           # scattered floaters behind a data hole are no floor (section 18.3)
OUTLINE_TOLS = (1.0, 2.0, 4.0)   # outline simplification tolerances (x h) offered to MDL


def assign_bits(counts):
    """Bits to say which child each point of a node belongs to: sum n_c log2(n / n_c) (section 17.5). Without it a
    split codes every point's position on half the area for free (1 bit per point for two halves)."""
    c = np.asarray([x for x in counts if x > 0], float)
    n = c.sum()
    return float(np.sum(c * np.log2(n / c))) if n > 0 else 0.0


def need_bits(dl_recoded):
    """Section 8 rule 3 on the recoded data (section 18.3): -dDL >= max(30 bits, 0.02 DL_R)."""
    return max(GAIN_BITS, GAIN_REL * max(float(dl_recoded), 0.0))


def cutter_band(cutters, X, sigma):
    """Points whose residual a cut can change: within 3 sigma of a cutter or inside it (a difference model equals
    its base outside its cutters)."""
    if not cutters or len(X) == 0:
        return np.zeros(len(X), bool)
    sd = np.min([c.sdf(X) for c in cutters], axis=0)
    return sd <= RECESS_K * np.broadcast_to(np.asarray(sigma, float), (len(X),))


def _subset_data(data, idx, sigma_bar, R, L_out):
    """Scoring data for a subset of already thinned points (thinning again at the same h keeps them all)."""
    return mdl.prepare(data["points"][idx], data["sigma"][idx], h=data["h"], sigma_bar=sigma_bar, R=R,
                       L_out=L_out)


def _best(models, data, evidence=None):
    """Lowest-DL fitted model by the section 6 selection rule (no 'none', no mesh: those are separate), scored
    with the same evidence as every other proposal."""
    scores = [s for s in mdl.candidate_scores(models, data, evidence, mesh=False, none=False)
              if s["model"] is not None]
    sel = mdl.select(scores)["best"] if scores else None
    return (sel["model"], sel["total"]) if sel else (None, math.inf)


def _fit_best(P, N, sig, sgn, data, sigma_fit, evidence=None):
    if len(P) < MIN_POINTS:
        return None, math.inf
    cand = fit.candidates(P, N, sig, sgn, sigma_fit)
    return _best(cand["models"], data, evidence)


def _two_means(X):
    """2-means seeded at the extremes of the main axis. Returns a boolean mask (half B) or None."""
    c = X.mean(0)
    w = np.linalg.svd(X - c, full_matrices=False)[2][0]
    s = (X - c) @ w
    A, B = X[np.argmin(s)], X[np.argmax(s)]
    lab = None
    for _ in range(20):
        new = np.linalg.norm(X - B, axis=1) < np.linalg.norm(X - A, axis=1)
        if lab is not None and np.array_equal(new, lab):
            break
        lab = new
        if lab.all() or not lab.any():
            return None
        A, B = X[~lab].mean(0), X[lab].mean(0)
    return lab


def diagnose(model, data):
    """Outliers, the largest protrusion component and whether the node is noise only."""
    X, s = data["points"], data["sigma"]
    d = model.residual(X)
    out = ~(np.isfinite(d) & (d <= mdl.INLIER_K * s))
    prot = None
    o = np.flatnonzero(out)
    if len(o) >= MIN_POINTS:
        pairs = cKDTree(X[o]).query_pairs(2 * data["h"], output_type="ndarray")
        if len(pairs):
            comp = _components(len(o), pairs[:, 0], pairs[:, 1], np.ones(len(pairs), bool))
            cnt = np.bincount(comp)
            k = int(np.argmax(cnt))
            if cnt[k] >= MIN_POINTS:
                prot = o[comp == k]
    inl = ~out
    rms = float(np.sqrt(np.mean((d[inl] / s[inl]) ** 2))) if inl.any() else math.inf
    return {"outliers": out, "protrusion": prot, "rms": rms, "noise_only": prot is None and rms <= NOISE_RMS}


def _plane_frame(n):
    """In-plane axes (a1 horizontal when the plane is not horizontal), with a2 = cross(-n, a1) so that an
    extrusion along -n has (u, v) = (a1, a2)."""
    z = np.array([0.0, 0.0, 1.0])
    a1 = np.cross(z, n) if abs(n @ z) < 0.9 else np.cross([1.0, 0.0, 0.0], n)
    a1 = unit(a1)
    return a1, np.cross(-n, a1)


def _thickness(model, c, n, h, limit):
    """Distance along -n from surface point c until the model is left again (for an opening)."""
    ts = np.arange(1, int(np.ceil(limit / h)) + 2) * h
    sd = signed_distance(model, c[None] - ts[:, None] * n[None])
    out = np.flatnonzero(sd > 0)
    inside = np.flatnonzero(sd < 0)
    if len(inside) == 0:
        return None
    later = out[out > inside[0]]
    return float(ts[later[0]]) if len(later) else float(ts[-1])


def _free_behind(S, Nm, model_X, evidence, sigma_bar):
    """Samples that face a camera, are not hidden (by the part itself or by another part's occ_depth) and land on
    a free pixel in some view."""
    flag = np.zeros(len(S), bool)
    for e in evidence or []:
        free = e.get("free")
        if free is None:
            free = e["free_dist"] > 0
        cam = e["cam"]
        _, zb = VW.splat(cam, model_X, close=0)
        toc = cam["C"] - S
        front = (Nm * toc).sum(1) > 0
        u, v, z = VW.project(cam, S)
        ok, ui, vi = VW.pixels(cam, u, v, z)
        sel = ok & front
        tol = 3 * sigma_bar + 3.0 * z / cam["f"]
        zz = np.full(len(S), np.inf)
        zz[sel] = zb[vi[sel], ui[sel]]
        sel &= z <= zz + tol
        occ = e.get("occ_depth")
        if occ is not None:
            oz = np.full(len(S), np.inf)
            oz[sel] = occ[vi[sel], ui[sel]]
            sel &= z <= oz + tol
        hit = np.zeros(len(S), bool)
        hit[sel] = free[vi[sel], ui[sel]]
        flag |= hit
    return flag


def recess_proposals(model, h, sigma_bar, ctx_P, ctx_sigma, evidence=None, rng=None):
    """Section 8 recess / opening trigger (section 17.3). Returns [{cutter, area, depth, kind, n_samples}],
    largest first. Needs an oriented surface (not the mesh proxy)."""
    if not has_oriented_surface(model):
        return []
    rng = np.random.default_rng(0) if rng is None else rng
    base = model.base if isinstance(model, Difference) else model
    S, Nm = model.sample(h, rng)
    if len(S) < 8:
        return []
    a_s = model.area() / len(S)
    ctx_P = np.asarray(ctx_P, float)
    ctx_s = np.broadcast_to(np.asarray(ctx_sigma, float), (len(ctx_P),))
    tree = cKDTree(ctx_P)
    d0, _ = tree.query(S, distance_upper_bound=RECESS_K * sigma_bar)
    empty = ~np.isfinite(d0)
    if not empty.any():
        return []
    sd = signed_distance(model, ctx_P)
    beh = np.flatnonzero(sd < -RECESS_K * ctx_s)
    if len(beh):
        nb = tree.query_ball_point(ctx_P[beh], SURF_R * h, return_length=True) - 1
        beh = beh[nb >= SURF_MIN]
    depth_of = [[] for _ in range(len(S))]
    by_data = np.zeros(len(S), bool)
    if len(beh):
        st = cKDTree(S)
        d1, _ = st.query(ctx_P[beh])                    # about the depth below the surface
        balls = st.query_ball_point(ctx_P[beh], np.sqrt(d1 ** 2 + (BEHIND_LATERAL * h) ** 2) + 1e-9)
        for r, q in enumerate(beh):
            js = np.asarray(balls[r], int)
            if len(js) == 0:
                continue
            dv = ctx_P[q] - S[js]
            along = (dv * Nm[js]).sum(1)
            lat = np.linalg.norm(dv - along[:, None] * Nm[js], axis=1)
            ok = (along < 0) & (lat <= BEHIND_LATERAL * h)
            for j in js[ok]:
                by_data[j] = True
                depth_of[j].append(q)
    by_free = _free_behind(S, Nm, S, evidence, sigma_bar) if evidence else np.zeros(len(S), bool)
    # connected empty areas; one is a recess or opening when most of its samples have data or free space behind
    # them. Seen at a slant, part of a mouth shows the recess's own side faces instead (neither behind along the
    # normal nor free), so the support is a majority of the area, not every sample; a data hole has none.
    supp = by_data | by_free
    cand = np.flatnonzero(empty)
    if len(cand) < 3 or not supp[cand].any():
        return []
    pairs = cKDTree(S[cand]).query_pairs(2 * h, output_type="ndarray")
    comp = _components(len(cand), pairs[:, 0], pairs[:, 1], np.ones(len(pairs), bool)) if len(pairs) \
        else np.arange(len(cand))
    out = []
    min_area = (RECESS_AREA_H * h) ** 2
    ext = float(np.linalg.norm(np.ptp(S, axis=0)))
    for c in range(int(comp.max()) + 1):
        idx = cand[comp == c]
        area = len(idx) * a_s
        if area <= min_area or 2 * int(supp[idx].sum()) < len(idx):
            continue
        n = unit(Nm[idx].mean(0))
        c0 = S[idx].mean(0)
        c0 = c0 - ((S[idx] - c0) @ n).mean() * n
        a1, a2 = _plane_frame(n)
        Q = np.column_stack([(S[idx] - c0) @ a1, (S[idx] - c0) @ a2])
        raw = OL.component_outline(Q, h)
        if raw is None or len(raw) < 3:
            continue
        qs = np.asarray([q for j in idx for q in depth_of[j]], int)
        margin = CUT_MARGIN * sigma_bar
        # section 18.3 item 7: the cutter starts 3 sigma_bar outside the outermost mouth sample (on a curved face the
        # mean of the samples lies inside the surface) and ends at the floor measured along its own axis
        t_out = float(((S[idx] - c0) @ n).max())
        # a floor and a see-through are exclusive: samples with data behind vote for a floor, samples that see free
        # space through the surface vote against it. Rim samples also catch the opening's own side walls, so a
        # few depths alone do not make a recess; the majority decides.
        if len(qs) and int(by_data[idx].sum()) >= int(by_free[idx].sum()):
            t_floor = float(np.median((ctx_P[qs] - c0) @ n))
            depth, kind = t_out - t_floor, "recess"
        else:
            th = _thickness(base, c0, n, h, ext)
            if th is None:
                continue
            depth, kind = t_out + th + margin, "opening"
        # raster stairs stray up to 0.71 h from a straight edge, so the outline is simplified at >= h; MDL picks
        # the tolerance among OUTLINE_TOLS (in repair); step 4 drops samples within 3 sigma_bar of the rim
        cutters = []
        for tol in OUTLINE_TOLS:
            poly = OL.offset(OL.simplify(raw, tol * h), RECESS_K * sigma_bar)
            if len(poly) >= 3 and OL.polygon_area(poly) > 0:
                cutters.append(Extrusion(c0 + (t_out + margin) * n, -n, a1, depth + margin, "polygon", poly))
        if not cutters:
            continue
        out.append({"cutter": cutters[0], "cutters": cutters, "area": area, "depth": depth, "kind": kind,
                    "n_samples": int(len(idx)), "by_data": int(by_data[idx].sum()), "by_free": int(by_free[idx].sum())})
    return sorted(out, key=lambda r: -r["area"])


def _hash(nodes, probe, sigma_bar):
    """Canonical state: every node's residual on the root's points, quantised to sigma_bar, in id order."""
    h = hashlib.sha1()
    for nd in sorted(nodes, key=lambda n: n["id"]):
        r = nd["model"].residual(probe)
        h.update(np.round(np.minimum(r, 1e3) / sigma_bar).astype(np.int64).tobytes())
    return h.hexdigest()


def repair(model, part, sigma_bar, R, L_out, sigma_fit=None, evidence=None, max_depth=MAX_DEPTH,
           max_retries=MAX_RETRIES, context=None, recess=True):
    """Repair one part's model. sigma_fit: fitting tolerance (the part's own noise); sigma_bar, R, L_out: the
    scene's pricing units. context: {points, sigma} of the whole cloud near the part, for the recess trigger
    (a recess floor segmented into another part still counts as data behind); default the part's own points."""
    P = np.asarray(part["points"], float)
    Nn = np.asarray(part["normals"], float)
    sig = np.broadcast_to(np.asarray(part["sigma"], float), (len(P),)).astype(float)
    sgn = np.broadcast_to(np.asarray(part["sigma_n"], float), (len(P),)).astype(float)
    sigma_fit = float(np.median(sig)) if sigma_fit is None else float(sigma_fit)
    root = mdl.prepare(P, sig, sigma_bar=sigma_bar, R=R, L_out=L_out)
    keep = root["index"]                                   # thinned point -> part point
    Pk, Nk, Sk, Gk = P[keep], Nn[keep], sig[keep], sgn[keep]
    allk = np.arange(len(keep))

    # every proposal is scored with the same evidence. Silhouette and edge samples belong to the whole part (they
    # are not attributed among the pieces of a split), so repair uses the free-space test and unseen creases, which
    # add up over pieces; the full view terms choose the part in pipeline pass 2 (section 17.3)
    ev_score = mdl.free_space_only(evidence)

    def score(m, idx):
        return mdl.score(m, _subset_data(root, idx, sigma_bar, R, L_out), ev_score)["total"]

    def recoded_dl(nd, sub):
        """DL_R of section 18.3: the node's current code of the points it recodes (3D terms on the subset) plus the
        node's view bits (they come from the same surface)."""
        if len(sub) == 0:
            return 0.0
        idx = nd["tidx"]
        view = nd["dl"] - mdl.score(nd["model"], _subset_data(root, idx, sigma_bar, R, L_out), None)["total"] \
            if ev_score else 0.0
        return mdl.score(nd["model"], _subset_data(root, sub, sigma_bar, R, L_out), None)["total"] + max(view, 0.0)

    nodes = [{"id": "0", "model": model, "tidx": allk, "dl": score(model, allk), "depth": 0, "retries": 0,
              "lineage": "0", "actions": [], "done": False}]
    joins, log, tabu = [], [], set()
    seen = {_hash(nodes, Pk, sigma_bar)}
    total = sum(n["dl"] for n in nodes)
    counter = [0]

    ctx = context if context is not None else {"points": P, "sigma": sig}
    recess_log = []

    def new_id(parent):
        counter[0] += 1
        return f"{parent}.{counter[0]}"

    while True:
        moved = False
        for nd in sorted([n for n in nodes if not n["done"]], key=lambda n: n["id"]):
            if nd["retries"] >= max_retries or len(nd["tidx"]) < MIN_POINTS:
                nd["done"] = True
                continue
            idx = nd["tidx"]
            data = _subset_data(root, idx, sigma_bar, R, L_out)
            dg = diagnose(nd["model"], data)
            only_recess = dg["noise_only"]       # its own points are noise; a recess needs only context data
            if only_recess and not recess:
                nd["done"] = True
                continue
            props = []
            need_of = {}                         # rule 3 on the recoded data, per action (section 18.3)
            if not only_recess and (nd["lineage"], "child") not in tabu and nd["depth"] < max_depth and dg["protrusion"] is not None \
                    and len(idx) - len(dg["protrusion"]) >= MIN_POINTS:
                c = idx[dg["protrusion"]]
                rest = np.setdiff1d(idx, c)
                cm, cdl = _fit_best(Pk[c], Nk[c], Sk[c], Gk[c], _subset_data(root, c, sigma_bar, R, L_out),
                                    sigma_fit, ev_score)
                if cm is not None:
                    props.append(("child", cdl + score(nd["model"], rest) + JOIN_BITS + assign_bits([len(c), len(rest)]),
                                  [(nd["model"], rest, False), (cm, c, True)]))
                    need_of["child"] = need_bits(recoded_dl(nd, c))
            if recess and (nd["lineage"], "recess") not in tabu and has_oriented_surface(nd["model"]):
                rp = recess_proposals(nd["model"], data["h"], sigma_bar, ctx["points"], ctx["sigma"], evidence)
                base = nd["model"].base if isinstance(nd["model"], Difference) else nd["model"]
                cuts = list(nd["model"].cutters) if isinstance(nd["model"], Difference) else []
                cur, cur_dl, kept = nd["model"], nd["dl"], []
                for r in rp:
                    best = None
                    for ct in r["cutters"]:                          # outline tolerance chosen by MDL
                        tm = Difference(base, cuts + [ct])
                        d_ = score(tm, idx)
                        if best is None or d_ < best[1]:
                            best = (tm, d_, ct)
                    trial_m, dl, ct = best
                    if cur_dl - dl >= GAIN_BITS:                     # each cutter must save >= 30 bits
                        cuts.append(ct)
                        cur, cur_dl = trial_m, dl
                        r = dict(r, cutter=ct)
                        kept.append(dict(r, saved_bits=float(nd["dl"] - dl)))
                    else:
                        recess_log.append({"node": nd["id"], "kind": r["kind"], "area": r["area"], "kept": False,
                                           "dl_change": float(dl - cur_dl)})
                if kept:
                    props.append(("recess", cur_dl, [(cur, idx, False)]))
                    band = idx[cutter_band([r["cutter"] for r in kept], Pk[idx], Sk[idx])]
                    need_of["recess"] = need_bits(recoded_dl(nd, band))
                    for r in kept:
                        recess_log.append({"node": nd["id"], "kind": r["kind"], "area": r["area"],
                                           "depth": r["depth"], "kept": True, "n_samples": r["n_samples"]})
            if not only_recess and (nd["lineage"], "split") not in tabu and nd["depth"] < max_depth:
                lab = _two_means(Pk[idx])
                if lab is not None and lab.sum() >= MIN_POINTS and (~lab).sum() >= MIN_POINTS:
                    halves = []
                    for part_idx in (idx[~lab], idx[lab]):
                        m, dl = _fit_best(Pk[part_idx], Nk[part_idx], Sk[part_idx], Gk[part_idx],
                                          _subset_data(root, part_idx, sigma_bar, R, L_out), sigma_fit,
                                          ev_score)
                        halves.append((m, part_idx, dl))
                    if all(h[0] is not None for h in halves):
                        props.append(("split", halves[0][2] + halves[1][2] + JOIN_BITS
                                      + assign_bits([len(halves[0][1]), len(halves[1][1])]),
                                      [(halves[0][0], halves[0][1], True), (halves[1][0], halves[1][1], True)]))
            if not only_recess and (nd["lineage"], "family") not in tabu:
                fm, fdl = _fit_best(Pk[idx], Nk[idx], Sk[idx], Gk[idx], data, sigma_fit, ev_score)
                if fm is not None:
                    props.append(("family", fdl, [(fm, idx, False)]))
            if not only_recess and (nd["lineage"], "mesh") not in tabu:
                proxy = Mesh.proxy(data["points"], sigma_bar, data["h"])
                if proxy.V > 0:
                    props.append(("mesh", mdl.score(proxy, data, ev_score)["total"], [(proxy, idx, False)]))
            need_node = need_bits(nd["dl"])
            ok = [p for p in props if nd["dl"] - p[1] >= need_of.get(p[0], need_node)]
            for p_ in props:
                if p_[0] == "recess":
                    rec = {"node": nd["id"], "saved_bits": float(nd["dl"] - p_[1]),
                           "need_bits": float(need_of["recess"]), "need_node_bits": float(need_node)}
                    recess_log.append(rec if p_ in ok else dict(rec, refused="rule 3 (relative gain)"))
            if not ok:
                nd["done"] = True
                continue
            lo = min(p[1] for p in ok)
            act, new_dl, outs = min([p for p in ok if p[1] <= lo + mdl.TIE_BITS], key=lambda p: ORDER.index(p[0]))
            trial = [n for n in nodes if n is not nd]
            made = []
            for m, tidx, child in outs:
                if child:
                    nid = new_id(nd["id"])
                    made.append({"id": nid, "model": m, "tidx": tidx, "dl": score(m, tidx), "depth": nd["depth"] + 1,
                                 "retries": 0, "lineage": nid, "actions": [], "done": False})
                else:
                    made.append(dict(nd, model=m, tidx=tidx, dl=score(m, tidx), retries=nd["retries"] + 1,
                                     actions=nd["actions"] + [act], done=False))
            trial += made
            new_total = sum(n["dl"] for n in trial) + JOIN_BITS * (len(joins) + (len(made) - 1)) \
                + assign_bits([len(n["tidx"]) for n in trial])
            hs = _hash(trial, Pk, sigma_bar)
            tabu.add((nd["lineage"], act))
            if new_total >= total or hs in seen:                 # rules 4 and 6
                nd["done"] = hs in seen
                continue
            seen.add(hs)
            ids = [m["id"] for m in made]
            if act == "split":
                joins.append((ids[0], ids[1]))
            elif act == "child":
                joins.append((ids[0], ids[1]))
            log.append({"node": nd["id"], "action": act, "dl_before": nd["dl"], "dl_after": new_dl,
                        "total_before": total, "total_after": new_total})
            nodes, total, moved = trial, new_total, True
            break
        if not moved:
            break
    out_nodes = [{"id": n["id"], "model": n["model"], "index": keep[n["tidx"]], "dl": n["dl"], "depth": n["depth"],
                  "retries": n["retries"], "lineage": n["lineage"], "actions": n["actions"]}
                 for n in sorted(nodes, key=lambda n: n["id"])]
    return {"nodes": out_nodes, "joins": joins, "log": log, "total": total, "hashes": len(seen),
            "recess": recess_log}
