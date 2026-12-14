#!/usr/bin/env python3
"""splat_check.py - does every building mesh sit where the splat (or any dense cloud) says it is?

Two steps, so the numeric check does not need Blender:

  1. sample (inside Blender): area-weighted points on the outward surfaces of every building, grouped by the id
     prefix of the object name (<id>_<part>, AGENTS.md). Hidden-render helpers are skipped, and so are surfaces that
     cannot be seen from outside: undersides (normal z < -0.5), walls facing the building's own centre, and
     up-facing surfaces with more of the building above them (floors and slabs under a roof).
       blender -b merged.blend --python splat_check.py -- sample --out samples.npz [--per-m2 20] [--max 20000]
       [--ids A,B] [--collection NAME] [--import village.glb]     (--import: empty scene, then load a .glb/.gltf/.obj)
       blender -b --python splat_check.py -- sample --blends wiki/*/b*_v*.blend --out samples.npz
            (--blends: open each building's own .blend in turn; the id is the file name up to the first "_" or
             "_v<n>". A blend whose active scene holds no <id>_* mesh is reported as missing geometry: an empty file,
             or the building's objects left out of the active scene)
  2. check (plain Python, numpy + scipy):
       splat_check.py check --samples samples.npz --cloud splat.ply [--align world_align.json]
                            [--min-opacity 0.1] [--max-median 1.0] [--max-offset 0.4] [--max-part-median 1.5]
                            [--min-near 0.2] --out report.json [--md report.md]

For each building: the median and 90th-percentile distance from its surface samples to the nearest cloud point, and a
translation-only fit of the samples onto the cloud (trimmed, iterated), which gives the offset that would move the mesh
onto the cloud. A building is flagged when
  * the median distance is above --max-median (1.0 m: a gross misfit),
  * the offset is above --max-offset (0.4 m) and consistent (the 95% Wilson lower bound of the
    share of nearest-point vectors that point along it is at least 75%),
  * a part (object) of >= 10 m2 has a median above --max-part-median (1.5 m): stretched or misplaced. With sample
    normals (the sampler writes them), such a part fails only when at least --min-seen (18 %) of its samples have
    cloud on their normal line (0.3 m radius, 3 m reach): a misplaced surface has its real cloud there at an offset.
    Under that share the capture never saw the surface; the part is listed as unconfirmed, not failed, or
  * fewer than --min-near (0.2) of the cloud points inside the building's box lie within 1 m of the mesh: the box is
    much larger than the geometry the cloud sees, as when a roof runs on to the next building. A long wall or fence
    whose box encloses a yard sits near this limit; read those by eye.
The defaults come from a real village of 54 buildings: the splat lies ~0.15-0.2 m from well-seen walls and 0.3-0.9 m
at the edge of the capture, so 0.3 m flagged 42 of 54, good buildings included. Pass a tighter --max-median for the
well-seen core. The check sees placement and size, not a missing roof step: a single box over two roof heights can
sit within these limits (the edge-line roof-step check is the gate for that).

The cloud: a 3DGS PLY (opacity is a logit; points below --min-opacity after the sigmoid are dropped) or any point
cloud the outline-fit tools read (.ply, .npz, .npy, .xyz). --align is a JSON file with a 4x4 "matrix" (training
frame -> mesh frame) applied to the cloud, e.g. the scene's world_align.json; leave it out when the cloud is already
in the mesh frame. A splat trained by Brush or the INRIA code stays in the COLMAP training frame, so it usually needs it.
Keep --min-opacity low (default 0.1): an aerial splat spreads walls over many faint Gaussians. At 0.5, a real scene
kept ~9 points per m2 of wall, and the median measured that sparsity (0.35-0.74 m) instead of the placement
(0.12-0.29 m at 0.05-0.2).
"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUTLINE = os.path.join(os.path.dirname(os.path.dirname(HERE)), "360-outline-fit", "scripts")

FLAG_MEDIAN = 1.0       # gross misfit. 0.3 m flagged 42 of 54 buildings of a real village, good ones included:
FLAG_OFFSET = 0.40      # the splat itself is ~0.15-0.2 m from well-seen walls and 0.3-0.9 m at the capture's edge
CONSISTENT = 0.75       # 95% Wilson lower bound, not the raw share. A raw 0.60 sat in the noise.
FLAG_NEAR = 0.20        # share of splat points in the building's box that lie within 1 m of its mesh


def wilson_lower(k, n, z=1.959963984540054):
    """95% Wilson score lower bound of k successes in n trials.

    Wilson, E. B. 1927, JASA 22(158). Brown, Cai and DasGupta 2001, Statistical Science 16(2),
    recommend this interval over the Wald interval. The formula is the published one; no code is copied.
    """
    if n <= 0:
        return 0.0
    phat = k / n
    z2 = z * z
    centre = phat + z2 / (2.0 * n)
    margin = z * math.sqrt(phat * (1.0 - phat) / n + z2 / (4.0 * n * n))
    return (centre - margin) / (1.0 + z2 / n)


# ----------------------------------------------------------------------------- step 1: sampling (Blender)
def building_id(name):
    head = name.split("_", 1)[0]
    return head if head and head != name else None


def sample_in_blender(argv):
    import bpy

    ap = argparse.ArgumentParser(prog="splat_check.py sample")
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-m2", type=float, default=20.0)
    ap.add_argument("--max", type=int, default=20000, help="samples per building at most")
    ap.add_argument("--ids", default="", help="comma-separated building ids (default: all)")
    ap.add_argument("--collection", default="", help="only objects in this collection (and its children)")
    ap.add_argument("--import", dest="import_path", default="", help="start empty and import this .glb/.gltf/.obj")
    ap.add_argument("--blends", nargs="*", default=[], help="open each building .blend in turn and sample it")
    a = ap.parse_args(argv)
    if a.blends:
        import glob
        files = sorted({f for pat in a.blends for f in (glob.glob(pat) or [pat])})
        out, names, areas, missing = {}, {}, {}, {}
        for path in files:
            bid = os.path.basename(path).split("_")[0].upper()
            bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
            got = _sample_scene(a, set(), list(bpy.context.scene.objects))
            mine = [k for k in got[1] if k.upper() == bid]
            got = ({k: v for k, v in got[0].items() if k.split("__")[0] in mine},
                   {k: got[1][k] for k in mine}, {k: got[2][k] for k in mine})
            if not mine:
                missing[bid] = (f"no {bid}_* mesh in the active scene of {os.path.basename(path)} "
                                f"(scenes: {', '.join(s.name for s in bpy.data.scenes)})")
                print(f"splat_check sample: {bid}: MISSING - {missing[bid]}")
            out.update(got[0])
            names.update(got[1])
            areas.update(got[2])
        return _save_samples(a.out, out, names, areas, missing)
    if a.import_path:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        ext = os.path.splitext(a.import_path)[1].lower()
        if ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=a.import_path)
        elif ext == ".obj":
            bpy.ops.wm.obj_import(filepath=a.import_path)
        else:
            print(f"splat_check sample: cannot import {ext}")
            return 2
    want = {s.strip() for s in a.ids.split(",") if s.strip()}
    objs = list(bpy.data.collections[a.collection].all_objects) if a.collection else list(bpy.context.scene.objects)
    out, part_names, part_area = _sample_scene(a, want, objs)
    return _save_samples(a.out, out, part_names, part_area, {})


def _save_samples(path, out, part_names, part_area, missing):
    import numpy as np
    if not out and not missing:
        print("splat_check sample: no building objects named <id>_<part> found")
        return 1
    out = dict(out)
    out["__parts__"] = np.array(json.dumps({"names": part_names, "area_m2": part_area, "missing": missing}))
    np.savez_compressed(path, **out)
    print(f"splat_check sample: {len(part_names)} building(s), {len(missing)} missing -> {path}")
    return 0


def _sample_scene(a, want, objs):
    import bpy
    import numpy as np
    deps = bpy.context.evaluated_depsgraph_get()
    tris = {}
    for ob in objs:
        if ob.type != "MESH" or ob.hide_render:
            continue
        bid = building_id(ob.name)
        if not bid or (want and bid not in want):
            continue
        ev = ob.evaluated_get(deps)
        me = ev.to_mesh()
        try:
            me.calc_loop_triangles()
            n = len(me.loop_triangles)
            if not n:
                continue
            co = np.empty(len(me.vertices) * 3, np.float64)
            me.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            idx = np.empty(n * 3, np.int64)
            me.loop_triangles.foreach_get("vertices", idx)
            mw = np.array(ob.matrix_world, np.float64)
            world = co @ mw[:3, :3].T + mw[:3, 3]
            tris.setdefault(bid, []).append((ob.name, world[idx.reshape(-1, 3)]))
        finally:
            ev.to_mesh_clear()
    rng = np.random.default_rng(0)
    out, part_names, part_area = {}, {}, {}
    for bid, parts in sorted(tris.items()):
        T = np.concatenate([t for _n, t in parts])
        owner = np.concatenate([np.full(len(t), k, np.int32) for k, (_n, t) in enumerate(parts)])
        n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
        area = 0.5 * np.linalg.norm(n, axis=1)
        keep = area > 1e-8
        T, n, area, owner = T[keep], n[keep] / (2 * area[keep, None]), area[keep], owner[keep]
        centre = T.reshape(-1, 3).mean(0)
        # dense area-weighted samples over every face; the top heightmap comes from all of them
        k_all = int(min(20 * a.max, max(2000, area.sum() * 4 * a.per_m2)))
        pick = rng.choice(len(T), size=k_all, p=area / area.sum())
        r1, r2 = rng.random(k_all), rng.random(k_all)
        s = np.sqrt(r1)
        tri = T[pick]
        pts = (1 - s)[:, None] * tri[:, 0] + (s * (1 - r2))[:, None] * tri[:, 1] + (s * r2)[:, None] * tri[:, 2]
        nn = n[pick]
        cell = 0.5
        ij = np.floor((pts[:, :2] - pts[:, :2].min(0)) / cell).astype(np.int64)
        top = np.full(tuple(ij.max(0) + 1), -np.inf)
        np.maximum.at(top, (ij[:, 0], ij[:, 1]), pts[:, 2])
        up = nn[:, 2] > 0.5
        uncovered = pts[:, 2] >= top[ij[:, 0], ij[:, 1]] - 0.3          # nothing of the building above it
        facing_out = (nn[:, :2] * (pts[:, :2] - centre[:2])).sum(1) >= 0
        visible = (up & uncovered) | ((np.abs(nn[:, 2]) <= 0.5) & facing_out)
        pts, pick, nn = pts[visible], pick[visible], nn[visible]
        if not len(pts):
            continue
        keep_n = int(min(a.max, max(200, area[np.unique(pick)].sum() * a.per_m2)))
        if len(pts) > keep_n:
            sel = rng.choice(len(pts), size=keep_n, replace=False)
            pts, pick, nn = pts[sel], pick[sel], nn[sel]
        out[bid] = pts.astype(np.float32)
        out[bid + "__normal"] = nn.astype(np.float16)
        out[bid + "__part"] = owner[pick].astype(np.int32)
        part_names[bid] = [nm for nm, _t in parts]
        part_area[bid] = [round(float(area[owner == k].sum()), 2) for k in range(len(parts))]
        area = area[np.unique(pick)]
        print(f"splat_check sample: {bid}: {len(pts)} points over {area.sum():.0f} m2 of outward surface")
    return out, part_names, part_area


# ----------------------------------------------------------------------------- step 2: check (plain Python)
def read_cloud(path, min_opacity):
    """x, y, z (N,3). A PLY with an 'opacity' property is a 3DGS splat: keep sigmoid(opacity) >= min_opacity."""
    import numpy as np
    if path.lower().endswith(".ply"):
        with open(path, "rb") as fh:
            props, n, fmt = [], 0, ""
            while True:
                line = fh.readline().decode("ascii", "replace").strip()
                if line.startswith("format"):
                    fmt = line.split()[1]
                elif line.startswith("element vertex"):
                    n = int(line.split()[-1])
                elif line.startswith("element") and props:
                    break
                elif line.startswith("property") and len(line.split()) == 3:
                    props.append(line.split()[1:3])
                if line == "end_header":
                    break
            offset = fh.tell()
        names = [p[1] for p in props]
        if fmt == "binary_little_endian" and "opacity" in names:
            types = {"float": "<f4", "float32": "<f4", "double": "<f8", "uchar": "u1", "uint8": "u1",
                     "int": "<i4", "int32": "<i4", "uint": "<u4", "short": "<i2", "ushort": "<u2"}
            data = np.memmap(path, dtype=np.dtype([(nm, types[t]) for t, nm in props]), mode="r",
                             offset=offset, shape=(n,))
            keep = 1.0 / (1.0 + np.exp(-data["opacity"].astype(np.float64))) >= min_opacity
            xyz = np.stack([data["x"][keep], data["y"][keep], data["z"][keep]], 1).astype(np.float64)
            return xyz, int(n)
    sys.path.insert(0, OUTLINE)
    from pflib import load_points
    xyz = np.asarray(load_points(path), np.float64)
    return xyz, len(xyz)


def load_align(path):
    import numpy as np
    if not path:
        return None
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    M = np.asarray(doc.get("matrix", doc), np.float64)
    if M.shape != (4, 4):
        raise ValueError(f"{path}: 'matrix' must be 4x4")
    return M


FLAG_PART = 1.5
PART_MIN_M2 = 10.0
MIN_SEEN = 0.18         # share of a far part's samples with cloud along their normal (settings log 76)
SEEN_RADIUS, SEEN_REACH = 0.3, 3.0


def seen_share(tree, cloud, pts, normals, rng=None, n=400):
    """share of samples with >= 3 cloud points on their normal line (within SEEN_RADIUS of it, SEEN_REACH in front
    or behind). A misplaced surface has its real cloud there at an offset; a surface the capture never saw has
    nothing there, and its nearest points are other surfaces off to the side (the roof edge, the ground)."""
    import numpy as np
    rng = rng or np.random.default_rng(0)
    sub = rng.choice(len(pts), min(n, len(pts)), replace=False)
    seen = 0
    for j in sub:
        nn = normals[j] / max(1e-9, float(np.linalg.norm(normals[j])))
        idx = tree.query_ball_point(pts[j], SEEN_REACH)
        if len(idx) < 3:
            continue
        v = cloud[idx] - pts[j]
        a = v @ nn
        perp = np.linalg.norm(v - a[:, None] * nn, axis=1)
        seen += int(((perp < SEEN_RADIUS) & (np.abs(a) < SEEN_REACH)).sum() >= 3)
    return seen / max(1, len(sub))


def check_parts(d, owner, names, areas, max_part_median=FLAG_PART, seen=None, min_seen=MIN_SEEN):
    """Per-object median distance; parts of >= PART_MIN_M2 above the limit are named. seen(mask) -> share of that
    part's samples with cloud along their normal (needs sample normals): under min_seen the part is listed as
    unseen (unconfirmed), not failed: the cloud cannot say where that surface is."""
    import numpy as np
    rows, flags, unseen = [], [], []
    for k, nm in enumerate(names):
        sel = owner == k
        if sel.sum() < 10:
            continue
        med = float(np.median(d[sel]))
        row = {"part": nm, "samples": int(sel.sum()), "area_m2": areas[k], "median_m": round(med, 3)}
        rows.append(row)
        if med > max_part_median and areas[k] >= PART_MIN_M2:
            share = seen(sel) if seen else None
            if share is not None:
                row["seen"] = round(share, 3)
            if share is not None and share < min_seen:
                unseen.append(f"part {nm} median {med:.2f} m but only {100 * share:.0f}% of it has cloud along its "
                              "normal: unseen by the capture, unconfirmed")
            else:
                flags.append(f"part {nm} median {med:.2f} m over {areas[k]:.0f} m2 (stretched or misplaced)")
    rows.sort(key=lambda r: -r["median_m"])
    return rows[:5], flags, unseen


def check_building(tree, cloud, pts, max_median=FLAG_MEDIAN, max_offset=FLAG_OFFSET, iters=40, trim=1.0,
                   parts=None, max_part_median=FLAG_PART, min_near=FLAG_NEAR, normals=None, min_seen=MIN_SEEN):
    """Distances, a trimmed translation-only fit onto the cloud, and the flag reasons."""
    import numpy as np
    d, i = tree.query(pts)
    vec = cloud[i] - pts
    t = np.zeros(3)
    for _ in range(iters):                       # translation-only ICP, trimmed to matches within `trim` m
        dd, ii = tree.query(pts + t)
        near = dd < trim
        if near.sum() < 20:
            break
        step = np.mean(cloud[ii[near]] - (pts[near] + t), axis=0)     # point-to-point ICP, trimmed at `trim`
        t = t + step
        if np.linalg.norm(step) < 0.002:
            break
    off = float(np.linalg.norm(t))
    if off > 1e-6:
        same = (vec @ (t / off)) > 0
        along = float(same.mean())
        along_lo = wilson_lower(int(same.sum()), int(same.size))
    else:
        along, along_lo = 0.0, 0.0
    med, p90 = float(np.median(d)), float(np.percentile(d, 90))
    lo, hi = pts.min(0), pts.max(0)
    inside = cloud[np.all((cloud >= lo - 0.5) & (cloud <= hi + 0.5), axis=1)]
    inside = inside[inside[:, 2] > lo[2] + 0.3]
    back = None
    if len(inside):
        from scipy.spatial import cKDTree
        dc, _ = cKDTree(pts).query(inside)
        near = dc[dc < 1.0]
        back = {"splat_to_mesh_m": round(float(np.median(near)), 3) if len(near) else None,
                "splat_near_frac": round(float(len(near) / len(dc)), 3)}
    flags = []
    if back and back["splat_near_frac"] is not None and back["splat_near_frac"] < min_near:
        flags.append(f"only {100 * back['splat_near_frac']:.0f}% of the splat in its box is near the mesh "
                     "(stretched part or stray object)")
    worst, unseen = [], []
    if parts is not None:
        seen = None
        if normals is not None:
            def seen(mask):
                return seen_share(tree, cloud, pts[mask], normals[mask])
        worst, part_flags, unseen = check_parts(d, parts[0], parts[1], parts[2], max_part_median, seen, min_seen)
        flags += part_flags
    if med > max_median:
        flags.append(f"median {med:.2f} m > {max_median:g} m")
    if off > max_offset and along_lo >= CONSISTENT:
        flags.append(f"consistent offset {off:.2f} m ({100 * along:.0f}% of samples point along it, "
                     f"lower bound {100 * along_lo:.0f}%)")
    return {"samples": int(len(pts)), "median_m": round(med, 3), "p90_m": round(p90, 3),
            "within_0_3_m": round(float((d <= 0.3).mean()), 3),
            "offset_m": [round(float(x), 3) for x in t], "offset_norm_m": round(off, 3),
            "offset_consistency": round(along, 3), **(back or {"splat_to_mesh_m": None, "splat_near_frac": None}),
            "worst_parts": worst, "flags": flags, "unconfirmed": unseen, "ok": not flags}


def check(argv):
    import numpy as np
    from scipy.spatial import cKDTree

    ap = argparse.ArgumentParser(prog="splat_check.py check")
    ap.add_argument("--samples", required=True)
    ap.add_argument("--cloud", required=True)
    ap.add_argument("--align", default="")
    ap.add_argument("--min-opacity", type=float, default=0.1)
    ap.add_argument("--max-median", type=float, default=FLAG_MEDIAN)
    ap.add_argument("--max-offset", type=float, default=FLAG_OFFSET)
    ap.add_argument("--max-part-median", type=float, default=FLAG_PART)
    ap.add_argument("--min-near", type=float, default=FLAG_NEAR)
    ap.add_argument("--min-seen", type=float, default=MIN_SEEN,
                    help="a far part fails only when this share of its samples has cloud along the normal; below it "
                         "the part is listed as unseen/unconfirmed (needs samples with normals; default 0.18)")
    ap.add_argument("--margin", type=float, default=3.0, help="cloud kept around each building's box (m)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--md", default="")
    a = ap.parse_args(argv)
    S = np.load(a.samples)
    meta = json.loads(str(S["__parts__"])) if "__parts__" in S.files else {"names": {}, "area_m2": {}}
    missing = meta.get("missing") or {}
    samples = {k: np.asarray(S[k], np.float64) for k in S.files if not k.startswith("__") and "__" not in k}
    owners = {k[:-6]: np.asarray(S[k]) for k in S.files if k.endswith("__part")}
    normals = {k[:-8]: np.asarray(S[k], np.float64) for k in S.files if k.endswith("__normal")}
    if not samples and not missing:
        print("splat_check: no samples")
        return 2
    cloud, total = read_cloud(a.cloud, a.min_opacity)
    M = load_align(a.align)
    if M is not None:
        cloud = cloud @ M[:3, :3].T + M[:3, 3]
    if samples:
        lo = np.min([p.min(0) for p in samples.values()], axis=0) - a.margin
        hi = np.max([p.max(0) for p in samples.values()], axis=0) + a.margin
        cloud = cloud[np.all((cloud >= lo) & (cloud <= hi), axis=1)]
    print(f"splat_check: {len(cloud)} of {total} cloud points near {len(samples)} building(s)")
    report = {"cloud": os.path.basename(a.cloud), "align": os.path.basename(a.align) if a.align else None,
              "min_opacity": a.min_opacity, "max_median_m": a.max_median, "max_offset_m": a.max_offset,
              "buildings": {}}
    for bid, pts in sorted(samples.items()):
        box_lo, box_hi = pts.min(0) - a.margin, pts.max(0) + a.margin
        local = cloud[np.all((cloud >= box_lo) & (cloud <= box_hi), axis=1)]
        if len(local) < 50:
            report["buildings"][bid] = {"samples": int(len(pts)), "ok": False,
                                        "flags": [f"only {len(local)} cloud points around the building"]}
            continue
        parts = None
        if bid in owners and bid in meta["names"]:
            parts = (owners[bid], meta["names"][bid], meta["area_m2"][bid])
        report["buildings"][bid] = check_building(cKDTree(local), local, pts, a.max_median, a.max_offset,
                                                  parts=parts, max_part_median=a.max_part_median,
                                                  min_near=a.min_near, normals=normals.get(bid), min_seen=a.min_seen)
    for bid, why in missing.items():
        report["buildings"][bid] = {"samples": 0, "ok": False, "flags": [f"missing geometry: {why}"]}
    rows = report["buildings"]
    report["flagged"] = sorted(k for k, v in rows.items() if not v.get("ok"))
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    lines = ["| id | samples | median m | p90 m | <=0.3 m | offset m (x, y, z) | splat->mesh m (near) | flags |",
             "|---|---|---|---|---|---|---|---|"]
    for bid, r in sorted(rows.items(), key=lambda kv: -(kv[1].get("median_m") or math.inf)):
        off = r.get("offset_m")
        lines.append(f"| {bid} | {r.get('samples')} | {r.get('median_m', '-')} | {r.get('p90_m', '-')} | "
                     f"{r.get('within_0_3_m', '-')} | {', '.join(f'{x:+.2f}' for x in off) if off else '-'} | "
                     f"{r.get('splat_to_mesh_m', '-')} ({r.get('splat_near_frac', '-')}) | "
                     f"{'; '.join(r.get('flags') or []) or 'ok'}"
                     f"{' (unconfirmed: ' + '; '.join(r['unconfirmed']) + ')' if r.get('unconfirmed') else ''} |")
    text = "\n".join(lines)
    print(text)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(f"splat_check: {len(report['flagged'])} flagged of {len(rows)} -> {a.out}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv:                              # blender -b f.blend --python splat_check.py -- sample ...
        argv = argv[argv.index("--") + 1:]
    if not argv or argv[0] not in ("sample", "check"):
        print(__doc__)
        return 2
    return sample_in_blender(argv[1:]) if argv[0] == "sample" else check(argv[1:])


if __name__ == "__main__":
    code = main()
    if "bpy" not in sys.modules:
        sys.exit(code)
