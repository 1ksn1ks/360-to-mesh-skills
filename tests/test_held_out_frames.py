#!/usr/bin/env python3
"""Held-out frames and the 30 deg proof-frame spread (spec 019).

    python tests/test_held_out_frames.py

split_frames.py splits the frames that see a part into proof frames (the fit) and held-out frames (the score);
parts_gate.py fails a row whose proof frames are clustered, and a `fit` part not scored on held-out frames. The
cameras are synthetic: a ring of 12 positions 30 deg apart in azimuth, 20 m out and 6 m above the part, all looking at
it, plus one camera position with three views (a panorama). Any object and part: nothing here names one.
Pure Python, no Blender. Research note: docs/research/held-out-frames.md
"""
import io
import json
import math
import os
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
for sub in ("360-build-factory/scripts", "360-outline-fit/scripts"):
    sys.path.insert(0, str(SK / sub))
import metrics_file  # noqa: E402
import parts_gate as pg  # noqa: E402
import split_frames as sf  # noqa: E402
sys.path.insert(0, str(SK / "360-staged-modelling" / "scripts"))
import fit_distance  # noqa: E402
import split_frames as vb  # noqa: E402
import numpy as np
import factory_runner as ss  # noqa: E402

X = (0.0, 0.0, 2.0)                    # the part centre


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def look_at(C, target, yaw_off=0.0):
    """OpenCV c2w (x right, y down, z forward) at C looking at target, turned yaw_off deg about the vertical."""
    z = _unit([t - c for t, c in zip(target, C)])
    if yaw_off:
        a = math.radians(yaw_off)
        z = _unit([z[0] * math.cos(a) - z[1] * math.sin(a), z[0] * math.sin(a) + z[1] * math.cos(a), z[2]])
    x = _unit(_cross(z, [0.0, 0.0, 1.0]))
    y = _cross(z, x)
    return [[x[0], y[0], z[0], C[0]], [x[1], y[1], z[1], C[1]], [x[2], y[2], z[2], C[2]], [0, 0, 0, 1]]


def ring(n=12, r=20.0, h=6.0, step=30.0, start=0.0):
    out = {}
    for i in range(n):
        a = math.radians(start + i * step)
        C = (X[0] + r * math.cos(a), X[1] + r * math.sin(a), X[2] + h)
        out[f"cam{i:02d}"] = look_at(C, X)
    return out


def pano(C=(X[0] - 14.0, X[1] - 14.0, X[2] + 6.0), name="pano"):
    """three views of one camera position (a 360 rig), the first looking at the part."""
    return {f"{name}_v{k}": look_at(C, X, off) for k, off in enumerate((0.0, 8.0, -8.0))}


def frames_doc(c2ws):
    return {"frames": [{"name": n, "file": f"frames/{n}.jpg", "width": 1000, "height": 800, "fx": 800.0,
                        "fy": 800.0, "cx": 500.0, "cy": 400.0, "c2w": m} for n, m in sorted(c2ws.items())]}


def cams_of(c2ws):
    d = Path(tempfile.mkdtemp())
    (d / "frames.json").write_text(json.dumps(frames_doc(c2ws)), encoding="utf-8")
    return sf.read_cameras(d / "frames.json")


def used_entries(c2ws, order):
    """frames_used.json entries as pf_fit writes them (az, el, dist of camera - centre, rounded like pf_fit)."""
    out = []
    for n in order:
        C = [c2ws[n][k][3] for k in range(3)]
        dv = [C[k] - X[k] for k in range(3)]
        out.append({"frame": n, "size": 400, "vis": 0.9, "sharp": 120.0,
                    "az": round(math.degrees(math.atan2(dv[1], dv[0])), 1),
                    "el": round(math.degrees(math.atan2(dv[2], math.hypot(dv[0], dv[1]))), 1),
                    "dist": round(math.sqrt(sum(c * c for c in dv)), 1)})
    return out


