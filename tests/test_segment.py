#!/usr/bin/env python3
"""Spec 013 step 1: stage 2 segmentation without ground-truth part labels (research note sections 3 and 15).

    python tests/test_segment.py

Soft boundaries (3D lines, chromaticity) never cut a flat wall on their own (B11), but a line on a fold or a step
does; smooth, curved and noisy surfaces are not split (purity >= 0.95, no two touching patches of one true
surface); the gate falls into 2 posts, 1 rail and one tube per observed bar; the G8 composite into tower, helm
and dormers; uniform noise gives nothing (B1). Labels are read only to score. numpy + scipy only.
Research note: docs/research/universal-decomposition.md
"""
import numpy as np

from udecomp_testlib import check, run
from udecomp import cases, group, segment as SG

PURITY = 0.95          # section 15.4
COVER = 0.95           # the stripe wall: one patch holds >= 95 % of the wall


def seg_of(c):
    return SG.segment(c["points"], c["normals"], c["sigma"], c["sigma_n"], lines=c.get("lines"),
                      chroma=c.get("chroma"))


def majority(L, sel):
    v = L[sel & (L >= 0)]
    return int(np.bincount(v).argmax()) if len(v) else -1


def test_b11_stripe_one_patch():
    c = cases.make("B11", variant="stripe")
    s = seg_of(c)
    check(s["line_edges"] > 0 and s["chroma_edges"] > 0, f"soft boundaries not seen: lines {s['line_edges']}, "
          f"chroma {s['chroma_edges']}")
    wall = c["labels"] >= 0
    k = majority(s["labels"], wall)
    share = float(np.mean(s["labels"][wall] == k))
    check(share >= COVER, f"stripe cut the wall: largest patch holds {share:.3f} of it")


def test_b11_fold_and_step_cut():
    for variant in ("fold", "step"):
        c = cases.make("B11", variant=variant)
        s = seg_of(c)
        T, L = c["labels"], s["labels"]
        a, b = majority(L, T == 0), majority(L, T == 1)
        check(a >= 0 and b >= 0 and a != b, f"{variant}: the two sides share patch {a}")
        pur = SG.purity(L, T)
        check(pur[a] >= PURITY and pur[b] >= PURITY, f"{variant}: purity {pur[a]:.3f} / {pur[b]:.3f}")


def test_smooth_curved_noisy_not_split():
    for cid in ("G1", "G2", "G3", "G4", "G5", "G9", "B4"):
        c = cases.make(cid)
        s = seg_of(c)
        T, L = c["labels"], s["labels"]
        pur = SG.purity(L, T)
        surf = [k for k, kd in enumerate(s["kind"]) if kd == "surface"]
        check(surf, f"{cid}: no surface patch")
        bad = {k: round(pur[k], 3) for k in surf if pur[k] < PURITY}
        check(not bad, f"{cid}: impure patches {bad}")
        for (a, b), e in s["adjacency"].items():
            if a in surf and b in surf:
                ta, tb = majority(T, L == a), majority(T, L == b)
                check(ta != tb, f"{cid}: patches {a} and {b} of one surface (label {ta}) touch over "
                      f"{e['edges']} edges: split")
        lab = T >= 0
        cover = float(np.mean(L[lab] >= 0))
        check(cover >= 0.9, f"{cid}: only {cover:.3f} of the surface points assigned")
        small = sum(int(np.sum(L == k)) for k, kd in enumerate(s["kind"]) if kd == "cluster")
        check(small <= 0.01 * lab.sum(), f"{cid}: {small} points in clusters")


def test_helix_is_tubes():
    c = cases.make("G7")
    s = seg_of(c)
    T, L = c["labels"], s["labels"]
    tube = np.isin(L, [k for k, kd in enumerate(s["kind"]) if kd == "tube"])
    share = float(np.mean(tube[T >= 0]))
    check(share >= 0.9, f"G7: only {share:.3f} of the handrail in tubes")
    pur = SG.purity(L, T)
    check(min(pur.values()) >= PURITY, f"G7: impure segment {min(pur.values()):.3f}")


def _parts(c):
    s = seg_of(c)
    parts, _ = group.assemble(c, s)
    T = c["labels"]
    return parts, [T[p["index"]] for p in parts]


def _holder(parts, labs, want, min_share=PURITY):
    """The part holding most points of the true labels `want`; that part must be >= min_share those labels."""
    hits = [int(np.isin(t, want).sum()) for t in labs]
    i = int(np.argmax(hits))
    share = hits[i] / max(1, int(np.sum(labs[i] >= 0)))
    return i, share >= min_share, share


def test_gate_posts_rail_bars():
    for cid in ("G6", "B8"):
        c = cases.make(cid)
        parts, labs = _parts(c)
        used = {}
        for name, want in (("post_l", range(0, 6)), ("post_r", range(6, 12)), ("rail", range(12, 18))):
            i, ok, share = _holder(parts, labs, list(want))
            check(ok and parts[i]["kind"] == "surface", f"{cid} {name}: part {i} ({parts[i]['kind']}) is only "
                  f"{share:.3f} {name}")
            check(i not in used.values(), f"{cid}: {name} shares part {i}")
            used[name] = i
        T = c["labels"]
        for j in range(cases.GATE_BARS):
            if np.sum(T == 100 + j) < 100:
                continue
            i, ok, share = _holder(parts, labs, [100 + j], 0.9)
            check(ok and parts[i]["kind"] == "tube", f"{cid} bar {j}: part {i} ({parts[i]['kind']}) is only "
                  f"{share:.3f} that bar (merged with the rail or a neighbour)")
            check(i not in used.values(), f"{cid} bar {j} shares part {i}")
            used[f"bar{j}"] = i


def test_compound_tower_helm_dormers():
    c = cases.make("G8")
    parts, labs = _parts(c)
    got = []
    for name, want in (("tower", range(0, 10)), ("helm", range(10, 30))):
        i, ok, share = _holder(parts, labs, list(want))
        check(ok, f"G8 {name}: part {i} is only {share:.3f} {name}")
        got.append(i)
    dormers = set()
    for d in range(4):
        want = list(range(30 + 10 * d, 40 + 10 * d))
        if np.sum(np.isin(c["labels"], want)) < 1000:
            continue                                            # a dormer hidden by the camera cap
        i, ok, share = _holder(parts, labs, want)
        check(ok, f"G8 dormer {d}: part {i} is only {share:.3f} that dormer")
        dormers.add(i)
    check(len(set(got) | dormers) == len(got) + len(dormers), "G8: two components share a part")
    check(len(dormers) >= 3, f"G8: {len(dormers)} dormers found")


def test_wall_frames_parts():
    c = cases.make("W1")
    parts, labs = _parts(c)
    i, ok, share = _holder(parts, labs, [0])
    check(ok, f"W1 wall: part {i} is only {share:.3f} wall")
    check(np.sum(labs[i] == 0) >= 0.9 * np.sum(c["labels"] == 0), "W1: the wall band is split")
    seen = {i}
    for j in range(cases.FRAME_COUNT):
        k, ok, share = _holder(parts, labs, list(range(10 + 10 * j, 20 + 10 * j)))
        check(ok and k not in seen, f"W1 frame {j}: part {k}, share {share:.3f}")
        seen.add(k)


def test_noise_cube_gives_nothing():
    c = cases.make("B1")
    s = seg_of(c)
    check(len(s["kind"]) == 0, f"B1: invented {s['kind']}")


if __name__ == "__main__":
    run(dict(globals()), "test_segment")
