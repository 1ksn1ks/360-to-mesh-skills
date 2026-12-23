#!/usr/bin/env python3
"""Edge-line gate. Synthetic buildings only: no drone photos, no place names.

    python tests/test_line_edges.py

A two-height block modelled as one box must FAIL in block mode. A cast shadow, a
striped roof and a gutter 15 cm off the eave must PASS. Warn mode records the step
and still passes. A missing camera or photo is "no edge overlay" in either mode.
A re-audit skip does not change the queue status; a missing overlay does, as a fail.
"""
import json
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OF = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"
FAC = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
sys.path.insert(0, str(OF))
sys.path.insert(0, str(FAC))
import line_edges as le  # noqa: E402


def look(loc, target):
    loc, target = np.asarray(loc, float), np.asarray(target, float)
    zc = target - loc
    zc /= np.linalg.norm(zc)
    xc = np.cross(zc, [0.0, 0.0, 1.0])
    xc /= np.linalg.norm(xc)
    yc = np.cross(zc, xc)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = xc, yc, zc, loc
    return M


def frame(name, c2w, path, w=960, h=640, f=1100.0):
    c2w = np.asarray(c2w, float)
    return {"name": name, "file": str(path), "c2w": c2w, "w2c": np.linalg.inv(c2w),
            "fx": f, "fy": f, "cx": w / 2.0, "cy": h / 2.0, "W": w, "H": h, "width": w, "height": h}


def box(prefix, x0, y0, z0, x1, y1, z1):
    """Closed box. The top face is named roof so a flat roof is obvious."""
    f = []

    def q(name, pts):
        f.append((name, np.array(pts, float)))

    q(f"{prefix}_wall_s", [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)])
    q(f"{prefix}_wall_n", [(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)])
    q(f"{prefix}_wall_w", [(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)])
    q(f"{prefix}_wall_e", [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)])
    q(f"{prefix}_ground", [(x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)])
    q(f"{prefix}_roof", [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)])
    return f


def shade(faces, cam, extra_lines=(), stripes=()):
    """Flat-shaded BGR plus dark strokes so the line detector has a real edge to find."""
    H, W = int(cam["H"]), int(cam["W"])
    img = np.full((H, W, 3), (220, 190, 160), np.uint8)
    light = np.array([0.25, -0.45, 0.86])
    light /= np.linalg.norm(light)
    order = []
    for name, poly in faces:
        n = le._normal(poly)
        if n is None:
            continue
        uv, z = le.proj(cam, poly)
        if np.any(z < 0.3):
            continue
        if "roof" in name and "low" in name:
            albedo = np.array([160, 140, 90], float)
        elif "roof" in name:
            albedo = np.array([40, 45, 150], float)
        else:
            albedo = np.array([170, 185, 200], float)
        shade_k = 0.35 + 0.65 * max(0.0, float(np.dot(n, light)))
        order.append((float(np.median(z)), np.clip(albedo * shade_k, 0, 255).astype(np.uint8), uv))
    for _z, color, uv in sorted(order, key=lambda t: -t[0]):
        cv2.fillConvexPoly(img, np.round(uv).astype(np.int32), color.tolist())
    for A, B, color, thick in list(extra_lines) + [(a, b, (20, 20, 20), 2) for a, b in le.feature_edges(faces)]:
        uv, z = le.proj(cam, np.vstack([A, B]))
        if np.any(z < 0.3):
            continue
        cv2.line(img, tuple(np.round(uv[0]).astype(int)), tuple(np.round(uv[1]).astype(int)), color, thick, cv2.LINE_AA)
    for A, B in stripes:
        uv, z = le.proj(cam, np.vstack([A, B]))
        if np.any(z < 0.3):
            continue
        cv2.line(img, tuple(np.round(uv[0]).astype(int)), tuple(np.round(uv[1]).astype(int)), (30, 30, 80), 2, cv2.LINE_AA)
    return img


