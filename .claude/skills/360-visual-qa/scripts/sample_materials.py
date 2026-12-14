#!/usr/bin/env python3
"""sample_materials.py - measured colour per material: the median of whole-area averages over the N (default 5)
best-placed close ORIGINAL photos. Never guess colour from a material name; never take a spot sample or the single
brightest photo.

    # every material of a built model (the .blend is read headless; world coordinates = the cameras' world)
    python3 sample_materials.py --frames raw/frames.json --blend wiki/b01/b01_v4.blend --blender /path/to/blender \
           [--collection B01] [--materials plaster,roof_tile] [--points raw/reconstruction/points.npz] \
           [--n 5] [--json wiki/b01/qa/materials_b01.json] [--md] [--overlay-dir wiki/b01/qa]
    # before anything is modelled: named planar polygons in world coordinates
    python3 sample_materials.py --frames raw/frames.json --regions regions.json ...   # {"plaster_n": [[x,y,z], ...]}
    # internal: dump renderable triangles per material (runs inside Blender)
    blender -b FILE.blend --python sample_materials.py -- --dump tris.npz [--collection NAME]

Per frame and material
  * the model's triangles are drawn with a painter's z-order into an id buffer, so faces hidden by the building
    itself are never sampled; the mask is eroded by --erode px to stay clear of edges (alignment error, bleeding);
  * with --points, cloud points in front of the surface (trees, cars, neighbours) mask the pixels behind them;
  * clipped pixels (any channel >= 253, or all <= 2) are dropped unless --keep-clipped;
  * the whole-area average is taken in linear light;
  * score = visible pixels x mean |cos| between the face normal and the view ray (close and square-on wins).
The N best frames with >= --min-px pixels give the median per channel. Their spread (MAD, in sRGB 0-255) is
reported, with a warning above --max-mad: shadows, a wrong area or white-balance jumps.
Output per material: sRGB hex (for materials.md), linear RGB (Blender Base Color), the frames used and their
averages, and (--overlay-dir) matsample_<material>.jpg showing exactly which pixels were averaged in each frame.
Needs numpy + opencv-python(-headless); the --blend mode also needs Blender.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]


# ============================================================================= inside Blender
def base_color(m, bsdf):
    """the material's Base Color in linear RGB: the Principled input, or the colour node wired into it, else the
    viewport colour. NaN when it is driven by a texture or attribute (no single colour to compare)."""
    if bsdf is None:
        return [float(v) for v in m.diffuse_color[:3]]
    inp = bsdf.inputs["Base Color"]
    if not inp.is_linked:
        return [float(v) for v in inp.default_value[:3]]
    node = inp.links[0].from_node
    if node.type == "RGB":
        return [float(v) for v in node.outputs[0].default_value[:3]]
    return [float("nan")] * 3


def dump(out, collection=None):
    import bpy
    import numpy as np

    dg = bpy.context.evaluated_depsgraph_get()
    if collection:
        c = bpy.data.collections.get(collection)
        if c is None:
            raise SystemExit(f"sample_materials: no collection '{collection}'")
        objs = list(c.all_objects)
    else:
        objs = list(bpy.context.scene.objects)
    names, props, tris, mids, base = [], [], [], [], []
    for o in objs:
        if o.hide_render or o.type not in ("MESH", "CURVE", "SURFACE", "FONT", "META"):
            continue
        if any(col.hide_render for col in o.users_collection):
            continue
        oe = o.evaluated_get(dg)
        me = oe.to_mesh()
        if me is None:
            continue
        me.calc_loop_triangles()
        mw = oe.matrix_world
        vw = [mw @ v.co for v in me.vertices]
        slots = [s.material for s in oe.material_slots]
        for t in me.loop_triangles:
            m = slots[t.material_index] if t.material_index < len(slots) else None
            key = m.name if m else "(no material)"
            if key not in names:
                names.append(key)
                if m is not None:
                    b = m.node_tree.nodes.get("Principled BSDF") if m.node_tree else None
                    met = float(b.inputs["Metallic"].default_value) if b else float(m.metallic)
                    rough = float(b.inputs["Roughness"].default_value) if b else float(m.roughness)
                    props.append([met, rough])
                    base.append(base_color(m, b))
                else:
                    props.append([0.0, 0.5])
                    base.append([float("nan")] * 3)
            tris.append([list(vw[i]) for i in t.vertices])
            mids.append(names.index(key))
        oe.to_mesh_clear()
    np.savez_compressed(out, tris=np.asarray(tris, np.float64).reshape(-1, 3, 3), mat=np.asarray(mids, np.int32),
                        names=np.asarray(names), props=np.asarray(props, np.float64).reshape(-1, 2),
                        base=np.asarray(base, np.float64).reshape(-1, 3))
    print(f"sample_materials: dumped {len(tris)} triangles, {len(names)} materials -> {out}")


# ============================================================================= outside Blender
def srgb_to_lin(c):
    """8-bit sRGB -> linear. Same IEC 61966-2-1 transfer as color_mgmt.srgb_channel_to_linear
    (360-staged-modelling/scripts/color_mgmt.py); that module is what a material assignment calls."""
    import numpy as np
    c = np.asarray(c, np.float64) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _lab(srgb8):
    import numpy as np
    lin = srgb_to_lin(srgb8)
    M = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = M @ lin / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def delta_e2000(srgb_a, srgb_b):
    """CIEDE2000 colour difference of two 8-bit sRGB colours (Sharma, Wu, Dalal 2005, Color Res. Appl. 30(1))."""
    return delta_e2000_lab(_lab(srgb_a), _lab(srgb_b))


def delta_e2000_lab(lab1, lab2):
    import math
    L1, a1, b1 = (float(v) for v in lab1)
    L2, a2, b2 = (float(v) for v in lab2)
    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360
    dLp, dCp = L2 - L1, C2p - C1p
    dh = 0.0 if C1p * C2p == 0 else (h2p - h1p if abs(h2p - h1p) <= 180 else
                                      h2p - h1p - 360 if h2p > h1p else h2p - h1p + 360)
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dh / 2))
    Lbp, Cbp = (L1 + L2) / 2, (C1p + C2p) / 2
    if C1p * C2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbp = (h1p + h2p) / 2
    else:
        hbp = (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    T = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dth = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    Rc = 2 * math.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7))
    Sl = 1 + 0.015 * (Lbp - 50) ** 2 / math.sqrt(20 + (Lbp - 50) ** 2)
    Sc, Sh = 1 + 0.045 * Cbp, 1 + 0.015 * Cbp * T
    Rt = -math.sin(math.radians(2 * dth)) * Rc
    return math.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


def lin_to_srgb(x):
    import numpy as np
    x = np.clip(np.asarray(x, np.float64), 0, 1)
    return 255.0 * np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)


def load_mesh(a):
    import numpy as np
    if a.regions:
        reg = json.loads(Path(a.regions).read_text(encoding="utf-8"))
        tris, mids, names = [], [], []
        for k, poly in reg.items():
            P = np.asarray(poly, float)
            names.append(k)
            for i in range(1, len(P) - 1):                  # fan: polygons must be planar and convex
                tris.append([P[0], P[i], P[i + 1]])
                mids.append(len(names) - 1)
        return (np.asarray(tris), np.asarray(mids), names, np.full((len(names), 2), np.nan),
                np.full((len(names), 3), np.nan))
    path = a.mesh
    tmp = None
    if a.blend:
        tmp = tempfile.NamedTemporaryFile(suffix=".npz", delete=False)
        tmp.close()
        path = tmp.name
        cmd = [a.blender, "-b", a.blend, "--python-exit-code", "1", "--python", str(Path(__file__).resolve()), "--",
               "--dump", path] + (["--collection", a.collection] if a.collection else [])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or os.path.getsize(path) == 0:
            raise SystemExit("sample_materials: Blender dump failed\n" + (r.stdout + r.stderr)[-3000:])
    d = np.load(path)
    base = d["base"] if "base" in d.files else np.full((len(d["names"]), 3), np.nan)
    out = d["tris"], d["mat"], [str(n) for n in d["names"]], d["props"], base
    d.close()
    if tmp:
        os.unlink(tmp.name)
    return out


def rasterize(f, tris, s):
    """painter's id buffer + mean-depth buffer at scale s; also per-triangle |cos| to the view ray."""
    import cv2
    import numpy as np
    from pflib import proj
    W, H = int(round(f["W"] * s)), int(round(f["H"] * s))
    uv, z = proj(f, tris.reshape(-1, 3))
    uv = uv.reshape(-1, 3, 2) * s
    z = z.reshape(-1, 3)
    C = f["c2w"][:3, 3]
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    ray = C - tris.mean(1)
    ray /= np.linalg.norm(ray, axis=1, keepdims=True) + 1e-12
    cos = np.abs((n * ray).sum(1))
    ok = (z > 0.1).all(1)
    lo, hi = uv.min(1), uv.max(1)
    ok &= (hi[:, 0] >= 0) & (hi[:, 1] >= 0) & (lo[:, 0] < W) & (lo[:, 1] < H)
    idb = np.full((H, W), -1, np.int32)
    zb = np.full((H, W), np.inf, np.float32)
    order = np.where(ok)[0]
    order = order[np.argsort(-z[order].mean(1))]            # far to near: nearer faces overwrite
    for t in order:
        pts = np.round(uv[t] * 16).astype(np.int32)         # 4 bits of sub-pixel precision
        cv2.fillConvexPoly(idb, pts, int(t), lineType=cv2.LINE_8, shift=4)
        cv2.fillConvexPoly(zb, pts, float(z[t].mean()), lineType=cv2.LINE_8, shift=4)
    return idb, zb, cos


