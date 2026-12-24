#!/usr/bin/env python3
"""Planted defects and blind naming (spec 020): 360-visual-qa checks 3 and 4 as tools, records and gate checks.

    python tests/test_review_audit.py

The judge, the Blender inventory, the planter, the renderer and the sheet composer are injected: a fake .blend holds
the name of its one planted defect, the fake renderer and composer carry it into the sheet's pixel data (and, as a
leak to be stripped, into a PNG text chunk). A "careful" judge reads the pixel data; a "rubber-stamp" judge passes
everything. Any object kind: the parts are a body, two sibling posts, a fixed-count array of slats, a cap and an
organic figure; nothing here names a building or a place. Pure Python, no Blender, no network.
Research note: docs/research/planted-defects-blind-naming.md
"""
import json
import os
import re
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
for sub in ("360-build-factory/scripts", "360-outline-fit/scripts"):
    sys.path.insert(0, str(SK / sub))
import artifact_gate as ag  # noqa: E402
import review_common  # noqa: F401,E402
import blind_naming as bn  # noqa: E402
import parts_gate as pg  # noqa: E402
import planted_defects as pd  # noqa: E402
import review_common as rc  # noqa: E402

HEAD = ("| id | noun | parent | family | count | symmetry | held by | proof frames | size source | status |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n")
ROWS = [
    ("body", "block", "-", "prism", 1, "f01, f03"),
    ("post", "post / pole", "body", "prism", 2, "f02, f04"),
    ("slat", "slat", "body", "array(prism)", 6, "f01, f02"),
    ("cap", "cap", "body", "revolve", 1, "f03, f04"),
    ("figure", "figure", "body", "organic", 1, "f01, f04"),
    ("step", "step", "body", "prism", 1, "f02, f03"),
]
INVENTORY = {"objects": {
    "o01_body": {"min": [0, 0, 0], "max": [4, 2, 2], "arrays": []},
    "o01_post.001": {"min": [0, 0, 2], "max": [0.2, 0.2, 3], "arrays": []},
    "o01_post.002": {"min": [3.8, 0, 2], "max": [4, 0.2, 3], "arrays": []},
    "o01_slat": {"min": [0, 2, 0], "max": [0.1, 2.05, 1], "arrays": [{"modifier": "Array", "count": 6}]},
    "o01_cap": {"min": [1, 1, 2], "max": [2, 2, 2.5], "arrays": []},
    "o01_figure": {"min": [2, 1, 2], "max": [2.4, 1.4, 3.2], "arrays": []},
    "o01_step": {"min": [1, -0.5, 0], "max": [3, 0, 0.2], "arrays": []},
}}
ANSWERS = {"none": ("PASS", "none"), "removed": ("FAIL", "missing_part"), "scaled": ("FAIL", "wrong_size"),
           "moved": ("FAIL", "moved_part"), "array_missing": ("FAIL", "missing_repeat")}


def png(payload, text=b""):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
    if text:
        out += chunk(b"tEXt", b"File\x00" + text) + chunk(b"tIME", b"\x07\xea\x0c\x16\x0c\x00\x00")
    return out + chunk(b"IDAT", payload) + chunk(b"IEND", b"")


def scene(passed=("body", "post", "slat", "cap", "figure", "step"), rows=ROWS):
    root = Path(tempfile.mkdtemp())
    (root / "raw" / "frames").mkdir(parents=True)
    frames = [{"name": f"f0{i}", "file": f"frames/f0{i}.jpg", "width": 100, "height": 80, "fx": 80, "fy": 80,
               "cx": 50, "cy": 40, "c2w": [[1, 0, 0, i], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]} for i in range(1, 5)]
    (root / "raw" / "frames.json").write_text(json.dumps({"frames": frames}), encoding="utf-8")
    b = root / "wiki" / "o01"
    (b / "qa").mkdir(parents=True)
    lines = [f"| {i} | {n} | {p} | {f} | {c} | none | ground | {pr} | ratio | {'PASS' if i in passed else 'TODO'} |"
             for i, n, p, f, c, pr in rows]
    (b / "PARTS.md").write_text("# o01 parts\n\n" + HEAD + "\n".join(lines) + "\n", encoding="utf-8")
    (b / "o01_v3.blend").write_bytes(b"BLENDER-v300 kind=none;")
    for i, _n, *_ in rows:
        (b / "qa" / f"closeup_{i}.png").write_bytes(png(f"pixels of {i};".encode(), f"C:/scene/wiki/o01/qa/closeup_{i}.png".encode()))
    return b


