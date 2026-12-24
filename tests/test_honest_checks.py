#!/usr/bin/env python3
"""Honest checks: a model in the wrong place does not pass, and a check that had nothing to look at says so.

    python tests/test_honest_checks.py

Synthetic solids only, photographed by a ring of cameras; no Blender. Every known-good scene has known-bad twins that
change one thing: the cameras moved one metre, no point cloud, a part moved or too long
in the .blend, a check that crashes, versions with equal file times.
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
import review_common  # noqa: F401,E402
import judge_evidence  # noqa: E402
import merge_scene  # noqa: E402
import metrics_file  # noqa: E402
import newest_blend  # noqa: E402
import parts_gate as pg  # noqa: E402
import sbs as pf_critic  # noqa: E402
import pf_fit  # noqa: E402
import pf_fit as fit_diag  # noqa: E402
CRITIC = SK / "360-metric-grid" / "scripts" / "sbs.py"
import pflib  # noqa: E402
import factory_runner as ss  # noqa: E402
import test_parts_gate as pt  # noqa: E402

ONE_METRE = (0.7, 0.7)                  # 0.99 m, the camera shift that used to pass


def must(cond, detail):
    if not cond:
        raise AssertionError(detail)


def box(name, x0, y0, z0, x1, y1, z1):
    """The faces of a closed box: (name, corners)."""
    c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    out = [(f"{name}_side{k}", [(*c[k], z0), (*c[k - 3], z0), (*c[k - 3], z1), (*c[k], z1)]) for k in range(4)]
    out += [(f"{name}_ground", [(*p, z0) for p in c[::-1]]), (f"{name}_roof", [(*p, z1) for p in c])]
    return [(n, np.array(p, float)) for n, p in out]


def shade(faces, cam):
    """A picture of the solids: flat colours, dark outlines, far faces painted first."""
    img = np.full((cam["H"], cam["W"], 3), (220, 190, 160), np.uint8)
    light = np.array([0.25, -0.45, 0.86])
    rows = []
    for name, p in faces:
        n = np.cross(p[1] - p[0], p[2] - p[1])
        uv, z = pflib.proj(cam, p)
        tone = 0.35 + 0.65 * max(0.0, float(n @ light) / np.linalg.norm(n))
        rows.append((float(np.median(z)), np.round(uv).astype(np.int32),
                     [tone * c for c in ((40, 45, 150) if "roof" in name else (170, 185, 200))]))
    for _z, uv, color in sorted(rows, key=lambda r: -r[0]):
        cv2.fillConvexPoly(img, uv, color)
        cv2.polylines(img, [uv], True, (20, 20, 20), 2, cv2.LINE_AA)
    return img


def ring(n, target, r=30.0, h=16.0, folder=Path("."), w=1200, ht=900, f=1100.0):
    """n cameras on a circle at height h, all looking at the target."""
    out = []
    for k in range(n):
        a = 2 * np.pi * k / n
        eye = np.array([target[0] + r * np.cos(a), target[1] + r * np.sin(a), h])
        z = (target - eye) / np.linalg.norm(target - eye)
        x = np.cross(z, [0.0, 0.0, 1.0])
        x /= np.linalg.norm(x)
        m = np.eye(4)
        m[:3] = np.column_stack([x, np.cross(z, x), z, eye])
        out.append({"name": f"v{k:02d}", "file": str(folder / f"v{k:02d}.png"), "c2w": m, "w2c": np.linalg.inv(m), "fx": f,
                    "fy": f, "cx": w / 2.0, "cy": ht / 2.0, "W": w, "H": ht, "width": w, "height": ht})
    return out


BLOCK = box("block", 0, 0, 0, 12, 8, 4)


def moved(cams, shift):
    """The same photos with every solved camera moved: the model is that far off in the photos."""
    out = []
    for c in cams:
        m = np.array(c["c2w"], float)
        m[:2, 3] += shift
        out.append(dict(c, c2w=m, w2c=np.linalg.inv(m)))
    return out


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
    true = ring(n, (0, 0, 2.2), r=17, h=8, folder=tmp / "raw" / "frames", w=800, ht=600, f=760.0)
    rng = np.random.default_rng(1)
    rows = []
    for t, c in zip(true, moved(true, shift)):
        im = shade(faces, t).astype(float) + texture((600, 800), grey, rng)[..., None]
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


# ----------------------------------------------------------------------------- the critic sheet
def test_critic_sheet_draws_only_edges_that_the_camera_sees():
    """A crate with a thin wide lid. The crate's top edge is 0.10 m under the lid, less than 1 % of the camera distance."""
    with tempfile.TemporaryDirectory() as tmp:
        cam = ring(1, (0, 0, 1), r=13, h=16, folder=Path(tmp), w=800, ht=600, f=1800.0)[0]
        cv2.imwrite(cam["file"], np.full((600, 800, 3), 128, np.uint8))
        faces = box("crate", -1, -1, 0, 1, 1, 1) + box("lid", -1.4, -1.4, 1, 1.4, 1.4, 1.1)
        rim, under = (("e", "g", np.array([x, -x, z]), np.array([x, x, z])) for x, z in ((1.4, 1.1), (1.0, 1.0)))

        def sheet(*edges):
            M = types.SimpleNamespace(build=lambda P: (faces, edges), pose=lambda P: (np.eye(3), np.zeros(3)),
                                      part_of=lambda name: name.split("_")[0])
            return pf_critic.row_for(M, {}, cam, "v00", 1200)[0]
        must(np.abs(sheet(rim).astype(int) - sheet()).max() > 100, "the rim of the lid is not drawn")
        must(np.array_equal(sheet(rim, under), sheet(rim)), "an edge under the lid is drawn")


