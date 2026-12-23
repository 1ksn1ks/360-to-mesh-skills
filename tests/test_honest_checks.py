#!/usr/bin/env python3
"""Honest checks: a model in the wrong place does not pass, and a check that had nothing to look at says so.

    python tests/test_honest_checks.py

Synthetic solids only, photographed by a ring of cameras; no Blender. Every known-good scene has known-bad twins that
change one thing: the cameras moved one metre, a volume missing from the model, empty photos, no point cloud, a part
moved or too long in the .blend, a check that crashes, versions with equal file times.
Research note: docs/research/honest-checks.md
"""
import ast
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
for sub in ("360-scene-merge/scripts", "360-staged-modelling/scripts", "360-build-factory/scripts",
            "360-outline-fit/scripts"):
    sys.path.insert(0, str(SK / sub))
sys.path.insert(0, str(ROOT / "tests"))
import artifact_gate as ag  # noqa: E402
import displaced  # noqa: E402
import fit_distance  # noqa: E402
import judge_evidence  # noqa: E402
import line_edges as le  # noqa: E402
import merge_scene  # noqa: E402
import metrics_file  # noqa: E402
import newest_blend  # noqa: E402
import parts_gate as pg  # noqa: E402
import pf_fit  # noqa: E402
import pflib  # noqa: E402
import review_common  # noqa: E402
import stage_sessions as ss  # noqa: E402
import support  # noqa: E402
import test_line_edges as lt  # noqa: E402
import test_parts_gate as pt  # noqa: E402

ONE_METRE = (0.7, 0.7)                  # 0.99 m, the camera shift that used to pass
BLOCK = lt.box("block", 0, 0, 0, 12, 8, 4)


def must(cond, detail):
    if not cond:
        raise AssertionError(detail)


def moved(cams, shift):
    """The same photos with every solved camera moved: the model is that far off in the photos."""
    out = []
    for c in cams:
        m = np.array(c["c2w"], float)
        m[:2, 3] += shift
        out.append(dict(c, c2w=m, w2c=np.linalg.inv(m)))
    return out


# ----------------------------------------------------------------------------- photo lines (B3)
def photo(faces, cam, planks=False, seed=0):
    """Shaded solids, 1 px blur, 3 grey levels of noise; planks: courses 0.6 m apart on the block."""
    im = lt.shade(faces, cam).copy()
    eye = np.asarray(cam["c2w"])[:3, 3]
    lines = []
    for h in np.arange(0.6, 4.0, 0.6) if planks else []:
        lines += [((0, y, h), (12, y, h)) for y, seen in ((0, eye[1] < 0), (8, eye[1] > 8)) if seen]
        lines += [((x, 0, h), (x, 8, h)) for x, seen in ((0, eye[0] < 0), (12, eye[0] > 12)) if seen]
    lines += [((0, y, 4), (12, y, 4)) for y in (np.arange(0.6, 8.0, 0.6) if planks else [])]
    for a, b in lines:
        uv, _z = pflib.proj(cam, np.array([a, b], float))
        cv2.line(im, tuple(int(v) for v in uv[0]), tuple(int(v) for v in uv[1]), (70, 80, 90), 1, cv2.LINE_AA)
    im = im + np.random.default_rng(seed).normal(0, 3, im.shape)
    return cv2.GaussianBlur(np.clip(im, 0, 255).astype(np.uint8), (0, 0), 1)


def line_report(true_faces, n, model=BLOCK, shift=None, planks=False):
    cams = lt.ring(n, target=(7, 4, 3))
    photos = [photo(true_faces, c, planks, k) for k, c in enumerate(cams)]
    return lt.run_views(model, photos, moved(cams, shift) if shift else cams)[0]


def test_lines_of_the_right_model_pass():
    neighbour = lt.box("other", 13, 1, 0, 18, 6, 5)                          # 1 m beside it: not part of the object
    for label, faces, planks in (("plain", BLOCK, False), ("planked", BLOCK, True), ("neighbour", BLOCK + neighbour, False)):
        rep = line_report(faces, 12, planks=planks)
        must(rep["lines_ok"] is True and not rep["bad"], (label, rep["counts"], rep["messages"][:2]))
        must(rep["counts"]["confirmed"] >= le.MIN_CONFIRMED and rep["counts"]["edges"] >= 6, (label, rep["counts"]))


def test_known_bad_missing_volume_is_seen():
    """A whole volume the model lacks: its lines lie outside the model, where no line used to be looked for."""
    for label, extra in (("beside", lt.box("wing", 12, 1, 0, 18, 7, 4)), ("on top", lt.box("tower", 4, 2, 4, 7, 5, 13)),
                         ("storey", lt.box("upper", 0, 0, 4, 6, 8, 7))):
        rep = line_report(BLOCK + extra, 8)
        must(rep["lines_ok"] is False and rep["bad"], (label, rep["counts"]))
        ln = rep["bad"][0]
        must(ln["px"] and len(ln["frames"]) >= le.MIN_SUPPORT and "photo px" in le.line_message(ln), ln)


def test_known_bad_cameras_moved_one_metre():
    """The measured bug: 24 views, 1 m off, 0 unexplained lines and PASS."""
    for n, planks in ((8, False), (8, True), (24, False)):
        rep = line_report(BLOCK, n, shift=ONE_METRE, planks=planks)
        must(rep["lines_ok"] is False, (n, planks, rep["counts"], rep["messages"][:2]))


