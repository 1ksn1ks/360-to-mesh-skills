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
  2  ground.py (densest height per cell -> local ground plane) + bld_sections.py (top / across / along sections)
  3  pick_sides.py ranks cameras per wall; grid.py draws the numbered 1 m grid on the best photo of each wall
  4  pf_fit.py from a deliberately wrong start (must reach the truth, every frame edge <= 4 px and IoU >= 0.9),
     pf_critic.py sheet of the worst + a random frame, photo_index.py -> raw/photo_index.json
  5  [Blender] render_cams.py from the EXACT photo cameras (B01 only, transparent) -> sbs.py photo|model|blend
  6  [Blender] render accuracy: alpha box of each render vs frame.py projection of the true vertices (<= --tol px)
  7  [Blender] views.py walk + closeup rigs -> render_cams.py -> contact_sheet.py / close-up JPGs
  8  wiki pages (index, log, materials, neighbors, HANDOFF), wiki_lint.py, artifact_gate.py [--mesh-check]
Needs numpy, Pillow, scipy, opencv-python-headless. Paths are arguments; nothing outside --scene is written.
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
from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
S = REPO / ".claude" / "skills"
TK = S / "360-metric-grid" / "scripts"
QA_TOOLS = S / "360-visual-qa" / "scripts"
GATE = S / "360-build-factory" / "scripts" / "artifact_gate.py"
LINT = S / "360-scene-wiki" / "scripts" / "wiki_lint.py"
OF = S / "360-outline-fit" / "scripts"
sys.path.insert(0, str(TK))
from frame import load_frames, project  # noqa: E402
sys.path.append(str(OF))
from metrics_file import frames_of, STAMP  # noqa: E402
import fit_diag  # noqa: E402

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
    cmd = ([a.blender, "-b"] + ([blend] if blend else [])
           + ["--factory-startup", "--python-exit-code", "1", "--python", script, "--"] + args)
    return run(cmd, step)


# ----------------------------------------------------------------------------- 2 + 4 outline-fit tools
TRUTH_P = {"yaw": 0.0, "ox": 10.0, "oy": 5.0, "hu": 4.0, "hv": 2.5, "ze": 3.0, "zr": 4.6, "ov": 0.3, "og": 0.3}
# the skill's accuracy target (10-20 cm), at its tight end; workbench photos land within ~1 cm, Cycles (CI) within ~9 cm
TOL_P = {"yaw": 0.6, "ox": 0.10, "oy": 0.10, "hu": 0.10, "hv": 0.10, "ze": 0.10, "zr": 0.10, "ov": 0.10, "og": 0.10}


def ground_and_sections(scene, b, qa, truth):
    pts, pf = scene / "raw" / "reconstruction" / "points.npz", b / "scripts" / "planefit"
    ox, oy = truth["origin"]
    out = run([sys.executable, OF / "ground.py", "--points", pts, "--center", f"{ox},{oy}", "--radius", "14",
               "--exclude", f"{ox - 5},{oy - 3.5},{ox + 5},{oy + 3.5}", "--out", pf / "ground.json"], "2")
    G = json.loads((pf / "ground.json").read_text(encoding="utf-8"))
    run([sys.executable, OF / "bld_sections.py", "--points", pts, "--center", f"{ox},{oy}", "--yaw", "0", "--half-u", "6",
         "--half-v", "4.5", "--ground", pf / "ground.json", "--scale", "2", "--out", qa / "section_b01.jpg"], "2")
    return G, out.strip()


def eval_only_checks(common, wd):
    """--eval-only (no --tag) writes this attempt's metrics.json with diagnostics; a known-bad empty silhouette
    (--sil-z0 above the building, tagged) names the mask and leaves metrics.json alone
    (docs/research/shell-fit-and-infill-support.md, A3/A4)."""
    mj = wd / "metrics.json"
    before = json.loads(mj.read_text(encoding="utf-8"))[STAMP]
    r = subprocess.run([sys.executable, OF / "pf_fit.py", *map(str, common), "--eval-only"], capture_output=True, text=True)
    doc = json.loads(mj.read_text(encoding="utf-8"))
    fr = frames_of(doc)
    if r.returncode != 0 or not doc[STAMP] > before or not (wd / "metrics_eval.json").is_file():
        raise SystemExit(f"[4] FAILED: --eval-only did not write a fresh metrics.json (exit {r.returncode})")
    if not all({"sil", "limits", "why"} <= set(v) for v in fr.values()) or fit_diag.summary(fr):
        raise SystemExit("[4] FAILED: passing frames lack sil/limits/why or have a failure summary")
    stamp = doc[STAMP]
    r = subprocess.run([sys.executable, OF / "pf_fit.py", *map(str, common), "--eval-only", "--tag", "badsil",
                        "--sil-z0", "100"], capture_output=True, text=True)
    bad = frames_of(json.loads((wd / "metrics_badsil.json").read_text(encoding="utf-8")))
    lines = fit_diag.summary(bad)
    if r.returncode != 1 or not any("EMPTY" in ln for ln in lines) or "WARNING: 0 silhouette points" not in r.stdout:
        raise SystemExit(f"[4] FAILED: an empty photo-side silhouette is not named as the mask: {lines[:3]}")
    if json.loads(mj.read_text(encoding="utf-8"))[STAMP] != stamp:
        raise SystemExit("[4] FAILED: a tagged --eval-only overwrote metrics.json")
    say(4, f"--eval-only writes metrics.json; empty silhouette named: {lines[1][:70]}")