# ----------------------------------------------------------------------------- the helper
def test_ring_split_is_spread_disjoint_and_deterministic():
    c2ws = ring()
    cams = cams_of(c2ws)
    order = sorted(c2ws)
    doc = sf.split(order, cams, X, "shaft")
    assert doc["status"] == "ok", doc
    assert len(doc["proof"]) == 5 and len(doc["held_out"]) == 7, doc
    assert not set(doc["proof"]) & set(doc["held_out"])
    assert sorted(doc["proof"] + doc["held_out"]) == order
    assert doc["spread_deg"] >= 30.0
    # neighbours on the ring are 30 deg apart in azimuth but 28.7 deg apart as rays (the part is seen from above):
    # the first pair is therefore cam00 + cam02, not cam00 + cam01
    assert sf.ray_angle_deg(X, cams["cam00"]["C"], cams["cam01"]["C"]) < 30.0
    assert doc["proof"][:2] == ["cam00", "cam02"], doc["proof"]
    again = sf.split(list(order), cams_of(c2ws), X, "shaft")
    assert sf.dumps(doc) == sf.dumps(again)


def test_proof_size_table():
    want = {0: 0, 1: 1, 2: 2, 3: 2, 4: 3, 5: 3, 6: 3, 8: 4, 10: 5, 24: 5}
    got = {n: sf.proof_size(n) for n in want}
    assert got == want, got


def test_one_camera_position_is_never_split():
    c2ws = dict(ring(), **pano())
    cams = cams_of(c2ws)
    order = ["pano_v0", "pano_v1", "pano_v2"] + sorted(ring())
    doc = sf.split(order, cams, X, "shaft")
    assert doc["groups"] == 13, doc
    in_proof = {"pano_v0"} & set(doc["proof"])
    assert in_proof, doc                              # the best-ranked position is a proof position
    assert set(doc["set_aside"]) == {"pano_v1", "pano_v2"}, doc
    assert not {"pano_v1", "pano_v2"} & set(doc["held_out"] + doc["proof"])


def test_narrow_arc_says_narrow():
    c2ws = ring(n=4, step=5.0)                        # 15 deg of azimuth in all
    cams = cams_of(c2ws)
    doc = sf.split(sorted(c2ws), cams, X, "shaft")
    assert doc["status"] == "narrow" and doc["spread_deg"] < 30.0, doc
    d = Path(tempfile.mkdtemp())
    (d / "frames.json").write_text(json.dumps(frames_doc(c2ws)), encoding="utf-8")
    with redirect_stdout(io.StringIO()):
        code = sf.main(["--frames", str(d / "frames.json"), "--visible", ",".join(sorted(c2ws)),
                        "--center", "0,0,2", "--out-dir", str(d / "fit"), "--part", "shaft"])
    assert code == 1 and json.loads((d / "fit" / "split.json").read_text())["status"] == "narrow"


def test_two_positions_say_few():
    c2ws = ring(n=2, step=90.0)
    doc = sf.split(sorted(c2ws), cams_of(c2ws), X, "shaft")
    assert doc["status"] == "few" and doc["held_out"] == [] and len(doc["proof"]) == 2, doc


def test_box_mode_finds_the_frames_that_hold_the_box():
    c2ws = ring(n=4, step=90.0)
    c2ws["away"] = look_at((30.0, 0.0, 8.0), (60.0, 0.0, 8.0))     # looks away from the part
    c2ws["near"] = look_at((8.0, 0.0, 4.0), X)
    cams = cams_of(c2ws)
    order = sf.box_candidates(cams, (-0.5, -0.5, 1.0, 0.5, 0.5, 3.0))
    assert "away" not in order and order[0] == "near" and len(order) == 5, order


def test_centre_from_frames_used():
    c2ws = ring()
    c = sf.centre_from_frames_used(used_entries(c2ws, sorted(c2ws)), cams_of(c2ws))
    assert max(abs(a - b) for a, b in zip(c, X)) < 0.1, c


def test_cli_writes_the_same_split_twice():
    c2ws = ring()
    d = Path(tempfile.mkdtemp())
    (d / "frames.json").write_text(json.dumps(frames_doc(c2ws)), encoding="utf-8")
    fit = d / "fit"
    fit.mkdir()
    (fit / "frames_used.json").write_text(json.dumps(used_entries(c2ws, sorted(c2ws))), encoding="utf-8")
    texts = []
    for _ in range(2):
        out = io.StringIO()
        with redirect_stdout(out):
            code = sf.main(["--frames", str(d / "frames.json"), "--frames-used", str(fit / "frames_used.json"),
                            "--part", "shaft"])
        assert code == 0
        assert "--eval-only --tag heldout --only-frames" in out.getvalue(), out.getvalue()
        texts.append((fit / "split.json").read_text(encoding="utf-8"))
    assert texts[0] == texts[1]


