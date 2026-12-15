#!/usr/bin/env python3
"""Open-item runners for docs/research/plane-detection-rootcause-3.md, section 6 follow-up.

Report-only: no repo code, threshold or rule change. The M1 patch is applied on a
scratch copy of the scripts (cp -r + append, as the plane-rootcause-3-verify run did)
and selected with --scripts DIR; without it the repo finder runs as is.

    python pr3oi.py latent REPO [--scripts DIR] --out FILE   (a) the two latent failures
    python pr3oi.py sweep4 REPO [--scripts DIR] --out CSV    (b) sigma 0.10/0.12/0.15/0.20 x 20 seeds
    python pr3oi.py stepped REPO [--scripts DIR] --out CSV   (c) stepped-flat width vs truth, 20 seeds
    python pr3oi.py eave REPO [--scripts DIR] --out CSV      (d) eave_over at sigma 0.03 and 0.05

Seed conventions: sweep4 and eave use tests/plane_finder_sweep.py streams
(vols 10000+100*fi+s, scene 50000+100*fi+10*si+s) with sigma->si {0.10:3, 0.15:4} for
sweep4 and {0.03:0, 0.05:1} for eave, so those rows are the verify run's clouds;
sweep4 adds {0.12:5, 0.20:6}. stepped uses test_shapes_on_five_seeds streams
(vols 2400+s, scene 3400+10*s+k). latent uses the exact test_noise_sweep (1034/2034)
and test_shapes_on_five_seeds (2400/3400) clouds.
"""
import argparse
import sys
import traceback
from pathlib import Path

import numpy as np


def bind(repo, scripts):
    """The test module, with structure_card/planes_o3d pointed at --scripts when given."""
    repo = Path(repo)
    sys.path.insert(0, str(repo / "tests"))
    sys.path.insert(0, str(repo / ".claude" / "skills" / "360-outline-fit" / "scripts"))
    import test_structure_card as T
    if scripts:
        sys.path.insert(0, str(scripts))
        for name in ("structure_card", "planes_o3d"):
            sys.modules.pop(name, None)
        import structure_card
        T.sc = structure_card
    return T


def instrument(po):
    """Count k-planes rounds: wrap the assign step, record per-round label counts."""
    state = {"calls": 0, "rounds": []}
    fn_name = "_m1_assign" if hasattr(po, "_m1_assign") else "_assign_nearest"
    orig = getattr(po, fn_name)

    def wrapper(X, *a, **kw):
        lab = np.asarray(orig(X, *a, **kw))
        state["calls"] += 1
        counts = [int(c) for c in np.bincount(lab[lab >= 0])]
        state["rounds"].append((state["calls"], counts, int(np.count_nonzero(lab < 0))))
        return lab

    setattr(po, fn_name, wrapper)
    return state


def diag_lines(T, P, state, card, card_rounds):
    """Hypotheses, labels, rounds and the card of one cloud.

    `state` holds the rounds of a fresh roof_planes detect; `card_rounds` those of
    the detect that produced `card`. Both detects are deterministic, so the two
    round lists are printed as identical or not.
    """
    sc = T.sc
    O = dict(sc.DEFAULTS)
    ground = sc.ground_level(P)
    R = sc.top_points(P, ground, O)
    raw = sc.roof_planes(R, O)
    planes = sc.merge_coplanar(R, raw, O)
    unsettled = bool(getattr(raw, "labels_unsettled", False))
    same = state["rounds"] == card_rounds
    lines = [f"  rounds (assign calls): {state['calls']}, settled: {not unsettled}, "
             f"planes-detect rounds identical to card-detect: {same}"]
    for i, cnt, un in state["rounds"]:
        lines.append(f"    round {i}: labels {cnt}, unassigned {un}")
    total = sum(len(p[2]) for p in planes)
    lines.append(f"  final planes: {len(planes)}, labelled {total} of {len(R)} (unassigned {len(R) - total})")
    for k, (n, _d, idx, band) in enumerate(planes):
        Q = R[idx]
        c = Q.mean(0)
        lines.append(f"    plane {k}: points {len(idx)}, tilt {sc.tilt_deg(n):.2f} deg, band {band:.4f}, "
                     f"extent {po_extent(Q, n):.3f} m, centroid ({c[0]:.2f}, {c[1]:.2f}, {c[2]:.2f})")
    lines.append(f"  card kits {T.kits(card)}, needs_review {card['needs_review']}, "
                 f"minor_patches {len(card.get('minor_patches') or [])}")
    return lines


def po_extent(Q, n):
    sc_mod = sys.modules["planes_o3d"]
    return float(sc_mod._smaller_extent(Q, n))


# ---------------------------------------------------------------- (a) latent failures