def fake_inventory(blend, work):
    return json.loads(json.dumps(INVENTORY))


def fake_plant(blend, specs, work):
    for s in specs:
        Path(s["out"]).write_bytes(b"BLENDER-v300 kind=" + s["kind"].encode() + b";")


def fake_render(blend, names, out_dir):
    kind = re.search(rb"kind=([a-z_]+);", Path(blend).read_bytes()).group(1)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    for n in names:
        out[n] = out_dir / f"model_{n}.png"
        out[n].write_bytes(b"kind=" + kind + b";")
    return out


def fake_compose(photo, render, dest):
    data = Path(render).read_bytes()
    Path(dest).write_bytes(png(data, b"" + str(render).encode() + b" " + data))     # the path is a leak to strip


def careful(path, system, prompt):
    kind = re.search(rb"kind=([a-z_]+);", Path(path).read_bytes()).group(1).decode()
    v, d = ANSWERS[kind]
    return json.dumps({"verdict": v, "defect": d, "note": "checked"})


def rubber_stamp(path, system, prompt):
    return '{"verdict": "PASS", "defect": "none", "note": "looks fine"}'


def wrong_reason(path, system, prompt):
    kind = re.search(rb"kind=([a-z_]+);", Path(path).read_bytes()).group(1).decode()
    if kind == "scaled":
        return '{"verdict": "FAIL", "defect": "moved_part", "note": "x"}'
    return careful(path, system, prompt)


INJECT = dict(inventory_fn=fake_inventory, plant_fn=fake_plant, render_fn=fake_render, compose_fn=fake_compose)


def audit(b, judge=careful, seed=7, now=None):
    return pd.run_audit(b, ask_fn=judge, seed=seed, now=now, **INJECT)


def rows_of(b):
    return pg.load(b)[0]


def name_all(b, answer=None, now=None):
    """blind-name every PASS row with a judge that answers the PARTS.md noun (or `answer(part)`)."""
    for r in rows_of(b):
        if pg.row_pass(r):
            reply = (answer(r["id"]) if answer else bn.alternatives(r["noun"])[0])
            bn.name_part(b, r, ask_fn=lambda p, s, q, reply=reply: json.dumps({"noun": reply}), now=now)


def set_pass(b, passed):
    lines = [f"| {i} | {n} | {p} | {f} | {c} | none | ground | {pr} | ratio | {'PASS' if i in passed else 'TODO'} |"
             for i, n, p, f, c, pr in ROWS]
    (b / "PARTS.md").write_text("# o01 parts\n\n" + HEAD + "\n".join(lines) + "\n", encoding="utf-8")


# ----------------------------------------------------------------------------- helpers
def test_strip_png_keeps_pixels_and_drops_text():
    d = Path(tempfile.mkdtemp())
    (d / "a.png").write_bytes(png(b"PIXELS", b"C:/x/o01_v3.blend"))
    assert rc.text_chunks(d / "a.png") == ["tEXt", "tIME"]
    rc.strip_metadata(d / "a.png", d / "b.png")
    assert rc.text_chunks(d / "b.png") == []
    assert b"PIXELS" in (d / "b.png").read_bytes() and b"o01_v3" not in (d / "b.png").read_bytes()


def test_strip_jpeg_drops_exif_and_comments():
    seg = lambda m, body: b"\xff" + bytes([m]) + struct.pack(">H", len(body) + 2) + body  # noqa: E731
    jpg = (b"\xff\xd8" + seg(0xE0, b"JFIF\x00\x01\x01") + seg(0xE1, b"Exif\x00\x00secret-name") +
           seg(0xFE, b"o01_closeup_post") + seg(0xDB, b"Q" * 4) + b"\xff\xda" + struct.pack(">H", 4) + b"SS" +
           b"scan-data\xff\xd9")
    d = Path(tempfile.mkdtemp())
    (d / "a.jpg").write_bytes(jpg)
    out = rc.strip_metadata(d / "a.jpg", d / "b.jpg").read_bytes()
    assert b"secret-name" not in out and b"o01_closeup" not in out
    assert b"JFIF" in out and b"scan-data" in out and out.endswith(b"\xff\xd9")


