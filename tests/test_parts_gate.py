#!/usr/bin/env python3
"""Gate checks for the universal method (spec 018): PARTS.md registry and counts, proof frames, negative words,
per-part fits (work/planefit/<id>/<part>/ included), card checks only where the object has roofed volumes.

    python tests/test_parts_gate.py

One known-good object (any kind: a body, an array of posts, a handed pair, a mirrored cap) passes; each known-bad
case changes one thing and must fail with its rule's line. Objects are given as mesh_check --json records, metrics
are written with metrics_file.write_metrics. Pure Python, no Blender.
Research note: docs/research/gate-checks-universal-method.md
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
for sub in ("360-build-factory/scripts", "360-outline-fit/scripts", "360-staged-modelling/scripts"):
    sys.path.insert(0, str(SK / sub))
import artifact_gate as ag  # noqa: E402
import mesh_check  # noqa: E402
import metrics_file  # noqa: E402
import parts_gate as pg  # noqa: E402
import stage_sessions as ss  # noqa: E402

HEAD = ("| id | noun (what a stranger calls it) | parent | family | count | symmetry | held by | proof frames | "
        "size source | status |\n|---|---|---|---|---|---|---|---|---|---|\n")
ROWS = {
    "body": "| body | block | - | prism | 1 | none | ground | f01, f05 | fit | PASS |",
    "post": "| post | post | body | array(prism) | 4 (f01, f05) | none | ground | f01, f05, f09 | fit | PASS |",
    "arm": "| arm | arm | body | prism | 2 | mirror pair | body | f02, f06 (40 deg) | ratio | PASS |",
    "cap": "| cap | cap | body | revolve | 2 | mirror | body | f03 f07 | cloud | PASS |",
}
OBJECTS = {"x01_body": {"instances": 1}, "x01_post": {"instances": 4}, "x01_arm_L": {"instances": 1},
           "x01_arm_R": {"instances": 1}, "x01_cap": {"instances": 2}}
TESTED = {"score": 1.0, "copies": 3.0, "p": 0.01, "n": 50}   # the displaced-copy test of a right model
FITS = {"body": {"f01": [2.1, 40, 0.9], "f05": [3.2, 33, 0.8]},
        "post": {"f01": [3.0, 25, 0.8], "f05": [2.4, 19, 0.9], "f09": [3.9, 12, 0.7]}}
HELD = {"body": {"f11": [2.6, 30, 0.9]}, "post": {"f12": [3.1, 21, 0.8]}}   # spec 019: frames the fit did not use


def scene(rows=None, fits=None, handoff="body: PASS, no gap in f01\npost: nothing wrong in f05, PASS\n", extra=None):
    """-> object folder <tmp>/wiki/x01 with PARTS.md, HANDOFF.md and per-part fits in work/planefit/x01/<part>/."""
    root = Path(tempfile.mkdtemp())
    b = root / "wiki" / "x01"
    (b / "qa").mkdir(parents=True)
    rows = dict(ROWS) if rows is None else rows
    (b / "PARTS.md").write_text("# x01 parts\n\n" + HEAD + "\n".join(rows.values()) + "\n", encoding="utf-8")
    (b / "HANDOFF.md").write_text(handoff, encoding="utf-8")
    for part, frames in (FITS if fits is None else fits).items():
        d = root / "work" / "planefit" / "x01" / part
        d.mkdir(parents=True)
        doc = {f: {"pass": False, "parts": {part: v}} for f, v in frames.items()}   # a part's own model: IoU fails
        metrics_file.write_metrics(d / "metrics.json", doc, {part: TESTED})
        held = HELD.get(part, {})
        split = {"schema": "frame-split/1", "part": part, "proof": sorted(frames), "held_out": sorted(held),
                 "status": "ok", "centre": [0.0, 0.0, 0.0]}
        (d / "split.json").write_text(json.dumps(split), encoding="utf-8")
        metrics_file.write_metrics(d / "metrics_heldout.json",
                                   {f: {"pass": False, "parts": {part: v}} for f, v in held.items()}, {part: TESTED})
    for rel, text in (extra or {}).items():
        (b / rel).parent.mkdir(parents=True, exist_ok=True)
        (b / rel).write_text(text, encoding="utf-8")
    return b


def run(b, objects=None, newest=None):
    return pg.check(b, dict(OBJECTS) if objects is None else objects, newest, 5.0)


def expect_fail(b, want, **kw):
    ok, lines, _info = run(b, **kw)
    assert not ok and any(want in ln for ln in lines), (want, lines)
    return lines


# ----------------------------------------------------------------------------- known-good
def test_known_good_object_passes():
    b = scene()
    ok, lines, info = run(b, newest=time.time() - 120)
    assert ok, lines
    assert info == {"rows": 4, "objects": 5, "pass_rows": 4, "warnings": [], "position_shown": True, "frames": None}, info


def test_instance_count():
    arr = SimpleNamespace(type="ARRAY", show_render=True, fit_type="FIXED_COUNT", count=4)
    mir = SimpleNamespace(type="MIRROR", show_render=True, use_axis=(True, True, False))
    off = SimpleNamespace(type="ARRAY", show_render=False, fit_type="FIXED_COUNT", count=9)
    fit = SimpleNamespace(type="ARRAY", show_render=True, fit_type="FIT_LENGTH", count=3)
    bev = SimpleNamespace(type="BEVEL", show_render=True)
    assert mesh_check.instance_count([]) == 1
    assert mesh_check.instance_count([arr]) == 4
    assert mesh_check.instance_count([mir]) == 4
    assert mesh_check.instance_count([arr, mir, bev]) == 16
    assert mesh_check.instance_count([off, bev]) == 1
    assert mesh_check.instance_count([arr, fit]) is None


def test_names_map_to_rows():
    ids = ["post", "post_cap", "arm"]
    assert pg.part_of("X01_post.001", ids, "x01") == "post"
    assert pg.part_of("x01_post_02", ids, "x01") == "post"
    assert pg.part_of("x01_post_cap", ids, "x01") == "post_cap"      # the longest row id wins
    assert pg.part_of("x01_arm_R", ids, "x01") == "arm"
    assert pg.part_of("arm_l.003", ids, "x01") == "arm"               # no id prefix is fine
    assert pg.part_of("x01_post_frame", ids, "x01") is None           # a new word is a new part


def test_negation_in_the_same_clause():
    assert pg.negative_hits("no gap at the head") == []
    assert pg.negative_hits("nothing wrong, doesn't look blocky") == []
    assert pg.negative_hits("not fixed: gap at the head") == ["gap"]
    assert pg.negative_hits("no change, gaps still there") == ["gaps"]
    assert pg.negative_hits("rail is 1 cm off") == ["off"]
    assert pg.negative_hits("offset and gapless") == []


def test_no_roofed_volumes_with_inventory_checks_parts_not_card():
    b = scene()
    (b / "structure.json").write_text(json.dumps({"schema": "structure-card/1", "parts": []}), encoding="utf-8")
    rep = gate(b)
    assert rep["checks"]["parts"] is True and rep["checks"]["card_check"] is None, rep["checks"]
    assert any("no roofed volumes" in w for w in rep["warnings"]), rep["warnings"]
    assert not [m for m in rep["missing"] if m.startswith("parts:")], rep["missing"]


def test_stage_fit_check_uses_per_part_fits():
    b = scene()
    ok, line = ss.fit_check(b, since=None, newest_mtime=time.time() - 120)
    assert ok, line                                   # no whole-model metrics.json: the per-part fits decide


def test_factory_passes_the_same_mode():
    import factory_runner as fr
    g = {"min_blends": 3, "min_qa_images": 12, "_queue": "q.md"}
    assert "--parts-check off" in fr.gate_cmd(dict(g, gate={}), "wiki/x01")
    assert "--parts-check require" in fr.gate_cmd(dict(g, gate={"parts_check": "require"}), "wiki/x01")
    tpl = json.loads((SK / "360-build-factory/templates/factory.config.json").read_text(encoding="utf-8"))
    assert tpl["gate"]["parts_check"] == "require" and "parts_check" in fr.GATE_KEYS
    assert json.dumps(tpl).count('"edge_gate_mode": "warn"') == 1


# ----------------------------------------------------------------------------- known-bad
def test_known_bad_object_without_a_row():
    expect_fail(scene(), "invented part: object 'x01_handle' has no PARTS.md row",
                objects=dict(OBJECTS, x01_handle={"instances": 1}))


def test_known_bad_count_mismatch():
    expect_fail(scene(), "row 'post' has 3 instance(s) in the model, PARTS.md count is 4",
                objects=dict(OBJECTS, x01_post={"instances": 3}))
    expect_fail(scene(), "row 'post' object 'x01_post': array count not fixed",
                objects=dict(OBJECTS, x01_post={"instances": None}))


def test_known_bad_one_proof_frame():
    rows = dict(ROWS, arm="| arm | arm | body | prism | 2 | mirror pair | body | f02 (close) | ratio | PASS |")
    expect_fail(scene(rows=rows), "row 'arm' has 1 proof frame(s); a row needs >= 2")


def test_known_bad_pass_part_with_negative_word():
    b = scene(extra={"qa/review_x01.md": "post: small gap at the top of f05\n"})
    expect_fail(b, "negative word 'gap' about PASS part 'post' in review_x01.md:1")
    b = scene(handoff="body: PASS\nopen fails: the block looks lumpy in f05\n")    # named by its noun
    expect_fail(b, "negative word 'lumpy' about PASS part 'body' in HANDOFF.md:2")


def test_known_bad_per_part_fit_above_4px():
    fits = dict(FITS, body={"f01": [2.1, 40, 0.9], "f05": [6.3, 33, 0.5]})
    expect_fail(scene(fits=fits), "part 'body' per-part fit above 4 px or under 10 samples in 1/2 frame(s)")


def test_known_bad_fit_only_in_the_per_part_folder():
    """On 6eacf5d the reader never descended into work/planefit/<id>/<part>/: the fit was not seen at all. Now it is
    read, and judged: above 4 px fails, at most 4 px passes."""
    fits = dict(FITS, body={"f01": [2.1, 40, 0.9], "f05": [5.0, 33, 0.5]})
    b = scene(fits=fits)
    part_file = b.parent.parent / "work" / "planefit" / "x01" / "body" / "metrics.json"
    assert part_file not in ss.fit_metrics_files(b)                 # the whole-model reader (old path) misses it
    assert part_file in ss.part_metrics_files(b)
    expect_fail(b, "part 'body' per-part fit above 4 px")
    ok, line = ss.fit_check(b, since=None, newest_mtime=time.time() - 120)
    assert not ok and "part 'body'" in line, line                    # the stage fit check sees it too
    assert run(scene())[0]


def test_known_bad_stale_fit_result():
    lines = expect_fail(scene(), "is older than the newest .blend", newest=time.time() + 60)
    assert any("'body'" in ln for ln in lines) and any("'post'" in ln for ln in lines), lines


def test_known_bad_no_roofed_volumes_and_no_inventory():
    b = scene()
    (b / "PARTS.md").unlink()
    (b / "structure.json").write_text(json.dumps({"schema": "structure-card/1", "parts": []}), encoding="utf-8")
    rep = gate(b)
    assert rep["checks"]["parts"] is False and rep["checks"]["card_check"] is None, rep["checks"]
    assert any("parts: no PARTS.md" in m for m in rep["missing"]), rep["missing"]
    b2 = scene()                                                      # card checks auto, no card at all: same
    (b2 / "PARTS.md").unlink()
    assert any("parts: no PARTS.md" in m for m in gate(b2)["missing"])


def test_known_bad_pass_row_without_object():
    objs = {k: v for k, v in OBJECTS.items() if k != "x01_cap"}
    expect_fail(scene(), "row 'cap' is PASS but the model has no object for it", objects=objs)


def test_known_bad_no_object_list():
    ok, lines, _info = pg.check(scene(), None, time.time() - 120, 5.0)
    assert not ok and any("no object list to check PARTS.md against" in ln for ln in lines), lines
    ok, lines, info = pg.check(scene(), None, time.time() - 120, 5.0, need_objects=False)   # the gate's auto mode
    assert ok and any("no object list" in w for w in info["warnings"]), (lines, info)


# ----------------------------------------------------------------------------- the gate wiring
def gate(b):
    """check_building with mesh_check faked: it writes OBJECTS to the --json file the gate passes."""
    blend = b / "x01_v1.blend"
    blend.write_bytes(b"BLENDER-v400" + b"\0" * 64)
    old = time.time() - 120
    os.utime(blend, (old, old))
    calls = {}

    def fake_mesh(newest, *a, json_out=None, **kw):
        Path(json_out).write_text(json.dumps({"objects": OBJECTS}), encoding="utf-8")
        return True, "mesh_check: ok", list(OBJECTS)

    def no_card(*a, **kw):
        calls["card"] = True
        return True, "card_check: PASS", []
    keep = ag.run_mesh_check, ag.run_card_check
    ag.run_mesh_check, ag.run_card_check = fake_mesh, no_card
    try:
        rep = ag.check_building(b, mesh_check=True, card_check="auto")
    finally:
        ag.run_mesh_check, ag.run_card_check = keep
    assert "card" not in calls, "card_check ran on an object with no roofed volumes"
    return rep


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:600])
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