def test_known_bad_empty_photos_are_not_a_pass():
    cams = lt.ring(8, target=(7, 4, 3))
    blank = [photo([], c, seed=k) for k, c in enumerate(cams)]
    few = lt.ring(3, target=(7, 4, 3))
    for label, rep in (("blank", lt.run_views(BLOCK, blank, cams)[0]),
                       ("3 cameras", lt.run_views(BLOCK, [photo(BLOCK, c) for c in few], few)[0])):
        must(rep["overlay_ok"] and rep["lines_ok"] is None and not rep["bad"], (label, rep))
        must(any(m.startswith(le.NOT_TESTED) for m in rep["messages"]), (label, rep["messages"]))
        must(le.NOT_TESTED in le.summary(rep), (label, le.summary(rep)))


def test_ground_lines_are_not_the_object():
    """Shadows and paths start at the wall; the ground may slope. An edge above the ground still counts."""
    edges = lt.edges_of(BLOCK)
    flat = 0.0
    slope = {"center": [6.0, 4.0], "a": -0.5, "bx": 0.1, "by": 0.0}          # 1.2 m rise over the block
    shadow = {"a": np.array([12.1, 0.0, 0.0]), "b": np.array([17.0, -4.0, 0.05]), "frames": []}
    path = {"a": np.array([12.0, 3.0, 0.12]), "b": np.array([22.0, 3.5, 1.1]), "frames": []}
    slab = {"a": np.array([12.1, 1.0, 1.0]), "b": np.array([16.0, 1.0, 1.0]), "frames": []}
    foot = {"a": np.array([0.0, -0.1, 0.0]), "b": np.array([12.0, -0.1, 0.0]), "frames": []}
    must(le.on_terrain(shadow["a"], shadow["b"], flat, edges), "the object's own shadow")
    must(le.on_terrain(path["a"], path["b"], slope, edges), "a path on sloped ground")
    must(not le.on_terrain(foot["a"], foot["b"], flat, edges), "the foot of a wall is an edge of the model")
    must(le.unexplained([shadow], edges, BLOCK, flat, 0.02) == [], "a shadow was reported")
    must(len(le.unexplained([slab], edges, BLOCK, flat, 0.02)) == 1, "a missing part 1 m above the ground was not")
    with tempfile.TemporaryDirectory() as tmp:
        model = Path(tmp) / "model.py"
        must(le.find_ground(str(model), BLOCK) == 0.0, "no ground.json: the model's lowest point")
        (Path(tmp) / "ground.json").write_text(json.dumps(slope), encoding="utf-8")
        must(abs(le._ground_at(le.find_ground(str(model), BLOCK), (12.0, 0.0)) - 0.1) < 1e-9, "the slope was dropped")


def test_pieces_of_one_edge_are_joined():
    row = np.array([[x, 50.0, x + 12.0, 50.4] for x in range(0, 120, 16)], float)       # 8 pieces, gaps of 4 px
    other = np.array([[0.0, 60.0, 100.0, 60.0]])
    got = le._join_pieces(np.vstack([row, other]), le.SEG_PX)
    must(len(got) == 2 and max(np.hypot(*(s[2:] - s[:2])) for s in got) > 120, got)
    far = le._join_pieces(np.array([[0.0, 0, 20, 0], [60.0, 0, 80, 0]]), le.SEG_PX)
    must(len(far) == 2, "a 40 px gap was bridged")


# ----------------------------------------------------------------------------- one scene folder for the fit and the gate
MODEL = '''
import numpy as np
PARAMS = [("ox", 0.0, -3, 3), ("oy", 0.0, -3, 3), ("hu", 4.0, 3, 5), ("hv", 2.5, 2, 3), ("ze", 3.0, 2, 4), ("zr", 4.8, 4, 6)]
NO_SCORE_GROUPS = {"ground"}


def part_of(name):
    return name.split("_")[0]


def pose(P):
    return np.eye(3), np.array([P["ox"], P["oy"], 0.0])


def build(P):
    u, v, e, r = P["hu"], P["hv"], P["ze"], P["zr"]
    F, E = [], []
    c = [(-u, -v), (u, -v), (u, v), (-u, v)]
    for i in range(4):
        (a, b), (p, q) = c[i], c[(i + 1) % 4]
        F.append((f"body_side{i}", np.array([(a, b, 0), (p, q, 0), (p, q, e), (a, b, e)], float)))
        E.append((f"body_corner{i}", "corner", np.array([a, b, 0.3]), np.array([a, b, e])))
    for s, x in ((0, u), (1, -u)):
        F.append((f"body_end{s}", np.array([(x, -v, e), (x, v, e), (x, 0, r)], float)))
        for t, y in ((0, -v), (1, v)):
            E.append((f"cap_slope{s}{t}", "slope", np.array([x, y, e], float), np.array([x, 0, r], float)))
    for t, y in ((0, -v), (1, v)):
        F.append((f"cap_roof{t}", np.array([(-u, y, e), (u, y, e), (u, 0, r), (-u, 0, r)], float)))
        E.append((f"cap_eave{t}", "eave", np.array([-u, y, e], float), np.array([u, y, e], float)))
    E.append(("cap_top", "ridge", np.array([-u, 0, r], float), np.array([u, 0, r], float)))
    return F, E
'''


def texture(shape, grey, rng):
    """Leaf- and tile-sized blotches everywhere: a photo edge lies within 4 px of any place."""
    out = np.zeros(shape)
    for size, weight in ((1.2, 1.0), (2.5, 1.2), (5, 1.2), (12, 1.0)):
        n = cv2.GaussianBlur(rng.normal(size=shape), (0, 0), size)
        out += weight * n / n.std()
    return grey * out / out.std()


