#!/usr/bin/env python3
"""Spec 013 step 3: residual-driven repair tree (B6, B7) and the pure-Python pipeline end to end (section 15).

    python tests/test_repair_e2e.py

B7: a cone whose fit starts as a prism reaches a smooth ngon_revolve in <= 2 accepted actions. B6: two coplanar
slabs 1.5 sigma apart give the same parts for every seed, the tree terminates within its limits and never
repeats a state. Pure noise on a fitted plane gets no action. End to end from the raw cloud, without labels: a
box (G1); a box tower, an N = 8 helm and the dormers with locked welds (G8); posts, rail and one array of 14 with
mask [5, 6, 7] (B8); a wall locked to its frame row (W1). Every card validates and round-trips as JSON.
Labels are read only to score. numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import numpy as np

from udecomp_testlib import check, run
from udecomp import card, cases, fit, pipeline, repair

B6_SEEDS = (206, 1206, 2206)


def scene_units(c):
    sb = float(np.median(c["sigma"]))
    ext = np.maximum(np.ptp(c["points"], 0), 2 * sb)
    return sb, float(np.linalg.norm(ext)), float(np.sum(np.log2(ext / sb)))


def part_of(c):
    return {k: c[k] for k in ("points", "normals", "sigma", "sigma_n")}


def check_tree(out, tag):
    tot = [l["total_before"] for l in out["log"]] + [out["total"]]
    check(all(b < a for a, b in zip(tot, tot[1:])), f"{tag}: total DL not strictly decreasing {tot}")
    check(out["hashes"] == len(out["log"]) + 1, f"{tag}: a state repeated ({out['hashes']} hashes, "
          f"{len(out['log'])} actions)")
    for nd in out["nodes"]:
        check(nd["depth"] <= repair.MAX_DEPTH and nd["retries"] <= repair.MAX_RETRIES, f"{tag}: limits broken {nd}")
    for l in out["log"]:
        check(l["dl_before"] - l["dl_after"] >= max(repair.GAIN_BITS, repair.GAIN_REL * l["dl_before"]) - 1e-6,
              f"{tag}: accepted a sub-threshold action {l}")


def test_b7_cone_from_prism():
    c = cases.make("B7")
    sb, R, Lo = scene_units(c)
    start = fit.fit_prism(c["points"], c["normals"], sb)
    out = repair.repair(start, part_of(c), sb, R, Lo)
    check_tree(out, "B7")
    check(1 <= len(out["log"]) <= c["gt"]["max_actions"], f"B7: {len(out['log'])} accepted actions")
    check(len(out["nodes"]) == 1, f"B7: cone split into {len(out['nodes'])} nodes")
    m = out["nodes"][0]["model"]
    check(m.family == "ngon_revolve" and m.N == 0, f"B7: ended as {m.family} N {getattr(m, 'N', None)}")


def test_b6_same_for_every_seed():
    sigs = []
    for seed in B6_SEEDS:
        c = cases.make("B6", seed=seed)
        sb, R, Lo = scene_units(c)
        out = repair.repair(fit.fit_prism(c["points"], c["normals"], sb), part_of(c), sb, R, Lo)
        check_tree(out, f"B6 seed {seed}")
        res = pipeline.run(c)
        check(not res["errors"], f"B6 seed {seed}: card errors {res['errors']}")
        sigs.append(sorted(p["model"].family for p in res["parts"]))
    check(all(s == sigs[0] for s in sigs), f"B6: results differ by seed {sigs}")


def test_noise_plane_no_action():
    rng = np.random.default_rng(31)
    n = 9000
    P = np.column_stack([rng.uniform(0, 3, n), rng.uniform(0, 3, n), rng.normal(0, 0.01, n)])
    N = np.tile([0.0, 0.0, 1.0], (n, 1)) + rng.normal(0, 0.05, (n, 3))
    part = {"points": P, "normals": N / np.linalg.norm(N, axis=1, keepdims=True), "sigma": np.full(n, 0.01),
            "sigma_n": np.full(n, 0.05)}
    m = fit.fit_prism(P, part["normals"], 0.01)
    out = repair.repair(m, part, 0.01, 4.3, float(3 * np.log2(300)))
    check(len(out["log"]) == 0, f"noise plane repaired: {[l['action'] for l in out['log']]}")


def box_dims(model):
    """Sorted extents of a model's surface samples along their principal axes."""
    X, _ = model.sample(0.05, np.random.default_rng(0))
    Q = X - X.mean(0)
    V = np.linalg.svd(Q, full_matrices=False)[2]
    return np.sort(np.ptp(Q @ V.T, axis=0))