def card_round_trip(scene, pf, work):
    """A card holding the true numbers -> card_model.py -> pf_fit --init scores the generated model: every frame
    passes, the photo-side silhouette comes from the card and the 3D audit is there
    (docs/research/shell-fit-rootcause.md, R2/R4/R5)."""
    G = json.loads((pf / "ground.json").read_text(encoding="utf-8"))
    gz = float(G["a"])
    d = work / "card009"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    card = {"schema": "structure-card/1", "domain": "building", "id": "b01", "ground_z": gz,
            "review": {"status": "approved", "by": "run_example", "at": None}, "parts": [
                {"id": "b01_v1", "kit": "building.gable", "parent": None, "joint": "rigid", "symmetry": [],
                 "params": {"cx": TRUTH_P["ox"], "cy": TRUTH_P["oy"], "yaw_deg": TRUTH_P["yaw"],
                            "length": 2 * TRUTH_P["hu"], "width": 2 * TRUTH_P["hv"], "ground_z": gz,
                            "wall_h": TRUTH_P["ze"] - gz,
                            "pitch_deg": float(np.degrees(np.arctan2(TRUTH_P["zr"] - TRUTH_P["ze"], TRUTH_P["hv"]))),
                            "eave_over": TRUTH_P["ov"], "gable_over": TRUTH_P["og"], "slab": 0.15}}]}
    (d / "structure.json").write_text(json.dumps(card, indent=1), encoding="utf-8")
    run([sys.executable, OF / "card_model.py", "--card", d / "structure.json", "--out", d / "model.py"], "4")
    r = subprocess.run([sys.executable, OF / "pf_fit.py", "--model", str(d / "model.py"),
                        "--frames", str(scene / "raw" / "frames.json"),
                        "--points", str(scene / "raw" / "reconstruction" / "points.npz"), "--ground", str(pf / "ground.json"),
                        "--out-dir", str(d / "fit"), "--min-sharp", "0", "--init", "--tag", "card"],
                       capture_output=True, text=True)
    mj = d / "fit" / "metrics_card.json"
    if r.returncode != 0 or not mj.is_file():
        print((r.stdout + r.stderr)[-3000:])
        raise SystemExit(f"[4] FAILED: pf_fit --init on the card model (exit {r.returncode})")
    fr = frames_of(json.loads(mj.read_text(encoding="utf-8")))
    bad = {k: (v.get("edge_med"), v.get("iou")) for k, v in fr.items() if not v["pass"]}
    refs = {(v.get("cloud") or {}).get("ref") for v in fr.values()}
    if not fr or bad or refs != {"card"}:
        print("\n".join(fit_diag.summary(fr)))
        raise SystemExit(f"[4] FAILED: the model written from a true card does not pass every frame {bad} "
                         f"(silhouette from {refs})")
    v = next(iter(fr.values()))["cloud"]
    say(4, f"card_model.py: a true card passes {len(fr)}/{len(fr)} frames (worst edge "
           f"{max(x['edge_med'] for x in fr.values()):.2f} px, min IoU {min(x['iou'] for x in fr.values()):.3f}; "
           f"3D audit: {v.get('outside')} outside, {v.get('above')} above)")