def test_known_bad_critic_photo_that_cannot_be_read():
    """The frame is named and the script fails, so a sheet with a missing row is not taken for the whole set."""
    with tempfile.TemporaryDirectory() as tmp:
        b = scene_folder(tmp, n=2)
        (Path(tmp) / "raw" / "frames" / "v01.png").write_bytes(b"")
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            rc = pf_critic.main(["--model", str(b / "scripts" / "planefit" / "model.py"), "--frames",
                                 str(Path(tmp) / "raw" / "frames.json"), "--frame", "v00,v01", "--out", str(b / "critic.jpg")])
        must(rc == 1 and "no row for v01 (cannot read" in said.getvalue() and (b / "critic.jpg").is_file(), (rc, said.getvalue()))


# ----------------------------------------------------------------------------- the .blend, the cloud and the fit (B1)
def write_ply(path, pts):
    head = f"ply\nformat binary_little_endian 1.0\nelement vertex {len(pts)}\n" \
           "property float x\nproperty float y\nproperty float z\nend_header\n"
    Path(path).write_bytes(head.encode() + np.asarray(pts, "<f4").tobytes())


def surface(faces, step=0.25):
    """Points on every face but the ground one."""
    out = []
    for name, p in faces:
        a, u, v = p[0], p[1] - p[0], p[3] - p[0]
        s, t = np.meshgrid(np.arange(step / 2, 1, step / np.linalg.norm(u)), np.arange(step / 2, 1, step / np.linalg.norm(v)))
        if "ground" not in name:
            out.append(a + s.reshape(-1, 1) * u + t.reshape(-1, 1) * v)
    return np.vstack(out)


def gate(bdir, mesh_ok=True, objects=None, seen=None, **kw):
    """check_building with a faked Blender run. seen (a dict) gets the options of that run."""
    blend = bdir / "x01_v1.blend"
    blend.write_bytes(b"BLENDER-v400" + b"\0" * 64)
    old = time.time() - 120
    os.utime(blend, (old, old))
    line = "mesh_check: ok | NOTE coverage not run: no point cloud" if mesh_ok else "FAIL loose part"

    def run_mesh(*_a, json_out=None, **_kw):
        (seen if seen is not None else {}).update(_kw)
        Path(json_out).write_text(json.dumps({"objects": objects or {}}), encoding="utf-8")
        return mesh_ok, line, []
    keep = ag.run_mesh_check
    ag.run_mesh_check = run_mesh
    try:
        return ag.check_building(bdir, mesh_check=True, **kw)
    finally:
        ag.run_mesh_check = keep