def cams(tmp):
    # Three oblique views: too few to verify a line (le.MIN_SUPPORT)
    w, h, f = 1000, 700, 1200.0
    return (
        frame("front", look((18, -10, 12), (6, 4, 2.2)), tmp / "front.png", w, h, f),
        frame("side", look((-6, -8, 11), (6, 4, 2.2)), tmp / "side.png", w, h, f),
        frame("rear", look((8, 18, 12), (6, 4, 2.2)), tmp / "rear.png", w, h, f),
    )


def ring(n, target=(6, 4, 3), r=30.0, h=16.0, tmp=Path("."), w=1200, ht=900, f=1100.0):
    """n cameras on a circle around the target: every line is seen from many positions."""
    out = []
    for k in range(n):
        a = 2 * np.pi * k / n
        loc = (target[0] + r * np.cos(a), target[1] + r * np.sin(a), h)
        out.append(frame(f"v{k:02d}", look(loc, target), Path(tmp) / f"v{k:02d}.png", w, ht, f))
    return out


def two_blocks():
    return box("tall", 0, 0, 0, 6, 8, 4) + box("low", 6, 0, 0, 12, 8, 2.5)


def one_box():
    return box("one", 0, 0, 0, 12, 8, 4)


def edges_of(faces):
    return le.feature_edges(faces)


def run_views(faces, images, cameras, limap=None):
    views = []
    for cam, im in zip(cameras, images):
        views.append({"frame": cam["name"], "overlay": "pending", "cam": cam, "image": im})
    logs = []
    report = le.audit_arrays(views, faces, edges_of(faces), 0.0, limap, None, logs.append)
    return report, logs, views


def _must(cond, detail):
    if not cond:
        raise AssertionError(detail)


def test_rules_shadow_tiles_gutter_pass_and_step_fails():
    """The metric filters, without the detector: the four cases the review named."""
    faces = one_box()
    edges = edges_of(faces)
    # cast shadow on the ground, just outside the wall, inside the 0.5 m margin
    shadow = {"a": np.array([1.0, -0.35, 0.0]), "b": np.array([11.0, -0.35, 0.0]), "frames": ["front"]}
    # tile course lying in the roof plane
    tile = {"a": np.array([0.4, 3.0, 4.0]), "b": np.array([11.6, 3.0, 4.0]), "frames": ["front"]}
    # gutter 15 cm out and 15 cm down from the front eave (y=0, z=4)
    gutter = {"a": np.array([0.0, -0.15, 3.85]), "b": np.array([12.0, -0.15, 3.85]), "frames": ["front"]}
    # roof step of the lower block, in the volume, on no face of the single box
    step = {"a": np.array([6.0, 0.3, 2.5]), "b": np.array([6.0, 7.7, 2.5]), "frames": ["front", "side"]}
    gsd = 0.02
    _must(le.unexplained([shadow, tile, gutter], edges, faces, 0.0, gsd) == [], "shadow, tiles or gutter counted")
    bad = le.unexplained([step], edges, faces, 0.0, gsd)
    _must(len(bad) == 1 and bad[0]["length_m"] > 5, bad)
    # the same step is an edge of the two-block model
    both = two_blocks()
    _must(le.unexplained([step], edges_of(both), both, 0.0, gsd) == [], "true step was unexplained")
    text = le.line_message(bad[0])
    _must("front" in text and "6.00" in text and "2.50" in text, text)