def scene_folder(tmp, shift=(0.0, 0.0), n=6, grey=20.0):
    """<tmp>/raw (photos, cameras, cloud) and <tmp>/wiki/x01 with the model; shift moves the solved cameras only."""
    tmp = Path(tmp)
    pf = tmp / "wiki" / "x01" / "scripts" / "planefit"
    fit = tmp / "work" / "planefit" / "x01"
    for d in (tmp / "raw" / "frames", tmp / "raw" / "reconstruction", pf, fit, tmp / "masks"):
        d.mkdir(parents=True)
    (pf / "model.py").write_text(MODEL, encoding="utf-8")
    M = pflib.load_model(str(pf / "model.py"))
    P = dict(zip(M.NAMES, map(float, M.X0)))
    (fit / "params.json").write_text(json.dumps({"P": P}), encoding="utf-8")
    faces = M.build(P)[0]
    true = lt.ring(n, target=(0, 0, 2.2), r=17, h=8, tmp=tmp / "raw" / "frames", w=800, ht=600, f=760.0)
    rng = np.random.default_rng(1)
    rows = []
    for t, c in zip(true, moved(true, shift)):
        im = lt.shade(faces, t).astype(float) + texture((600, 800), grey, rng)[..., None]
        cv2.imwrite(t["file"], np.clip(im, 0, 255).astype(np.uint8))
        mask = np.zeros((600, 800), np.uint8)                                # the silhouette of the model as it is placed:
        for _name, poly in faces:                                            # only the edge test can refuse a moved one
            cv2.fillPoly(mask, [np.round(pflib.proj(c, poly)[0]).astype(np.int32)], 255)
        cv2.imwrite(str(tmp / "masks" / (t["name"] + ".png")), mask)
        rows.append({**{k: t[k] for k in ("name", "file", "width", "height", "fx", "fy", "cx", "cy")},
                     "c2w": np.asarray(c["c2w"]).tolist()})
    (tmp / "raw" / "frames.json").write_text(json.dumps({"frames": rows}), encoding="utf-8")
    return tmp / "wiki" / "x01"


def score(bdir):
    """pf_fit --eval-only on the folder -> (exit code, metrics.json)."""
    tmp, pf = bdir.parents[1], bdir / "scripts" / "planefit"
    out = tmp / "work" / "planefit" / "x01"
    with contextlib.redirect_stdout(io.StringIO()):
        rc = pf_fit.main(["--model", str(pf / "model.py"), "--frames", str(tmp / "raw" / "frames.json"), "--sil-dir",
                          str(tmp / "masks"), "--out-dir", str(out), "--min-sharp", "0", "--eval-only"])
    return rc, json.loads((out / "metrics.json").read_text(encoding="utf-8"))


def test_known_bad_not_tested_is_named_by_the_gate():
    """Three cameras can verify no line, and three heights no roof: the report says so, and block mode fails."""
    with tempfile.TemporaryDirectory() as tmp:
        b = scene_folder(tmp, n=3)
        for heights in (None, np.zeros((3, 3))):
            if heights is not None:
                (Path(tmp) / "survey").mkdir()
                np.savez(Path(tmp) / "survey" / "dem.npz", xyz=heights)
            rep = le.apply_to_report({"ok": True}, str(b), "warn", log=lambda *a: None)
            must(rep["ok"] and rep["checks"]["line_edges"] is None and le.DEM_NOT_RUN in rep["warnings"], rep["warnings"])
            must(any(w.startswith(le.NOT_TESTED) for w in rep["warnings"]), rep["warnings"])
        rep = le.apply_to_report({"ok": True}, str(b), "block", log=lambda *a: None)
        must(not rep["ok"] and any(m.startswith(le.NOT_TESTED) for m in rep["missing"]), rep)
    must("not run" in (le.dem_flag([("broken", None)], np.zeros((20, 3)), 0.0) or ""), "an error in the check was silent")


# ----------------------------------------------------------------------------- displaced copies (B2)
def test_fit_right_model_passes_on_texture():
    with tempfile.TemporaryDirectory() as tmp:
        b = scene_folder(tmp)
        rc, doc = score(b)
        frames = metrics_file.frames_of(doc)
        must(rc == 0 and frames and all(f["pass"] for f in frames.values()), (rc, doc.get("_displaced")))
        for name in ("all", "body", "cap"):
            must(metrics_file.displaced_ok(doc, name)[0] is True, (name, doc["_displaced"]))
        ok, line = ss.fit_result(b)
        must(ok and "p 0.01" in line, line)


def test_known_bad_fit_with_cameras_moved_one_metre():
    """On texture every frame is within 4 px at the wrong place too. Moved along the ridge, the ridge and the eaves still
    lie on their photo lines: only the copies along the part's own directions tell."""
    for shift in (ONE_METRE, (1.0, 0.0)):
        with tempfile.TemporaryDirectory() as tmp:
            b = scene_folder(tmp, shift)
            rc, doc = score(b)
            frames = metrics_file.frames_of(doc)
            must(all(f["pass"] and f["edge_med"] <= 4.0 for f in frames.values()), "the old rule should pass here")
            ok, why = metrics_file.displaced_ok(doc)
            must(rc == 1 and ok is False and "copies moved" in why, (shift, rc, doc["_displaced"]))
            ok, line = ss.fit_result(b)
            must(not ok and "copies moved" in line, line)