def test_known_bad_no_cloud_is_not_a_pass():
    """Solved photos without a cloud: the scene is broken, so the gate cannot pass and no repair session starts."""
    with tempfile.TemporaryDirectory() as tmp:
        b = scene_folder(tmp, n=4)
        rec = Path(tmp) / "raw" / "reconstruction"
        must(ag.mesh_check_files(b)["points"] is None and "no point cloud" in ag.cover_input_problem(b), "no cloud")
        rep = gate(b)
        must(rep["infra_errors"] and not rep["ok"] and rep["checks"]["mesh_check"] is None, rep["checks"])
        must(any(m.startswith("infra_error: photo coverage not run") for m in rep["missing"]), rep["missing"])
        must(any(w.startswith("NOTE coverage not run") for w in rep["warnings"]), rep["warnings"])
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
        must(ag.cover_input_problem(b) is None and ag.mesh_check_files(b)["points"], "a .ply cloud was not found")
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

        def flags():
            tail = ag.mesh_check_tail(b)
            return [Path(tail[i + 1]) for i, x in enumerate(tail) if x == "--fit"]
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
        versions(b, ["x01_v1.blend"])
        keep = ag.subprocess
        try:
            for flag in (True, False):                                       # False: only the missing verdict line tells
                ag.subprocess = blender(True, flag)
                rep = ag.check_building(b, mesh_check=True)
                must(not rep["ok"] and rep["checks"]["mesh_check"] is None, rep["checks"])
                must(len(rep["infra_errors"]) == 1 and all("did not finish" in x and "TypeError: bad value" in x
                                                           for x in rep["infra_errors"]), rep["infra_errors"])
                must(not any("failed on" in m for m in rep["missing"]), rep["missing"])
                ok, line = ss.make_checker(b, ag, {"gate": {}})("mesh", {"name": "s1"}, 0)
                must(ok is None and line.startswith("infra_error:"), (ok, line))
            ag.subprocess = blender(False)
            rep = ag.check_building(b, mesh_check=True)
            must(rep["checks"]["mesh_check"] is True and not rep["infra_errors"], rep)
        finally:
            ag.subprocess = keep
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
    must(calls >= 7 and not bad, (calls, bad))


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




# --- fit diagnostics (was test_fit_diag.py). A failed check raises.
ROOT = Path(__file__).resolve().parents[1]
OUTLINE = ROOT / '.claude' / 'skills' / '360-outline-fit' / 'scripts'
sys.path.insert(0, str(OUTLINE))
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / '360-build-factory' / 'scripts'))
H = W = 200

def check(cond, msg):
    if not cond:
        raise AssertionError(msg)

def rect(y0, y1, x0, x1):
    m = np.zeros((H, W), bool)
    m[y0:y1, x0:x1] = True
    return m

def iou(a, b):
    return round(float((a & b).sum() / max((a | b).sum(), 1)), 3)

def record(model, ref, edge, parts=None):
    r = {'edge_med': edge, 'iou': iou(model, ref), 'sil': fit_diag.sil_diag(model, ref), 'limits': [4.0, 0.9], 'parts': parts or {}}
    r['why'] = fit_diag.frame_why(r)
    r['pass'] = not r['why']
    return r

def has(lines, *bits):
    return any((all((b in ln for b in bits)) for ln in lines))

def test_sil_diag_signs():
    ref = rect(50, 100, 40, 80)
    d = fit_diag.sil_diag(rect(10, 100, 40, 80), ref)
    check(d['top'] == 40 and d['bottom'] == 0 and (d['left'] == 0) and (d['right'] == 0), 'a model 40 px taller: top +40, other sides 0 ({})'.format(d))
    d = fit_diag.sil_diag(rect(50, 100, 30, 90), ref)
    check(d['left'] == 10 and d['right'] == 10 and (d['area_ratio'] == 1.5), 'a wider model: left/right +10 ({})'.format(d))
    d = fit_diag.sil_diag(rect(50, 100, 40, 80), np.zeros((H, W), bool))
    check(d['ref_empty'] and 'top' not in d, 'an empty mask is flagged ({})'.format(d))

def test_known_bad_too_tall():
    """Known-bad: the model is 40 px too tall in every frame; the line names the direction, count and median."""
    frames = {'f%02d' % i: record(rect(10, 100, 40, 80), rect(50, 100, 40, 80), 6.5) for i in range(7)}
    lines = fit_diag.summary(frames)
    check(has(lines, 'TOO TALL', '7/7', '+40'), 'too tall named with 7/7 and +40 ({})'.format(lines))
    check(has(lines, 'edge > 4 px in 7', 'IoU < 0.9 in 7'), 'counts by limit ({})'.format(lines[:1]))
    check(has(lines, 'f00: edge 6.5 > 4 px', 'IoU'), 'worst frame carries its numbers')
    check(not has(lines, 'EMPTY') and (not has(lines, 'silhouette suspect')), 'not blamed on the mask')