def outline_fit(scene, b, qa, work):
    pf, wd = b / "scripts" / "planefit", work / "planefit" / "b01"
    shutil.rmtree(wd, ignore_errors=True)
    common = ["--model", pf / "model.py", "--frames", scene / "raw" / "frames.json",
              "--points", scene / "raw" / "reconstruction" / "points.npz", "--ground", pf / "ground.json",
              "--out-dir", wd, "--min-sharp", "0"]
    r = subprocess.run([sys.executable, OF / "pf_fit.py", *map(str, common), "--overlay-dir", str(qa)],
                       capture_output=True, text=True)
    log = (r.stdout + r.stderr).strip().splitlines()
    for ln in log:
        if ln.startswith(("[fit]", "   f0", "   BOUND", "it ")):
            say(4, ln.strip())
    if r.returncode not in (0, 1) or not (wd / "params.json").exists():
        print("\n".join(log[-30:]))
        raise SystemExit(f"[4] FAILED: pf_fit exit {r.returncode}")
    P = json.loads((wd / "params.json").read_text(encoding="utf-8"))["P"]
    off = {k: abs(P[k] - v) for k, v in TRUTH_P.items()}
    bad = {k: round(d, 3) for k, d in off.items() if d > TOL_P[k]}
    if r.returncode != 0 or bad:
        raise SystemExit(f"[4] FAILED: frames failing (exit {r.returncode}) or params off truth {bad}")
    say(4, "pf_fit converged to the truth: " + ", ".join(f"{k} {P[k]:.3f}" for k in TRUTH_P)
        + f" | worst off: {max(off, key=off.get)} {max(off.values()):.3f}")
    eval_only_checks(common, wd)
    card_round_trip(scene, pf, work)
    run([sys.executable, OF / "pf_critic.py", "--model", pf / "model.py", "--params", wd / "params.json",
         "--frames", scene / "raw" / "frames.json", "--worst", wd / "metrics.json", "--n-worst", "2", "--n-random", "1",
         "--out", qa / "fit_critic_1.jpg"], "4")
    out = run([sys.executable, OF / "photo_index.py", "--frames", scene / "raw" / "frames.json", "--model", pf / "model.py",
               "--params", wd / "params.json", "--points", scene / "raw" / "reconstruction" / "points.npz",
               "--prefix", "b01/", "--out", scene / "raw" / "photo_index.json"], "4")
    photos = int(out.split("photos=")[1].split()[0])
    say(4, f"pf_critic sheet + photo_index.json written (b01 photos = {photos})")
    metrics = frames_of(json.loads((wd / "metrics.json").read_text(encoding="utf-8")))
    return P, metrics, photos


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
def write_wiki(scene, G, P, metrics, photos, worst):
    wiki = scene / "wiki"; b = wiki / "b01"
    (wiki / "index.md").write_text(
        "# Queue\n\n| # | id | name | kind | quality | photos | status |\n|---|----|------|------|---------|--------|--------|\n"
        f"| 1 | b01 | gable house | house | synthetic | {photos} | DONE |\n", encoding="utf-8")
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
    worst_edge = max(r["edge_med"] for r in metrics.values())
    min_iou = min(r["iou"] for r in metrics.values())
    acc = f"{worst:.2f} px (max box error over 3 photos)" if worst is not None else "not run (no Blender)"
    old = (b / "HANDOFF.md").read_text(encoding="utf-8") if (b / "HANDOFF.md").exists() else ""
    if worst is None and "render accuracy: " in old:            # keep the last Blender run's figure
        acc = old.split("render accuracy: ", 1)[1].splitlines()[0]
    (b / "HANDOFF.md").write_text(
        "# b01 HANDOFF\n\n"
        "## 1. Current version .blend\n\nwiki/b01/b01_v3.blend (v1 shell, v2 infill, v3 roof; collection B01)\n\n"
        "## 2. Script rebuild order\n\nexamples/synthetic_scene/make_scene.py builds v1 -> v2 -> v3 and the photos; "
        "run_example.py renders the QA set.\n\n"
        "## 3. Locked parameters\n\n"
        f"- outline (pf_fit.py, all {len(metrics)} frames PASS, worst edge {worst_edge:.2f} px, min IoU {min_iou:.3f}): "
        + ", ".join(f"{k} {v:.3f}" for k, v in P.items()) + "\n"
        "- ov (eave overhang) pinned 0.30 m and rt (roof slab) pinned 0.15 m: measured in qa/section_b01.jpg; the photos "
        "barely show the eave line, and the free fit drifted ov to 0.45 m (fit log)\n"
        f"- local ground z = {G['a']:+.3f} m (ground.py: densest height per 2 m cell, robust plane, MAD {G['mad']:.3f})\n"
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
        for d in (scene / "raw", b / "qa", work):                # generated data only: wiki/b01/scripts (the
            shutil.rmtree(d, ignore_errors=True)                 # hand-written outline model) stays
        for p in b.glob("*.blend"):
            p.unlink()
        blender_run(a, None, HERE / "make_scene.py", ["--out", scene, "--engine", a.engine], "1")
        say(1, "scene regenerated")
    if not (scene / "raw" / "frames.json").exists():
        raise SystemExit(f"no scene at {scene}: run with --blender PATH once to generate it")
    qa.mkdir(parents=True, exist_ok=True); work.mkdir(parents=True, exist_ok=True)
    frames = load_frames(scene / "raw" / "frames.json")
    truth = json.loads((scene / "raw" / "truth.json").read_text(encoding="utf-8"))

    for p in list(qa.glob("section*")) + list(qa.glob("fit_*")) + list(qa.glob("grid_*")):
        p.unlink()                                             # regenerated below
    G, msg = ground_and_sections(scene, b, qa, truth)
    say(2, msg)
    if abs(G["a"]) > 0.03:
        raise SystemExit(f"[2] FAILED: local ground {G['a']:+.3f} is off the truth (0.000) by more than 3 cm")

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

    P, metrics, photos = outline_fit(scene, b, qa, work)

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

    write_wiki(scene, G, P, metrics, photos, worst)
    out = run([sys.executable, LINT, scene], "8"); say(8, "wiki_lint: " + (out.strip().splitlines() or ["clean"])[-1])
    gate = [sys.executable, GATE, b, "--strict"]
    if a.blender:
        gate += ["--mesh-check", "--blender", a.blender, "--collection", "B01"]
    print(run(gate, "8").rstrip())
    say(8, "artifact gate PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