def latent(repo, scripts, out):
    T = bind(repo, scripts)
    po = sys.modules["planes_o3d"]
    lines = []

    # (a1) test_noise_sweep, outshot at sigma 0.15: test streams 1034 / 2034.
    name, make, expected, allowed, _check = T._fixture_clouds()[3]
    assert name == "outshot", name
    vols = make(np.random.default_rng(1000 + 10 * 3 + 4))
    P = T.scene(*vols, rng=np.random.default_rng(2000 + 10 * 3 + 4), sigma=0.15)
    state = instrument(po)
    card = T.card_of(P)
    card_rounds = list(state["rounds"])
    state["calls"] = 0
    state["rounds"] = []
    wrong = T._no_wrong_kit(card, allowed)
    reviewed = "needs-review" in T.kits(card) or bool(card["needs_review"])
    lines.append("== (a1) test_noise_sweep ('outshot', 0.15): the 0.15-branch assertion")
    lines.append(f"  wrong kits {wrong}; kits {T.kits(card)}; expected {expected}; reviewed {reviewed}")
    try:
        assert T.kits(card) == expected or reviewed, ("outshot", 0.15, T.kits(card), card["needs_review"])
        lines.append("  assertion passed")
    except AssertionError:
        lines.append(traceback.format_exc())
    lines.extend(diag_lines(T, P, state, card, card_rounds))

    # (a2) test_shapes_on_five_seeds, stepped seed 0 at sigma 0.02: test streams 2400 / 3400.
    name, make, expected, parts = T._kit_fixtures()[4]
    assert name == "stepped", name
    vols = make(T._rng(2000 + 100 * 4 + 0))
    P = T.scene(*vols, rng=T._rng(3000 + 100 * 4 + 0), sigma=0.02)
    state = instrument(po)
    card = T.card_of(P)
    card_rounds = list(state["rounds"])
    state["calls"] = 0
    state["rounds"] = []
    lines.append("== (a2) test_shapes_on_five_seeds, stepped seed 0 sigma 0.02: the re-raised assertion")
    try:
        T._check_shape(card, expected, parts, 0.1)
        lines.append("  assertion passed")
    except AssertionError as exc:
        try:
            raise AssertionError(f"{name} seed 0 sigma 0.02: {exc}") from exc
        except AssertionError:
            lines.append(traceback.format_exc())
    lines.extend(diag_lines(T, P, state, card, card_rounds))

    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


# ---------------------------------------------------------------- (b) four-sigma sweep

SWEEP_SIGMAS = ((0.10, 3), (0.12, 5), (0.15, 4), (0.20, 6))