def occluder_mask(f, pts, zb, s, margin):
    """pixels where a cloud point sits clearly in front of the model surface."""
    import cv2
    import numpy as np
    from pflib import proj
    H, W = zb.shape
    uv, z = proj(f, pts)
    uv = uv * s
    ok = (z > 0.3) & (uv[:, 0] >= 0) & (uv[:, 1] >= 0) & (uv[:, 0] < W) & (uv[:, 1] < H)
    uv, z = uv[ok], z[ok]
    ui, vi = uv[:, 0].astype(int), uv[:, 1].astype(int)
    front = np.isfinite(zb[vi, ui]) & (z < zb[vi, ui] - margin)
    m = np.zeros((H, W), np.uint8)
    for (x, y), zz in zip(uv[front], z[front]):
        cv2.circle(m, (int(x), int(y)), max(1, int(0.08 * f["fx"] * s / zz)), 1, -1)
    return m > 0


def frame_masks(f, tris, mids, names, want, pts, a):
    """(image at working scale, {material: usable-pixel mask}, per-pixel triangle ids, |cos| per triangle) or None."""
    import cv2
    import numpy as np
    img = cv2.imread(str(f["file"]), cv2.IMREAD_COLOR)
    if img is None:
        return None
    s = min(1.0, a.max_side / max(f["W"], f["H"]))
    if s < 1.0:
        img = cv2.resize(img, (int(round(f["W"] * s)), int(round(f["H"] * s))), interpolation=cv2.INTER_AREA)
    idb, zb, cos = rasterize(f, tris, s)
    occ = occluder_mask(f, pts, zb, s, a.occ_margin) if pts is not None else None
    rgb = img[..., ::-1]
    clipped = None if a.keep_clipped else ((rgb >= 253).any(-1) | (rgb <= 2).all(-1))
    valid = idb >= 0
    tri_mat = mids[np.clip(idb, 0, None)]
    masks = {}
    for m in want:
        mask = valid & (tri_mat == names.index(m))
        if a.erode > 0:
            mask = cv2.erode(mask.astype(np.uint8), np.ones((2 * a.erode + 1,) * 2, np.uint8)) > 0
        if occ is not None:
            mask &= ~occ
        if clipped is not None:
            mask &= ~clipped
        masks[m] = mask
    return img, masks, idb, cos