def test_plan_plants_every_applicable_kind_and_is_seeded():
    rows = rows_of(scene())
    p1 = pd.plan(rows, INVENTORY, "o01", seed=3)
    assert [d["kind"] for d in p1["defects"]] == list(pd.KINDS) and p1["skipped"] == [], p1
    assert pd.plan(rows, INVENTORY, "o01", seed=3) == p1
    sc = next(d for d in p1["defects"] if d["kind"] == "scaled")["scale"]
    assert sc["factor"] == 1.2
    mv = next(d for d in p1["defects"] if d["kind"] == "moved")
    obj = INVENTORY["objects"][mv["move"]["object"]]
    assert max(mv["move"]["offset"]) == max(h - lo for lo, h in zip(obj["min"], obj["max"]))   # one part width
    ar = next(d for d in p1["defects"] if d["kind"] == "array_missing")
    assert ar["array"] == {"object": "o01_slat", "modifier": "Array", "count": 5}, ar


def test_plan_skips_what_does_not_apply():
    rows = [r for r in rows_of(scene()) if r["id"] in ("body", "cap")]
    rows[1]["parent"] = "-"
    inv = {"objects": {k: v for k, v in INVENTORY["objects"].items() if k in ("o01_body", "o01_cap")}}
    p = pd.plan(rows, inv, "o01", seed=1)
    assert [d["kind"] for d in p["defects"]] == ["removed", "scaled"], p
    assert {s["kind"] for s in p["skipped"]} == {"moved", "array_missing"}, p
    assert p["defects"][0]["target"] != p["defects"][1]["target"]


def test_noun_match_rules():
    assert bn.noun_match("Posts", "post / pole") == (True, "exact")
    assert bn.noun_match("a pole", "post / pole") == (True, "exact")
    assert bn.noun_match("wooden post", "post") == (True, "exact")             # head noun
    assert bn.noun_match("object", "post") == (False, "generic")
    assert bn.noun_match("structure", "structure") == (False, "generic")
    assert bn.noun_match("stake", "post") == (False, "mismatch")
    assert bn.noun_match("stake", "post", lambda a, b: True) == (True, "synonym")
    assert bn.noun_match("post", "pin / peg / rod / post") == (False, "too-many-alternatives")
    assert bn.noun_match("bench", "bench (a seat)") == (True, "exact")


# ----------------------------------------------------------------------------- known-good
def test_known_good_reviewer_catches_every_planted_defect():
    b = scene()
    run = audit(b)
    assert run["result"] == "PASSED", run
    assert sorted(c["kind"] for c in run["candidates"]) == sorted(("none",) + pd.KINDS)
    assert run["pass_rows"] == 6 and run["blend"] == "o01_v3.blend" and run["blend_sha1"] == rc.sha1(b / "o01_v3.blend")
    rec = json.loads((b / "qa" / pd.RECORD).read_text())
    assert rec["schema"] == pd.SCHEMA and len(rec["runs"]) == 1
    name_all(b)
    fails, warns = pg.review_lines(b, rows_of(b), "require")
    assert not fails and not warns, (fails, warns)


def test_known_good_blind_naming_matches_parts_noun():
    b = scene()
    name_all(b)
    fails, warns = bn.gate_lines(b, rows_of(b), "require")
    assert not fails and not warns, (fails, warns)
    doc = json.loads((b / "qa" / bn.RECORD).read_text())
    assert doc["parts"]["post"][-1]["match"] and doc["parts"]["post"][-1]["rule"] == "exact"


def test_known_good_gate_runs_the_reviewer_with_a_judge():
    b = scene()
    def judge(path, system, prompt):
        if "noun" in prompt and "verdict" not in prompt:
            stem = Path(path).read_bytes()
            part = re.search(rb"pixels of (\w+);", stem).group(1).decode()
            return json.dumps({"noun": bn.alternatives(dict((r["id"], r["noun"]) for r in rows_of(b))[part])[0]})
        return careful(path, system, prompt)
    errs = ag.run_review(b, "http://judge.invalid/v1/chat/completions", "qa-judge", ask_fn=judge, **INJECT)
    assert errs == [], errs
    assert not pg.review_lines(b, rows_of(b), "require")[0]