def test_known_bad_empty_mask():
    """Known-bad: an empty mask in every frame is named, and not the model."""
    frames = {'f%d' % i: record(rect(50, 100, 40, 80), np.zeros((H, W), bool), 2.0) for i in range(5)}
    lines = fit_diag.summary(frames)
    check(has(lines, 'EMPTY', '5/5', 'fix the masks'), 'empty mask named ({})'.format(lines))
    check(not has(lines, 'TOO TALL') and (not has(lines, 'TOO WIDE')), 'no model direction from an empty mask')
    check(all((fit_diag.frame_cause(r) == 'mask' for r in frames.values())), 'cause class mask')

def test_known_bad_edges_pass_iou_fails():
    """Known-bad: edges on the photo lines, IoU low in most frames: check the mask first."""
    frames = {'f%d' % i: record(rect(50, 100, 40, 80), rect(40, 120, 20, 120), 2.1) for i in range(4)}
    frames['ok'] = record(rect(50, 100, 40, 80), rect(50, 100, 40, 80), 1.0)
    lines = fit_diag.summary(frames)
    check(has(lines, 'silhouette suspect', '4/4', 'magenta'), 'mask suspect named ({})'.format(lines))
    check(not has(lines, 'ok:'), 'a passing frame is not listed')

def test_without_masks_the_edges_decide():
    """No mask, no IoU: nothing is said about one, and what the photos show in 3D comes before the pixel numbers."""
    bare = {'edge_med': 2.0, 'iou': None, 'sil': {}, 'limits': [4.0, 0.9], 'parts': {}, 'pass': False, 'cloud': ['size: the model is 0.51 m too short at its end at 2.9, 0.8', 'coverage: 18% of the points']}
    check(fit_diag.frame_why(bare) == [], 'edges within 4 px are enough')
    lines = fit_diag.summary({'f%d' % i: dict(bare, edge_med=7.0) for i in range(3)})
    check(lines[0] == 'limits: edge > 4 px in 3 of 3 failing frame(s)' and (not has(lines, 'IoU')) and (not has(lines, 'mask')), 'only the edges are named ({})'.format(lines))
    check([ln[:8] for ln in lines[1:4]] == ['3D: size', '3D: cove', 'f0: edge'], '3D lines, then the frames ({})'.format(lines))

def test_shift_width_and_parts():
    up = {'f%d' % i: record(rect(30, 80, 40, 80), rect(50, 100, 40, 80), 9.0) for i in range(3)}
    check(has(fit_diag.summary(up), 'shifted UP'), 'top + and bottom - read as shifted up')
    wide = {'f%d' % i: record(rect(50, 100, 20, 100), rect(50, 100, 40, 80), 7.0) for i in range(3)}
    check(has(fit_diag.summary(wide), 'TOO WIDE', '3/3'), 'left + right read as too wide')
    narrow = {'f%d' % i: record(rect(50, 100, 50, 70), rect(50, 100, 40, 80), 7.0) for i in range(3)}
    check(has(fit_diag.summary(narrow), 'TOO NARROW'), 'too narrow')
    parts = {'f%d' % i: record(rect(50, 100, 40, 80), rect(50, 100, 40, 80), 6.0, {'roof_N': [9.5, 120, 0.2], 'walls': [1.0, 300, 0.99]}) for i in range(4)}
    lines = fit_diag.summary(parts)
    check(has(lines, 'parts off', 'roof_N', '4/4') and (not has(lines, 'walls >')), 'the part over the limit is named')
    check(has(lines, 'edges only'), 'IoU passes, edges fail: edges only')
    mixed = {'a': record(rect(10, 100, 40, 80), rect(50, 100, 40, 80), 6.0), 'b': record(rect(50, 100, 40, 80), rect(10, 100, 40, 80), 6.0), 'c': record(rect(50, 100, 40, 80), rect(50, 110, 40, 80), 6.0)}
    check(not has(fit_diag.summary(mixed), 'direction:'), 'no majority, no direction claimed')

def test_legacy_and_limits_and_pass():
    lines = fit_diag.summary({'f1': {'pass': False, 'edge_med': 6.0, 'iou': 0.95}, 'f2': {'pass': True}})
    check(has(lines, 'f1: edge 6 > 4 px') and (not has(lines, 'direction')), 'old record: numbers, no direction')
    check(fit_diag.summary({'f1': {'pass': False}}) != [], 'a bare record still gets a line')
    r = {'pass': False, 'edge_med': 3.0, 'iou': 0.96, 'limits': [2.0, 0.95]}
    check(fit_diag.frame_why(r) == ['edge 3 > 2 px'], "the record's own limits are used ({})".format(fit_diag.frame_why(r)))
    good = {'f%d' % i: record(rect(50, 100, 40, 80), rect(50, 100, 40, 80), 1.0) for i in range(3)}
    check(fit_diag.summary(good) == [], 'all PASS: no summary')

