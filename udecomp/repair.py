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
- mesh: the octree proxy.
Stop rules (section 8): accept only if -dDL >= max(30 bits, 0.02 DL_node); total DL strictly decreasing; depth
<= 3; <= 3 accepted actions per leaf; tabu on (lineage, action); a repeated cycle hash (every node's residual
on the root points quantised to sigma_bar) stops the loop. Ties within 30 bits break child, split, family, mesh.
Every list is sorted, so the tree is deterministic. DL is bounded below and strictly decreasing over a finite
move set, so the loop ends.
numpy + scipy only.
"""
import hashlib
import math

import numpy as np
from scipy.spatial import cKDTree

from . import fit, mdl
from .models import Mesh
from .segment import _components

GAIN_BITS = 30.0           # section 8 rule 3: -dDL >= max(30 bits, 0.02 DL_node)
GAIN_REL = 0.02
MAX_DEPTH = 3              # section 8 rule 1
MAX_RETRIES = 3            # section 8 rule 2
MIN_POINTS = 30            # thin evidence
NOISE_RMS = 1.5            # section 8: noise only when RMS <= 1.5 sigma
JOIN_BITS = 2.0            # a join: op (union / subtract) and seam (weld / none), one bit each
ORDER = ("child", "split", "family", "mesh")


def _subset_data(data, idx, sigma_bar, R, L_out):
    """Scoring data for a subset of already thinned points (thinning again at the same h keeps them all)."""
    return mdl.prepare(data["points"][idx], data["sigma"][idx], h=data["h"], sigma_bar=sigma_bar, R=R,
                       L_out=L_out)


def _best(models, data):
    """Lowest-DL fitted model by the section 6 selection rule (no 'none', no mesh: those are separate)."""
    scores = [s for s in mdl.candidate_scores(models, data, mesh=False, none=False) if s["model"] is not None]
    sel = mdl.select(scores)["best"] if scores else None
    return (sel["model"], sel["total"]) if sel else (None, math.inf)


def _fit_best(P, N, sig, sgn, data, sigma_fit):
    if len(P) < MIN_POINTS:
        return None, math.inf
    cand = fit.candidates(P, N, sig, sgn, sigma_fit)
    return _best(cand["models"], data)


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


def _hash(nodes, probe, sigma_bar):
    """Canonical state: every node's residual on the root's points, quantised to sigma_bar, in id order."""
    h = hashlib.sha1()
    for nd in sorted(nodes, key=lambda n: n["id"]):
        r = nd["model"].residual(probe)
        h.update(np.round(np.minimum(r, 1e3) / sigma_bar).astype(np.int64).tobytes())
    return h.hexdigest()


def repair(model, part, sigma_bar, R, L_out, sigma_fit=None, evidence=None, max_depth=MAX_DEPTH,
           max_retries=MAX_RETRIES):
    """Repair one part's model. sigma_fit: fitting tolerance (the part's own noise); sigma_bar, R, L_out: the
    scene's pricing units."""
    P = np.asarray(part["points"], float)
    Nn = np.asarray(part["normals"], float)
    sig = np.broadcast_to(np.asarray(part["sigma"], float), (len(P),)).astype(float)
    sgn = np.broadcast_to(np.asarray(part["sigma_n"], float), (len(P),)).astype(float)
    sigma_fit = float(np.median(sig)) if sigma_fit is None else float(sigma_fit)
    root = mdl.prepare(P, sig, sigma_bar=sigma_bar, R=R, L_out=L_out)
    keep = root["index"]                                   # thinned point -> part point
    Pk, Nk, Sk, Gk = P[keep], Nn[keep], sig[keep], sgn[keep]
    allk = np.arange(len(keep))

    def score(m, idx):
        return mdl.score(m, _subset_data(root, idx, sigma_bar, R, L_out), evidence)["total"]

    nodes = [{"id": "0", "model": model, "tidx": allk, "dl": score(model, allk), "depth": 0, "retries": 0,
              "lineage": "0", "actions": [], "done": False}]
    joins, log, tabu = [], [], set()
    seen = {_hash(nodes, Pk, sigma_bar)}
    total = sum(n["dl"] for n in nodes)
    counter = [0]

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
            if dg["noise_only"]:
                nd["done"] = True
                continue
            props = []
            if (nd["lineage"], "child") not in tabu and nd["depth"] < max_depth and dg["protrusion"] is not None \
                    and len(idx) - len(dg["protrusion"]) >= MIN_POINTS:
                c = idx[dg["protrusion"]]
                rest = np.setdiff1d(idx, c)
                cm, cdl = _fit_best(Pk[c], Nk[c], Sk[c], Gk[c], _subset_data(root, c, sigma_bar, R, L_out),
                                    sigma_fit)
                if cm is not None:
                    props.append(("child", cdl + score(nd["model"], rest) + JOIN_BITS,
                                  [(nd["model"], rest, False), (cm, c, True)]))
            if (nd["lineage"], "split") not in tabu and nd["depth"] < max_depth:
                lab = _two_means(Pk[idx])
                if lab is not None and lab.sum() >= MIN_POINTS and (~lab).sum() >= MIN_POINTS:
                    halves = []
                    for part_idx in (idx[~lab], idx[lab]):
                        m, dl = _fit_best(Pk[part_idx], Nk[part_idx], Sk[part_idx], Gk[part_idx],
                                          _subset_data(root, part_idx, sigma_bar, R, L_out), sigma_fit)
                        halves.append((m, part_idx, dl))
                    if all(h[0] is not None for h in halves):
                        props.append(("split", halves[0][2] + halves[1][2] + JOIN_BITS,
                                      [(halves[0][0], halves[0][1], True), (halves[1][0], halves[1][1], True)]))
            if (nd["lineage"], "family") not in tabu:
                fm, fdl = _fit_best(Pk[idx], Nk[idx], Sk[idx], Gk[idx], data, sigma_fit)
                if fm is not None:
                    props.append(("family", fdl, [(fm, idx, False)]))
            if (nd["lineage"], "mesh") not in tabu:
                proxy = Mesh.proxy(data["points"], sigma_bar, data["h"])
                if proxy.V > 0:
                    props.append(("mesh", mdl.score(proxy, data, evidence)["total"], [(proxy, idx, False)]))
            need = max(GAIN_BITS, GAIN_REL * nd["dl"])
            ok = [p for p in props if nd["dl"] - p[1] >= need]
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
            new_total = sum(n["dl"] for n in trial) + JOIN_BITS * (len(joins) + (len(made) - 1))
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
    return {"nodes": out_nodes, "joins": joins, "log": log, "total": total, "hashes": len(seen)}
