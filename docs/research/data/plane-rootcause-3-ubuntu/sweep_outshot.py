#!/usr/bin/env python3
"""Outshot noise sweep: sigma 0.03, 0.05, 0.07, 0.10 x 20 seeds. Report-only.

Calls the repo's own fixture and card code unchanged (tests/test_structure_card.py).
Seeds follow tests/plane_finder_sweep.py so the 0.05/0.07/0.10 rows are directly
comparable with the round-2 sweep (docs/research/data/plane-rootcause-2-ubuntu/):
house rng = 10000 + 100*3 + s, scene rng = 50000 + 100*3 + 10*si + s, sigma list
(0.03, 0.05, 0.07, 0.10) at index si.

Two pass rules per seed, both from the repo's own tests, neither tuned here:
  kit  (round-2 sweep rule): kits == ["building.gable", "building.outshot"].
  shape (test_shapes_on_five_seeds rule): T._check_shape with the test's eave
    ladder (sigma < 0.07 -> 0.1 m, else 0.25 m).
Eave within 0.1 m at sigma <= 0.05 is recorded separately as well.

    python docs/research/data/plane-rootcause-3-ubuntu/sweep_outshot.py

Writes sweep_outshot.txt (table + failing-seed lines) and sweep_outshot.json.
"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / ".claude" / "skills" / "360-outline-fit" / "scripts"))

import test_structure_card as T  # noqa: E402

SIGMAS = (0.03, 0.05, 0.07, 0.10)
SEEDS = 20
FIXTURE = 3  # outshot in T._kit_fixtures()
EXPECTED = ["building.gable", "building.outshot"]


def main():
    name, make, _expected, parts = T._kit_fixtures()[FIXTURE]
    assert name == "outshot", name
    rows, hits, shape_hits, eave_miss = [], {}, {}, []
    lines = [f"outshot sweep, {SEEDS} seeds, sigmas {SIGMAS}",
             f"kit pass rule: kits == {EXPECTED} (round-2 rule)",
             f"shape pass rule: T._check_shape, eave tol 0.1 m below sigma 0.07 else 0.25 m (test ladder)"]
    for si, sigma in enumerate(SIGMAS):
        ok = shape_ok = 0
        for s in range(SEEDS):
            vols = make(np.random.default_rng(10000 + 100 * FIXTURE + s))
            P = T.scene(*vols, rng=np.random.default_rng(50000 + 100 * FIXTURE + 10 * si + s), sigma=sigma)
            card = T.card_of(P)
            kits = T.kits(card)
            try:
                T._check_shape(card, EXPECTED, parts, 0.1 if sigma < 0.07 else 0.25)
                shape_pass = True
            except AssertionError as exc:
                shape_pass = False
                shape_msg = str(exc)[:300]
            else:
                shape_msg = ""
            row = {"sigma": sigma, "seed": s, "kits": kits, "pass": kits == EXPECTED,
                   "shape_pass": shape_pass, "shape_msg": shape_msg,
                   "needs_review": card["needs_review"], "eave_ok": None, "gable": None, "shed": None}
            for p in card["parts"]:
                pr = p["params"]
                if p["kit"] == "building.gable":
                    row["gable"] = {"length": pr.get("length"), "width": pr.get("width"),
                                    "pitch": pr.get("pitch_deg"), "eave_over": pr.get("eave_over")}
                elif p["kit"] == "building.outshot":
                    row["shed"] = {"length": pr.get("length"), "width": pr.get("width"),
                                   "pitch": pr.get("pitch_deg"), "cx": pr.get("cx"), "cy": pr.get("cy")}
            if sigma <= 0.05 + 1e-9 and kits == EXPECTED:
                g = next(p for p in card["parts"] if p["kit"] == "building.gable")
                row["eave_ok"] = abs(float(g["params"]["eave_over"]) - 0.4) <= 0.1
                if not row["eave_ok"]:
                    eave_miss.append({"sigma": sigma, "seed": s, "eave_over": g["params"]["eave_over"]})
            if row["pass"]:
                ok += 1
            if shape_pass:
                shape_ok += 1
            if not row["pass"] or not shape_pass:
                lines.append(f"FAIL sigma {sigma} seed {s}: kit_pass={row['pass']} shape_pass={shape_pass} "
                             f"kits {kits} needs_review {json.dumps(card['needs_review'])} "
                             f"shape_msg {shape_msg!r} gable {json.dumps(row['gable'])} shed {json.dumps(row['shed'])}")
            rows.append(row)
        hits[str(sigma)] = ok
        shape_hits[str(sigma)] = shape_ok
        lines.append(f"sigma {sigma}: kit {ok}/{SEEDS}, shape {shape_ok}/{SEEDS}")
    lines.append(f"eave misses at sigma <= 0.05: {json.dumps(eave_miss)}")
    out = "\n".join(lines)
    (HERE / "sweep_outshot.txt").write_text(out + "\n", encoding="utf-8")
    (HERE / "sweep_outshot.json").write_text(
        json.dumps({"sigmas": list(SIGMAS), "seeds": SEEDS, "hits": hits, "shape_hits": shape_hits,
                    "eave_miss": eave_miss, "rows": rows}, indent=1), encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())