"""Real-cloud command line (research note section 16.3).

    python -m udecomp.cli CLOUD.ply --out DIR [--frames frames.json] [--lines lines.json] [--sigma S]
                          [--max-points 200000] [--build [--formats obj,glb,ply]] [--blender BLENDER]

Reads a PLY cloud (ASCII or binary; XYZ, optional normals, colour, sigma, sigma_n), estimates what is missing,
runs pipeline.run, writes a validated card.json, part_points.npz (points of `mesh` parts, for the wrap) and
summary.json; with --build the watertight solids (model.obj/.mtl/.glb/.ply, build.json; manifold3d needed); with
--blender also model.blend through scripts/udecomp_to_blend.py.

Exit codes: 0 done; 2 bad input (malformed or empty cloud, unreadable frames or lines); 3 no valid card (nothing
found, or the card fails validation); 4 build failed (manifold3d missing, a solid not watertight, Blender failed).
Importing this module needs numpy + scipy only.
"""
import argparse
import json
import math
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

from . import card as CD
from . import cloudio

EXIT_OK, EXIT_INPUT, EXIT_CARD, EXIT_BUILD = 0, 2, 3, 4
BRIDGE = Path(__file__).resolve().parents[1] / "scripts" / "udecomp_to_blend.py"


def _parser():
    ap = argparse.ArgumentParser(prog="python -m udecomp.cli", description=__doc__.split("\n\n")[0])
    ap.add_argument("cloud", help="point cloud .ply (ASCII or binary)")
    ap.add_argument("--out", required=True, help="output folder")
    ap.add_argument("--frames", help="frames.json (c2w, fx, fy, cx, cy, width, height; OpenCV axes)")
    ap.add_argument("--lines", help="3D line segments JSON (LIMAP export, pinned to SOLD2)")
    ap.add_argument("--sigma", type=float, help="measured point noise in metres (overrides the estimate)")
    ap.add_argument("--max-points", type=int, default=200_000, help="Poisson-disk thinning budget")
    ap.add_argument("--no-repair", action="store_true", help="skip the repair tree")
    ap.add_argument("--build", action="store_true", help="build watertight solids (needs manifold3d)")
    ap.add_argument("--formats", default="obj,glb,ply", help="build outputs, comma separated")
    ap.add_argument("--blender", help="Blender 4.2 LTS binary: also write model.blend (implies --build)")
    return ap


def _refuse(code, msg):
    print(f"udecomp.cli: refused: {msg}", file=sys.stderr)
    return code


def _chroma(rgb):
    s = rgb.sum(1, keepdims=True)
    return np.where(s > 1e-9, rgb[:, :2] / np.where(s > 1e-9, s, 1.0), 1.0 / 3.0)


def _material(rgb, idx):
    if rgb is None or len(idx) == 0:
        return None
    med = np.median(rgb[idx], axis=0)
    return {"base_color_srgb": [round(float(x), 4) for x in med], "roughness": 0.5, "metallic": 0.0,
            "colour_source": f"median of {len(idx)} point colours", "pbr_source": "default, not measured"}


def summarize(res, cloud_info, t0):
    crd = res["card"]
    parts = crd["parts"]
    L_out = float(res["L_out"])
    total = float(sum(p["dl_bits"] for p in parts if isinstance(p.get("dl_bits"), (int, float))))
    raw = float(sum(len(p["index"]) for p in res["parts"])) * L_out
    locks = [{"part": e["id"], **e["locked_to"]} for e in parts if e.get("locked_to")]
    return CD.jsonable({
        "schema": "udecomp.summary/1", "cloud": cloud_info, "sigma_bar": res["sigma_bar"],
        "n_parts": len(parts), "families": dict(Counter(p["family"] for p in parts)),
        "mdl_bits_total": total, "mdl_bits_raw": raw, "bits_saved": raw - total,
        "bits_per_outlier_point": L_out, "parent_locks": locks,
        "residuals_rms_over_sigma": {p["id"]: p.get("rms_over_sigma") for p in parts},
        "joins": len(crd["joins"]), "card_errors": res["errors"], "seconds": round(time.time() - t0, 1)})


