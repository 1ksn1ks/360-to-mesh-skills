"""The pure-Python udecomp core end to end (research note section 15.3, "Pipeline").

    out = run(cloud, lines=None, chroma=None, evidence=None)
    out["card"]        # validated card.json dict (card.dumps(out["card"]) for the file)
    out["parts"]       # [{id, model, score, index, kind, locked, repair}]
    out["arrays"]      # group.find_arrays entries (members are indices into the assembled parts)

cloud: {points, normals, sigma, sigma_n} as the noise model writes it; no part labels are read.
Steps: segment -> assemble (patches to parts) -> arrays among the parts (family-free descriptors) -> per-part
candidates and MDL (fitted at the part's own noise, priced in the scene's sigma_bar, R and L_out; planar parts
also try a codirectional extrusion and an N-gon revolve from their own facet patches) -> coaxial parts merged
when one revolve over their union codes them in fewer bits -> parent lock from each array -> repair tree ->
card.make_card + card.validate_card. With multi-view evidence only the per-part free-space reject applies:
per-part silhouette and crease terms need per-part attribution of the images (the real renderer, Spec 014).
numpy + scipy only.
"""

import numpy as np

from . import card as CD
from . import coplanar, fit, group, kinematic, mdl, repair as RP, segment as SG


def _scene_units(P, sigma):
    sb = float(np.median(sigma))
    ext = np.maximum(np.ptp(P, axis=0), 2 * sb)
    return sb, float(np.linalg.norm(ext)), float(np.sum(np.log2(ext / sb)))


def _part_models(part, sb_fit, tau):
    cand = fit.candidates(part["points"], part["normals"], part["sigma"], part["sigma_n"], sb_fit)
    models = list(cand["models"])
    planar = [p for p in part.get("patches", []) if p.get("planar")]
    if len(planar) >= 3:
        for fn in (lambda: group.codirectional_extrusion(planar, sb_fit, tau),
                   lambda: group.ngon_from_facets(planar, sb_fit)):
            try:
                r = fn()
            except (np.linalg.LinAlgError, ValueError, IndexError, FloatingPointError):
                r = None
            if r is not None and r.get("model") is not None:
                models.append(r["model"])
    return models


def _select(models, data, evidence):
    scores = [s for s in mdl.candidate_scores(models, data, evidence) if s["family"] != "array"]
    return mdl.select(scores)["best"]


def _free_space_only(evidence):
    """Evidence reduced to the free-space test: no silhouette or edge samples to attribute."""
    if not evidence:
        return None
    out = []
    for e in evidence:
        f = dict(e)
        f["bnd_pix"] = (np.zeros(0, int), np.zeros(0, int))
        f["edge_sparse"] = np.zeros((0, 2))
        out.append(f)
    return out


