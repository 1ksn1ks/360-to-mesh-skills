"""Real-cloud command line (research note section 16.3).

    python -m udecomp.cli CLOUD.ply --out DIR [--frames frames.json [--images DIR]] [--lines lines.json]
                          [--sigma S] [--max-points 200000] [--build [--formats obj,glb,ply]] [--blender BLENDER]

Reads a PLY cloud (ASCII or binary; XYZ, optional normals, colour, sigma, sigma_n), estimates what is missing,
runs pipeline.run, writes a validated card.json, part_points.npz (points of `mesh` parts, for the wrap) and
summary.json; with --images (the frames' photographs) a view subset of 150-300 frames (section 1 stage 1a) is
observed (free space, contours, edges; render.observe_images) and the pipeline renders every part in those views,
cuts recesses and openings and proposes missing volumes (section 17); with --build the watertight solids (model.obj/.mtl/.glb/.ply, build.json; manifold3d needed); with
--blender also model.blend through scripts/udecomp_to_blend.py.

Exit codes: 0 done; 2 bad input (malformed or empty cloud, unreadable frames or lines, a selected frame's
image missing, unreadable or not the frame's size); 3 no valid card (nothing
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
    ap.add_argument("--images", help="folder of the frames' images (matched by the frame's file, then its name)")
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


IMAGE_EXT = (".png", ".npy", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")


def find_image(folder, fr):
    """The frame's image in folder: its file (base name, then the relative path), then its name with any image
    extension. None when there is none."""
    folder = Path(folder)
    f = fr.get("file")
    if f:
        for cand in (folder / Path(f).name, folder / f):
            if cand.is_file():
                return cand
    name = fr.get("name") or (Path(f).stem if f else None)
    if name:
        for ext in IMAGE_EXT:
            for cand in (folder / (name + ext), folder / (name + ext.upper())):
                if cand.is_file():
                    return cand
    return None


def image_evidence(frames, folder, P, sigma_bar):
    """Section 1 stage 1a + section 17: view subset, images at the working scale, observed evidence.
    Returns (evidence, info). Raises cloudio.CloudError for a missing, unreadable or wrongly sized image."""
    from . import imgio, noise, render as RD, views as VW
    cams = []
    for i, fr in enumerate(frames):
        k = RD.working_scale(fr["w"], fr["h"])
        c = RD.cams_from_frames([fr], scale=k)[0]
        c.update(index=i, scale=k)
        cams.append(c)
    center, radius = VW.scene_sphere(P)
    sel, info = RD.select_subset(cams, center, radius)
    if not sel:
        raise cloudio.CloudError("no frame sees the cloud (check the frames' axes: OpenCV, camera to world)")
    imgs, used = [], []
    for i in sel:
        fr = frames[i]
        path = find_image(folder, fr)
        if path is None:
            raise cloudio.CloudError(f"no image for frame {fr.get('name') or fr.get('file') or i} in {folder}")
        try:
            im = imgio.read_image(path)
        except imgio.ImageError as e:
            raise cloudio.CloudError(f"cannot read image {path.name}: {e}") from None
        if im.shape[0] != fr["h"] or im.shape[1] != fr["w"]:
            raise cloudio.CloudError(f"image {path.name} is {im.shape[1]} x {im.shape[0]}, the frame says "
                                     f"{fr['w']} x {fr['h']}")
        if im.ndim == 2:
            im = np.repeat(im[..., None], 3, axis=2)
        imgs.append(imgio.downscale(im[..., :3], cams[i]["scale"]))
        used.append(cams[i])
    h_cloud = noise.thinning_spacing(sigma_bar)
    ev = RD.observe_images(imgs, used, P, sigma_bar, h_cloud)
    info.update(images=len(ev), working_scale=sorted({c["scale"] for c in used}),
                with_sky=int(sum(bool(e.get("sky")) for e in ev)))
    return ev, info


def _plain(r):
    """A log record without model objects at any depth (they go to the card, not the summary)."""
    from .models import Model
    if isinstance(r, dict):
        return {k: _plain(v) for k, v in r.items() if not isinstance(v, Model)}
    if isinstance(r, (list, tuple)):
        return [_plain(v) for v in r if not isinstance(v, Model)]
    return r


def view_summary(res, subset):
    """summary.json: the view subset, the per-part view terms, recesses and volumes (section 17)."""
    parts = []
    for p in res["parts"]:
        s = p.get("score") or {}
        parts.append({"id": p["id"], "kind": p["kind"],
                      **{k: s.get(k) for k in ("L_sil", "L_free", "L_crease", "unexplained_edges") if k in s}})
    rec = [_plain(r) for r in res.get("recess") or []]
    vol = res.get("volumes") or {}
    return {"subset": subset, "views": res.get("views"), "parts": parts,
            "recesses": {"cut": [r for r in rec if r.get("kept") and r.get("kind") in ("recess", "opening")],
                         "merged": [r for r in rec if r.get("absorbed") and r.get("kept")],
                         "refused": [r for r in rec if r.get("refused") or r.get("kept") is False]},
            "volumes": {"accepted": [_plain(a) for a in vol.get("accepted", [])],
                        "refused": [_plain(r) for r in vol.get("refused", [])]}}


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
        if a.images and not cams:
            raise cloudio.CloudError("--images needs --frames")
        if a.images and not Path(a.images).is_dir():
            raise cloudio.CloudError(f"--images {a.images} is not a folder")
        cl = cloudio.load_cloud(a.cloud, cams=cams, max_points=a.max_points, sigma=a.sigma)
        evidence, subset = None, None
        if a.images:
            evidence, subset = image_evidence(cams, a.images, cl["points"], float(np.median(cl["sigma"])))
    except cloudio.CloudError as e:
        return _refuse(EXIT_INPUT, str(e))
    from . import pipeline
    cloud = {k: cl[k] for k in ("points", "normals", "sigma", "sigma_n")}
    chroma = _chroma(cl["rgb"]) if cl["rgb"] is not None else None
    res = pipeline.run(cloud, lines=lines, chroma=chroma, evidence=evidence, do_repair=not a.no_repair)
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
    if evidence is not None:
        summ["views"] = CD.jsonable(view_summary(res, subset))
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