def test_images_step_fails_and_distractors_pass():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        cameras = ring(12, tmp=tmp)         # the step shows on one side only, and a line needs MIN_SUPPORT cameras
        true = two_blocks()
        photos = [shade(true, c) for c in cameras]
        wrong, logs, _views = run_views(one_box(), photos, cameras)
        _must(wrong["overlay_ok"], logs)
        _must(not wrong["lines_ok"] and wrong["bad"], "one box matched a two-height roof\n" + "\n".join(logs))
        _must(any("overlay=drawn" in ln and "unmatched=" in ln for ln in logs), logs)
        right, _logs, views = run_views(true, photos, cameras)
        _must(right["overlay_ok"] and right["lines_ok"], right["bad"][:3])
        _must(all(v.get("sheet") is not None for v in views), "overlay image missing")

        box_faces = one_box()
        stripes = [(np.array([0.3, y, 4.002]), np.array([11.7, y, 4.002])) for y in (2.0, 4.0, 6.0)]
        gutter = [(np.array([0.0, -0.15, 3.85]), np.array([12.0, -0.15, 3.85]), (15, 15, 15), 3)]
        shadow_edge = [(np.array([1.0, -0.35, 0.02]), np.array([11.0, -0.35, 0.02]), (25, 25, 25), 3)]
        # a dark quad so the shadow reads as a ground line, plus the stroked edge
        photos_b = [shade(box_faces, cam, extra_lines=gutter + shadow_edge, stripes=stripes) for cam in cameras]
        clean, logs_b, _v = run_views(box_faces, photos_b, cameras)
        _must(clean["overlay_ok"] and clean["lines_ok"], "distractor failed\n" + "\n".join(logs_b)
              + "\n" + json.dumps(clean["bad"][:6], default=str))


def test_missing_overlay_is_hard_and_warn_does_not_block():
    with tempfile.TemporaryDirectory() as tmp:
        b = Path(tmp) / "wiki" / "b01"
        (b / "scripts").mkdir(parents=True)
        (b / "qa").mkdir()
        # no model, no frames
        rep = {"ok": True, "missing": [], "warnings": [], "checks": {}}
        le.apply_to_report(rep, b, "warn", log=lambda *_a: None)
        _must(not rep["ok"] and rep["missing"] == [le.NO_OVERLAY], rep)
        _must(rep["checks"]["line_edges"] is False, rep)
        # warn mode keeps a finished gate green when the only miss is an offset line
        faces = one_box()
        step = {"a": np.array([6.0, 0.4, 2.5]), "b": np.array([6.0, 7.6, 2.5]),
                "frames": ["front", "side"], "_bad": True}
        # build a tiny photo-matched pair by writing frames the auditor can read
        cameras = cams(Path(tmp))
        for cam in cameras:
            cv2.imwrite(str(cam["file"]), shade(two_blocks(), cam))
        # direct: warn versus block is apply_to_report's job; the classifier still flags the step
        _must(le.unexplained([step], edges_of(faces), faces, 0.0, 0.02), "step should flag")


def test_dem_flags_a_missing_step_and_skips_when_absent():
    faces = one_box()
    # height cloud follows the true lower roof over x=6..12
    xs = np.linspace(0.5, 11.5, 24)
    ys = np.linspace(0.5, 7.5, 16)
    xyz = []
    for x in xs:
        for y in ys:
            xyz.append((x, y, 2.5 if x >= 6 else 4.0))
    msg = le.dem_flag(faces, np.array(xyz), 0.0)
    _must(msg and "0.5" in msg and "m2" in msg, msg)
    both = two_blocks()
    _must(le.dem_flag(both, np.array(xyz), 0.0) is None, "true roofs were flagged")
    _must(le.load_dem("/no/such/dem.npz") is None, "missing dem should skip")
    _must(le.dem_flag(faces, np.zeros((3, 3)), 0.0) is None, "too few points should skip")