def test_known_bad_fit_without_the_copies_is_not_run():
    with tempfile.TemporaryDirectory() as tmp:
        b = scene_folder(tmp)
        path = Path(tmp) / "work" / "planefit" / "x01" / "metrics.json"
        for table in (None, {}, {"body": {"p": 0.01}}):                      # an old file, no samples, a part only
            metrics_file.write_metrics(path, {"v00": {"pass": True, "edge_med": 1.0}}, table)
            ok, line = ss.fit_result(b)
            must(not ok and "not run" in line, (table, line))


def test_a_part_with_one_direction_is_tested_across_it():
    """A rail or a row of posts has edges in one direction only: sliding along it changes nothing, across it does."""
    def copies(step):
        """A photo with one upright photo edge at x = 100; the post's edge stands `step` px beside it."""
        cam = {"w2c": np.eye(4), "off": np.zeros(2), "fx": 100.0, "fy": 100.0, "cx": 100.0, "cy": 100.0}
        x = np.abs(np.arange(200) - 100.0)
        dts = np.repeat(np.broadcast_to(x, (200, 200))[None], 8, 0)
        a, b = np.array([step * 0.1, -5.0, 10.0]), np.array([step * 0.1, 5.0, 10.0])
        test = displaced.Test([("post_edge", "post", a, b)])
        S = a + (b - a) * np.linspace(0, 1, 40)[:, None]
        test.add(cam, dts, np.zeros(40, int), S, np.tile([1.0, 0.0], (40, 1)), np.array(["post"] * 40))
        return test.table()["post"]
    right, wrong = copies(0.0), copies(16.0)
    must(right["p"] == 0.01 and right["along"].startswith("across") and "post_edge" in right["loose"], right)
    must(wrong["p"] > metrics_file.LEVEL, wrong)


def unclear(bdir, parts):
    """Rewrite the parts' metrics so that copies fit as well as the part."""
    for part in parts:
        for path in (bdir.parents[1] / "work" / "planefit" / "x01" / part).glob("metrics*.json"):
            frames = metrics_file.frames_of(json.loads(path.read_text(encoding="utf-8")))
            metrics_file.write_metrics(path, frames, {part: {"p": 0.6, "along": "eave", "score": 2.0, "copies": 2.1, "n": 90,
                                                             "loose": []}})


def test_part_not_shown_by_the_photos_is_reported():
    """One part of a right model is often half hidden: a warning that names it, not a failure and not silence."""
    b = pt.scene()
    unclear(b, ["post"])
    ok, fails, info = pt.run(b)
    notes = [w for w in info["warnings"] if pg.NOT_SHOWN in w]
    must(ok and len(notes) == 1 and "'post'" in notes[0] and info["position_shown"], (fails, info))
    rep = gate(b, objects=pt.OBJECTS, require_fit_pass=True, parts_check="auto")
    must(rep["checks"]["fit_pass"] is not False and any(pg.NOT_SHOWN in w for w in rep["warnings"]), rep["missing"])


def test_known_bad_no_part_is_shown():
    """No whole-model score and no part whose position the photos show: nothing says the object is in place."""
    b = pt.scene()
    unclear(b, ["body", "post"])
    rep = gate(b, objects=pt.OBJECTS, require_fit_pass=True, parts_check="auto")
    must(rep["checks"]["fit_pass"] is False and not rep["ok"], rep["checks"])
    must(any("do not show the position of the fitted parts" in m for m in rep["missing"]), rep["missing"])


def test_known_bad_one_lucky_part_of_many():
    """At the 5 % level one of ten misplaced parts passes by luck: it does not carry the object."""
    must(metrics_file.shown_together([0.01, 1.0]) and metrics_file.shown_together([0.01] * 4 + [0.6] * 5), "right models")
    must(not metrics_file.shown_together([0.03] + [0.5] * 9) and not metrics_file.shown_together([0.2, 0.3]), "luck")
    must(not metrics_file.shown_together([]), "nothing fitted")


# ----------------------------------------------------------------------------- the .blend, the cloud and the fit (B1)
def write_ply(path, pts):
    head = f"ply\nformat binary_little_endian 1.0\nelement vertex {len(pts)}\n" \
           "property float x\nproperty float y\nproperty float z\nend_header\n"
    Path(path).write_bytes(head.encode() + np.asarray(pts, "<f4").tobytes())


def mesh_part(name, faces):
    verts = np.vstack([p for _n, p in faces])
    starts = np.cumsum([0] + [len(p) for _n, p in faces])[:-1]
    return {"name": name, "verts": verts, "polys": [tuple(range(s, s + len(p))) for s, (_n, p) in zip(starts, faces)],
            "mats": [], "props": {}}


def surface(faces, step=0.25):
    """Points on every face but the ground one."""
    out = []
    for name, p in faces:
        a, u, v = p[0], p[1] - p[0], p[3] - p[0]
        s, t = np.meshgrid(np.arange(step / 2, 1, step / np.linalg.norm(u)), np.arange(step / 2, 1, step / np.linalg.norm(v)))
        if "ground" not in name:
            out.append(a + s.reshape(-1, 1) * u + t.reshape(-1, 1) * v)
    return np.vstack(out)


def coverage(cloud, **kw):
    """support.check_mesh of the block against a cloud written as .ply and read back."""
    with tempfile.TemporaryDirectory() as tmp:
        write_ply(Path(tmp) / "points.ply", cloud)
        frames = [dict(name=c["name"], c2w=c["c2w"], w2c=c["w2c"], fx=c["fx"], fy=c["fy"], cx=c["cx"], cy=c["cy"], W=c["W"],
                       H=c["H"]) for c in lt.ring(6, target=(7, 4, 3))]
        pts = support.load_points(str(Path(tmp) / "points.ply"))
        fails, _ex, notes = support.check_mesh([mesh_part("x01_body", BLOCK)], frames=frames, points=pts, **kw)
    return [f for f in fails if "not covered" in f], [n for n in notes if "cover" in n]


