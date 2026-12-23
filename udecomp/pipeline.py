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
card.make_card + card.validate_card.

Evidence (section 17.3). Synthetic evidence (views.observe_model) is reduced to the free-space test, as before.
Evidence from photographs (render.observe_images, source "images") runs a second pass: the pass-1 card is
rendered in every view, the observed contour and edge samples are attributed to parts (occlusion included), and
every part is re-selected and repaired with its own silhouette, free-space and crease terms. The repair tree may
cut recesses (models.Difference): the card then holds the base part, one extrusion part per cutter and a subtract
join each. With photographs, missing volumes are proposed from the unexplained outlines (volumes.propose) and
added only if MDL and the free-space check accept them. numpy + scipy only.
"""

import numpy as np

from . import card as CD
from . import coplanar, fit, group, kinematic, mdl, noise, repair as RP, segment as SG, views as VW
from .models import Difference, has_oriented_surface, signed_distance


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
    return mdl.free_space_only(evidence)


def is_image_evidence(evidence):
    return bool(evidence) and all(e.get("source") == "images" for e in evidence)


MDL_VIEWS, MDL_SEP_DEG = 24, 15.0      # section 6 subsample V' for the MDL view terms


def mdl_views(evidence, center):
    """Section 6 / 18.3: the MDL view terms use at most 24 views pairwise >= 15 deg apart (views.select_views, in the
    given order). Neighbouring views see the same pixels of the same misfit, so counting all of them as independent
    evidence lets the view terms grow with the number of views (section 18.1 item 8). Returns the subset (the list
    itself when every view is kept)."""
    if not evidence:
        return evidence
    keep = VW.select_views([e["cam"] for e in evidence], np.asarray(center, float), MDL_VIEWS, MDL_SEP_DEG)
    if len(keep) == len(evidence):
        return evidence
    ids = {id(c) for c in keep}
    return [e for e in evidence if id(e["cam"]) in ids]


def _expand(pid, model):
    """A repaired node as card parts: a Difference gives its base and one cutter per subtract join."""
    if isinstance(model, Difference):
        return [(pid, model.base, None)] + [(f"{pid}.c{j}", c, pid) for j, c in enumerate(model.cutters)]
    return [(pid, model, None)]


def _with_cuts(models, data, evidence, P, sig, sb):
    """Section 17.3: sky seen through an opening rejects the uncut part by free space, so the cut variants of the
    geometry-best oriented candidate (scored without views) compete in the same selection."""
    if not evidence:
        return models
    geo = [s for s in mdl.candidate_scores(models, data, None, mesh=False, none=False)
           if s["model"] is not None and has_oriented_surface(s["model"]) and not isinstance(s["model"], Difference)]
    if not geo:
        return models
    m0 = min(geo, key=lambda s: s["total"])["model"]
    extra = []
    for r in RP.recess_proposals(m0, data["h"], sb, P, sig, evidence):
        extra += [Difference(m0, [c]) for c in r["cutters"]]
    return list(models) + extra


def _absorb_recesses(singles, P, sig, prep, ev, sb):
    """Section 17.3: the segmenter cuts a recess's floor and side faces into parts of their own, so the base part
    alone has nothing behind its empty mouth to gain from. A part that lies (by majority of its points) inside a
    proposed cutter is merged into the base when the cut base codes the union in fewer bits than the separate parts
    and their joins, by the same relative-gain stop as repair. The repair tree then cuts the recess itself."""
    log = []
    k = 0
    while k < len(singles):
        s = singles[k]
        k += 1
        if s.get("locked") or not has_oriented_surface(s["model"]):
            continue
        ev_s = mdl.free_space_only(s.get("ev", ev))
        data = prep(s["points"])
        props = []
        if isinstance(s["model"], Difference):                 # cut in pass 2: its sides may be parts of their own
            props += [{"kind": "cut", "cutters": [s["model"]], "region": c} for c in s["model"].cutters]
        props += [dict(r, region=r["cutters"][0])
                  for r in RP.recess_proposals(s["model"], data["h"], sb, P, sig, s.get("ev", ev))]
        for r in props:
            ct = r["region"]
            cand = []
            for t in singles:
                if t is s or t.get("locked"):
                    continue
                X, st = t["points"]["points"], t["points"]["sigma"]
                if 2 * int((signed_distance(ct, X) <= 3 * st).sum()) >= len(X):
                    cand.append(t)
            if not cand:
                continue
            grp = [s] + cand
            U = {q: np.concatenate([g["points"][q] for g in grp]) for q in ("points", "normals", "sigma", "sigma_n",
                                                                               "index")}
            dU = prep(U)
            trials = r["cutters"] if r["kind"] == "cut" else [Difference(s["model"], [c]) for c in r["cutters"]]
            new = min(mdl.score(m, dU, ev_s)["total"] for m in trials)
            old = sum(mdl.score(g["model"], prep(g["points"]), mdl.free_space_only(g.get("ev", ev)))["total"]
                      for g in grp) + RP.JOIN_BITS * len(cand) + RP.assign_bits([len(g["points"]["points"])
                                                                                  for g in grp])
            # rule 3 on the recoded data (section 18.3): the absorbed parts and the base's points in the cutter's
            # band; the base's other points keep their code
            Xb, sb_b = s["points"]["points"], s["points"]["sigma"]
            out_b = ~RP.cutter_band([ct], Xb, sb_b)
            kept_dl = 0.0
            if out_b.sum() >= 3:
                kept_dl = mdl.score(s["model"], prep({"points": Xb[out_b], "sigma": sb_b[out_b]}), None)["total"]
            need = RP.need_bits(old - kept_dl)
            ok = old - new >= need
            log.append({"part": s["part"], "kind": r["kind"], "absorbed": [g["part"] for g in cand], "kept": ok,
                        "saved_bits": float(old - new), "need_bits": float(need)})
            if not ok:
                continue
            s["points"] = U
            s["score"] = mdl.score(s["model"], dU, s.get("ev", ev))
            ids = {id(g) for g in cand}
            singles[:] = [g for g in singles if id(g) not in ids]
            k = singles.index(s) + 1
            break
    return log


def run(cloud, lines=None, chroma=None, evidence=None, do_repair=True, do_lock=True, do_recess=True,
        do_volumes=True):
    P = np.asarray(cloud["points"], float)
    n = len(P)
    sig = np.broadcast_to(np.asarray(cloud["sigma"], float), (n,)).astype(float)
    sgn = np.broadcast_to(np.asarray(cloud["sigma_n"], float), (n,)).astype(float)
    cl = {"points": P, "normals": np.asarray(cloud["normals"], float), "sigma": sig, "sigma_n": sgn}
    tau = kinematic.TAU_FACTOR * float(np.median(sgn))
    seg = SG.segment(P, cl["normals"], sig, sgn, lines=lines, chroma=chroma)
    parts, labels = group.assemble(cl, seg, tau)
    sb, R, L_out = _scene_units(P[labels >= 0] if (labels >= 0).sum() >= SG.MIN_POINTS else P, sig)
    evidence_all = evidence
    evidence = mdl_views(evidence, VW.scene_sphere(P)[0]) if evidence else evidence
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
        models_i = _part_models(p, sb_fit, tau)
        if ev and do_recess and do_repair:
            models_i = _with_cuts(models_i, data, ev, P, sig, sb)
        best = _select(models_i, data, ev)
        if best is None or best["model"] is None:
            continue                                            # "none" wins: noise, not a part
        singles.append({"part": i, "points": p, "model": best["model"], "score": best, "sb_fit": sb_fit,
                        "models": models_i})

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
            keep.update(points=U, model=merged, score=s, part=keep["part"], models=[merged])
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

    # pass 2 (photographs): attribute the observed evidence to the pass-1 parts and re-select with it
    images = is_image_evidence(evidence)
    h_scene = noise.thinning_spacing(sb)
    views_info = None
    if images and singles:
        from . import render as RD
        cams = [e["cam"] for e in evidence]
        scene_models = [s["model"] for s in singles] + [a["array"] for a in arrays]
        scene = RD.render_scene(scene_models, cams, sb)
        per, unexpl = RD.attribute(evidence, scene, h_scene, n_parts=len(scene_models))
        for k, s in enumerate(singles):
            s["ev"] = per[k]
            data = prep(s["points"])
            if s.get("locked"):
                s["score"] = mdl.score(s["model"], data, per[k])
                continue
            pool = list(s["models"]) + ([s["model"]] if all(m is not s["model"] for m in s["models"]) else [])
            if do_recess and do_repair:
                pool = _with_cuts(pool, data, per[k], P, sig, sb)
            best = _select(pool, data, per[k])
            if best is not None and best["model"] is not None:
                s["model"], s["score"] = best["model"], best
        views_info = {"n_views": len(evidence_all), "mdl_views": len(evidence),
                      "unexplained_contour": int(sum(len(u["bnd_pix"][0]) for u in unexpl)),
                      "unexplained_edges": int(sum(len(u["edge_sparse"]) for u in unexpl)),
                      "with_sky": int(sum(bool(e.get("sky")) for e in evidence))}

    ctx = {"points": P, "sigma": sig}
    out_parts, joins, recess_log = [], [], []
    if do_repair and do_recess:
        recess_log += _absorb_recesses(singles, P, sig, prep, ev, sb)
    cutter_of = {}

    def emit(pid, model, score, index, kind, locked, rep_info):
        for qid, m, parent in _expand(pid, model):
            if parent is None:
                out_parts.append({"id": qid, "model": m, "score": score, "index": index, "kind": kind,
                                  "locked": locked, "repair": rep_info})
            else:
                cutter_of[qid] = parent
                out_parts.append({"id": qid, "model": m, "score": None, "index": np.zeros(0, int), "kind": "cutter",
                                  "locked": None, "repair": {"depth": 0, "retries": 0, "actions": []}})
                joins.append(CD.make_join(parent, qid, sb, op="subtract", locked=False))

    for s in singles:
        pid = f"p{len(out_parts)}"
        ev_s = s.get("ev", ev)
        tree = None
        if do_repair:
            tree = RP.repair(s["model"], s["points"], sb, R, L_out, sigma_fit=s["sb_fit"], evidence=ev_s,
                             context=ctx, recess=do_recess)
            recess_log += [dict(r, part=pid) for r in tree.get("recess", [])]
        if tree is None or len(tree["log"]) == 0:
            emit(pid, s["model"], s["score"], s["points"]["index"], parts[s["part"]]["kind"], s.get("locked"),
                 {"depth": 0, "retries": 0, "actions": []})
            continue
        ids = {}
        for nd in tree["nodes"]:
            sub = {k: s["points"][k][nd["index"]] for k in ("points", "sigma")}
            ids[nd["id"]] = f"{pid}.{nd['id']}" if len(tree["nodes"]) > 1 else pid
            emit(ids[nd["id"]], nd["model"],
                 mdl.score(nd["model"], mdl.prepare(sub["points"], sub["sigma"], sigma_bar=sb, R=R, L_out=L_out), ev_s),
                 s["points"]["index"][nd["index"]], parts[s["part"]]["kind"], s.get("locked"),
                 {"depth": nd["depth"], "retries": nd["retries"], "actions": nd["actions"]})
        joins += [CD.make_join(ids[a], ids[b], sb) for a, b in tree["joins"]]

    for k, a in enumerate(arrays):
        idx = np.concatenate([parts[i]["index"] for i in a["members"]])
        pts = {"points": P[idx], "sigma": sig[idx]}
        out_parts.append({"id": f"a{k}", "model": a["array"],
                          "score": mdl.score(a["array"], mdl.prepare(pts["points"], pts["sigma"], sigma_bar=sb, R=R,
                                                                       L_out=L_out), ev),
                          "index": idx, "kind": "array", "locked": None,
                          "repair": {"depth": 0, "retries": 0, "actions": []}})

    volumes = None
    if images and do_volumes:
        from . import volumes as VL
        volumes = VL.propose([p["model"] for p in out_parts if p["kind"] != "cutter"], evidence_all, P, sig, sb, R,
                             L_out, h_scene)
        for k, v in enumerate(volumes["accepted"]):
            out_parts.append({"id": f"v{k}", "model": v["model"], "score": v["score"], "index": np.zeros(0, int),
                              "kind": "volume", "locked": None, "views": v["views"],
                              "repair": {"depth": 0, "retries": 0, "actions": ["volume from views"]}})

    entries = [(p["id"], p["model"], p["score"]) for p in out_parts]
    solid = [e for e in entries if e[0] not in cutter_of]
    inferred = CD.infer_joins([e[0] for e in solid], [e[1] for e in solid], sb)
    have = {(j["a"], j["b"]) for j in joins} | {(j["b"], j["a"]) for j in joins}
    joins += [j for j in inferred if (j["a"], j["b"]) not in have]
    order = []
    for pid in CD.build_order([e[0] for e in solid], [e[1] for e in solid]):
        order.append(pid)
        order += [c for c, b in cutter_of.items() if b == pid]
    crd = CD.make_card(entries, sb, joins=joins, order=order)
    for e, p in zip(crd["parts"], out_parts):
        e["repair_tree"] = CD.jsonable(p["repair"])
        if p["locked"]:
            e["locked_to"] = CD.jsonable(p["locked"])
        if p["kind"] == "cutter":
            e["role"] = "cutter"
            e["cutter_of"] = cutter_of[p["id"]]
            e["evidence"] = ["recess"]
        if p["kind"] == "volume":
            e["evidence"] = ["views"]
            e["n_views"] = int(p["views"])
    errs = CD.validate_card(crd)
    return {"card": crd, "errors": errs, "parts": out_parts, "arrays": arrays, "segment": seg, "labels": labels,
            "sigma_bar": sb, "R": R, "L_out": L_out, "recess": recess_log, "views": views_info, "volumes": volumes}