def _scene(d):
    b = Path(d) / 'wiki' / 'b01'
    b.mkdir(parents=True)
    return b

def test_stage_line_and_lookup():
    with tempfile.TemporaryDirectory() as d:
        b = _scene(d)
        w = Path(d) / 'work' / 'planefit' / 'B01'
        w.mkdir(parents=True)
        frames = {'f%02d' % i: record(rect(10, 100, 40, 80), rect(50, 100, 40, 80), 6.5) for i in range(7)}
        now = time.time()
        metrics_file.write_metrics(w / 'metrics.json', frames)
        ok, line = ss.fit_result(b, since=now - 1)
        check(not ok and '7/7 frames FAIL' in line, 'work/planefit/B01 is read for wiki/b01 ({})'.format(line[:80]))
        check('TOO TALL' in line and 'not the Blender shell' in line, 'stage line carries direction and scope note')
        (w / 'metrics.json').unlink()
        metrics_file.write_metrics(w / 'metrics_eval.json', frames)
        ok, line = ss.fit_result(b, since=now - 1)
        check(not ok and 'looked in' in line and ('work' in line), 'no verdict: the line names where it looked ({})'.format(line))
        hint = ss.check_lines({'checks': ['fit']}, 'wiki/b01', 'B01')[0]
        check('work/planefit/b01' in hint and '--eval-only' in hint, 'the fit hint names the out-dir and eval-only')

def test_model_lint_refuses_tilt_and_split_sides():
    """pf_fit refuses a model with a free tilt or a side pair fitted apart; pinned or declared ones pass."""

    def lint(extra, **attrs):
        params = [('yaw', 0, -8, 8), ('hu', 4, 3, 5), ('hv', 2.5, 2, 3), ('ze', 3, 2.5, 3.5), ('zr', 4.6, 4, 5.5)] + extra
        return pflib.model_lint(types.SimpleNamespace(NAMES=[p[0] for p in params], LO=np.array([p[2] for p in params], float), HI=np.array([p[3] for p in params], float), **attrs))
    free = [('tilt', 0, -3, 3), ('ov_S', 0.3, 0.1, 0.5), ('ov_N', 0.3, 0.1, 0.5)]
    check(lint([('ov', 0.3, 0.1, 0.5)]) == [], 'one overhang for both sides passes')
    bad = lint(free)
    check(len(bad) == 2 and 'tilt' in bad[0] and ('ov_N' in bad[1]) and ('ov_S' in bad[1]), 'tilt and split sides ({})'.format(bad))
    check(lint([('hv_front', 2, 1, 3), ('hv_back', 2, 1, 3)]) != [], 'front and back fitted apart')
    check(lint([('roll_deg', 0.0, -0.001, 0.001)]) == [], 'a pinned tilt is measured, not free')
    why = {'tilt': 'leaning barn, frames 12 and 40', 'ov': 'lower over the open bay'}
    check(lint(free, ASYMMETRIC=why) == [], 'a declared asymmetry with its reason passes')

def test_known_bad_malformed_model():
    """A model.py without NAMES/X0/LO/HI/build/pose raised SystemExit, which flew past `except Exception` guards and ended
    a thread. The library raises a ValueError; a script still exits 1 with the message, not a traceback."""
    with tempfile.TemporaryDirectory() as d:
        model = Path(d) / 'model.py'
        model.write_text('# model\n', encoding='utf-8')
        (Path(d) / 'frames.json').write_text('{}', encoding='utf-8')
        try:
            pflib.load_model(str(model))
            got = None
        except Exception as exc:
            got = exc
        check(isinstance(got, ValueError) and 'must define NAMES' in str(got), 'load_model raises a ValueError ({!r})'.format(got))
        r = subprocess.run([sys.executable, str(CRITIC), '--model', str(model), '--frames', str(Path(d) / 'frames.json'), '--out', str(Path(d) / 'critic.jpg')], capture_output=True, text=True, timeout=120)
        check(r.returncode == 1 and 'must define NAMES' in r.stderr and ('Traceback' not in r.stderr), 'the script exits 1 with the message ({}, {})'.format(r.returncode, r.stderr[-300:]))


if __name__ == "__main__":
    sys.exit(main())