def boxlike(model):
    """A box in any family MDL may write it in: prism, a 4-sided polygon extrusion or a 4-gon revolve."""
    if model.family == "prism":
        return True
    if model.family == "extrusion" and model.kind == "polygon":
        return len(model.outline) == 4
    return model.family == "ngon_revolve" and model.N == 4


def valid(res, tag):
    check(not res["errors"], f"{tag}: card errors {res['errors']}")
    back = card.loads(card.dumps(res["card"]))
    check(back == card.loads(card.dumps(back)), f"{tag}: card does not round-trip")


def holder(res, labels, want):
    T = labels
    hits = [np.isin(T[p["index"]], want).sum() for p in res["parts"]]
    return res["parts"][int(np.argmax(hits))]


def test_e2e_box():
    c = cases.make("G1")
    res = pipeline.run(c)
    valid(res, "G1")
    check(len(res["parts"]) == 1, f"G1: {len(res['parts'])} parts")
    m = res["parts"][0]["model"]
    check(boxlike(m), f"G1: {m.family}")
    d = box_dims(m)
    check(np.all(np.abs(d - [2.5, 3.0, 4.0]) <= 0.05), f"G1: box {np.round(d, 3)}")


def test_e2e_tower_helm_dormers():
    c = cases.make("G8")
    res = pipeline.run(c)
    valid(res, "G8")
    T = c["labels"]
    tower = holder(res, T, list(range(0, 10)))
    helm = holder(res, T, list(range(10, 30)))
    check(boxlike(tower["model"]), f"G8 tower: {tower['model'].family}")
    check(helm["model"].family == "ngon_revolve" and helm["model"].N == 8,
          f"G8 helm: {helm['model'].family} N {getattr(helm['model'], 'N', None)}")
    dormers = {holder(res, T, list(range(30 + 10 * d, 40 + 10 * d)))["id"] for d in (0, 1, 3)}
    check(len(dormers) == 3 and not dormers & {tower["id"], helm["id"]}, f"G8 dormers: {dormers}")
    joins = {(j["a"], j["b"]): j for j in res["card"]["joins"]} | {(j["b"], j["a"]): j for j in res["card"]["joins"]}
    j = joins.get((tower["id"], helm["id"]))
    check(j is not None and j["op"] == "union" and j["seam"] == "weld" and j["locked"], f"G8 tower-helm join {j}")
    for d in dormers:
        check(any(k[0] == d and v["locked"] for k, v in joins.items()), f"G8 dormer {d} has no locked weld")


def test_e2e_gate_array():
    c = cases.make("B8")
    res = pipeline.run(c)
    valid(res, "B8")
    arrs = [p for p in res["parts"] if p["model"].family == "array"]
    check(len(arrs) == 1, f"B8: {len(arrs)} arrays")
    a = arrs[0]["model"]
    check(a.count == 14 and a.missing == [5, 6, 7], f"B8: array of {a.count}, missing {a.missing}")
    T = c["labels"]
    ids = [holder(res, T, list(r))["id"] for r in (range(0, 6), range(6, 12), range(12, 18))]
    check(len(set(ids)) == 3 and arrs[0]["id"] not in ids, f"B8: posts and rail parts {ids}")


def test_e2e_wall_locked():
    c = cases.make("W1")
    res = pipeline.run(c)
    valid(res, "W1")
    wall = holder(res, c["labels"], [0])
    check(wall["locked"] is not None, "W1: wall not locked")
    e = [p for p in res["card"]["parts"] if p["id"] == wall["id"]][0]
    check("locked_to" in e, "W1: lock missing from the card")
    arrs = [p for p in res["parts"] if p["model"].family == "array"]
    check(len(arrs) == 1 and arrs[0]["model"].count == 8, "W1: frame row not one array of 8")


if __name__ == "__main__":
    run(dict(globals()), "test_repair_e2e")