def test_a_ply_cloud_runs_the_coverage():
    wing = lt.box("wing", 12, 1, 0, 18, 7, 4)
    box = (-1.0, -1.0, 20.0, 9.0)
    must(coverage(surface(BLOCK), footprint=box) == ([], []), "the right model")
    fails, _notes = coverage(surface(BLOCK + wing), footprint=box)
    must(len(fails) == 1, "a wing in the photos that the model misses")
    fails, notes = coverage(surface(BLOCK + wing), footprint=box, cover_note="the model is not finished")
    must(not fails and any("not finished" in n for n in notes), (fails, notes))
    fails, notes = coverage(surface(BLOCK + wing), footprint=box, region=lambda p: p[:, 0] < 12.01)
    must(not fails, "points outside the object's region were counted")
    _fails, notes = coverage(surface(BLOCK)[:20], footprint=box)
    must(any(n.startswith(support.COVER_NOT_RUN) for n in notes), notes)
    _f, _e, notes = support.check_mesh([mesh_part("x01_body", BLOCK)])
    must(any(n.startswith(support.COVER_NOT_RUN) for n in notes), notes)


def gate(bdir, mesh_ok=True, objects=None, seen=None, **kw):
    """check_building with a faked Blender run. seen (a dict) gets the options of that run."""
    blend = bdir / "x01_v1.blend"
    blend.write_bytes(b"BLENDER-v400" + b"\0" * 64)
    old = time.time() - 120
    os.utime(blend, (old, old))
    line = "mesh_check: ok | NOTE support: base contact not run: no terrain file" if mesh_ok else "FAIL loose part"

    def run_mesh(*_a, json_out=None, **_kw):
        (seen if seen is not None else {}).update(_kw)
        Path(json_out).write_text(json.dumps({"objects": objects or {}}), encoding="utf-8")
        return mesh_ok, line, []
    keep = ag.run_mesh_check
    ag.run_mesh_check = run_mesh
    try:
        return ag.check_building(bdir, mesh_check=True, card_check="off", **kw)
    finally:
        ag.run_mesh_check = keep


