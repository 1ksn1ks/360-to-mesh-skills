#!/usr/bin/env python3
"""Spec 012 step 5: grouping, repeated-part arrays and the card.json emitter (research note sections 1, 5, 14).

    python tests/test_arrays.py

Coaxial revolves merge, codirectional planes merge into one extrusion outline (G2), rigid-transform voting finds
translational (G6) and rotational (ring) arrays with missing-member masks (B8: one array of 14, never 11 bars),
and the G8 composite becomes a card whose joins are union + weld + locked in a ground-up build order, validated
and round-tripped as strict JSON. numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import copy
import math

import numpy as np

from udecomp_testlib import angle_between, check, deg, run
from udecomp import card, cases, fit, group, kinematic, mdl, models as M

SB = 0.01
Z = np.array([0.0, 0.0, 1.0])


def patch(c, labels):
    sel = np.isin(c["labels"], list(labels))
    return {k: c[k][sel] for k in ("points", "normals", "sigma", "sigma_n")}


def tau_of(c):
    return kinematic.TAU_FACTOR * float(np.median(c["sigma_n"]))


def gate_parts(c):
    defs = {"post_l": range(0, 6), "post_r": range(6, 12), "rail": range(12, 18)}
    for j in range(cases.GATE_BARS):
        defs[f"bar{j}"] = [100 + j]
    parts, names = [], []
    for name, labs in defs.items():
        p = patch(c, labs)
        if len(p["points"]) >= 30:
            parts.append(p)
            names.append(name)
    return parts, names


def gate_arrays(cid):
    c = cases.make(cid)
    parts, names = gate_parts(c)
    scene = mdl.prepare(c["points"], c["sigma"])
    arrs = group.find_arrays(parts, SB, tau_of(c), R=scene["R"], L_out=scene["L_out"])
    return c, parts, names, arrs


# ----------------------------------------------------------------------------- arrays

def test_g6_regular_gate_is_one_array():
    c, parts, names, arrs = gate_arrays("G6")
    check(len(arrs) == 1, f"G6: {len(arrs)} arrays")
    a = arrs[0]
    A = a["array"]
    sp = float(np.linalg.norm(A.g))
    print(f"   G6: {A.count} members, spacing {1000 * sp:.2f} mm, base {a['base_family']}, missing {A.missing}, "
          f"DL array {a['dl_array']:.0f} vs separate {a['dl_parts']:.0f} bits")
    check(A.kind == "translate" and A.count == cases.GATE_BARS, f"G6 count {A.count}, want {cases.GATE_BARS}")
    check(abs(sp - cases.GATE_SPACING) <= 0.005, f"G6 spacing {sp:.4f} m")
    check(not A.missing, f"G6 has no missing bars, got {A.missing}")
    check(sorted(names[i] for i in a["members"]) == sorted(f"bar{j}" for j in range(cases.GATE_BARS)),
          "G6 members must be the bars only")
    check(a["base_family"] not in ("mesh", "array"), "array base must be analytic")
    xs = np.array([A.member(j).anchor() @ np.array([1.0, 0, 0]) for j in range(A.count)])
    err = np.abs(xs - np.array(c["gt"]["bar_x"]))
    check(err.max() <= 3 * SB, f"bar positions off by up to {err.max():.4f} m")
    check(a["dl_array"] < a["dl_parts"], "the array must code the bars in fewer bits than separate bars")


def test_b8_missing_bars_give_a_mask_not_eleven_bars():
    c, parts, names, arrs = gate_arrays("B8")
    check(len(arrs) == 1, f"B8: {len(arrs)} arrays")
    A = arrs[0]["array"]
    sp = float(np.linalg.norm(A.g))
    print(f"   B8: {A.count} members, missing {A.missing}, spacing {1000 * sp:.2f} mm, "
          f"{len(arrs[0]['members'])} observed bars in one array")
    check(A.count == cases.GATE_BARS, f"B8 count {A.count}, want 14 (never 11 separate bars)")
    check(A.missing == [5, 6, 7], f"B8 mask {A.missing}, want [5, 6, 7]")
    check(abs(sp - cases.GATE_SPACING) <= 0.005, f"B8 spacing {sp:.4f} m")
    check(len(arrs[0]["members"]) == 11, "all 11 observed bars belong to the array")
    check(A.cost()["bits"] == 1 + A.count, "missing-member mask: one flag bit + one bit per member")


def test_rotational_ring_with_missing_members():
    c = cases.make("G6r")
    parts, slots = [], []
    for j in range(cases.RING_SLOTS):
        p = patch(c, range(10 * j, 10 * j + 6))
        if len(p["points"]) >= 200:
            parts.append(p)
            slots.append(j)
    scene = mdl.prepare(c["points"], c["sigma"])
    arrs = group.find_arrays(parts, SB, tau_of(c), R=scene["R"], L_out=scene["L_out"])
    check(len(arrs) == 1, f"ring: {len(arrs)} arrays")
    a = arrs[0]
    A = a["array"]
    n = cases.RING_SLOTS
    want_missing = sorted(set(range(n)) - set(slots))
    s0, k0 = slots[a["members"][0]], a["k"][0]
    fwd = sorted((m + s0 - k0) % n for m in A.missing)          # the ring may run either way round
    rev = sorted((s0 + k0 - m) % n for m in A.missing)
    got_missing = fwd if fwd == want_missing else rev
    print(f"   ring: {A.kind}, count {A.count}, angle {math.degrees(A.angle):.3f} deg, axis tilt "
          f"{deg(angle_between(A.rd, Z)):.3f} deg, missing slots {got_missing} (empty or occluded: {want_missing}), "
          f"base {a['base_family']}, partly observed members {len(a['partial'])}")
    check(A.kind == "rotate" and A.count == cases.RING_SLOTS, f"ring count {A.count}")
    check(abs(A.angle - 2 * math.pi / cases.RING_SLOTS) < 1e-9 and A.full_ring(), "ring must snap to a full ring")
    check(deg(angle_between(A.rd, Z)) <= 0.5, "ring axis must be vertical")
    check(np.linalg.norm(A.ra[:2]) <= 3 * SB, f"ring axis point {np.round(A.ra, 3)}")
    check(got_missing == want_missing, f"ring mask {got_missing}, want {want_missing}")
    check(a["dl_array"] < a["dl_parts"], "the ring array must beat separate pillars")


def test_pairs_and_dissimilar_parts_make_no_array():
    c = cases.make("G6")
    parts, names = gate_parts(c)
    posts = [parts[names.index("post_l")], parts[names.index("post_r")]]
    check(not group.find_arrays(posts, SB, tau_of(c)), "two posts are a repeat, not an array (needs 3)")
    mixed = posts + [parts[names.index("rail")]] + [parts[names.index("bar0")]]
    check(not group.find_arrays(mixed, SB, tau_of(c)), "dissimilar parts must not form an array")
    d = [group.descriptor(p["points"]) for p in parts]
    i0, i1 = names.index("post_l"), names.index("bar3")
    check(not group._similar(d[i0], d[i1], SB, tau_of(c)), "a post and a bar must not pair")


# ----------------------------------------------------------------------------- merges

def test_coaxial_revolves_merge():
    c = cases.make("G4")
    P, N = c["points"], c["normals"]
    surf = c["labels"] == 0
    lo, hi = surf & (P[:, 2] < 3.0), surf & (P[:, 2] >= 3.0)
    patches = [{"points": P[s], "normals": N[s], "sigma_n": c["sigma_n"][s]} for s in (lo, hi)]
    c3 = cases.make("G3")
    s3 = c3["labels"] == 0
    patches.append({"points": c3["points"][s3] + np.array([6.0, 0, 0]), "normals": c3["normals"][s3],
                    "sigma_n": c3["sigma_n"][s3]})
    models = []
    for p in patches:
        cl = kinematic.classify(p["points"], p["normals"], p["sigma_n"])
        rot = cl["rotation"]
        ap = cl["frame"]["s"] * rot["point"] + cl["frame"]["mu"]
        models.append(fit.fit_revolve(p["points"], p["normals"], ap, rot["dir"], SB))
    groups = sorted(group.coaxial_groups(models, SB, tau_of(c)), key=len)
    print(f"   coaxial: groups {groups}; dome halves axis gap "
          f"{1000 * group._line_gap(models[0].a, models[0].d, models[1].a):.1f} mm")
    check(sorted(map(sorted, groups)) == [[0, 1], [2]], f"coaxial groups {groups}, want [[0, 1], [2]]")
    merged = group.merge_coaxial(patches, models, [0, 1], SB)
    check(deg(angle_between(merged.d, Z)) <= 0.5, "merged axis must be vertical")
    zw = merged.z + merged.a @ merged.d
    ok = (zw > 0.2) & (zw < 1.0) | (zw > 2.6) & (zw < 5.8)     # observed heights (bulb underside unseen)
    from udecomp import synth as S
    err = merged.R[ok] - S.onion_profile(zw[ok])
    rms = float(np.sqrt(np.mean(err ** 2)))
    check(rms <= 1.5 * SB, f"merged profile RMS {rms:.4f} m")


def test_codirectional_planes_make_the_g2_outline():
    c = cases.make("G2")
    pats = [patch(c, [k]) for k in range(7)]
    pats = [p for p in pats if len(p["points"]) >= 50]
    r = group.codirectional_extrusion(pats, SB)
    check(r is not None, "G2 sides did not merge")
    m = r["model"]
    check(deg(angle_between(m.t, [1.0, 0, 0])) <= 0.5, "extrusion direction must be X")
    W = m.o + m.outline[:, :1] * m.u + m.outline[:, 1:2] * m.v
    V = W[:, 1:3]                                            # the gable is drawn in (y, z)
    gt = np.array(cases.GABLE)
    err = [float(np.min(np.linalg.norm(gt - v, axis=1))) for v in V]
    s0, s1 = m.extent()
    print(f"   G2: {len(V)} vertices, max error {1000 * max(err):.1f} mm, unobserved edges {m.unobserved_edges}, "
          f"length {m.L:.3f} m from x = {s0:.3f}")
    check(len(V) == 5, f"G2 outline has {len(V)} vertices, want 5")
    check(max(err) <= 2 * SB, f"G2 vertices off by up to {max(err):.4f} m")
    check(len(m.unobserved_edges) == 1, "the unseen floor edge must be flagged")
    side_hi = max(float(np.quantile(pats[i]["points"][:, 0], 0.998)) for i in r["sides"])
    check(abs(s0 + 6.0) <= 2 * SB or abs(s1 - 6.0) <= 2 * SB, f"G2: an observed cap must fix one end ({s0:.3f})")
    check(s1 >= side_hi - 2 * SB and m.L <= 12.0 + 2 * SB, f"G2 extent {s0:.3f} .. {s1:.3f} must cover the sides")
    bad = [patch(c, [k]) for k in (1, 2)] + [{"points": c["points"][c["labels"] == 3] + np.array([30.0, 0, 0]),
                                              "normals": c["normals"][c["labels"] == 3],
                                              "sigma_n": c["sigma_n"][c["labels"] == 3]}]
    rb = group.codirectional_extrusion(bad, SB)
    check(rb is None or len(rb["sides"]) < 3, "a plane 30 m further along the extrusion must not join it")


# ----------------------------------------------------------------------------- card.json

def g8_card():
    c = cases.make("G8")
    tower_p = patch(c, range(0, 4))
    tower = fit.fit_prism(tower_p["points"], tower_p["normals"], SB)
    facets = [patch(c, [k]) for k in range(10, 18)]
    helm = group.ngon_from_facets([f for f in facets if len(f["points"]) >= 100], SB)
    parts = [("tower", tower, None), ("helm", helm["model"], None)]
    for d in range(4):
        ps = [patch(c, [30 + 10 * d + i]) for i in range(7)]
        r = group.codirectional_extrusion([p for p in ps if len(p["points"]) >= 30], SB)
        if r is not None:
            parts.append((f"dormer{d}", r["model"], None))
    return c, helm, parts, card.make_card(parts, SB)


def test_g8_card_joins_are_locked_welds():
    c, helm, parts, cd = g8_card()
    check(helm["N"] == 8 and helm["model"].N == 8, f"helm N {helm['N']}, want 8")
    th = math.degrees(helm["model"].theta0) % 45.0
    print(f"   G8: {len(parts)} parts, helm N = 8 theta0 {th:.2f} deg; order {cd['build_order']}; joins "
          + ", ".join(f"{j['a']}+{j['b']}" for j in cd["joins"]))
    check(abs(th - 22.5) <= 1.0, f"helm theta0 {th:.2f} deg")
    errs = card.validate_card(cd)
    check(not errs, f"G8 card invalid: {errs}")
    check(cd["build_order"][:2] == ["tower", "helm"], f"build order {cd['build_order']}")
    pairs = {(j["a"], j["b"]) for j in cd["joins"]}
    check(("tower", "helm") in pairs, "tower and helm must be joined")
    dormers = [p[0] for p in parts if p[0].startswith("dormer")]
    check(len(dormers) >= 3, f"only {len(dormers)} dormers fitted")
    for dm in dormers:
        check(("helm", dm) in pairs, f"{dm} must be joined to the helm")
        check(("tower", dm) not in pairs, f"{dm} does not touch the tower")
    for j in cd["joins"]:
        check(j["op"] == "union" and j["seam"] == "weld" and j["locked"] is True and j["seam_curve"] == "auto"
              and j["tolerance"] == "sigma" and j["tolerance_m"] == SB, f"join {j}")
    check(cd["build"]["boolean_engine"] == "manifold3d" and cd["build"]["require_manifold"] is True,
          "booleans must run through manifold3d with a manifold check")
    fams = {p["id"]: p["family"] for p in cd["parts"]}
    check(fams["tower"] == "prism" and fams["helm"] == "ngon_revolve"
          and all(fams[d] == "extrusion" for d in dormers), f"families {fams}")
    text = card.dumps(cd)
    back = card.loads(text)
    check(back == cd and not card.validate_card(back), "card must round-trip as strict JSON")
    CARD["g8"] = cd


CARD = {}


def test_broken_cards_fail_validation():
    cd = CARD.get("g8") or g8_card()[3]

    def broken(fn):
        x = copy.deepcopy(cd)
        fn(x)
        return card.validate_card(x)

    cases_ = {
        "duplicate id": lambda x: x["parts"].append(copy.deepcopy(x["parts"][0])),
        "unknown family": lambda x: x["parts"][0].update(family="blob"),
        "join to a missing part": lambda x: x["joins"].append(card.make_join("tower", "ghost", SB)),
        "weld with subtract": lambda x: x["joins"][0].update(op="subtract"),
        "locked without weld": lambda x: x["joins"][0].update(seam="none"),
        "child before parent": lambda x: x.update(build_order=list(reversed(x["build_order"]))),
        "part missing from build order": lambda x: x["build_order"].pop(),
        "no manifold check": lambda x: x["build"].update(require_manifold=False),
        "NaN value": lambda x: x["parts"][0]["params"].update(bad=float("nan")),
        "bad status": lambda x: x["parts"][0].update(status="maybe"),
    }
    for name, fn in cases_.items():
        check(broken(fn), f"validator accepted a card with {name}")
    print(f"   {len(cases_)} broken cards rejected")


def test_array_part_in_a_card():
    c, parts, names, arrs = gate_arrays("B8")
    A = arrs[0]["array"]
    posts = [fit.fit_prism(parts[names.index(n)]["points"], parts[names.index(n)]["normals"], SB)
             for n in ("post_l", "post_r")]
    cd = card.make_card([("post_l", posts[0], None), ("post_r", posts[1], None), ("bars", A, None)], SB)
    errs = card.validate_card(cd)
    check(not errs, f"array card invalid: {errs}")
    bars = [p for p in cd["parts"] if p["id"] == "bars"][0]
    check(bars["family"] == "array" and bars["params"]["count"] == 14 and bars["params"]["missing"] == [5, 6, 7],
          f"array entry {bars['params'].get('count')}, {bars['params'].get('missing')}")
    check(bars["params"]["base"]["family"] in M.FAMILIES, "array base family")
    x = copy.deepcopy(cd)
    [p for p in x["parts"] if p["id"] == "bars"][0]["params"]["missing"] = [14]
    check(card.validate_card(x), "a missing index outside [0, count) must fail")


if __name__ == "__main__":
    run(dict(globals()), "udecomp grouping, arrays and card")
