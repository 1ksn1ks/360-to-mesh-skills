#!/usr/bin/env python3
"""terrain_materials_measure.py - measured colour per ground class: the median of whole-area averages
over the N (default 5) best-aligned close ORIGINAL photos (the materials.md rule, same conventions as
360-visual-qa/scripts/sample_materials.py: linear-light averages, clipped pixels dropped, score =
visible pixels x mean |cos|, median over the N frames, MAD warning). Never one photo, never a name.

    terrain_materials_measure.py --zones zones.npz --cloud COLOURED_CLOUD [--frames frames.json]
        [--dem terrain/dem.npz] [--bases terrain/bases.json] [--band 0.6]
        [--n 5] [--min-px 200] [--max-side 1600] [--max-mad 12] [--occ-margin 0.3] [--max-points 300000]
        [--roughness grass=0.9,...] [--metallic paving=0,...] [--out materials.json] [--md]

Per frame and class: the ground points of that class are projected into the frame; a pixel belongs to a
point when the point is the nearest cloud hit there (within --occ-margin), so leaves and cars in front
mask the ground behind them; the image RGB at those pixels is averaged in linear light. The N best frames
(>= --min-px pixels) give the per-channel median; the spread (MAD, sRGB 0-255) is reported, warned above
--max-mad (shadows, white balance). Without --frames, or for a class no frame shows, the colour falls
back to the cloud median stored in zones.json (source: cloud, warned) - never assumed from the class name.
Inferred cells (zones.npz `inferred`, the cells the classifier's coverage fill added from a neighbour)
carry no ground data of their own, so their points are never sampled: the coverage fill cannot shift a
measured colour, which keeps coming from exactly the cells it used before the fill.

Ground gate (one rule for the whole scene): with --dem (the terrain stage's dem.npz) a point is sampled
only when it lies on the DTM surface, within --band of it - the same band the classifier uses. A cell's
label is inherited by every cloud point inside the cell, so roofs, walls, vehicles and canopies carry a
ground label too; they sit metres above the DTM and are never sampled. With --bases (the terrain stage's
bases.json) a point inside a building's base box is never sampled either: there the DTM itself carries
the roof height, so the band alone would keep roof tiles as "ground". Both gates are scene-wide, from
the terrain stage's own outputs; without them the gate is off.

Roughness/metallic per class: generic dielectric defaults (metallic 0 everywhere; roughness grass 0.9,
gravel 0.95, asphalt 0.85, concrete 0.8, soil 0.95, paving 0.75 - reference ranges from CC0 libraries,
see references/sources.md), overridable; the sun+sky judgement happens in the QA render of the library.
Out: materials.json {class: {hex, srgb, linear, roughness, metallic, source, n_frames, mad_srgb, warnings,
frames[]}}. Exit 0 ok, 1 no class measured. numpy + scipy + Pillow + pflib (frames) only.
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUTLINE = os.path.normpath(os.path.join(HERE, "..", "..", "360-outline-fit", "scripts"))
sys.path.insert(0, OUTLINE)

from pflib import load_frames, proj  # noqa: E402

DEFAULT_ROUGH = {"grass": 0.9, "gravel": 0.95, "asphalt": 0.85, "concrete": 0.8, "soil": 0.95,
                 "paving": 0.75, "dirt_path": 0.95, "unclassified": 0.9}


def srgb01_to_linear(c):
    c = np.asarray(c, float) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb01(x):
    x = np.clip(np.asarray(x, float), 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)


def parse_overrides(text):
    out = {}
    for part in (text or "").split(","):
        if not part.strip():
            continue
        k, v = part.split("=")
        out[k.strip()] = float(v)
    return out


def frame_pixels(f, xyz, lab, nrm, img, a, rng, gnd):
    """-> {class: (px, linear mean, mean |cos|)} for the ground points visible in this frame."""
    n = len(xyz)
    idx = np.arange(n) if n <= a.max_points else rng.choice(n, a.max_points, replace=False)
    P = xyz[idx]
    uv, z = proj(f, P)
    ok = (z > 0.1) & (uv[:, 0] >= 0) & (uv[:, 1] >= 0) & (uv[:, 0] < f["W"]) & (uv[:, 1] < f["H"])
    P, uv, z, lb0, nr, g0 = P[ok], uv[ok], z[ok], lab[idx[ok]], nrm[idx[ok]], gnd[idx][ok]
    ui = np.clip(np.round(uv[:, 0]).astype(np.int64), 0, f["W"] - 1)
    vi = np.clip(np.round(uv[:, 1]).astype(np.int64), 0, f["H"] - 1)
    zb = np.full((f["H"], f["W"]), np.inf)
    order = np.argsort(-z)                       # far to near: the nearest write wins per pixel
    zb[vi[order], ui[order]] = z[order]
    front = z <= zb[vi, ui] + a.occ_margin       # the point is the visible surface hit here
    sel = front & (lb0 >= 0) & g0                # and on the DTM surface, when the gate is on
    if not sel.any():
        return {}
    vi_s, ui_s = vi[sel], ui[sel]
    rgb = rgb_of(img, vi_s, ui_s)
    clipped = (rgb >= 253).any(1) | (rgb <= 2).all(1)
    keep = ~clipped
    vi, ui, rgb, lb0, nr, Ps = vi_s[keep], ui_s[keep], rgb[keep], lb0[sel][keep], nr[sel][keep], P[sel][keep]
    if not len(rgb):
        return {}
    C = f["c2w"][:3, 3]
    ray = C - Ps
    ray /= np.linalg.norm(ray, axis=1, keepdims=True) + 1e-12
    cos_all = np.abs((nr * ray).sum(1))
    lin = srgb01_to_linear(rgb)
    out = {}
    for c in np.unique(lb0):
        m = lb0 == c
        out[int(c)] = (int(m.sum()), lin[m].mean(0), float(cos_all[m].mean()))
    return out


def rgb_of(img, vi, ui):
    return np.asarray(img, np.uint8)[vi, ui].astype(float)      # PIL RGB order


def measure_from_obs(a, rough, metal_over):
    """The 5-photo rule on the evidence grid's records (terrain_obs.py): per class and frame the whole-area
    average of the records of that frame over the class's eligible cells (observed, lit, >= 1 cell inside
    the zone, not bridged), frames ranked by records x mean weight, median over the --n best, MAD warning.
    Colour under white light: x the gray-edge white balance (sun.npz wb); the photographed colour is logged.
    Variation: std of 2 m block means of the class's lit cells, relative to the class mean (drives the
    procedural noise; numbers only)."""
    from scipy import ndimage
    z = np.load(a.zones)
    o = np.load(a.obs)
    labels = z["labels"]
    classes = [str(c) for c in z["classes"]]
    observed = z["observed"].astype(bool)
    bridged = z["bridged"].astype(bool) if "bridged" in z.files else np.zeros(labels.shape, bool)
    shadow = np.zeros(labels.shape, bool)
    wb = np.ones(3)
    if a.sun:
        s = np.load(a.sun)
        shadow = s["shadow"].astype(bool)
        wb = s["wb"].astype(float) if "wb" in s.files else wb
    iy, ix = o["cell_iy"], o["cell_ix"]
    krgb = o["keep_rgb"].astype(np.float64)
    kw = o["keep_w"].astype(np.float64)
    kf = o["keep_frame"].astype(np.int64)
    fnames = [str(n) for n in o["frame_names"]]
    rgb_cell = o["rgb_lin"].astype(np.float64)
    blk = max(1, int(round(2.0 / float(z["G"]))))
    result = {}
    for ci, nm in enumerate(classes):
        zone = labels == ci
        inner = ndimage.binary_erosion(zone, iterations=1)
        elig = inner & observed & ~shadow & ~bridged
        sel = elig[iy, ix]
        entry = {"roughness": rough.get(nm, rough.get("soil" if nm == "dirt_path" else nm, 0.9)),
                 "metallic": metal_over.get(nm, 0.0)}
        recs_rgb, recs_w, recs_f = krgb[sel].reshape(-1, 3), kw[sel].ravel(), kf[sel].ravel()
        ok = (recs_f >= 0) & np.isfinite(recs_rgb).all(1) & (recs_w > 0)
        recs_rgb, recs_w, recs_f = recs_rgb[ok], recs_w[ok], recs_f[ok]
        obs_rows = []
        if len(recs_f):
            n_f = np.bincount(recs_f)
            sw = np.bincount(recs_f, weights=recs_w)
            for f in np.flatnonzero(n_f >= a.min_px):
                m = recs_f == f
                obs_rows.append((n_f[f] * sw[f] / n_f[f], fnames[f], recs_rgb[m].mean(0), int(n_f[f])))
        o5 = sorted(obs_rows, key=lambda t: -t[0])[: a.n]
        if o5:
            lins = np.array([t[2] for t in o5])
            med = np.median(lins, 0)
            per_srgb = linear_to_srgb01(lins * wb[None]) * 255.0
            mad = float(np.median(np.abs(per_srgb - np.median(per_srgb, 0)), 0).max())
            lin_w = np.clip(med * wb, 0, 1)
            srgb = linear_to_srgb01(lin_w) * 255.0
            photo = linear_to_srgb01(med) * 255.0
            warn = []
            if len(o5) < a.n:
                warn.append(f"only {len(o5)} usable frame(s) (rule: {a.n})")
            if mad > a.max_mad:
                warn.append(f"frames disagree (MAD {mad:.1f} > {a.max_mad}): shadows, a wrong area or white balance")
            # low-frequency variation of the lit class cells (2 m blocks)
            cells = elig & np.isfinite(rgb_cell).all(-1)
            var = None
            if cells.sum() >= 4 * blk * blk:
                L = np.where(cells, rgb_cell @ np.array([0.2126, 0.7152, 0.0722]), 0.0)
                H, W = L.shape
                Hb, Wb = H // blk, W // blk
                sL = L[:Hb * blk, :Wb * blk].reshape(Hb, blk, Wb, blk).sum((1, 3))
                sn = cells[:Hb * blk, :Wb * blk].reshape(Hb, blk, Wb, blk).sum((1, 3))
                full = sn >= blk * blk * 0.75
                if full.sum() >= 4:
                    bm = sL[full] / sn[full]
                    var = round(float(bm.std() / max(bm.mean(), 1e-6)), 3)
            entry.update({"hex": "#" + "".join(f"{int(round(v)):02x}" for v in srgb),
                          "srgb": [int(round(v)) for v in srgb], "linear": [round(float(v), 4) for v in lin_w],
                          "as_photographed_hex": "#" + "".join(f"{int(round(v)):02x}" for v in photo),
                          "white_balance": [round(float(v), 4) for v in wb],
                          "source": "photos", "n_frames": len(o5), "mad_srgb": round(mad, 1), "warnings": warn,
                          "variation": var, "eligible_cells": int(elig.sum()),
                          "frames": [{"frame": t[1], "records": t[3]} for t in o5]})
        else:
            entry.update({"hex": None, "source": "none", "n_frames": 0, "warnings":
                          ["no frame shows this class's lit interior with enough records"]})
        result[nm] = entry
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zones", required=True, help="zones.npz from terrain_materials_classify.py")
    ap.add_argument("--cloud", default="", help="the same coloured cloud as the classification (cloud mode)")
    ap.add_argument("--obs", default="", help="terrain_obs.py obs.npz: measure from the evidence-grid records "
                                              "(zones from terrain_zones/terrain_paths) instead of the cloud")
    ap.add_argument("--sun", default="", help="terrain_sun.py sun.npz (shadow mask, white balance) for --obs")
    ap.add_argument("--frames", default="", help="frames.json / transforms.json; empty = cloud fallback colours")
    ap.add_argument("--dem", default="", help="terrain stage dem.npz; with it only points on the DTM surface "
                                              "(within --band) are sampled, so roofs/walls/vehicles never enter a class")
    ap.add_argument("--band", type=float, default=0.6, help="ground band around the DTM (m), same as the classifier's --band")
    ap.add_argument("--bases", default="", help="terrain stage bases.json; a point inside a building base box is never ground")
    ap.add_argument("--n", type=int, default=5, help="frames per class (the rule: 5)")
    ap.add_argument("--min-px", type=int, default=200)
    ap.add_argument("--max-side", type=int, default=1600)
    ap.add_argument("--max-mad", type=float, default=12.0)
    ap.add_argument("--occ-margin", type=float, default=0.3, help="a point this far (m) in front masks the pixel")
    ap.add_argument("--max-points", type=int, default=300000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--roughness", default="", help="overrides, e.g. grass=0.85,asphalt=0.8")
    ap.add_argument("--metallic", default="", help="overrides, e.g. paving=0.1")
    ap.add_argument("--out", required=True)
    ap.add_argument("--md", action="store_true", help="print materials.md rows")
    a = ap.parse_args(argv)
    rng = np.random.default_rng(a.seed)
    if a.obs:
        rough = dict(DEFAULT_ROUGH); rough.update(parse_overrides(a.roughness))
        result = measure_from_obs(a, rough, parse_overrides(a.metallic))
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1)
        for nm, e in result.items():
            print(f"  {nm:<14} {e['hex']}  photo={e.get('as_photographed_hex')}  n={e['n_frames']} "
                  f"MAD={e.get('mad_srgb')} var={e.get('variation')}"
                  + (f"  WARNING {'; '.join(e['warnings'])}" if e["warnings"] else ""))
        return 0 if any(e["source"] == "photos" for e in result.values()) else 1
    if not a.cloud:
        ap.error("--cloud is required without --obs")

    import terrain_materials_classify as tm
    from PIL import Image

    z = np.load(a.zones)
    labels, normals = z["labels"], z["normals"]
    inferred = z["inferred"] if "inferred" in z.files else None
    x0, y0, G = float(z["x0"]), float(z["y0"]), float(z["G"])
    zjson = json.loads(open(os.path.splitext(a.zones)[0] + ".json", encoding="utf-8").read())
    classes, zstats = zjson["classes"], zjson["stats"]
    xyz, rgb = tm.load_colored(a.cloud)
    ix = np.floor((xyz[:, 0] - x0) / G).astype(np.int64)
    iy = np.floor((xyz[:, 1] - y0) / G).astype(np.int64)
    okc = (ix >= 0) & (ix < labels.shape[1]) & (iy >= 0) & (iy < labels.shape[0])
    lab = np.full(len(xyz), -1, np.int32)
    if inferred is not None:                 # inferred cells carry no ground data: never sampled
        lab[okc] = np.where(inferred[iy[okc], ix[okc]], -1, labels[iy[okc], ix[okc]])
    else:
        lab[okc] = labels[iy[okc], ix[okc]]
    nrm = np.zeros((len(xyz), 3))
    nrm[okc] = normals[iy[okc], ix[okc]]
    nrm[~okc] = (0, 0, 1)
    gnd = np.ones(len(xyz), bool)
    if a.dem:
        d = np.load(a.dem)
        dx0, dy0, dG = float(d["x0"]), float(d["y0"]), float(d["G"])
        if max(abs(dx0 - x0), abs(dy0 - y0), abs(dG - G)) > 1e-3:
            raise SystemExit(f"terrain_materials_measure: dem grid ({dx0}, {dy0}, {dG}) != zones grid "
                             f"({x0}, {y0}, {G}); the DTM and the zones must share one grid")
        dem = d["dem"]
        have = d["covered"] if "covered" in d.files else np.isfinite(dem)
        dix = np.floor((xyz[:, 0] - dx0) / dG).astype(np.int64)
        diy = np.floor((xyz[:, 1] - dy0) / dG).astype(np.int64)
        dok = (dix >= 0) & (dix < dem.shape[1]) & (diy >= 0) & (diy < dem.shape[0])
        e = dem[np.clip(diy, 0, dem.shape[0] - 1), np.clip(dix, 0, dem.shape[1] - 1)]
        h = have[np.clip(diy, 0, have.shape[0] - 1), np.clip(dix, 0, have.shape[1] - 1)]
        gnd = dok & h & (np.abs(xyz[:, 2] - e) <= a.band)
        if a.bases:
            inside = np.zeros(len(xyz), bool)
            for base in json.load(open(a.bases, encoding="utf-8"))["bases"]:
                bx = base["box"]
                inside |= ((xyz[:, 0] >= bx[0]) & (xyz[:, 0] <= bx[2])
                           & (xyz[:, 1] >= bx[1]) & (xyz[:, 1] <= bx[3]))
            gnd &= ~inside
        print(f"terrain_materials_measure: DTM gate on ({a.band} m){' + bases' if a.bases else ''}: "
              f"{int(gnd.sum())} of {len(xyz)} cloud points are ground")
    frames = load_frames(a.frames) if a.frames else {}
    rough = dict(DEFAULT_ROUGH); rough.update(parse_overrides(a.roughness))
    metal = {c: 0.0 for c in classes}; metal.update(parse_overrides(a.metallic))

    obs = {c: [] for c in classes}
    for nm, f in frames.items():
        if not os.path.exists(f["file"]):
            continue
        img = Image.open(f["file"]).convert("RGB")
        s = min(1.0, a.max_side / max(f["W"], f["H"]))
        if s < 1.0:
            img = img.resize((max(1, int(f["W"] * s)), max(1, int(f["H"] * s))), Image.LANCZOS)
            f = dict(f); f["W"], f["H"] = img.size; f["fx"] *= s; f["fy"] *= s; f["cx"] *= s; f["cy"] *= s
        rgb_img = np.asarray(img)
        got = frame_pixels(f, xyz, lab, nrm, rgb_img, a, rng, gnd)
        for c, (px, linmean, cos) in got.items():
            if px < a.min_px or c >= len(classes):
                continue
            obs[classes[c]].append((px, nm, linmean, cos))
    result = {}
    for c, nm in enumerate(classes):
        o = sorted(obs[nm], key=lambda t: -t[0] * t[3])[: a.n]       # score = pixels x mean |cos|
        entry = {"roughness": rough.get(nm, 0.9), "metallic": metal.get(nm, 0.0)}
        if o:
            lins = np.array([t[2] for t in o])
            med = np.median(lins, 0)
            per_srgb = linear_to_srgb01(lins) * 255.0
            mad = float(np.median(np.abs(per_srgb - np.median(per_srgb, 0)), 0).max())
            srgb = linear_to_srgb01(med) * 255.0
            warn = []
            if len(o) < a.n:
                warn.append(f"only {len(o)} usable frame(s) (rule: {a.n})")
            if mad > a.max_mad:
                warn.append(f"frames disagree (MAD {mad:.1f} > {a.max_mad}): shadows, a wrong area or white balance")
            entry.update({"hex": "#" + "".join(f"{int(round(v)):02x}" for v in srgb),
                          "srgb": [int(round(v)) for v in srgb], "linear": [round(float(v), 4) for v in med],
                          "source": "photos", "n_frames": len(o), "mad_srgb": round(mad, 1), "warnings": warn,
                          "frames": [{"frame": t[1], "px": t[0]} for t in o]})
        else:
            srgb = np.array(zstats[nm]["cloud_srgb"], float)
            entry.update({"hex": "#" + "".join(f"{int(round(v)):02x}" for v in srgb),
                          "srgb": [int(v) for v in srgb],
                          "linear": [round(float(v), 4) for v in srgb01_to_linear(srgb)],
                          "source": "cloud", "n_frames": 0, "mad_srgb": None,
                          "warnings": ["no frame shows this class with enough pixels; cloud median used"]})
        result[nm] = entry
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1)
    for nm, e in result.items():
        print(f"  {nm:<14} {e['hex']}  source={e['source']:<6} n={e['n_frames']}"
              + (f"  WARNING {'; '.join(e['warnings'])}" if e["warnings"] else ""))
    if a.md:
        print("\n| material | RGB | how measured | metallic | roughness | owner-confirmed |\n|---|---|---|---|---|---|")
        for nm, e in result.items():
            how = (f"median of {e['n_frames']} whole-area photo averages ({e['hex']}, MAD {e['mad_srgb']})"
                   if e["source"] == "photos" else f"cloud median ({e['hex']}) - no photos")
            print(f"| terrain_{nm} | {' '.join(f'{v:.2f}' for v in e['linear'])} | {how} | "
                  f"{e['metallic']} | {e['roughness']} | no |")
    return 1 if not result else 0


if __name__ == "__main__":
    sys.exit(main())