# ----------------------------------------------------------------------------- the gate
HEAD = ("| id | noun | parent | family | count | symmetry | held by | proof frames | size source | status |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n")
TESTED = {"score": 1.0, "copies": 3.0, "p": 0.01, "n": 50}   # the displaced-copy test of a right model
GOOD = [2.4, 30, 0.9]


def scene(c2ws=None, proof=None, held_px=None, split_edit=None, heldout=True, used=None, part_proof=None):
    """<tmp>/wiki/o01 with a `fit` row 'shaft', raw/frames.json, and work/planefit/o01/shaft/ holding the proof fit
    (metrics.json, params.json), frames_used.json, split.json (from split_frames) and metrics_heldout.json."""
    c2ws = ring() if c2ws is None else c2ws
    root = Path(tempfile.mkdtemp())
    (root / "raw").mkdir()
    (root / "raw" / "frames.json").write_text(json.dumps(frames_doc(c2ws)), encoding="utf-8")
    cams = sf.read_cameras(root / "raw" / "frames.json")
    order = sorted(c2ws) if used is None else used
    fit = root / "work" / "planefit" / "o01" / "shaft"
    fit.mkdir(parents=True)
    (fit / "frames_used.json").write_text(json.dumps(used_entries(c2ws, order)), encoding="utf-8")
    doc = sf.split(order, cams, X, "shaft")
    if split_edit:
        split_edit(doc)
    sf.write_split(str(fit), doc)
    pf = doc["proof"] if part_proof is None else part_proof
    b = root / "wiki" / "o01"
    b.mkdir(parents=True)
    row = f"| shaft | upright | - | prism | 1 | none | ground | {', '.join(proof or pf)} | fit | PASS |"
    (b / "PARTS.md").write_text("# o01 parts\n\n" + HEAD + row + "\n", encoding="utf-8")
    (fit / "params.json").write_text('{"P": {}}', encoding="utf-8")
    old = time.time() - 100
    os.utime(fit / "params.json", (old, old))
    metrics_file.write_metrics(fit / "metrics.json", {f: {"pass": False, "parts": {"shaft": GOOD}} for f in pf},
                               {"shaft": TESTED})
    if heldout:
        px = held_px or {}
        hd = {f: {"pass": False, "parts": {"shaft": px.get(f, GOOD)}} for f in doc["held_out"] if px.get(f, 1) is not None}
        metrics_file.write_metrics(fit / "metrics_heldout.json", hd, {"shaft": TESTED})
    return b, doc


OBJ = {"o01_shaft": {"instances": 1}}


def check(b, newest=None):
    return pg.check(b, dict(OBJ), time.time() - 120 if newest is None else newest, 5.0)


def expect_fail(b, want, newest=None):
    ok, lines, _info = check(b, newest)
    assert not ok and any(want in ln for ln in lines), (want, lines)
    return lines


def test_known_good_spread_proof_and_held_out_pass():
    b, doc = scene()
    ok, lines, info = check(b)
    assert ok, lines
    assert info["frames"] and info["frames"].endswith("frames.json"), info
    ok, line = ss.fit_check(b, since=None, newest_mtime=time.time() - 120)
    assert ok, line                                   # the stage fit check passes the same fit


def test_known_good_few_positions_pass_without_held_out():
    b, doc = scene(c2ws=ring(n=2, step=90.0), heldout=False)
    assert doc["status"] == "few"
    ok, lines, _info = check(b)
    assert ok, lines


def test_known_bad_proof_frames_within_30_deg():
    # cam00 and cam01 are 30 deg apart in azimuth, 28.7 deg apart as rays at the part: clustered
    lines = expect_fail(scene(proof=["cam00", "cam01"])[0], "are within 28.7 deg of each other")
    assert any("row 'shaft'" in ln for ln in lines), lines
    b, doc = scene(c2ws=ring(n=4, step=5.0))           # the helper itself says narrow; the gate fails the row
    assert doc["status"] == "narrow"
    expect_fail(b, "two must be >= 30 deg apart")