def test_known_bad_no_cloud_is_not_a_pass():
    """Solved photos without a cloud: the scene is broken, so the gate cannot pass and no repair session starts."""
    with tempfile.TemporaryDirectory() as tmp:
        b = scene_folder(tmp, n=4)
        rec = Path(tmp) / "raw" / "reconstruction"
        must(ag.support_paths(b)["points"] is None and "no point cloud" in ag.cover_input_problem(b), "no cloud")
        rep = gate(b)
        must(rep["infra_errors"] and not rep["ok"] and rep["checks"]["mesh_check"] is None, rep["checks"])
        must(any(m.startswith("infra_error: photo coverage not run") for m in rep["missing"]), rep["missing"])
        must(any(w.startswith("NOTE support: base contact not run") for w in rep["warnings"]), rep["warnings"])
        rep = gate(b, mesh_ok=False)                                         # a real defect stays a defect
        must(rep["checks"]["mesh_check"] is False and any("loose part" in m for m in rep["missing"]), rep["missing"])
        fake = type("Gate", (), {"blend_problem": staticmethod(ag.blend_problem), "mesh_notes": staticmethod(ag.mesh_notes),
                                 "cover_input_problem": staticmethod(ag.cover_input_problem),
                                 "run_mesh_check": staticmethod(lambda *a, **kw: (True, "mesh_check: ok", []))})
        check = ss.make_checker(b, fake, {"gate": {}})
        ok, line = check("mesh", {"name": "s1"}, 0)
        must(ok is None and line.startswith("infra_error:"), (ok, line))
        write_ply(rec / "points.ply", surface(BLOCK))
        whole, seen = (rec / "points.ply").read_bytes(), {}
        for cut in (b"", b"not a cloud", whole[:60], whole[:len(whole) // 2], whole[:whole.index(b"end_header") + 11]):
            (rec / "points.ply").write_bytes(cut)                            # 60: inside the header
            must("cannot be read" in (ag.cover_input_problem(b) or ""), (len(cut), ag.cover_input_problem(b)))
            rep = gate(b, seen=seen)
            must(rep["infra_errors"] and rep["checks"]["mesh_check"] is None and seen["cover"] is False, (len(cut), rep["checks"]))
            must("--points" not in ag.mesh_check_tail(b, cover=False), "a broken cloud became a fault of the object")
        write_ply(rec / "points.ply", surface(BLOCK)[:0])
        must("has no points" in ag.cover_input_problem(b), "an empty cloud")
        write_ply(rec / "points.ply", surface(BLOCK))                        # the format the reconstruction step writes
        must(ag.cover_input_problem(b) is None and ag.support_paths(b)["points"], "a .ply cloud was not found")
        rep = gate(b, seen=seen)
        must(not rep["infra_errors"] and rep["checks"]["mesh_check"] is True and seen["cover"] is True, rep["missing"])
        ok, line = check("mesh", {"name": "s1"}, 0)
        must(ok is True, line)
        tail = ag.mesh_check_tail(b, early=True)
        must("--points" in tail and "--early" in tail, tail)


def blend_parts(faces, change=None, skip=""):
    """{object: its triangles} of a .blend with one object per part; change(part, corners) moves corners."""
    out = {}
    for name, p in faces:
        part = name.split("_")[0]
        p = np.array(p, float) if change is None else change(part, np.array(p, float))
        if name != skip:
            out.setdefault(part, []).extend(p[[0, i, i + 1]] for i in range(1, len(p) - 1))
    return {k: np.array(v) for k, v in out.items()}


def fitted(tmp):
    """The scored fit of the synthetic scene -> (its folder, the faces of its model)."""
    b = scene_folder(tmp)
    score(b)                                                                 # writes corners.json, faces.json, metrics.json
    M = pflib.load_model(str(b / "scripts" / "planefit" / "model.py"))
    return Path(tmp) / "work" / "planefit" / "x01", M.build(dict(zip(M.NAMES, map(float, M.X0))))[0]


def test_known_bad_blend_is_not_the_fitted_model():
    """The fit passes in the photos, but the .blend shows something else."""
    def overhang(part, p):
        low = (part == "cap") & (p[:, 2:] < p[:, 2].max())                   # the eave corners, 0.6 m down the slope
        return p + low * [0, 0.6, -0.36] * np.sign(p[:, 1:2]) * [0, 1, 0] + low * [0, 0, -0.36]
    with tempfile.TemporaryDirectory() as tmp:
        folder, faces = fitted(tmp)
        fit = fit_distance.load([str(folder)])
        must(set(fit.edges) == {"body", "cap"} and not fit.problems and not fit.unseen, fit)
        right = blend_parts(faces)
        must(fit_distance.check(fit, right) == ([], 2), fit_distance.check(fit, right))
        beam = np.array([(0, 0, 4.6), (0.1, 0, 4.6), (0.1, -4.0, 2.2), (0, 0, 4.6), (0.1, -4.0, 2.2), (0, -4.0, 2.2)], float)
        rafters = np.concatenate([beam + [x, 0, 0] for x in np.arange(-3.9, 3.9, 0.4)]).reshape(-1, 3, 3)
        must(fit_distance.check(fit, dict(right, rafters=rafters)) == ([], 2), "rafters that stick out are no longer roof")
        for what, change, skip, want in (
                ("moved 0.6 m", lambda _n, p: p + [0, 0.6, 0], "", {"body", "cap"}),
                ("one part lifted", lambda n, p: p + [0, 0, 0.6 * (n == "cap")], "", {"cap"}),
                ("1 m too long", lambda _n, p: p + (p[:, :1] > 0) * [1.0, 0, 0], "", {"body", "cap"}),
                ("too much overhang", overhang, "", {"cap"}),
                ("a wall missing", None, "body_side0", {"body", "cap"}),
                ("nothing there", lambda _n, p: p + [50, 0, 0], "", {"body", "cap"})):
            fails, n = fit_distance.check(fit, blend_parts(faces, change, skip))
            must(n == 2 and {x.split("'")[1] for x in fails} == want, (what, fails))


def test_only_edges_that_the_photos_place_are_compared():
    """Two photos of many agree by luck, and two photos from one place are one observation."""
    with tempfile.TemporaryDirectory() as tmp:
        folder, faces = fitted(tmp)
        path = folder / "metrics.json"
        text = path.read_text(encoding="utf-8")

        def after(change):
            """the fit when the scores were changed; change(frame records that show the eave, all records, the document)"""
            doc = json.loads(text)
            recs = list(metrics_file.frames_of(doc).values())
            change([r for r in recs if "cap_eave0" in r["edges"]], recs, doc)
            path.write_text(json.dumps(doc), encoding="utf-8")
            return fit_distance.load([str(folder)])

        def has(fit):
            return "cap_eave0" in [e[0] for e in fit.edges["cap"]]

        def luck(_seen, recs, _doc):                                         # two photos from opposite sides agree
            recs.sort(key=lambda r: r["cam"][1])
            for k, r in enumerate(recs):
                r["edges"]["cap_eave0"] = 1.0 if k in (0, len(recs) - 1) else 9.0

        def two(*step):
            def change(seen, _recs, doc):
                for r in seen[1:]:
                    r["edges"].pop("cap_eave0")
                doc["again"] = json.loads(json.dumps(seen[0]))
                doc["again"]["cam"] = [a + b for a, b in zip(seen[0]["cam"], step)]
            return change

        def no_body(_seen, recs, _doc):
            for r in recs:
                r["parts"].pop("body")
                r["edges"] = {k: v for k, v in r["edges"].items() if not k.startswith("body")}
        must(has(after(lambda *_a: None)), "the eave is measured")
        must(not has(after(luck)), "an edge that 2 of 6 photos show was used")
        must(has(after(two(0, 0, 12))), "two photos from two heights place the eave")
        must(not has(after(two(0, 0, 0.3))), "two photos from one place")
        must(not has(after(two(12, 0, 0))), "moving along the eave does not show its height or depth")
        fit = after(no_body)
        must(fit.unseen == ["body"] and fit_distance.check(fit, blend_parts(faces)) == ([], 1), fit.unseen)
        fit = after(lambda _s, recs, _d: [r.pop("cam") for r in recs])
        must(not fit.edges and "older pf_fit" in fit.problems[0], fit.problems)
        after(lambda *_a: None)
        old = time.time() - 600
        for name in ("metrics.json", "faces.json", "corners.json"):          # a newer fit that was not scored
            os.utime(folder / name, (old, old))
            fit = fit_distance.load([str(folder)])
            must(name in fit.problems[0] and "older than params.json" in fit.problems[0], fit.problems)


def test_each_part_is_compared_with_its_newest_fit():
    """A part fitted again in a folder of any name counts as soon as it is the newest score of that part."""
    with tempfile.TemporaryDirectory() as tmp:
        folder, faces = fitted(tmp)
        again = folder / "second_try"
        again.mkdir()
        docs = {n: json.loads((folder / n).read_text(encoding="utf-8")) for n in ("params.json", "corners.json", "faces.json")}
        for e in docs["corners.json"].values():                              # this fit puts the cap 0.6 m higher
            for end in ("a", "b"):
                e[end][2] += 0.6 * (e["part"] == "cap")
        for _n, part, verts in docs["faces.json"]["faces"]:
            for v in verts:
                v[2] += 0.6 * (part == "cap")
        for n, doc in docs.items():
            (again / n).write_text(json.dumps(doc), encoding="utf-8")
        old, new = blend_parts(faces), blend_parts(faces, lambda n, p: p + [0, 0, 0.6 * (n == "cap")])
        for later, right, wrong in ((100, new, old), (-100, old, new)):
            doc = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))
            doc[metrics_file.STAMP] += later
            for r in metrics_file.frames_of(doc).values():                   # it scores the cap only
                r["parts"].pop("body", None)
                r["edges"] = {k: v for k, v in r["edges"].items() if k.startswith("cap")}
            (again / "metrics.json").write_text(json.dumps(doc), encoding="utf-8")
            fit = fit_distance.load([str(folder)])
            must(fit_distance.check(fit, right) == ([], 2) and not fit.unseen, (later, fit_distance.check(fit, right)))
            fails, _n = fit_distance.check(fit, wrong)
            must(len(fails) == 1 and "'cap'" in fails[0], (later, fails))


