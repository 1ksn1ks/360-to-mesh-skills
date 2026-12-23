#!/usr/bin/env python3
"""Detail levels (low | high): presets, precedence, factory wiring, gate, dry-run - offline, no Blender.

    python tests/test_detail_levels.py         # exit 0 = pass   (also runs under pytest)

Scene: a copy of the committed example with a queue that has a `detail` column: b01 = high (the example building,
which passes the gate at low), b02 = empty, b03 = an unknown value, b04 = low. A fake "blender" prints a chosen
mesh_check triangle count, so the high-detail triangle warning is tested without Blender.
Checks: queue cell > --detail-level > config > low; unknown values warn and fall back; high = 60k / 6 versions /
24 QA images / --strict / mesh_check / 4x time / 90 min repair, low = the config unchanged; the config is never
mutated; builder prompt + gate command carry the level; the runner's gate check finds the row's level by itself;
a pass-2 claim (which gates while holding the queue lock) does not deadlock; artifact_gate --detail-level fills
only untyped options; < 15k triangles at high is a warning, never a fail; --dry-run prints every row's level.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
GATE = SCRIPTS / "artifact_gate.py"
RUNNER = SCRIPTS / "factory_runner.py"
TEMPLATE = ROOT / ".claude" / "skills" / "360-build-factory" / "templates" / "factory.config.json"
EXAMPLE = ROOT / "examples" / "synthetic_scene" / "scene"
sys.path.insert(0, str(SCRIPTS))
import detail_levels as dl  # noqa: E402
import factory_runner as fr  # noqa: E402

QUEUE = """# Queue