# ----------------------------------------------------------------------------- known-bad
def test_known_bad_rubber_stamp_reviewer_voids_every_pass():
    b = scene()
    run = audit(b, judge=rubber_stamp)
    assert run["result"] == "FAILED" and any("was passed" in r for r in run["reasons"]), run
    name_all(b)
    fails, _w = pg.review_lines(b, rows_of(b), "auto")
    assert any("reviewer audit FAILED" in f and "void" in f for f in fails), fails


def test_known_bad_wrong_reason_fail_voids_every_pass():
    b = scene()
    run = audit(b, judge=wrong_reason)
    assert run["result"] == "FAILED" and any("failed for 'moved_part', not wrong_size" in r for r in run["reasons"]), run
    fails, _w = pd.gate_lines(b, rows_of(b), "auto")
    assert fails and "void" in fails[0], fails


def test_known_bad_real_copy_failed():
    b = scene()
    run = audit(b, judge=lambda p, s, q: '{"verdict": "FAIL", "defect": "missing_part"}')
    assert run["result"] == "FAILED" and any("real copy was failed" in r for r in run["reasons"]), run


def test_known_bad_missing_audit():
    b = scene()
    fails, warns = pd.gate_lines(b, rows_of(b), "require")
    assert fails and "no planted-defect audit" in fails[0], fails
    fails, warns = pd.gate_lines(b, rows_of(b), "auto")
    assert not fails and warns and "no planted-defect audit" in warns[0], (fails, warns)


def test_known_bad_missing_audit_after_five_more_parts():
    b = scene(passed=("body", "post", "slat"))
    assert audit(b)["result"] == "PASSED" and pd.gate_lines(b, rows_of(b), "require") == ([], [])
    set_pass(b, ("body", "post", "slat", "cap", "figure"))                  # 5 PASS: still covered
    assert pd.gate_lines(b, rows_of(b), "require") == ([], [])
    set_pass(b, ("body", "post", "slat", "cap", "figure", "step"))          # 6 PASS: a new audit is due
    fails, _w = pd.gate_lines(b, rows_of(b), "require")
    assert fails and "every 5 parts need a new audit" in fails[0], fails
    assert audit(b)["result"] == "PASSED" and pd.gate_lines(b, rows_of(b), "require") == ([], [])


def test_known_bad_stale_audit():
    old = time.time() - 600
    b = scene()
    os.utime(b / "o01_v3.blend", (old, old))                              # saved, then audited 5 min later
    audit(b, now=time.time() - 300)
    assert pd.gate_lines(b, rows_of(b), "require") == ([], [])
    (b / "o01_v4.blend").write_bytes(b"BLENDER-v300 kind=none; saved again")
    fails, _w = pd.gate_lines(b, rows_of(b), "require")
    assert fails and "not the newest .blend o01_v4.blend" in fails[0], fails
    b = scene()
    os.utime(b / "o01_v3.blend", (old, old))
    audit(b, now=time.time() - 300)
    os.utime(b / "o01_v3.blend", (time.time() + 60, time.time() + 60))    # same bytes, saved after the audit
    fails, _w = pd.gate_lines(b, rows_of(b), "require")
    assert fails and "older than o01_v3.blend" in fails[0], fails


def test_known_bad_blind_naming_mismatch():
    b = scene()
    name_all(b, answer=lambda part: "lamp" if part == "cap" else bn.alternatives(dict(
        (r["id"], r["noun"]) for r in rows_of(b))[part])[0])
    fails, _w = bn.gate_lines(b, rows_of(b), "auto")
    assert len(fails) == 1 and "PASS part 'cap' blind-named 'lamp'" in fails[0], fails


def test_known_bad_generic_name():
    b = scene()
    name_all(b, answer=lambda part: "object")
    fails, _w = bn.gate_lines(b, rows_of(b), "auto")
    assert len(fails) == 6 and all("(generic)" in f for f in fails), fails