def test_the_gate_finds_every_fit_and_says_when_there_is_none():
    """Known-bad: a fit kept in the object's own folder was judged by the gate, but the .blend was not compared with it."""
    with tempfile.TemporaryDirectory() as tmp:
        folder, faces = fitted(tmp)
        b = Path(tmp) / "wiki" / "x01"
        flags = lambda: [Path(f) for a, f in zip(*[iter(ag.mesh_check_tail(b)[1:])] * 2) if a == "--fit"]   # noqa: E731
        must([f.resolve() for f in flags()] == [folder.resolve()], flags())
        folder.rename(b / "fit")
        must([f.resolve() for f in flags()] == [(b / "fit").resolve()], flags())
        lifted = blend_parts(faces, lambda n, p: p + [0, 0, 0.6 * (n == "cap")])
        off, lines = fit_distance.report(flags(), lifted)
        must(len(off) == 1 and lines == ["fit: 2 part(s) compared with the .blend, 1 off"], (off, lines))
        off, lines = fit_distance.report(flags(), lifted, early=True)
        must(not off and lines[1].startswith("NOTE fit: part 'cap'") and "not finished" in lines[1], lines)
        (b / "fit" / "params.json").unlink()
        off, lines = fit_distance.report(flags(), lifted)
        must(not off and "not run: no readable params.json" in lines[1], lines)
        off, lines = fit_distance.report([], lifted)
        must(not off and lines[1] == "NOTE fit: .blend against fit not run: no scored fit", lines)


def test_a_face_may_run_on_only_where_photos_do_not_see_it():
    """A small roof may run on inside the main roof; at its free border it may not."""
    quad = lambda *c: np.array(c, float)                                     # noqa: E731
    slope = quad((0, 0, 0), (10, 0, 0), (10, 5, 5), (0, 5, 5))
    flat = lambda y0, y1: quad((3, y0, 2), (6, y0, 2), (6, y1, 2), (3, y1, 2))   # noqa: E731
    cams = np.array([(4.5, -12.0, 12.0), (-8.0, -9.0, 11.0), (17.0, -9.0, 11.0)])
    edges = [("valley", np.array([3.0, 2, 2]), np.array([6.0, 2, 2]), cams),
             ("border", np.array([3.0, -3, 2]), np.array([6.0, -3, 2]), cams)]
    faces = {"main": [("main_slope", slope)], "annex": [("annex_top", flat(-3, 2))]}
    fit = fit_distance.Fit({"annex": edges}, {}, faces, [], [])

    def fails(y0, y1):
        return fit_distance.check(fit, blend_parts([("main_slope", slope), ("annex_top", flat(y0, y1))]))[0]
    must(fails(-3, 2) == [] and fails(-3, 3) == [], (fails(-3, 2), fails(-3, 3)))
    must(len(fails(-4, 2)) == 1 and "border: annex_top goes on past it" in fails(-4, 2)[0], fails(-4, 2))


def test_two_roofs_over_one_wall():
    """Known-bad: a wall under two roofs that both miss it stopped the whole mesh check with a TypeError."""
    def parts(*heights):
        wall = mesh_part("x01_wall_s", lt.box("w", 0, 0, 0, 4, 0.3, 3.0))
        flat = lambda z: np.array([(-1, -1, z), (5, -1, z), (5, 1, z), (-1, 1, z)], float)   # noqa: E731
        return [wall] + [mesh_part(f"x01_roof_{k}", [("top", flat(z))]) for k, z in enumerate(heights)]
    must(support.contact_failures(parts(3.0, 3.9), None, "x01", 0.06) == [], "one roof meets the wall")
    for heights in ((3.4, 3.9), (3.9, 3.4)):
        fails = support.contact_failures(parts(*heights), None, "x01", 0.06)
        must(len(fails) == 1 and "gap 0.90 m" in fails[0], fails)