def run(cloud, lines=None, chroma=None, evidence=None, do_repair=True, do_lock=True):
    P = np.asarray(cloud["points"], float)
    n = len(P)
    sig = np.broadcast_to(np.asarray(cloud["sigma"], float), (n,)).astype(float)
    sgn = np.broadcast_to(np.asarray(cloud["sigma_n"], float), (n,)).astype(float)
    cl = {"points": P, "normals": np.asarray(cloud["normals"], float), "sigma": sig, "sigma_n": sgn}
    tau = kinematic.TAU_FACTOR * float(np.median(sgn))
    seg = SG.segment(P, cl["normals"], sig, sgn, lines=lines, chroma=chroma)
    parts, labels = group.assemble(cl, seg, tau)
    sb, R, L_out = _scene_units(P[labels >= 0] if (labels >= 0).sum() >= SG.MIN_POINTS else P, sig)
    ev = _free_space_only(evidence)

    arrays = group.find_arrays(parts, sb, tau, R=R, L_out=L_out)
    in_array = {i for a in arrays for i in a["members"]}

    def prep(p):
        return mdl.prepare(p["points"], p["sigma"], sigma_bar=sb, R=R, L_out=L_out)

    singles = []
    for i, p in enumerate(parts):
        if i in in_array:
            continue
        sb_fit = max(sb, float(np.median(p["sigma"])))
        data = prep(p)
        best = _select(_part_models(p, sb_fit, tau), data, ev)
        if best is None or best["model"] is None:
            continue                                            # "none" wins: noise, not a part
        singles.append({"part": i, "points": p, "model": best["model"], "score": best, "sb_fit": sb_fit})

    # coaxial merge (a bulb on its neck, helix pieces): one refit over the union, kept if it codes in fewer bits
    models = [s["model"] for s in singles]
    for g in group.coaxial_groups(models, sb, tau):
        if len(g) < 2:
            continue
        pts = [singles[i]["points"] for i in g]
        try:
            merged = group.merge_coaxial(pts, models, g, max(singles[i]["sb_fit"] for i in g))
        except (np.linalg.LinAlgError, ValueError, IndexError):
            continue
        U = {k: np.concatenate([p[k] for p in pts]) for k in ("points", "normals", "sigma", "sigma_n")}
        U["index"] = np.concatenate([p["index"] for p in pts])
        s = mdl.score(merged, prep(U), ev)
        if not s["reject"] and s["total"] < sum(singles[i]["score"]["total"] for i in g):
            keep = singles[g[0]]
            keep.update(points=U, model=merged, score=s, part=keep["part"])
            for i in sorted(g[1:], reverse=True):
                singles[i] = None
    singles = [s for s in singles if s is not None]

    # parent lock: each array may lock the plane (or axis) of the one parent it saves the most bits on
    for a in arrays if do_lock else []:
        best = None
        for s in singles:
            r = coplanar.lock_parent(s["model"], s["points"], prep(s["points"]), a, tau, ev)
            if r["locked"] and (best is None or r["dl_free"] - r["dl_locked"] > best[1]["dl_free"] - best[1]["dl_locked"]):
                best = (s, r)
        if best is not None:
            s, r = best
            s["model"] = r["model"]
            s["score"] = mdl.score(r["model"], prep(s["points"]), ev)
            s["locked"] = {"array": arrays.index(a), "saved_bits": r["saved_bits"], "why": r["why"]}

    out_parts, joins = [], []
    for s in singles:
        pid = f"p{len(out_parts)}"
        tree = None
        if do_repair:
            tree = RP.repair(s["model"], s["points"], sb, R, L_out, sigma_fit=s["sb_fit"], evidence=ev)
        if tree is None or len(tree["log"]) == 0:
            out_parts.append({"id": pid, "model": s["model"], "score": s["score"], "index": s["points"]["index"],
                              "kind": parts[s["part"]]["kind"], "locked": s.get("locked"),
                              "repair": {"depth": 0, "retries": 0, "actions": []}})
            continue
        ids = {}
        for nd in tree["nodes"]:
            sub = {k: s["points"][k][nd["index"]] for k in ("points", "sigma")}
            ids[nd["id"]] = f"{pid}.{nd['id']}" if len(tree["nodes"]) > 1 else pid
            out_parts.append({"id": ids[nd["id"]], "model": nd["model"],
                              "score": mdl.score(nd["model"], mdl.prepare(sub["points"], sub["sigma"], sigma_bar=sb,
                                                                          R=R, L_out=L_out), ev),
                              "index": s["points"]["index"][nd["index"]], "kind": parts[s["part"]]["kind"],
                              "locked": s.get("locked"),
                              "repair": {"depth": nd["depth"], "retries": nd["retries"], "actions": nd["actions"]}})
        joins += [CD.make_join(ids[a], ids[b], sb) for a, b in tree["joins"]]

    for k, a in enumerate(arrays):
        idx = np.concatenate([parts[i]["index"] for i in a["members"]])
        pts = {"points": P[idx], "sigma": sig[idx]}
        out_parts.append({"id": f"a{k}", "model": a["array"],
                          "score": mdl.score(a["array"], mdl.prepare(pts["points"], pts["sigma"], sigma_bar=sb, R=R,
                                                                       L_out=L_out), ev),
                          "index": idx, "kind": "array", "locked": None,
                          "repair": {"depth": 0, "retries": 0, "actions": []}})

    entries = [(p["id"], p["model"], p["score"]) for p in out_parts]
    inferred = CD.infer_joins([e[0] for e in entries], [e[1] for e in entries], sb)
    have = {(j["a"], j["b"]) for j in joins} | {(j["b"], j["a"]) for j in joins}
    joins += [j for j in inferred if (j["a"], j["b"]) not in have]
    crd = CD.make_card(entries, sb, joins=joins)
    for e, p in zip(crd["parts"], out_parts):
        e["repair_tree"] = CD.jsonable(p["repair"])
        if p["locked"]:
            e["locked_to"] = CD.jsonable(p["locked"])
    errs = CD.validate_card(crd)
    return {"card": crd, "errors": errs, "parts": out_parts, "arrays": arrays, "segment": seg, "labels": labels,
            "sigma_bar": sb, "R": R, "L_out": L_out}
