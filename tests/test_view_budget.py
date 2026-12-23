#!/usr/bin/env python3
"""View budget. Synthetic only: no drone photos, no place names, no Blender.

    python tests/test_view_budget.py

Known-good: a small view list is unchanged; 300 views give the same 24 every time, spread over every sector.
Known-bad (docs/research/line-edges-view-budget.md, section 4): a cached 90-frame frames_used.json must not keep 90 frames.
"""
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
sys.path.insert(0, str(SK / "360-outline-fit" / "scripts"))
sys.path.insert(0, str(SK / "360-staged-modelling" / "scripts"))
import fit_distance  # noqa: E402
import view_budget as vb  # noqa: E402


def _must(cond, detail):
    if not cond:
        raise AssertionError(detail)


# ----------------------------------------------------------------------------- the budget itself
def _ring(n_positions, per_position, radius=30.0):
    """Rig-like items: several views share one centre; positions spread around the building."""
    items = []
    for p in range(n_positions):
        ang = 2 * math.pi * p / n_positions
        c = [radius * math.cos(ang), radius * math.sin(ang), 10.0]
        for v in range(per_position):
            items.append({"name": f"p{p:03d}_v{v:02d}", "az": math.degrees(ang),
                          "score": 1.0 + ((p * 7 + v * 3) % 11) / 10.0, "centre": c})
    return items


def test_constants_follow_the_derivation():
    _must(vb.SECTOR_DEG == 2 * fit_distance.MIN_ANGLE_DEG, "sector = 2 x the angle under which two views place no line")
    _must(vb.N_SECTORS == 12 and vb.PER_SECTOR == 2 and vb.VIEW_BUDGET == 24, vb.VIEW_BUDGET)
    _must(vb.VIEW_BUDGET - 1 >= 20, "LIMAP n_neighbors 20")
    _must((180 // vb.SECTOR_DEG) * vb.PER_SECTOR >= 4, "LIMAP n_visible_views 4")


def test_small_list_is_unchanged():
    items = _ring(6, 4)                              # 24 items: at the budget
    _must(vb.select(items) == items, "a list at the budget must come back unchanged")
    _must(vb.select(items[:5]) == items[:5], "a short list must come back unchanged")


def test_dense_ring_gives_24_spread_and_stable():
    """Known-bad shape: 300 views (25 rig positions x 12 views)."""
    items = _ring(25, 12)
    a, b = vb.select(items), vb.select(list(items))
    _must(len(a) == 24 and [x["name"] for x in a] == [x["name"] for x in b], "not deterministic")
    sectors = {}
    for it in a:
        sectors.setdefault(vb.sector_of(it["az"]), []).append(it)
    _must(len(sectors) == 12 and all(len(v) == 2 for v in sectors.values()), {k: len(v) for k, v in sectors.items()})
    for s, picked in sectors.items():
        avail = {tuple(it["centre"]) for it in items if vb.sector_of(it["az"]) == s}
        if len(avail) >= 2:
            _must(picked[0]["centre"] != picked[1]["centre"], f"sector {s}: two views of one centre")
    order = [it["name"] for it in items]
    _must([order.index(x["name"]) for x in a] == sorted(order.index(x["name"]) for x in a), "caller order lost")


def test_one_sided_building_fills_from_its_sectors():
    items = [it for it in _ring(60, 2) if vb.sector_of(it["az"]) in (0, 1, 2)]
    got = vb.select(items)
    _must(len(got) == 24 and {vb.sector_of(it["az"]) for it in got} == {0, 1, 2}, len(got))


# ----------------------------------------------------------------------------- pf_fit
def test_pf_fit_small_list_matches_old_selection_and_cache_is_capped():
    import pf_fit
    rng = np.random.default_rng(3)
    FR = {}
    frames = []
    for i in range(90):
        ang = 2 * math.pi * i / 90
        c2w = np.eye(4)
        c2w[:3, 3] = [40 * math.cos(ang), 40 * math.sin(ang), 12]
        FR[f"f{i:03d}"] = {"c2w": c2w}
        frames.append({"frame": f"f{i:03d}", "size": float(rng.uniform(400, 1200)), "vis": float(rng.uniform(.5, 1)),
                       "sharp": float(rng.uniform(60, 300)), "az": round(math.degrees(ang), 1)})
    small = sorted(frames[:20], key=lambda o: -pf_fit.frame_score(o))
    old = sorted(frames[:20], key=lambda o: -o["sharp"] * o["vis"] * min(o["size"] / 900, 1))[:90]
    _must(pf_fit.budget_frames(small, FR, 24) == old, "a small candidate list changed")
    ranked = sorted(frames, key=lambda o: -pf_fit.frame_score(o))
    capped = pf_fit.budget_frames(ranked, FR, 24)
    _must(len(capped) == 24, len(capped))                              # known-bad: the 90-frame cache
    _must(pf_fit.parse(["--model", "m", "--frames", "f", "--out-dir", "o"]).max_frames == vb.VIEW_BUDGET,
          "pf_fit default must be the view budget")
    _must(pf_fit.budget_frames(ranked, FR, 90) == ranked, "an explicit --max-frames must still win")


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__, flush=True)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:800], flush=True)
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