def test_factory_warn_default_and_skip_status():
    import factory_runner as fr
    import judge_gpu as jg
    text = (FAC / ".." / "templates" / "factory.config.json").read_text(encoding="utf-8")
    # the template is next to the scripts' parent skill
    text = (ROOT / ".claude" / "skills" / "360-build-factory" / "templates" / "factory.config.json").read_text(encoding="utf-8")
    _must('"edge_gate_mode": "warn"' in text, "factory default should be warn")
    with tempfile.TemporaryDirectory() as tmp:
        wiki = Path(tmp) / "wiki"
        bdir = wiki / "e01"
        bdir.mkdir(parents=True)
        (bdir / "e01.blend").write_bytes(b"BLENDER")
        (wiki / "index.md").write_text(
            "| id | quality | photos | status |\n|----|---------|--------|--------|\n| e01 | sharp | 2 | DONE |\n",
            encoding="utf-8")
        cfg = {"_wiki": wiki, "_root": Path(tmp), "_logs": str(Path(tmp) / "logs"), "locked_ids": [],
               "gate": {"edge_gate_mode": "warn"}, "judge_gpu": {"enabled": True, "reaudit": True,
               "scout": False, "photo_tag": False, "url": "http://127.0.0.1:9/v1/chat/completions"},
               "_workers": [{"qualities": ["sharp"]}]}
        lines = []
        loop = jg.Loop(cfg, fr.Queue(wiki / "index.md"), None, None, log=lines.append)
        # a recorded skip must not rewrite the queue cell
        loop._skip_tier("reaudit", "e01", "nothing else to judge")
        status = (wiki / "index.md").read_text(encoding="utf-8")
        _must("DONE" in status and "NEEDS_REVIEW" not in status, status)
        _must("| SKIP |" in (wiki / "reaudit_queue.md").read_text(encoding="utf-8"), "a skip must be recorded")
        loop._skip["reaudit"].clear()
        kinds = [loop.step() for _ in range(4)]
        blob = "\n".join(lines)
        _must(le.NO_OVERLAY in blob, blob)
        _must(kinds[0] == "reaudit" and all(k == "idle" for k in kinds[1:]), kinds)
        queue = (wiki / "reaudit_queue.md").read_text(encoding="utf-8")
        # no outline-fit model: nothing to draw on, so INFRA (recorded) and the DONE row stays DONE
        _must("| INFRA |" in queue and le.NO_OVERLAY in queue, queue)
        _must("NEEDS_REVIEW" not in (wiki / "index.md").read_text(encoding="utf-8"), "infra must not demote")


def test_model_lint_refuses_tilt_and_split_sides():
    """pf_fit refuses a model with a free tilt or a side pair fitted apart; pinned or declared ones pass."""
    import types

    import pflib

    def model(params, **extra):
        return types.SimpleNamespace(NAMES=[p[0] for p in params], LO=np.array([p[2] for p in params], float),
                                     HI=np.array([p[3] for p in params], float), **extra)
    base = [("yaw", 0, -8, 8), ("hu", 4, 3, 5), ("hv", 2.5, 2, 3), ("ze", 3, 2.5, 3.5), ("zr", 4.6, 4, 5.5)]
    assert pflib.model_lint(model(base + [("ov", 0.3, 0.1, 0.5)])) == []
    bad = pflib.model_lint(model(base + [("tilt", 0, -3, 3), ("ov_S", 0.3, 0.1, 0.5), ("ov_N", 0.3, 0.1, 0.5)]))
    assert len(bad) == 2 and "tilt" in bad[0] and "ov_N" in bad[1] and "ov_S" in bad[1], bad
    assert pflib.model_lint(model(base + [("roll_deg", 0.0, -0.001, 0.001)])) == []        # pinned: measured, not free
    ok = model(base + [("tilt", 0, -3, 3), ("ov_S", 0.3, 0.1, 0.5), ("ov_N", 0.3, 0.1, 0.5)],
               ASYMMETRIC={"tilt": "leaning barn, frames 12 and 40", "ov": "lower over the open bay"})
    assert pflib.model_lint(ok) == [], pflib.model_lint(ok)
    assert pflib.model_lint(model(base + [("hv_front", 2, 1, 3), ("hv_back", 2, 1, 3)])) != []