def run_blender(blender, out, obj, build_json):
    if not BRIDGE.is_file():
        return False, f"bridge script not found: {BRIDGE}"
    blend = out / "model.blend"
    cmd = [blender, "--background", "--factory-startup", "--python", str(BRIDGE), "--",
           "--obj", str(obj), "--build", str(build_json), "--out", str(blend)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"Blender did not run: {e}"
    (out / "blender.log").write_text(r.stdout + "\n" + r.stderr, encoding="utf-8")
    if r.returncode != 0 or not blend.is_file():
        tail = [ln for ln in r.stdout.splitlines() if "udecomp_to_blend" in ln][-5:]
        return False, f"Blender exit {r.returncode}: " + " | ".join(tail)
    return True, str(blend)


def main(argv=None):
    t0 = time.time()
    a = _parser().parse_args(argv)
    out = Path(a.out)
    try:
        cams = cloudio.load_frames(a.frames) if a.frames else None
        lines = cloudio.load_lines(a.lines) if a.lines else None
        if a.sigma is not None and not (math.isfinite(a.sigma) and a.sigma > 0):
            raise cloudio.CloudError("--sigma must be a positive number of metres")
        cl = cloudio.load_cloud(a.cloud, cams=cams, max_points=a.max_points, sigma=a.sigma)
    except cloudio.CloudError as e:
        return _refuse(EXIT_INPUT, str(e))
    from . import pipeline
    cloud = {k: cl[k] for k in ("points", "normals", "sigma", "sigma_n")}
    chroma = _chroma(cl["rgb"]) if cl["rgb"] is not None else None
    res = pipeline.run(cloud, lines=lines, chroma=chroma, do_repair=not a.no_repair)
    out.mkdir(parents=True, exist_ok=True)
    crd = res["card"]
    for e, p in zip(crd["parts"], res["parts"]):
        m = _material(cl["rgb"], p["index"])
        if m:
            e["material"] = m
        if cams:
            e["n_views"] = cloudio.frames_seeing(cams, p["model"].anchor())
    res["errors"] = CD.validate_card(crd)
    summ = summarize(res, cl["info"], t0)
    if res["errors"]:
        (out / "summary.json").write_text(json.dumps(summ, indent=1, allow_nan=False), encoding="utf-8")
        return _refuse(EXIT_CARD, "no valid card: " + "; ".join(res["errors"][:4]))
    (out / "card.json").write_text(CD.dumps(crd), encoding="utf-8")
    mesh_pts = {p["id"]: cl["points"][p["index"]] for p in res["parts"] if p["model"].family == "mesh"}
    np.savez_compressed(out / "part_points.npz", **mesh_pts)
    code = EXIT_OK
    if a.build or a.blender:
        from . import build as BD
        try:
            b = BD.build_card(crd, points=mesh_pts)
            files = BD.export(b, out, formats=tuple(f.strip() for f in a.formats.split(",") if f.strip()))
            summ["build"] = {"ok": b["ok"], "joins_ok": b["joins_ok"], "files": {k: Path(v).name for k, v in files.items()},
                             "failed_joins": [j for j in b["joins"] if not j["joined"]],
                             "solids": [{"name": s["name"], "parts": s["parts"],
                                         **{k: s["report"][k] for k in ("watertight", "outward", "components", "genus",
                                                                        "volume", "boundary_edges", "nonmanifold_edges")}}
                                        for s in b["solids"]]}
            if a.blender:
                if "obj" not in files:
                    raise BD.BuildError("--blender needs the obj format")
                ok, msg = run_blender(a.blender, out, files["obj"], files["build"])
                summ["build"]["blend"] = msg if ok else None
                if not ok:
                    summ["build"]["blend_error"] = msg
                    code = _refuse(EXIT_BUILD, msg)
        except BD.BuildError as e:
            summ["build"] = {"ok": False, "error": str(e)}
            code = _refuse(EXIT_BUILD, f"build failed: {e}")
    summ["seconds"] = round(time.time() - t0, 1)
    (out / "summary.json").write_text(json.dumps(CD.jsonable(summ), indent=1, allow_nan=False), encoding="utf-8")
    fam = ", ".join(f"{k} {v}" for k, v in summ["families"].items())
    wt = ""
    if "build" in summ and summ["build"].get("solids"):
        wt = f"; {len(summ['build']['solids'])} solid(s), watertight {summ['build']['ok']}"
    print(f"udecomp.cli: {summ['n_parts']} part(s) ({fam}); {summ['bits_saved']:.0f} bits saved{wt}; "
          f"{summ['seconds']} s -> {out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