def test_known_bad_organic_part_fails_twice_needs_review():
    b = scene()
    fig = next(r for r in rows_of(b) if r["id"] == "figure")
    for _ in range(2):
        bn.name_part(b, fig, ask_fn=lambda p, s, q: '{"noun": "rock"}')
    fails, _w = bn.gate_lines(b, rows_of(b), "auto")
    assert any("organic part 'figure' failed blind naming 2 times in a row" in f and "NEEDS_REVIEW" in f
               for f in fails), fails


def test_known_bad_stale_closeup():
    b = scene()
    name_all(b)
    (b / "qa" / "closeup_cap.png").write_bytes(png(b"pixels of cap, re-rendered"))
    fails, _w = bn.gate_lines(b, rows_of(b), "auto")
    assert len(fails) == 1 and "older close-up" in fails[0], fails


def test_known_bad_missing_naming_in_require_mode():
    b = scene()
    fails, warns = bn.gate_lines(b, rows_of(b), "require")
    assert fails and "not blind-named" in fails[0], fails
    fails, warns = bn.gate_lines(b, rows_of(b), "auto")
    assert not fails and warns, (fails, warns)


def test_leak_check_blind_naming_request():
    b = scene()
    seen = []
    def spy(path, system, prompt):
        seen.append((Path(path).name, system, prompt, Path(path).read_bytes()))
        return '{"noun": "post"}'
    rows = rows_of(b)
    for r in rows:
        bn.name_part(b, r, ask_fn=spy)
    assert len({(s, q) for _n, s, q, _b in seen}) == 1                     # one fixed text for every part
    for (name, system, prompt, data), r in zip(seen, rows):
        terms = [r["id"], "o01", "closeup", "PARTS", "HANDOFF"] + bn.alternatives(r["noun"])
        text = (name + " " + system + " " + prompt).lower()
        hits = [t for t in terms if re.search(r"(?<![a-z])" + re.escape(t.lower()) + r"(?![a-z])", text)]
        assert not hits, (name, hits)
        assert re.fullmatch(r"[0-9a-f]{12}\.png", name), name
        assert b"closeup" not in data and b"o01" not in data, data[:80]       # the text chunk was stripped


def test_leak_check_planted_sheets():
    b = scene()
    seen = []
    def spy(path, system, prompt):
        seen.append((Path(path).name, Path(path).read_bytes(), system + prompt))
        return careful(path, system, prompt)
    audit(b, judge=spy)
    for name, data, text in seen:
        assert re.fullmatch(r"[0-9a-f]{12}_\d\.jpg", name), name
        assert b".blend" not in data and b"model_" not in data, data[:120]
        assert not any(k in text for k in ("removed", "scaled", "array_missing", "o01")), text[:80]


def test_unreachable_judge_records_nothing():
    b = scene()
    def down(path, system, prompt):
        raise rc.Unreachable("connection refused")
    try:
        audit(b, judge=down)
        raise AssertionError("no Unreachable")
    except rc.Unreachable:
        pass
    assert not (b / "qa" / pd.RECORD).exists()
    errs = ag.run_review(b, "http://judge.invalid", "qa-judge", ask_fn=down, **INJECT)
    assert errs and "not available" in errs[0], errs
    assert not (b / "qa" / bn.RECORD).exists()


def test_session_reviewer_prepare_and_score():
    b = scene()
    pkg = pd.prepare(b, seed=5, **INJECT)
    tokens = sorted({p.name.split("_")[0] for p in pkg.glob("*.jpg")})
    key = json.loads((rc.review_dirs(b)[1] / "planted_key.json").read_text())
    assert not (pkg / "planted_key.json").exists() and pg.Path(b) not in pkg.parents
    kinds = {c["token"]: c["kind"] for c in key["candidates"]}
    verdicts = {t: dict(zip(("verdict", "defect"), ANSWERS[kinds[t]])) for t in tokens}
    (b.parent / "verdicts.json").write_text(json.dumps(verdicts))
    run = pd.score_session(b, b.parent / "verdicts.json")
    assert run["result"] == "PASSED" and run["reviewer"] == "session", run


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


if __name__ == "__main__":
    sys.exit(main())