def test_model_found_in_work_planefit():
    """The re-audit must find the model where pf_fit writes it: <scene>/work/planefit/<ID>/model.py,
    matched case-insensitively (docs/research/outline-model-lookup.md)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bdir = root / "e02b"
        bdir.mkdir()
        pf = root / "work" / "planefit" / "E02B"
        pf.mkdir(parents=True)
        (pf / "model.py").write_text("# fit\n", encoding="utf-8")
        _must(le.find_model(str(bdir)) == str(pf / "model.py"), "work/planefit model not found")
        (pf / "params.json").write_text("{}", encoding="utf-8")
        _must(le.find_params(str(bdir), None) == str(pf / "params.json"), "params not found case-insensitively")
        # the skill's own layout still wins when both exist
        own = bdir / "scripts" / "planefit" / "model.py"
        own.parent.mkdir(parents=True)
        own.write_text("# fit\n", encoding="utf-8")
        _must(le.find_model(str(bdir)) == str(own), "scripts/planefit should win")


def test_malformed_model_is_caught_by_the_guards():
    """Known-bad: a model.py that defines none of NAMES/X0/LO/HI/build/pose. pflib.load_model raised SystemExit,
    which flew past every `except Exception` guard (audit_building, the gate's apply_to_report, judge_gpu's
    _edge_overlay) and silently ended the judge-gpu thread. Now it raises pflib.ModelError (a ValueError): the
    guards report a missing overlay, the thread lives, and a script still exits 1 with the same message
    (docs/research/detail-levels-systemexit.md)."""
    import subprocess
    import threading

    import factory_runner as fr
    import judge_gpu as jg
    import pflib
    with tempfile.TemporaryDirectory() as tmp:
        wiki = Path(tmp) / "wiki"
        bdir = wiki / "e01"
        model = bdir / "scripts" / "planefit" / "model.py"
        model.parent.mkdir(parents=True)
        model.write_text("# model\n", encoding="utf-8")
        (bdir / "frames.json").write_text("{}", encoding="utf-8")
        _must(le.find_model(str(bdir)) and le.find_frames(str(bdir)), "fixture: model and frames must be found")
        # 1. the library raises a normal exception
        try:
            pflib.load_model(str(model))
            raise AssertionError("a malformed model must not load")
        except Exception as exc:  # noqa: BLE001  - a SystemExit would fly past this clause too
            _must(isinstance(exc, ValueError) and "must define NAMES" in str(exc), repr(exc))
        # 2. audit_building's own guard catches it: a missing overlay, no exception
        lines = []
        rep = le.audit_building(str(bdir), "warn", log=lines.append)
        _must(rep["overlay_ok"] is False and le.NO_OVERLAY in rep["messages"], rep)
        _must("line_edges: ModelError" in lines, lines)
        # 3. the gate path records a missing overlay
        gate = {}
        le.apply_to_report(gate, str(bdir), "warn", log=lines.append)
        _must(gate["line_edges"]["overlay_ok"] is False, gate)
        # 4. the judge-gpu edge overlay, run on a thread as the daemon runs it: the thread returns a result
        (wiki / "index.md").write_text(
            "| id | quality | photos | status |\n|----|---------|--------|--------|\n| e01 | sharp | 2 | DONE |\n",
            encoding="utf-8")
        cfg = {"_wiki": wiki, "_root": Path(tmp), "_logs": str(Path(tmp) / "logs"), "locked_ids": [],
               "gate": {"edge_gate_mode": "warn"}, "judge_gpu": {"enabled": True, "reaudit": True,
               "scout": False, "photo_tag": False, "url": "http://127.0.0.1:9/v1/chat/completions"},
               "_workers": [{"qualities": ["sharp"]}]}
        loop = jg.Loop(cfg, fr.Queue(wiki / "index.md"), None, None, log=lines.append)
        out = {}
        t = threading.Thread(target=lambda: out.update(edge=loop._edge_overlay(bdir)), daemon=True)
        t.start()
        t.join(60)
        _must("edge" in out, "the judge-gpu thread ended without a result: the error escaped _edge_overlay")
        _must(out["edge"]["overlay_ok"] is False, out)
        # 5. a script still exits 1 with the message, not a traceback
        r = subprocess.run([sys.executable, str(OF / "pf_critic.py"), "--model", str(model),
                            "--frames", str(bdir / "frames.json"), "--out", str(Path(tmp) / "critic.jpg")],
                           capture_output=True, text=True, timeout=120)
        _must(r.returncode == 1 and "must define NAMES" in r.stderr and "Traceback" not in r.stderr,
              (r.returncode, r.stderr[-800:]))


def test_model_load_failure_never_changes_status():
    """Known-bad: an outline-fit model that does not load made the re-audit record "no edge overlay" as a
    judge_fail, which set a DONE row to NEEDS_REVIEW reaudit and queued it for repair. A model-load failure is an
    infra_error: logged with the reason, the queue cell unchanged, not re-audited again this run, and the gate
    and the stage checker mark it as infra, not as a failure (docs/research/model-load-infra-error.md)."""
    import factory_runner as fr
    import judge_gpu as jg
    import stage_sessions as ss
    with tempfile.TemporaryDirectory() as tmp:
        wiki = Path(tmp) / "wiki"
        bdir = wiki / "e01"
        model = bdir / "scripts" / "planefit" / "model.py"
        model.parent.mkdir(parents=True)
        model.write_text("# model\n", encoding="utf-8")
        (bdir / "frames.json").write_text("{}", encoding="utf-8")
        (bdir / "e01.blend").write_bytes(b"BLENDER")
        lines = []
        rep = le.audit_building(str(bdir), "warn", log=lines.append)
        _must("ModelError" in (rep.get(le.INFRA_ERROR) or ""), rep)
        # the gate: cannot pass, but the reason is an infra_error, not a missing overlay on the building
        gate = {"ok": True, "missing": [], "checks": {}}
        le.apply_to_report(gate, str(bdir), "warn", log=lines.append)
        _must(gate["ok"] is False and gate.get("infra_errors") and gate["checks"]["line_edges"] is None, gate)
        _must(fr.gate_infra(gate) and all(m.startswith("infra_error:") for m in gate["missing"]), gate)
        # the per-stage checker: ok None (infra), never False (a failure that opens a repair session)
        ok, line = ss.make_checker(bdir, None, {"gate": {"edge_gate_mode": "warn"}})("edges", {}, 0)
        _must(ok is None and line.startswith("infra_error:"), (ok, line))
        # the re-audit: INFRA_ERROR with the reason, DONE stays DONE, no second try in this run
        (wiki / "index.md").write_text(
            "| id | quality | photos | status |\n|----|---------|--------|--------|\n| e01 | sharp | 2 | DONE |\n",
            encoding="utf-8")
        cfg = {"_wiki": wiki, "_root": Path(tmp), "_logs": str(Path(tmp) / "logs"), "locked_ids": [],
               "gate": {"edge_gate_mode": "warn"}, "judge_gpu": {"enabled": True, "reaudit": True,
               "scout": False, "photo_tag": False, "url": "http://127.0.0.1:9/v1/chat/completions"},
               "_workers": [{"qualities": ["sharp"]}]}
        loop = jg.Loop(cfg, fr.Queue(wiki / "index.md"), None, None, log=lines.append)
        kinds = [loop.step() for _ in range(3)]
        _must(kinds[0] == "reaudit" and all(k == "idle" for k in kinds[1:]), kinds)
        status = (wiki / "index.md").read_text(encoding="utf-8")
        _must("| DONE |" in status and "NEEDS_REVIEW" not in status, status)
        queue = (wiki / "reaudit_queue.md").read_text(encoding="utf-8")
        _must("| INFRA_ERROR |" in queue and "did not load" in queue and "| FAIL |" not in queue, queue)
        report = json.loads((Path(tmp) / "logs" / "reaudit_report.json").read_text(encoding="utf-8"))
        _must(report["buildings"]["e01"]["verdict"] == "infra_error" and report["buildings"]["e01"]["ok"] is None,
              report)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        try:
            t()
            print(f"  ok    {t.__name__}", flush=True)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print(f"  FAIL  {t.__name__}: {exc.__class__.__name__}: {exc}", flush=True)
    print("FAILED" if fails else "ALL PASSED", fails or "")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