def main(argv=None):
    if "--dump" in sys.argv:                                # inside Blender
        rest = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
        col = rest[rest.index("--collection") + 1] if "--collection" in rest else None
        dump(rest[rest.index("--dump") + 1], col)
        return 0
    ap = argparse.ArgumentParser(description="Median of whole-area averages over the N best close original photos")
    ap.add_argument("--frames", required=True, help="toolkit frames.json or nerfstudio transforms.json")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--blend", help="sample every material of this model (needs --blender)")
    src.add_argument("--regions", help="JSON {name: [[x,y,z], ...]} planar convex polygons in world coordinates")
    src.add_argument("--mesh", help="triangle dump (.npz) from --dump")
    ap.add_argument("--blender", default=os.environ.get("BLENDER", "blender"))
    ap.add_argument("--collection", help="only this collection of the .blend (one building of a merged scene)")
    ap.add_argument("--materials", help="comma-separated material names to sample (default: all)")
    ap.add_argument("--points", help="point cloud for scene occlusion (.ply/.npz/.npy/.xyz)")
    ap.add_argument("--occ-margin", type=float, default=0.4, help="a point this far (m) in front of the surface occludes")
    ap.add_argument("--n", type=int, default=5, help="frames per material (the rule: 5)")
    ap.add_argument("--min-px", type=int, default=300, help="min usable pixels in a frame (at --max-side scale)")
    ap.add_argument("--erode", type=int, default=2, help="mask erosion in px (at --max-side scale)")
    ap.add_argument("--max-side", type=int, default=1600, help="work on frames downscaled to this long side")
    ap.add_argument("--keep-clipped", action="store_true", help="keep blown-out / black pixels")
    ap.add_argument("--max-mad", type=float, default=12.0, help="warn when the frame-to-frame spread exceeds this (sRGB)")
    ap.add_argument("--json", help="write the result here")
    ap.add_argument("--md", action="store_true", help="print materials.md rows")
    ap.add_argument("--overlay-dir", help="write matsample_<material>.jpg (sampled pixels per chosen frame)")
    ap.add_argument("--frame-list", help="best_frames.json from photo_tag.py: only those original frames are averaged")
    a = ap.parse_args(argv)

    import cv2
    import numpy as np
    sys.path.insert(0, str(SKILLS / "360-outline-fit" / "scripts"))
    from pflib import load_frames, load_points

    frames = load_frames(a.frames)
    allow = None
    if a.frame_list:
        sys.path.insert(0, str(SKILLS / "360-build-factory" / "scripts"))
        import photo_tag
        allow = photo_tag.listed_frames(a.frame_list)
        if not allow:
            raise SystemExit(f"sample_materials: {a.frame_list} names no frames")
    tris, mids, names, props, base = load_mesh(a)
    if not len(tris):
        raise SystemExit("sample_materials: no triangles to sample")
    want = [m.strip() for m in a.materials.split(",")] if a.materials else names
    missing = [m for m in want if m not in names]
    if missing:
        raise SystemExit(f"sample_materials: not in the model: {missing} (have {names})")
    pts = load_points(a.points) if a.points else None
    lut = srgb_to_lin(np.arange(256))
    obs = {m: [] for m in want}                             # material -> [(score, frame, px, cos, linear mean)]
    for nm, f in frames.items():
        if allow is not None and nm not in allow and os.path.basename(f.get("file") or "") not in allow:
            continue
        got = frame_masks(f, tris, mids, names, want, pts, a)
        if got is None:
            print(f"  skip {nm}: cannot read {f['file']}")
            continue
        img, masks, idb, cos = got
        rgb = img[..., ::-1]
        for m, mask in masks.items():
            px = int(mask.sum())
            if px < a.min_px:
                continue
            c = float(cos[idb[mask]].mean())
            obs[m].append((px * c, nm, px, c, lut[rgb[mask]].mean(0)))
    cache = {}
    result = {}
    for m in want:
        o = sorted(obs[m], key=lambda t: -t[0])[: a.n]
        if not o:
            result[m] = {"error": f"no frame shows it with >= {a.min_px} usable pixels"}
            print(f"  {m}: no usable frame")
            continue
        lins = np.array([t[4] for t in o])
        med = np.median(lins, 0)
        srgb = lin_to_srgb(med)
        per_srgb = lin_to_srgb(lins)
        mad = float(np.median(np.abs(per_srgb - np.median(per_srgb, 0)), 0).max())
        hexc = "#" + "".join(f"{int(round(v)):02x}" for v in srgb)
        warn = []
        if len(o) < a.n:
            warn.append(f"only {len(o)} usable frame(s) (rule: {a.n})")
        if mad > a.max_mad:
            warn.append(f"frames disagree (MAD {mad:.1f} > {a.max_mad}): shadows, a wrong area or white balance")
        pm = props[names.index(m)] if m in names else [np.nan, np.nan]
        bm = base[names.index(m)] if m in names else np.full(3, np.nan)
        model = None if np.isnan(bm).any() else [round(float(v), 4) for v in bm]
        result[m] = {"hex": hexc, "srgb": [int(round(v)) for v in srgb], "linear": [round(float(v), 4) for v in med],
                     "model_linear": model,
                     "delta_e": None if model is None else round(delta_e2000(srgb, lin_to_srgb(bm)), 2),
                     "n": len(o), "mad_srgb": round(mad, 1), "warnings": warn,
                     "metallic": None if np.isnan(pm[0]) else round(float(pm[0]), 3),
                     "roughness": None if np.isnan(pm[1]) else round(float(pm[1]), 3),
                     "frames": [{"frame": t[1], "px": t[2], "cos": round(t[3], 3),
                                 "srgb": [int(round(v)) for v in lin_to_srgb(t[4])]} for t in o]}
        print(f"  {m:<28} {hexc}  linear {' '.join(f'{v:.3f}' for v in med)}  n={len(o)} MAD={mad:.1f}"
              + (f"  WARNING {'; '.join(warn)}" if warn else ""))
        if a.overlay_dir:
            tiles = []
            for t in o:
                if t[1] not in cache:                       # re-draw only the frames that were chosen
                    cache[t[1]] = frame_masks(frames[t[1]], tris, mids, names, want, pts, a)[:2]
                img, masks = cache[t[1]]
                mask = masks[m]
                ys, xs = np.where(mask)
                y0, y1 = max(ys.min() - 20, 0), min(ys.max() + 20, img.shape[0])
                x0, x1 = max(xs.min() - 20, 0), min(xs.max() + 20, img.shape[1])
                tile = img[y0:y1, x0:x1].copy()
                tile[~mask[y0:y1, x0:x1]] = (tile[~mask[y0:y1, x0:x1]] * 0.35).astype(np.uint8)
                cnts, _ = cv2.findContours(mask[y0:y1, x0:x1].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                cv2.drawContours(tile, cnts, -1, (0, 255, 255), 1)
                k = 300 / tile.shape[0]
                tile = cv2.resize(tile, (max(1, int(tile.shape[1] * k)), 300))
                cv2.putText(tile, f"{t[1]} {t[2]}px", (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
                tiles.append(tile)
            sw = np.zeros((300, 120, 3), np.uint8)
            sw[:] = srgb[::-1]
            cv2.putText(sw, hexc, (6, 290), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255) if srgb.mean() < 128 else (0, 0, 0), 1)
            os.makedirs(a.overlay_dir, exist_ok=True)
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in m)
            cv2.imwrite(os.path.join(a.overlay_dir, f"matsample_{safe}.jpg"), np.hstack(tiles + [sw]), [cv2.IMWRITE_JPEG_QUALITY, 90])
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
    if a.md:
        print("\n| material | RGB | how measured | metallic | roughness | owner-confirmed |\n|---|---|---|---|---|---|")
        for m, r in result.items():
            if "error" in r:
                continue
            how = f"median of {r['n']} whole-area photo averages ({r['hex']}, MAD {r['mad_srgb']})"
            met = "" if r["metallic"] is None else r["metallic"]
            rough = "" if r["roughness"] is None else r["roughness"]
            print(f"| {m} | {' '.join(f'{v:.2f}' for v in r['linear'])} | {how} | {met} | {rough} | no |")
    return 1 if any("error" in r for r in result.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