def test_known_bad_a_crashed_check_is_not_a_pass():
    """Blender ends with exit code 0 when a script raises, so a mesh check that crashed was a PASS."""
    def blender(raises, flag=True):
        def run(cmd, **_kw):                                                 # what Blender does, without Blender
            cmd = [str(c) for c in cmd]
            script = cmd.index("--python")
            if not raises:
                return subprocess.CompletedProcess(cmd, 0, f"{Path(cmd[script + 1]).stem}: PASS\n", "")
            before = cmd[:script] if flag else []
            code = int(before[before.index("--python-exit-code") + 1]) if "--python-exit-code" in before else 0
            return subprocess.CompletedProcess(cmd, code, "Blender 5.3.0\n\nBlender quit\n",
                                               'Traceback (most recent call last):\n  File "x.py"\nTypeError: bad value\n')
        return types.SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)
    with tempfile.TemporaryDirectory() as tmp:
        b = scene_folder(tmp, n=4)
        write_ply(Path(tmp) / "raw" / "reconstruction" / "points.ply", surface(BLOCK))
        (b / "structure.json").write_text(json.dumps({"parts": [{"id": "x01_a"}]}), encoding="utf-8")
        versions(b, ["x01_v1.blend"])
        keep = ag.subprocess
        try:
            for flag in (True, False):                                       # False: only the missing verdict line tells
                ag.subprocess = blender(True, flag)
                rep = ag.check_building(b, mesh_check=True, card_check="require")
                must(not rep["ok"] and rep["checks"]["mesh_check"] is None, rep["checks"])
                must(rep["checks"]["card_check"] is None, rep["checks"])
                must(len(rep["infra_errors"]) == 2 and all("did not finish" in x and "TypeError: bad value" in x
                                                           for x in rep["infra_errors"]), rep["infra_errors"])
                must(not any("failed on" in m for m in rep["missing"]), rep["missing"])
                for kind in ("mesh", "card:shell"):
                    ok, line = ss.make_checker(b, ag, {"gate": {}})(kind, {"name": "s1"}, 0)
                    must(ok is None and line.startswith("infra_error:"), (kind, ok, line))
            ag.subprocess = blender(False)
            rep = ag.check_building(b, mesh_check=True, card_check="require")
            must(rep["checks"]["mesh_check"] is True and rep["checks"]["card_check"] is True and not rep["infra_errors"], rep)
        finally:
            ag.subprocess = keep
    keep, le.audit_building = le.audit_building, lambda *a, **k: [][0]       # the line check, outside Blender
    try:
        rep = le.apply_to_report({"ok": True}, "x01", "warn", log=lambda *a: None)
    finally:
        le.audit_building = keep
    must(not rep["ok"] and "IndexError" in rep["infra_errors"][0] and rep["checks"]["line_edges"] is None, rep)
    said = lambda code, text: ag.verdict("mesh_check", subprocess.CompletedProcess([], code, text, ""))[0]   # noqa: E731
    must([said(0, "mesh_check: PASS"), said(1, "FAIL x\nmesh_check: FAIL"), said(1, "Error: cannot read file"), said(0, ""),
          said(-11, "mesh_check: PASS")] == [True, False, False, None, None], "exit codes")


def test_every_blender_call_reports_a_crash():
    """A command that runs a script in Blender sets --python-exit-code before --python, else a crash ends with exit 0."""
    calls, bad = 0, []
    for path in sorted(SK.rglob("*.py")) + sorted((ROOT / "examples").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            words = [getattr(e, "value", None) for e in node.elts] if isinstance(node, ast.List) else []
            if "--python" in words:
                calls += 1
                if "--python-exit-code" not in words[:words.index("--python")]:
                    bad.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    must(calls >= 10 and not bad, (calls, bad))


def versions(bdir, names, age=None):
    bdir.mkdir(parents=True, exist_ok=True)
    now = time.time() - 1000
    for k, n in enumerate(names):
        (bdir / n).write_bytes(b"BLENDER-v400" + bytes([k]) * 64)
        t = now + (age or {}).get(n, 0.0)
        os.utime(bdir / n, (t, t))


def test_equal_times_pick_the_highest_version():
    """A clone or a copy gives every version one time. The newest time then picked _v1 over _v3."""
    with tempfile.TemporaryDirectory() as tmp:
        b = Path(tmp) / "wiki" / "x01"
        versions(b, ["x01_v9.blend", "x01_v10.blend", "x01_v1.blend", "x01.blend"], {"x01_v1.blend": 2.0})
        want = "x01_v10.blend"                                               # _v10 is after _v9, and 2 s is a tie
        got = {"find": newest_blend.find(b), "stage": ss.gate_newest_blend(b, ag), "judge": judge_evidence.newest_blend(b),
               "review": review_common.newest_blend(b)}
        must(all(p is not None and p.name == want for p in got.values()), got)
        must(ag.check_building(b)["newest_blend"] == want, "artifact gate")
        os.utime(b / "x01_v1.blend", None)                                   # really saved later: the time decides
        got = [newest_blend.find(b), ss.gate_newest_blend(b, ag), judge_evidence.newest_blend(b), review_common.newest_blend(b)]
        must(all(p.name == "x01_v1.blend" for p in got), got)
        c = Path(tmp) / "wiki" / "x02"
        versions(c, ["part_a_v2.blend", "part_a_v3.blend"])
        must(merge_scene.pick_blend(c, "x02")[0].name == "part_a_v3.blend", merge_scene.pick_blend(c, "x02"))


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        t0 = time.time()
        try:
            t()
            print(f"  ok    {t.__name__} ({time.time() - t0:.1f} s)", flush=True)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print(f"  FAIL  {t.__name__}: {exc.__class__.__name__}: {str(exc)[:900]}", flush=True)
    print(f"FAILED {fails}" if fails else "ALL PASSED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