def test_known_bad_proof_frame_not_solved():
    expect_fail(scene(proof=["cam00", "cam04", "nosuch"])[0], "proof frame(s) nosuch not in raw/frames.json")


def test_known_bad_proof_and_held_out_overlap_by_name():
    b, doc = scene(split_edit=lambda d: d["held_out"].append(d["proof"][0]))
    expect_fail(b, "proof and held-out frames overlap")


def test_known_bad_proof_and_held_out_share_a_camera_position():
    c2ws = dict(ring(), **pano())
    order = ["pano_v0", "pano_v1", "pano_v2"] + sorted(ring())
    b, doc = scene(c2ws=c2ws, used=order, split_edit=lambda d: d["held_out"].append("pano_v1"))
    expect_fail(b, "held-out frame pano_v1 shares a camera position with proof frame pano_v0")


def test_known_bad_held_out_evaluation_missing():
    expect_fail(scene(heldout=False)[0], "was scored only on its proof frames: no metrics_heldout.json")
    ok, line = ss.fit_check(scene(heldout=False)[0], since=None, newest_mtime=time.time() - 120)
    assert not ok and "scored only on its proof frames" in line, line


def test_known_bad_held_out_frame_above_4px():
    h = scene()[1]["held_out"][0]
    b, doc = scene(held_px={h: [5.6, 30, 0.4]})
    expect_fail(b, "held-out frame(s) above 4 px or under 10 samples in 1/7 of")
    b, doc = scene(held_px={h: [2.0, 6, 0.9]})                       # under 10 samples
    expect_fail(b, f"{h} 2 px (6 samples)")
    b, doc = scene(held_px={h: None})                                # not scored at all
    expect_fail(b, f"{h} not scored (< 10 samples)")


def test_known_bad_stale_held_out_metrics():
    b, doc = scene()
    params = b.parent.parent / "work" / "planefit" / "o01" / "shaft" / "params.json"
    future = time.time() + 60
    os.utime(params, (future, future))                                # refit after the held-out score
    expect_fail(b, "params.json: re-score the held-out frames after the last fit")
    b, doc = scene()
    # the proof fit is re-scored after the .blend save, the held-out score is not
    fit = b.parent.parent / "work" / "planefit" / "o01" / "shaft"
    hd = json.loads((fit / "metrics_heldout.json").read_text())
    hd["_written_at"] = time.time() - 300
    os.utime(fit / "params.json", (time.time() - 1000, time.time() - 1000))   # fitted long before both
    (fit / "metrics_heldout.json").write_text(json.dumps(hd), encoding="utf-8")
    expect_fail(b, "is older than the newest .blend: re-score the held-out frames", newest=time.time() - 120)


def test_known_bad_split_says_none_but_other_frames_see_the_part():
    def none(d):
        d["held_out"], d["status"] = [], "few"
    expect_fail(scene(split_edit=none, heldout=False)[0], "frames_used.json shows other frames that see the part")


def test_known_bad_held_out_score_uses_a_proof_frame():
    b, doc = scene()
    fit = b.parent.parent / "work" / "planefit" / "o01" / "shaft"
    hd = {f: {"pass": False, "parts": {"shaft": GOOD}} for f in doc["held_out"] + doc["proof"][:1]}
    metrics_file.write_metrics(fit / "metrics_heldout.json", hd, {"shaft": TESTED})
    expect_fail(b, f"metrics_heldout.json scores proof frame(s) {doc['proof'][0]}")


def test_known_bad_no_held_out_set():
    b, doc = scene()
    fit = b.parent.parent / "work" / "planefit" / "o01" / "shaft"
    (fit / "split.json").unlink()
    (fit / "frames_used.json").unlink()
    expect_fail(b, "has no held-out set")


