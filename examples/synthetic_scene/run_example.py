#!/usr/bin/env python3
"""run_example.py - drive the whole toolkit on the tiny synthetic scene and gate the result.

    py run_example.py                                   # no Blender: QA images from the committed scene + lint + gate
    py run_example.py --blender "C:/.../blender.exe"    # full run: regenerate scene, exact-camera renders, sbs, walk,
                                                        #   close-ups, render-accuracy test, gate --mesh-check
    py run_example.py --blender blender --engine cycles --samples 8   # CI (no GPU: Cycles on the CPU)
    py run_example.py --negative                        # the gate must FAIL on broken copies of b01 (CI self-test)

Options: --scene DIR (default: scene/ next to this file), --keep (do not regenerate an existing scene with Blender),
--tol PX (render accuracy tolerance, default 1.5).
Steps (each prints one line; any failure exits 1):
  1  [Blender] make_scene.py: 3 staged .blend versions, 3 photos, frames.json, point cloud, truth.json
  2  section_plan / section_cross from the point cloud; local ground = densest z bin around the building
  3  pick_sides.py ranks cameras per wall; grid.py draws the numbered 1 m grid on the best photo of each wall
  4  fit_* overlays: the reference outline projected with frame.py (a real scene uses the outline-fit tools here)
  5  [Blender] render_cams.py from the EXACT photo cameras (B01 only, transparent) -> sbs.py photo|model|blend
  6  [Blender] render accuracy: alpha box of each render vs frame.py projection of the true vertices (<= --tol px)
  7  [Blender] views.py walk + closeup rigs -> render_cams.py -> contact_sheet.py / close-up JPGs
  8  wiki pages (index, log, materials, neighbors, HANDOFF), wiki_lint.py, artifact_gate.py [--mesh-check]
Needs numpy + Pillow. Paths are arguments; nothing outside --scene is written.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
S = REPO / ".claude" / "skills"
TK = S / "360-metric-grid" / "scripts"
QA_TOOLS = S / "360-visual-qa" / "scripts"
GATE = S / "360-build-factory" / "scripts" / "artifact_gate.py"
LINT = S / "360-scene-wiki" / "scripts" / "wiki_lint.py"
sys.path.insert(0, str(TK))
from frame import load_frames, project  # noqa: E402

WALLS = {  # outward normal = u x v; world coordinates (building centre 10, 5)
    "south": {"origin": [6.0, 2.5, 0.0], "u": [1, 0, 0], "v": [0, 0, 1], "width": 8.0, "height": 3.0},
    "east": {"origin": [14.0, 2.5, 0.0], "u": [0, 1, 0], "v": [0, 0, 1], "width": 5.0, "height": 3.0},
    "west": {"origin": [6.0, 7.5, 0.0], "u": [0, -1, 0], "v": [0, 0, 1], "width": 5.0, "height": 3.0},
}
PARTS = ["door:8.0,2.5,1.05:0,-1", "win_s1:10.6,2.5,1.45:0,-1", "win_e:14,5,1.45:1,0", "gable_e:14,5,3.7:1,0"]


def say(step, msg):
    print(f"[{step}] {msg}", flush=True)


def run(cmd, step, quiet=True):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode != 0:
        print((r.stdout + r.stderr)[-3000:])
        raise SystemExit(f"[{step}] FAILED (exit {r.returncode}): {' '.join(str(c) for c in cmd[:4])} ...")
    if not quiet:
        print(r.stdout.rstrip())
    return r.stdout


def blender_run(a, blend, script, args, step):
    cmd = [a.blender, "-b"] + ([blend] if blend else []) + ["--factory-startup", "--python", script, "--"] + args
    return run(cmd, step)


# ----------------------------------------------------------------------------- 2 sections + ground
def sections(scene, qa, truth):
    P = np.load(scene / "raw" / "reconstruction" / "points.npz")["xyz"].astype(float)
    ox, oy = truth["origin"]
    near = P[(np.abs(P[:, 0] - ox) < 9) & (np.abs(P[:, 1] - oy) < 7)]
    hist, edges = np.histogram(near[:, 2], bins=np.arange(-1.0, 6.0, 0.05))
    z0 = edges[hist.argmax()] + 0.025                         # densest z bin = the local ground ...
    ground = round(float(np.median(near[np.abs(near[:, 2] - z0) < 0.05, 2])), 3) + 0.0   # ... refined by the median
    bld = near[near[:, 2] > ground + 0.3]

    def canvas(xr, yr, px):
        w, h = int((xr[1] - xr[0]) * px) + 120, int((yr[1] - yr[0]) * px) + 100
        im = Image.new("RGB", (w, h), (24, 24, 28)); d = ImageDraw.Draw(im)
        to = lambda x, y: (60 + (x - xr[0]) * px, h - 50 - (y - yr[0]) * px)
        for gx in np.arange(np.ceil(xr[0]), xr[1] + 1e-6, 1.0):
            d.line([to(gx, yr[0]), to(gx, yr[1])], fill=(50, 50, 58)); d.text(to(gx, yr[0]), f"{gx:.0f}", fill=(150, 150, 150))
        for gy in np.arange(np.ceil(yr[0]), yr[1] + 1e-6, 1.0):
            d.line([to(xr[0], gy), to(xr[1], gy)], fill=(50, 50, 58)); d.text((8, to(xr[0], gy)[1] - 6), f"{gy:.0f}", fill=(150, 150, 150))
        return im, d, to

    im, d, to = canvas((ox - 6, ox + 6), (oy - 4.5, oy + 4.5), 60)
    for x, y in bld[:, :2]:
        d.point(to(x, y), fill=(240, 200, 90))
    d.text((60, 10), f"section_plan: points above ground+0.3 m (ground z = {ground:+.2f} m, densest bin); 1 m grid, world x/y",
           fill=(230, 230, 230))
    im.save(qa / "section_plan.jpg", quality=90)
    sl = near[np.abs(near[:, 0] - ox) < 0.25]
    im, d, to = canvas((oy - 4.5, oy + 4.5), (ground - 0.5, ground + 5.5), 70)
    for y, z in sl[:, 1:]:
        d.point(to(y, z), fill=(120, 200, 250))
    d.line([to(oy - 4.5, ground), to(oy + 4.5, ground)], fill=(90, 220, 120), width=2)
    d.text((60, 10), f"section_cross x={ox:.1f}+-0.25 m: y (horizontal) vs z; green = local ground {ground:+.2f} m",
           fill=(230, 230, 230))
    im.save(qa / "section_cross_x.jpg", quality=90)
    zmax = float(np.percentile(bld[:, 2], 99.5))
    return ground, zmax


# ----------------------------------------------------------------------------- 4 reference outline overlays
def outline_edges(truth):
    ox, oy = truth["origin"]; x0, x1, y0, y1 = truth["footprint_local"]
    e, r = truth["eave_z"], truth["ridge_z"]; yc = (y0 + y1) / 2
    P = lambda x, y, z: (ox + x, oy + y, z)
    segs = []
    for z in (0.0, e):
        c = [P(x0, y0, z), P(x1, y0, z), P(x1, y1, z), P(x0, y1, z)]
        segs += [(c[i], c[(i + 1) % 4]) for i in range(4)]
    for x in (x0, x1):
        segs += [(P(x, y0, 0), P(x, y0, e)), (P(x, y1, 0), P(x, y1, e)), (P(x, y0, e), P(x, yc, r)), (P(x, y1, e), P(x, yc, r))]
    segs.append((P(x0, yc, r), P(x1, yc, r)))
    return segs


def fit_overlays(scene, qa, frames, truth):
    for name, f in frames.items():
        im = Image.open(f["file"]).convert("RGB"); d = ImageDraw.Draw(im)
        for a, b in outline_edges(truth):
            uv, z = project(f, np.array([a, b]))
            if (z > 0).all():
                d.line([tuple(uv[0]), tuple(uv[1])], fill=(255, 220, 0), width=2)
        d.text((10, 10), f"fit_{name}: reference outline projected with frame.py (edge/IoU check: outline-fit skill)",
               fill=(255, 255, 255))
        im.save(qa / f"fit_{name}.jpg", quality=90)


# ----------------------------------------------------------------------------- 6 render accuracy
def render_accuracy(frames, truth, renders, tol):
    V = np.array(truth["b01_vertices"], float); worst = 0.0; rows = []
    for name, f in frames.items():
        alpha = np.asarray(Image.open(renders / f"model_{name}.png").convert("RGBA"))[..., 3]
        ys, xs = np.where(alpha > 127)
        box_r = np.array([xs.min(), ys.min(), xs.max() + 1, ys.max() + 1], float)
        uv, z = project(f, V)
        box_p = np.array([uv[:, 0].min(), uv[:, 1].min(), uv[:, 0].max(), uv[:, 1].max()])
        err = float(np.abs(box_r - box_p).max()); worst = max(worst, err)
        rows.append(f"{name} cx={f['cx']:.0f} cy={f['cy']:.0f} err={err:.2f}px")
    return worst, rows


# ----------------------------------------------------------------------------- 8 wiki pages
def write_wiki(scene, ground, zmax, worst, blender_used):
    wiki = scene / "wiki"; b = wiki / "b01"
    (wiki / "index.md").write_text(
        "# Queue\n\n| # | id | name | kind | quality | photos | status |\n|---|----|------|------|---------|--------|--------|\n"
        "| 1 | b01 | gable house | house | synthetic | 3 | DONE |\n", encoding="utf-8")
    (wiki / "log.md").write_text(
        "# Log\n\n## [2026-12-13] ingest | b01 | synthetic scene from make_scene.py (3 photos, point cloud)\n\n"
        "## [2026-12-13] build | b01 | v1 shell, v2 infill, v3 roof; QA by run_example.py; gate PASS\n", encoding="utf-8")
    (wiki / "materials.md").write_text(
        "# Materials\n\n| material | RGB | how measured | metallic | roughness | owner-confirmed |\n|---|---|---|---|---|---|\n"
        "| plaster_beige | 0.80 0.72 0.58 | synthetic (known) | 0 | 0.7 | n/a |\n"
        "| roof_tile_red | 0.55 0.17 0.10 | synthetic (known) | 0 | 0.7 | n/a |\n"
        "| door_wood | 0.30 0.17 0.09 | synthetic (known) | 0 | 0.7 | n/a |\n"
        "| glass_dark | 0.10 0.13 0.17 | synthetic (known) | 0 | 0.1 | n/a |\n", encoding="utf-8")
    (wiki / "neighbors.md").write_text(
        "# Neighbors\n\n| id | position (x, y) | height | touches |\n|---|---|---|---|\n| b01 | 10, 5 | 4.75 m | none |\n",
        encoding="utf-8")
    qa = sorted(p.relative_to(b).as_posix() for p in (b / "qa").glob("*") if p.is_file())
    acc = f"{worst:.2f} px (max box error over 3 photos)" if worst is not None else "not run (no Blender)"
    old = (b / "HANDOFF.md").read_text(encoding="utf-8") if (b / "HANDOFF.md").exists() else ""
    if worst is None and "render accuracy: " in old:            # keep the last Blender run's figure
        acc = old.split("render accuracy: ", 1)[1].splitlines()[0]
    (b / "HANDOFF.md").write_text(
        "# b01 HANDOFF\n\n"
        "## 1. Current version .blend\n\nwiki/b01/b01_v3.blend (v1 shell, v2 infill, v3 roof; collection B01)\n\n"
        "## 2. Script rebuild order\n\nexamples/synthetic_scene/make_scene.py builds v1 -> v2 -> v3 and the photos; "
        "run_example.py renders the QA set.\n\n"
        "## 3. Locked parameters\n\n- footprint 8.0 x 5.0 m, eave 3.0 m, ridge 4.6 m, overhang 0.30 m, roof slab 0.15 m: "
        "locked = ground truth of the synthetic scene\n"
        f"- local ground z = {ground:+.2f} m (densest z bin of the point cloud), point-cloud top {zmax:.2f} m\n"
        f"- exact-camera render accuracy: {acc}\n\n"
        "## 4. Exact next step\n\nNone: b01 is DONE (artifact_gate.py exit 0). To try the pipeline on it, delete "
        "b01_v2/v3 and rebuild from the photos with the skills.\n\n"
        "## 5. QA image list\n\n" + "\n".join(f"- {q}" for q in qa) + "\n", encoding="utf-8")


# ----------------------------------------------------------------------------- negative self-test
def negative(scene):
    src = scene / "wiki" / "b01"; bad = 0
    cases = {
        "zero-byte blend": lambda d: (d / "b01_v3.blend").write_bytes(b""),
        "text as jpg": lambda d: (d / "qa" / "sbs_f0001.jpg").write_text("not an image"),
        "no walk sheet": lambda d: [p.unlink() for p in (d / "qa").glob("walk*")],
        "stale QA (blend newer)": lambda d: os.utime(d / "b01_v3.blend", (4102444800, 4102444800)),
        "HANDOFF missing": lambda d: (d / "HANDOFF.md").unlink(),
    }
    for label, breaker in cases.items():
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "b01"; shutil.copytree(src, d); breaker(d)
            r = subprocess.run([sys.executable, GATE, d], capture_output=True, text=True)
            ok = r.returncode != 0
            print(f"[neg] {label}: gate exit {r.returncode} -> {'ok (FAIL as expected)' if ok else 'WRONG: gate passed'}")
            bad += 0 if ok else 1
    return bad


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scene", default=str(HERE / "scene"))
    ap.add_argument("--blender", help="Blender executable: enables steps 1, 5, 6, 7 and the mesh check")
    ap.add_argument("--engine", default="workbench", choices=["workbench", "eevee", "cycles"])
    ap.add_argument("--samples", type=int, default=16)
    ap.add_argument("--keep", action="store_true", help="keep an existing scene instead of regenerating it")
    ap.add_argument("--tol", type=float, default=1.5)
    ap.add_argument("--negative", action="store_true", help="only run the gate-must-fail self-test")
    a = ap.parse_args()
    scene = Path(a.scene).resolve(); b = scene / "wiki" / "b01"; qa = b / "qa"; work = scene / "work"
    if a.negative:
        return 1 if negative(scene) else 0
    if a.blender and not (a.keep and (b / "b01_v3.blend").exists()):
        for d in (scene / "raw", b, work):
            shutil.rmtree(d, ignore_errors=True)
        blender_run(a, None, HERE / "make_scene.py", ["--out", scene, "--engine", a.engine], "1")
        say(1, "scene regenerated")
    if not (scene / "raw" / "frames.json").exists():
        raise SystemExit(f"no scene at {scene}: run with --blender PATH once to generate it")
    qa.mkdir(parents=True, exist_ok=True); work.mkdir(parents=True, exist_ok=True)
    frames = load_frames(scene / "raw" / "frames.json")
    truth = json.loads((scene / "raw" / "truth.json").read_text(encoding="utf-8"))

    ground, zmax = sections(scene, qa, truth)
    say(2, f"sections written; ground z {ground:+.3f} (truth 0.000), top {zmax:.2f} m (truth ridge+slab 4.75)")
    if abs(ground) > 0.05:
        raise SystemExit("[2] FAILED: densest-bin ground is off by more than 5 cm")

    wdir = b / "scripts" / "walls"; wdir.mkdir(parents=True, exist_ok=True)
    for wname, wall in WALLS.items():
        wp = wdir / f"wall_{wname}.json"; wp.write_text(json.dumps(wall, indent=1), encoding="utf-8")
        ranked = json.loads(run([sys.executable, TK / "pick_sides.py", "--frames", scene / "raw" / "frames.json",
                                 "--wall", wp, "--top", "1", "--min-dist", "2", "--max-dist", "40", "--json"], "3"))
        if not ranked:
            raise SystemExit(f"[3] FAILED: no camera sees wall {wname}")
        best = ranked[0]["frame"]
        run([sys.executable, TK / "grid.py", "--frames", scene / "raw" / "frames.json", "--frame", best,
             "--wall", wp, "--out", qa / f"grid_{wname}_{best}.jpg"], "3")
        say(3, f"wall {wname}: best camera {best} -> grid_{wname}_{best}.jpg")

    fit_overlays(scene, qa, frames, truth)
    say(4, "fit_* reference outline overlays written")

    worst = None
    if a.blender:
        blend = b / "b01_v3.blend"; rend = work / "renders"
        args = ["--frames", scene / "raw" / "frames.json", "--out-dir", rend, "--prefix", "model_", "--collection", "B01",
                "--engine", a.engine, "--samples", a.samples]
        blender_run(a, blend, QA_TOOLS / "render_cams.py", args, "5")
        for name, f in frames.items():
            run([sys.executable, TK / "sbs.py", "--photo", f["file"], "--model", rend / f"model_{name}.png",
                 "--out", qa / f"sbs_{name}_v3.jpg", "--height", "500"], "5")
        say(5, "exact-camera renders + sbs_* written")

        worst, rows = render_accuracy(frames, truth, rend, a.tol)
        for r in rows:
            say(6, r)
        if worst > a.tol:
            raise SystemExit(f"[6] FAILED: render vs frame.py projection off by {worst:.2f} px (> {a.tol})")
        say(6, f"render accuracy OK: worst {worst:.2f} px <= {a.tol}")

        c = truth["origin"]
        run([sys.executable, TK / "views.py", "--mode", "walk", "--center", f"{c[0]},{c[1]},1.8", "--radius", "14",
             "--height", "4.6", "--out", work / "walk_rig.json"], "7")
        run([sys.executable, TK / "views.py", "--mode", "closeup", "--dist", "3.0", "--out", work / "closeup_rig.json"]
            + sum((["--part", p] for p in PARTS), []), "7")
        for rig, sub, res in (("walk_rig.json", "walk", "640x400"), ("closeup_rig.json", "closeup", "640x400")):
            blender_run(a, blend, QA_TOOLS / "render_cams.py", ["--rig", work / rig, "--out-dir", work / sub, "--res", res,
                                                                 "--engine", a.engine, "--samples", a.samples], "7")
        walks = sorted((work / "walk").glob("*.png"))
        run([sys.executable, QA_TOOLS / "contact_sheet.py", qa / "walk_sheet_v3.jpg", *walks, "--cols", "4",
             "--width", "1600"], "7")
        for p in sorted((work / "closeup").glob("*.png")):
            Image.open(p).convert("RGB").save(qa / f"{p.stem}_v3.jpg", quality=90)
        say(7, f"walk sheet ({len(walks)} views) + {len(list((work / 'closeup').glob('*.png')))} close-ups written")

    write_wiki(scene, ground, zmax, worst, bool(a.blender))
    out = run([sys.executable, LINT, scene], "8"); say(8, "wiki_lint: " + (out.strip().splitlines() or ["clean"])[-1])
    gate = [sys.executable, GATE, b, "--strict"]
    if a.blender:
        gate += ["--mesh-check", "--blender", a.blender, "--collection", "B01"]
    print(run(gate, "8").rstrip())
    say(8, "artifact gate PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