| # | id | name | kind | quality | photos | detail | status |
|---|----|------|------|---------|--------|--------|--------|
| 1 | b01 | gable house | house | synthetic | 3 | High | DONE |
| 2 | b02 | shed | shed | synthetic | 3 |  | todo |
| 3 | b03 | barn | barn | synthetic | 3 | Medium | todo |
| 4 | b04 | garage | garage | synthetic | 3 | low | todo |
"""


def scene(tmp, b01_detail="High", tris=9000):
    """example scene + detail queue; the config's gate Blender is a fake mesh_check reporting `tris` triangles, so
    the tests hold whether the template has mesh_check on or off. b01 also gets a passing outline-fit result where
    pf_fit writes it (work/planefit/b01/metrics.json), so the tests hold whether the template's require_fit_pass
    is on or off (docs/research/detail-levels-systemexit.md). b01 also gets a one-row PARTS.md that the fake
    mesh_check's object list matches, so they hold whether the template's parts_check is on or off
    (docs/research/gate-checks-universal-method.md)."""
    s = Path(tmp) / "scene"
    shutil.copytree(EXAMPLE, s)
    (s / "wiki" / "index.md").write_text(QUEUE.replace("| 3 | High |", f"| 3 | {b01_detail} |"), encoding="utf-8")
    exe = json.dumps(str(fake_blender(tmp, tris)))
    cfg_text = TEMPLATE.read_text(encoding="utf-8").replace('"blender": null', f'"blender": {exe}')
    cfg_text = cfg_text.replace('"colour_check": true', '"colour_check": false')   # no photos to measure here
    (s / "factory.config.json").write_text(cfg_text, encoding="utf-8")
    fit = s / "work" / "planefit" / "b01"
    fit.mkdir(parents=True, exist_ok=True)
    frames = {f"f{i:04d}": {"edge_med": 1.5, "iou": 0.95, "pass": True} for i in (1, 2, 3)}
    frames["_displaced"] = {"all": {"score": 1.0, "copies": 3.0, "p": 0.01, "n": 50}}
    (fit / "metrics.json").write_text(json.dumps(frames, indent=1), encoding="utf-8")
    (s / "wiki" / "b01" / "PARTS.md").write_text(
        "| id | noun | parent | family | count | symmetry | held by | proof frames | size source | status |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
        "| mass | main mass | - | prism | 1 | none | ground | f0001, f0002 | cloud | PASS |\n", encoding="utf-8")
    return s


def template_requires_fit_pass():
    return bool(json.loads(TEMPLATE.read_text(encoding="utf-8")).get("gate", {}).get("require_fit_pass"))


def fake_blender(tmp, tris):
    """an executable that answers like mesh_check.py with `tris` triangles and exit 0 (and its --json object list)."""
    py = Path(tmp) / "fake_blender.py"
    py.write_text("import json, sys\n"
                  "a = sys.argv\n"
                  "if '--json' in a:\n"
                  "    open(a[a.index('--json') + 1], 'w').write(json.dumps({'objects': {'b01_mass': {'instances': 1}}}))\n"
                  "print('mesh_check: whole file, 3 meshes, triangles=%d (max 60000, after modifiers)')\n"
                  "print('mesh_check: PASS')\n" % tris, encoding="utf-8")
    if os.name == "nt":
        exe = Path(tmp) / "fake_blender.cmd"
        exe.write_text(f'@"{sys.executable}" "{py}" %*\r\n', encoding="utf-8")
    else:
        exe = Path(tmp) / "fake_blender.sh"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py}" "$@"\n', encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


def gate(bdir, *extra):
    r = subprocess.run([sys.executable, str(GATE), str(bdir), *map(str, extra)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def rows(cfg):
    return {r["id"]: r for r in fr.Queue(cfg["_queue"]).rows()}


# ----------------------------------------------------------------------------- tests
def test_presets_and_precedence():
    base = {"min_blends": 3, "min_qa_images": 12, "timeout_sec": 5400, "repair_timeout_sec": 2400,
            "gate": {"max_tris": 15000, "strict": False, "mesh_check": False}}
    assert dl.level_for({"detail": " HIGH "}, base) == ("high", None)
    assert dl.level_for({"detail": ""}, base) == ("low", None)
    assert dl.level_for({"detail": ""}, dict(base, detail_level="high")) == ("high", None)      # run default fills
    assert dl.level_for({"detail": "low"}, dict(base, detail_level="high")) == ("low", None)    # the cell wins
    assert dl.level_for({"detail level": "high"}, base)[0] == "high"                           # header variant
    lv, note = dl.level_for({"id": "b03", "detail": "Medium"}, dict(base, detail_level="high"))
    assert lv == "high" and "unknown detail level 'Medium'" in note
    snapshot = repr(base)
    hi = dl.row_config(base, {"detail": "high"})
    lo = dl.row_config(base, {"detail": "low"})
    assert repr(base) == snapshot, "row_config must not mutate the config"
    assert (hi["gate"]["max_tris"], hi["min_blends"], hi["min_qa_images"], hi["gate"]["strict"],
            hi["gate"]["mesh_check"], hi["repair_timeout_sec"]) == (60000, 6, 24, True, True, 5400), hi
    assert dl.timeout(hi, 5400) == 21600 and dl.timeout(lo, 5400) == 5400
    assert all(lo[k] == base[k] for k in ("min_blends", "min_qa_images", "repair_timeout_sec")) and lo["gate"] == base["gate"]
    floor = dl.row_config(dict(base, min_qa_images=30), {"detail": "high"})
    assert floor["min_qa_images"] == 30, "a preset minimum is a floor, never lowers the config"
    tuned = dl.row_config(dict(base, detail_levels={"high": {"max_tris": 40000, "min_qa_images": 20}}), {"detail": "high"})
    assert tuned["gate"]["max_tris"] == 40000 and tuned["min_qa_images"] == 20 and tuned["min_blends"] == 6
    assert dl.triangle_warning("mesh_check: x, triangles=9000 (max 60000)", 15000)
    assert dl.triangle_warning("mesh_check: x, triangles=15000 (max 60000)", 15000) is None
    assert dl.triangle_warning("mesh_check: x, triangles=9000", None) is None


def test_prompt_and_gate_command():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = fr.load_config(scene(tmp) / "factory.config.json")
        q, w = rows(cfg), cfg["_workers"][0]
        hp = fr.build_prompt(cfg, w, q["b01"], False)
        assert "detail: high" in hp and "<= 60000 triangles" in hp and "DETAIL LEVEL: high" in hp, hp[:400]
        assert "--min-blends 6 --min-qa 24 --strict" in hp and "--mesh-check" in hp and "--max-tris 60000" in hp
        assert "Never photo-projected or baked textures" in hp and "<= 15000 triangles" not in hp
        lp = fr.build_prompt(cfg, w, q["b02"], False)
        assert "detail: low" in lp and "<= 15000 triangles" in lp and "DETAIL LEVEL: low" in lp
        assert "--min-blends 3 --min-qa 12" in lp and "--strict" not in lp and "--max-tris 60000" not in lp
        assert "Never photo-projected or baked textures" in lp
        assert "_detail_level" not in cfg, "build_prompt must not change the shared config"


def test_runner_gate_check_is_level_aware():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = fr.load_config(scene(tmp) / "factory.config.json")
        b01 = cfg["_wiki"] / "b01"
        rep = fr.gate_check(cfg, b01)                          # queue says High for b01
        miss = " | ".join(rep["missing"])
        assert not rep["ok"] and rep["detail_level"] == "high", rep
        assert "at least 6 distinct" in miss and "at least 24 distinct" in miss, miss
        assert rep["checks"]["mesh_check"] is True and any("only 9000 triangles" in w for w in rep["warnings"]), rep
    with tempfile.TemporaryDirectory() as tmp:
        cfg = fr.load_config(scene(tmp, b01_detail="") / "factory.config.json")
        rep = fr.gate_check(cfg, cfg["_wiki"] / "b01")         # empty cell -> config default low -> passes
        assert rep["ok"] and rep["detail_level"] == "low", rep["missing"]
        # the fit check ran (or is off) as the template says: the passing fixture, not a skipped check, made it pass
        assert rep["checks"]["fit_pass"] is (True if template_requires_fit_pass() else None), rep["checks"]
        cfg["detail_level"] = "high"                           # what --detail-level high does
        assert fr.gate_check(cfg, cfg["_wiki"] / "b01")["detail_level"] == "high"


def test_pass2_claim_does_not_deadlock():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = fr.load_config(scene(tmp) / "factory.config.json")
        out = {}

        def claim():
            out["res"] = fr.Queue(cfg["_queue"]).claim(cfg["_workers"][0], cfg, {"synthetic"}, set(), True, dry=True)
        t = threading.Thread(target=claim, daemon=True)
        t.start()
        t.join(60)
        assert not t.is_alive(), "pass-2 claim hung (gate check re-took the queue lock)"
        row, _lease = out["res"]
        assert row and row["id"] == "b01" and row["gate_before"]["detail_level"] == "high", row


def test_artifact_gate_cli():
    with tempfile.TemporaryDirectory() as tmp:
        b = scene(tmp) / "wiki" / "b01"
        assert gate(b)[0] == 0 and gate(b, "--detail-level", "low")[0] == 0
        rc, out = gate(b, "--detail-level", "high", "--blender", "no-such-blender-exe")
        assert rc == 1 and "at least 6 distinct" in out and "at least 24 distinct" in out and "Blender not found" in out, out
        rc, out = gate(b, "--detail-level", "high", "--min-blends", "3", "--min-qa=12", "--blender", "no-such-blender-exe")
        assert rc == 1 and "at least 6" not in out and "at least 24" not in out and "Blender not found" in out, out
        exe = fake_blender(tmp, 9000)
        rc, out = gate(b, "--detail-level", "high", "--min-blends", "3", "--min-qa", "12", "--blender", exe)
        assert rc == 0 and "only 9000 triangles (< 15000)" in out and "[x] mesh_check" in out, out
        exe = fake_blender(tmp, 22000)
        rc, out = gate(b, "--detail-level", "high", "--min-blends", "3", "--min-qa", "12", "--blender", exe)
        assert rc == 0 and "triangles (<" not in out, out
        rc, out = gate(b, "--mesh-check", "--blender", fake_blender(tmp, 9000))
        assert rc == 0 and "triangles (<" not in out, "no high-detail warning without --detail-level high"


def test_dry_run_prints_levels():
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = scene(tmp) / "factory.config.json"
        for extra, b02 in (([], "low"), (["--detail-level", "high"], "high")):
            r = subprocess.run([sys.executable, str(RUNNER), "--config", str(cfg_path), "--dry-run", *extra],
                               capture_output=True, text=True)
            out = r.stdout + r.stderr
            lines = {ln.split()[0]: ln for ln in out.splitlines() if ln.strip().startswith("b0")}
            assert r.returncode == 0, out
            assert "detail=high" in lines["b01"] and f"detail={b02}" in lines["b02"], out
            assert "detail=low" in lines["b04"], "the queue cell wins over --detail-level"
            assert "WARNING b03: unknown detail level 'Medium'" in lines["b03"], out


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        try:
            t()
            print(f"  ok    {t.__name__}", flush=True)
        except Exception as exc:          # noqa: BLE001
            fails += 1
            print(f"  FAIL  {t.__name__}: {exc.__class__.__name__}: {str(exc)[:1500]}", flush=True)
    print(f"\n{'FAILED: ' + str(fails) if fails else 'ALL PASSED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