def sweep4(repo, scripts, out):
    T = bind(repo, scripts)
    rows, hits, wrong = [], {}, []
    for fi, (name, make, expected, parts) in enumerate(T._kit_fixtures()):
        allowed = set(expected)
        for sigma, si in SWEEP_SIGMAS:
            got_hits = 0
            for s in range(20):
                vols = make(np.random.default_rng(10000 + 100 * fi + s))
                P = T.scene(*vols, rng=np.random.default_rng(50000 + 100 * fi + 10 * si + s), sigma=sigma)
                row = {"fixture": name, "seed": s, "sigma": sigma, "kits": "", "hit": 0,
                       "wrong": "", "needs_review": 0, "error": ""}
                try:
                    card = T.card_of(P)
                    got = T.kits(card)
                    row["kits"] = "|".join(got)
                    bad = [p["kit"] for p in card["parts"] if p["kit"] and p["kit"] not in allowed]
                    row["hit"] = int(got == expected)
                    row["wrong"] = "|".join(bad)
                    row["needs_review"] = int("needs-review" in got or bool(card["needs_review"]))
                    if got == expected:
                        got_hits += 1
                    if bad:
                        wrong.append((name, s, sigma, got))
                except Exception as exc:  # noqa: BLE001 — one cloud must not drop the rest
                    row["error"] = f"{type(exc).__name__}: {exc}"
                rows.append(row)
            hits.setdefault(name, {})[sigma] = got_hits
            print("%s sigma %.2f: %d/20 expected kits" % (name, sigma, got_hits), flush=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("fixture,seed,sigma,kits,hit,wrong,needs_review,error\n")
        for r in rows:
            fh.write("%s,%d,%.2f,%s,%d,%s,%d,%s\n" % (r["fixture"], r["seed"], r["sigma"], r["kits"],
                                                      r["hit"], r["wrong"], r["needs_review"], r["error"]))
    print("hits:", {k: {("%.2f" % s): v for s, v in d.items()} for k, d in hits.items()})
    print("wrong kits:", wrong)


# ---------------------------------------------------------------- (c) stepped-flat width

def stepped(repo, scripts, out):
    T = bind(repo, scripts)
    name, make, expected, parts = T._kit_fixtures()[4]
    assert name == "stepped", name
    rows = []
    for s in range(20):
        for k, sigma in enumerate((0.02, 0.07)):
            vols = make(T._rng(2000 + 100 * 4 + s))
            P = T.scene(*vols, rng=T._rng(3000 + 100 * 4 + 10 * s + k), sigma=sigma)
            try:
                card = T.card_of(P)
                got = T.kits(card)
                ps = sorted(card["parts"], key=lambda p: p["params"].get("cx", 0))
                for w in sorted(parts, key=lambda d: d.get("cx", 0)):
                    g = next((p for p in ps if p["kit"] == w["kit"] and
                              abs(p["params"].get("cx", 0) - w["cx"]) < 2.0), None)
                    if g is None:
                        rows.append((s, sigma, w["cx"], "missing", "", "", "", "", 0))
                        continue
                    p = g["params"]
                    rows.append((s, sigma, w["cx"], g["kit"], p["length"], p["width"],
                                 p["length"] - w["length"], p["width"] - w["width"],
                                 int(abs(p["length"] - w["length"]) <= 0.4 and abs(p["width"] - w["width"]) <= 0.4)))
                if len(ps) != len(parts):
                    print(f"seed {s} sigma {sigma}: {len(ps)} parts for {len(parts)} expected; kits {got}", flush=True)
            except Exception as exc:  # noqa: BLE001
                rows.append((s, sigma, "", type(exc).__name__, "", "", "", "", 0))
                print(f"seed {s} sigma {sigma}: {exc}", flush=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("seed,sigma,cx_truth,kit,length,width,dlength,dwidth,pass\n")
        for r in rows:
            fh.write("%d,%.2f,%s,%s,%s,%s,%s,%s,%d\n" % r)
    for sigma in (0.02, 0.07):
        widths = [r[5] for r in rows if r[1] == sigma and isinstance(r[5], float)]
        npass = sum(r[8] for r in rows if r[1] == sigma)
        ntot = sum(1 for r in rows if r[1] == sigma)
        fails = [(r[0], r[2], r[5]) for r in rows if r[1] == sigma and r[8] == 0 and isinstance(r[5], float)]
        print(f"sigma {sigma}: {npass}/{ntot} parts within 0.4 m; widths {min(widths):.3f}-{max(widths):.3f}; "
              f"fails (seed, cx, width): {fails}")


# ---------------------------------------------------------------- (d) eave_over at 0.03 and 0.05

EAVE_SIGMAS = ((0.03, 0), (0.05, 1))
EAVE_FIXTURES = (0, 1, 3)  # gable, hip, outshot: the fixtures whose parts carry an eave


def eave(repo, scripts, out):
    T = bind(repo, scripts)
    fixtures = T._kit_fixtures()
    rows = []
    for fi in EAVE_FIXTURES:
        name, make, expected, parts = fixtures[fi]
        want = [d for d in parts if "eave" in d]
        for sigma, si in EAVE_SIGMAS:
            misses = 0
            for s in range(20):
                vols = make(np.random.default_rng(10000 + 100 * fi + s))
                P = T.scene(*vols, rng=np.random.default_rng(50000 + 100 * fi + 10 * si + s), sigma=sigma)
                try:
                    card = T.card_of(P)
                    got = T.kits(card)
                    kits_ok = got == expected
                    for w in want:
                        g = next((p for p in card["parts"] if p["kit"] == w["kit"]), None)
                        if g is None or g["kit"] != w["kit"]:
                            rows.append((name, s, sigma, "|".join(got), w["kit"], "", "", "", 0, "no part"))
                            continue
                        eave_got = float(g["params"]["eave_over"])
                        delta = eave_got - float(w["eave"])
                        miss = int(kits_ok and abs(delta) > 0.1)
                        misses += miss
                        rows.append((name, s, sigma, "|".join(got), w["kit"], w["eave"],
                                     round(eave_got, 4), round(delta, 4), miss,
                                     f"pitch {g['params'].get('pitch_deg')} width {g['params'].get('width')}"))
                except Exception as exc:  # noqa: BLE001
                    rows.append((name, s, sigma, "", "", "", "", "", 0, f"{type(exc).__name__}: {exc}"))
            print(f"{name} sigma {sigma}: {misses} eave misses", flush=True)
    import csv
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["fixture", "seed", "sigma", "kits", "want_kit", "eave_expected",
                    "eave_got", "delta", "miss", "context"])
        for r in rows:
            w.writerow(r)
    for sigma in (0.03, 0.05):
        m = [r for r in rows if r[2] == sigma and r[8] == 1]
        print(f"sigma {sigma} misses ({len(m)}): " +
              ", ".join(f"{r[0]} seed {r[1]} eave {r[6]} (delta {r[7]})" for r in m))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=("latent", "sweep4", "stepped", "eave"))
    ap.add_argument("repo")
    ap.add_argument("--scripts")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    {"latent": latent, "sweep4": sweep4, "stepped": stepped, "eave": eave}[args.cmd](
        args.repo, args.scripts, args.out)


if __name__ == "__main__":
    main()