def main():
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok    {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {name} {type(exc).__name__} {exc}")
    print("ALL PASSED" if not failed else f"FAILED: {failed}")
    return 1 if failed else 0




# --- view budget (was test_view_budget.py).
ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / '.claude' / 'skills'
sys.path.insert(0, str(SK / '360-outline-fit' / 'scripts'))
sys.path.insert(0, str(SK / '360-staged-modelling' / 'scripts'))

def _must(cond, detail):
    if not cond:
        raise AssertionError(detail)

def _ring(n_positions, per_position, radius=30.0):
    """Rig-like items: several views share one centre; positions spread around the building."""
    items = []
    for p in range(n_positions):
        ang = 2 * math.pi * p / n_positions
        c = [radius * math.cos(ang), radius * math.sin(ang), 10.0]
        for v in range(per_position):
            items.append({'name': f'p{p:03d}_v{v:02d}', 'az': math.degrees(ang), 'score': 1.0 + (p * 7 + v * 3) % 11 / 10.0, 'centre': c})
    return items

def test_constants_follow_the_derivation():
    _must(vb.SECTOR_DEG == 2 * fit_distance.MIN_ANGLE_DEG, 'sector = 2 x the angle under which two views place no line')
    _must(vb.N_SECTORS == 12 and vb.PER_SECTOR == 2 and (vb.VIEW_BUDGET == 24), vb.VIEW_BUDGET)
    _must(vb.VIEW_BUDGET - 1 >= 20, 'LIMAP n_neighbors 20')
    _must(180 // vb.SECTOR_DEG * vb.PER_SECTOR >= 4, 'LIMAP n_visible_views 4')

def test_small_list_is_unchanged():
    items = _ring(6, 4)
    _must(vb.select(items) == items, 'a list at the budget must come back unchanged')
    _must(vb.select(items[:5]) == items[:5], 'a short list must come back unchanged')

def test_dense_ring_gives_24_spread_and_stable():
    """Known-bad shape: 300 views (25 rig positions x 12 views)."""
    items = _ring(25, 12)
    a, b = (vb.select(items), vb.select(list(items)))
    _must(len(a) == 24 and [x['name'] for x in a] == [x['name'] for x in b], 'not deterministic')
    sectors = {}
    for it in a:
        sectors.setdefault(vb.sector_of(it['az']), []).append(it)
    _must(len(sectors) == 12 and all((len(v) == 2 for v in sectors.values())), {k: len(v) for k, v in sectors.items()})
    for s, picked in sectors.items():
        avail = {tuple(it['centre']) for it in items if vb.sector_of(it['az']) == s}
        if len(avail) >= 2:
            _must(picked[0]['centre'] != picked[1]['centre'], f'sector {s}: two views of one centre')
    order = [it['name'] for it in items]
    _must([order.index(x['name']) for x in a] == sorted((order.index(x['name']) for x in a)), 'caller order lost')

def test_one_sided_building_fills_from_its_sectors():
    items = [it for it in _ring(60, 2) if vb.sector_of(it['az']) in (0, 1, 2)]
    got = vb.select(items)
    _must(len(got) == 24 and {vb.sector_of(it['az']) for it in got} == {0, 1, 2}, len(got))

def test_pf_fit_small_list_matches_old_selection_and_cache_is_capped():
    import pf_fit
    rng = np.random.default_rng(3)
    FR = {}
    frames = []
    for i in range(90):
        ang = 2 * math.pi * i / 90
        c2w = np.eye(4)
        c2w[:3, 3] = [40 * math.cos(ang), 40 * math.sin(ang), 12]
        FR[f'f{i:03d}'] = {'c2w': c2w}
        frames.append({'frame': f'f{i:03d}', 'size': float(rng.uniform(400, 1200)), 'vis': float(rng.uniform(0.5, 1)), 'sharp': float(rng.uniform(60, 300)), 'az': round(math.degrees(ang), 1)})
    small = sorted(frames[:20], key=lambda o: -pf_fit.frame_score(o))
    old = sorted(frames[:20], key=lambda o: -o['sharp'] * o['vis'] * min(o['size'] / 900, 1))[:90]
    _must(pf_fit.budget_frames(small, FR, 24) == old, 'a small candidate list changed')
    ranked = sorted(frames, key=lambda o: -pf_fit.frame_score(o))
    capped = pf_fit.budget_frames(ranked, FR, 24)
    _must(len(capped) == 24, len(capped))
    _must(pf_fit.parse(['--model', 'm', '--frames', 'f', '--out-dir', 'o']).max_frames == vb.VIEW_BUDGET, 'pf_fit default must be the view budget')
    _must(pf_fit.budget_frames(ranked, FR, 90) == ranked, 'an explicit --max-frames must still win')


if __name__ == "__main__":
    sys.exit(main())
