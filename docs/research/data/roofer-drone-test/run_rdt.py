#!/usr/bin/env python3
"""run_rdt.py - thin caller: roofer 1.0.0 vs the repo roof-plane finder on 9 drone buildings.

One fixed pipeline per building (documented defaults everywhere; the single documented change is
room_planes thresh 0.12 m = structure_card ransac_thr, see README). Outputs to $RDTW/<id>/;
QA overlays (JPG only) to docs/research/data/roofer-drone-test/img/; results.csv next to this file.
Nothing from any GPL tool is copied here; every tool is invoked as a subprocess or imported from
the repo's own scripts. Run with the rwqa venv python after sourcing ~/jobs/state/rdt_env.sh.

    python3 run_rdt.py [--ids S17,X03,...] [--skip-overlays]
"""
import argparse
import csv
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[4]
SKILLS = REPO / ".claude" / "skills"
sys.path.insert(0, str(SKILLS / "360-outline-fit" / "scripts"))
sys.path.insert(0, str(SKILLS / "360-interior" / "scripts"))
sys.path.insert(0, str(SKILLS / "360-metric-grid" / "scripts"))
import structure_card as sc          # noqa: E402  repo finder helpers (crop_cloud, ground_level, ...)
import room_planes as rp             # noqa: E402  repo interior plane extractor (wall polygon)
import frame as fm                   # noqa: E402  camera load/project for photo overlays
import laspy                         # noqa: E402

SCENE = Path(os.environ["SCENE"])
RDTW = Path(os.environ["RDTW"])
ROOFER = os.environ["ROOFER"]
GDAL_DATA, PROJ_DATA = os.environ["GDAL_DATA"], os.environ["PROJ_DATA"]
RWQA = os.environ["RWQA"]
MM, PDALENV = os.environ["MM"], os.environ["PDALENV"]
CLOUD = SCENE / "data" / "splat_full.ply"          # 3DGS splat cloud: the baseline's own input (no COLMAP dense exists)
ALIGN = SCENE / "data" / "world_align.json"        # training frame -> world, same matrix the baseline used
TRANSFORMS = SCENE / "data" / "transforms.json"    # cameras (nerfstudio; frame.py load_frames reads it)
IMAGES = SCENE / "data" / "images"
IMG_DIR = Path(__file__).resolve().parent / "img"
RESULTS = Path(__file__).resolve().parent / "results.csv"

# Box x0,y0,x1,y1 in world metres. X03..X18: the baseline's own structure_card --box args
# (each building's HANDOFF.md). S17/S18: the baseline card stage timed out before structure_card
# ran, so the recorded survey box from $SCENE/survey/inventory.json is used instead (documented).
BOXES = {
    "S17": ((87.0, -209.0, 100.0, -201.0), "survey/inventory.json"),
    "S18": ((87.0, -224.0, 96.0, -210.0), "survey/inventory.json"),
    "X03": ((150.0, 93.0, 158.0, 109.0), "baseline HANDOFF --box"),
    "X06": ((170.9, 51.9, 187.1, 69.9), "baseline HANDOFF --box"),
    "X08": ((178.6, 32.1, 194.6, 44.1), "baseline HANDOFF --box"),
    "X10": ((247.3, 10.6, 258.5, 25.6), "baseline HANDOFF --box"),
    "X11": ((167.4, -0.9, 180.1, 12.4), "baseline HANDOFF --box"),
    "X13": ((256.6, -23.7, 268.3, -15.7), "baseline HANDOFF --box"),
    "X18": ((189.44, -96.04, 203.32, -83.79), "baseline HANDOFF --box"),
}
PAD = 5.0            # fixed crop padding for roofer (ground around the building)
RP_THRESH = sc.DEFAULTS["ransac_thr"]   # 0.12 m: one setting for all buildings (README)
ROOFER_TIMEOUT = 300
FINDER_TIMEOUT = 600

# ----------------------------------------------------------------------------- helpers
def run(cmd, timeout, cwd=None, env=None):
    t0 = time.time()
    e = dict(os.environ)
    if env:
        e.update(env)
    try:
        p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=e, timeout=timeout,
                           capture_output=True, text=True)
        rc, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as exc:
        rc, out, err = 124, (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""), \
                      (exc.stderr or b"").decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    return rc, out, err, round(time.time() - t0, 1)


def align_matrix():
    return np.asarray(json.load(open(ALIGN))["matrix"], float)


def write_text_cloud(P, path):
    np.savetxt(path, P, fmt="%.4f %.4f %.4f")


def pdal_counts(las_path):
    """class counts of a LAS via laspy (rwqa has laspy 2.7.0)."""
    counts = {}
    with laspy.open(str(las_path)) as f:
        n = int(f.header.point_count)
        for chunk in f.chunk_iterator(2_000_000):
            c = np.asarray(chunk.classification)
            for v, k in zip(*np.unique(c, return_counts=True)):
                counts[int(v)] = counts.get(int(v), 0) + int(k)
    return counts, n


def rect_from_params(p):
    cx, cy, yaw = p["cx"], p["cy"], p["yaw_deg"]
    a = math.radians(yaw)
    c, s = math.cos(a), math.sin(a)
    L, W = p["length"] / 2, p["width"] / 2
    return [(cx + u * c - v * s, cy + u * s + v * c) for u, v in ((-L, -W), (L, -W), (L, W), (-L, W))]


# ----------------------------------------------------------------------------- footprint (step 3)
def footprint(bid, box, P_unpadded):
    ground = sc.ground_level(P_unpadded)
    o = sc.DEFAULTS
    W = P_unpadded[(P_unpadded[:, 2] > ground + o["wall_band"]) &
                   (P_unpadded[:, 2] < ground + o["min_roof_h"] - 0.2)]
    body = rp.extract(W, thresh=RP_THRESH, up="z")   # all other room_planes defaults
    src = "walls"
    ring = None
    if body["floor_polygon_closed"]:
        ring = [tuple(v) for v in body["floor_polygon_xy"]]
    else:
        src = "rectangle"
        yaw = sc.min_area_yaw(W[:, :2])
        ax, ay = sc.frame_of(yaw)
        (u0, u1), (v0, v1) = sc.extent(W[:, :2], ax, ay)
        ring = [tuple(u * ax + v * ay) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]
    ring = ring + [ring[0]]
    geo = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"bid": bid},
         "geometry": {"type": "Polygon", "coordinates": [ring]}}]}
    return geo, src, ground, len(W), body


# ----------------------------------------------------------------------------- roofer output (step 4)
def parse_cjseq(out_dir):
    """-> (header, features). CityJSONSeq: line 1 header (transform), then one *.city.jsonl feature line per building."""
    files = sorted(out_dir.rglob("*.jsonl")) or sorted(out_dir.rglob("*.cjseq")) or sorted(out_dir.rglob("*.json"))
    if not files:
        return None, []
    lines = [l for l in files[0].read_text(encoding="utf-8").splitlines() if l.strip()]
    header = json.loads(lines[0]) if lines else None
    feats = []
    for l in lines[1:]:
        try:
            feats.append(json.loads(l))
        except json.JSONDecodeError:
            pass
    return header, feats


def roof_rings(feat, header):
    """3D rings of every RoofSurface of one CityJSONFeature, de-scaled with the header transform.

    Feature layout (roofer 1.0.0): vertices are integers; world = v * transform.scale + transform.translate.
    The solid geometry lists boundaries (vertex-index rings) and semantics.surfaces/values mapping each
    ring to a surface type; keep the rings whose surface type is RoofSurface."""
    tr = header.get("transform") if header else None
    scale = tr["scale"] if tr else [1, 1, 1]
    base = tr["translate"] if tr else [0, 0, 0]
    rings = []
    for obj in (feat.get("CityObjects") or {}).values():
        for geom in obj.get("geometry") or []:
            if geom.get("type") != "Solid":
                continue
            verts = feat.get("vertices") or obj.get("vertices") or []
            sem = geom.get("semantics") or {}
            surfaces = sem.get("surfaces") or []
            roof_idx = {i for i, s in enumerate(surfaces) if s.get("type") == "RoofSurface"}
            values = (sem.get("values") or [[]])[0]
            # boundaries[face][ring] = vertex indices; values[face] = surface index of that face
            for group in geom.get("boundaries") or []:
                for i, wrap in enumerate(group):
                    if i < len(values) and values[i] not in roof_idx:
                        continue
                    for ring in (wrap if isinstance(wrap[0], list) else [wrap]):
                        pts = []
                        for vi in ring:
                            v = verts[vi] if vi < len(verts) else None
                            if v is None:
                                continue
                            pts.append([v[0] * scale[0] + base[0], v[1] * scale[1] + base[1],
                                        v[2] * scale[2] + base[2]])
                        if len(pts) >= 3:
                            rings.append(pts)
    return rings


def roofer_attrs(feat, bid):
    """rf_* attributes of the building object; rf_success is roofer's own attribute (roofer -a)."""
    obj = (feat.get("CityObjects") or {}).get(bid) or {}
    a = obj.get("attributes") or {}
    return {
        "success": a.get("rf_success"),
        "extrusion_mode": a.get("rf_extrusion_mode"),
        "roof_type": a.get("rf_roof_type"),
        "rmse_lod22": a.get("rf_rmse_lod22"),
        "pointcloud_unusable": a.get("rf_pointcloud_unusable"),
        "pt_density": a.get("rf_pt_density"),
        "h_ground": a.get("rf_h_ground"),
        "roof_planes": a.get("rf_roof_planes"),
        "nodata_frac": a.get("rf_nodata_frac"),
        "force_lod11": a.get("rf_force_lod11"),
    }


# ----------------------------------------------------------------------------- overlays (step 6)
JET = np.array([(40, 40, 170), (0, 150, 255), (0, 220, 120), (255, 210, 0), (255, 60, 40)], float)


def height_color(t):
    t = np.clip(t, 0, 1) * (len(JET) - 1)
    i = np.minimum(t.astype(int), len(JET) - 2)
    f = (t - i)[..., None]
    return (JET[i] * (1 - f) + JET[i + 1] * f).astype(np.uint8)


def save_jpg(img, path, max_w=1600, max_kb=400):
    if img.width > max_w:
        img = img.resize((max_w, int(img.height * max_w / img.width)), Image.LANCZOS)
    for q in (90, 80, 70, 60, 50):
        img.convert("RGB").save(path, "JPEG", quality=q)
        if path.stat().st_size <= max_kb * 1024:
            return q
    return None


def top_overlay(bid, box, P, ground, rings, footprint_ring, parts, path):
    x0, y0, x1, y1 = P[:, 0].min(), P[:, 1].min(), P[:, 0].max(), P[:, 1].max()
    scale = 1500.0 / max(x1 - x0, y1 - y0)
    W = max(2, int((x1 - x0) * scale)) + 100
    H = max(2, int((y1 - y0) * scale)) + 100
    img = np.zeros((H, W, 3), np.uint8)
    px = ((P[:, 0] - x0) * scale + 50).astype(int)
    py = ((y1 - P[:, 1]) * scale + 50).astype(int)
    ok = (px >= 0) & (px < W) & (py >= 0) & (py < H)
    h = P[ok, 2] - ground
    h = (h - h.min()) / max(1e-9, h.max() - h.min())
    img[py[ok], px[ok]] = height_color(h)
    im = Image.fromarray(img)
    d = ImageDraw.Draw(im)
    def top(pts):
        return [((p[0] - x0) * scale + 50, (y1 - p[1]) * scale + 50) for p in pts]
    d.line(top(footprint_ring) + [top(footprint_ring)[0]], fill=(0, 230, 230), width=2)   # wall footprint: cyan
    for ring in rings:                                    # roofer roof faces: red (over cyan where equal)
        d.line(top(ring) + [top(ring)[0]], fill=(255, 40, 40), width=3)
    for p in parts:                                       # our finder parts: yellow
        d.line(top(rect_from_params(p["params"])) + [top(rect_from_params(p["params"]))[0]], fill=(255, 230, 0), width=2)
    save_jpg(im, path)


def pick_frames(bid, box, center_z, n=2):
    """nearest valid frames: camera sees the box centre in front of it and inside the image.

    transforms.json cameras are already in the world frame (its applied_transform + applied_scale
    are the world_align formula), so no align matrix is applied here; only the splat cloud needs it."""
    frames = fm.load_frames(str(TRANSFORMS))
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    target = np.array([cx, cy, center_z])
    cands = []
    for name, f in frames.items():
        f2 = f
        cam = fm.camera_center(f2)
        v = target - cam
        dist = float(np.linalg.norm(v))
        if float(np.dot(fm.look_dir(f2), v / max(dist, 1e-9))) <= 0.0:
            continue                                      # centre behind the camera
        uv, z = fm.project(f2, target[None, :])
        if not (z[0] > 0.1 and 0 <= uv[0, 0] < f["width"] and 0 <= uv[0, 1] < f["height"]):
            continue
        cands.append((dist, name, f2))
    cands.sort(key=lambda c: c[0])
    picked = cands[:n]
    if len(cands) > n and len(picked) == n:               # avoid two near-identical views
        a, b = picked[0][2], picked[1][2]
        if float(np.dot(fm.look_dir(a), fm.look_dir(b))) > 0.97:
            picked = [picked[0], cands[2]]
    return [p[1] for p in picked], cands


def photo_overlays(bid, box, rings, out_dir, names):
    frames = fm.load_frames(str(TRANSFORMS))            # cameras already world-frame (see pick_frames)
    for i, name in enumerate(names):
        f = frames[name]
        img = Image.open(IMAGES / f"{name}.jpg").convert("RGB")
        d = ImageDraw.Draw(img)
        for ring in rings:
            pts = np.asarray(ring)
            uv, z = fm.project(f, pts)
            ok = z > 0.1
            run_pts = []
            for k in range(len(pts)):
                if ok[k]:
                    run_pts.append((uv[k, 0], uv[k, 1]))
                else:
                    if len(run_pts) >= 2:
                        d.line(run_pts, fill=(255, 40, 40), width=2)
                    run_pts = []
            if len(run_pts) >= 2:
                d.line(run_pts, fill=(255, 40, 40), width=2)
        save_jpg(img, out_dir / f"{bid}_photo_{i + 1}.jpg")


# ----------------------------------------------------------------------------- one building
def process(bid, skip_overlays=False):
    box, box_src = BOXES[bid]
    x0, y0, x1, y1 = box
    w = RDTW / bid
    w.mkdir(parents=True, exist_ok=True)
    M = align_matrix()
    res = {"id": bid, "box": list(box), "box_source": box_src}
    notes = []

    # 1. crop padded by PAD, write readers.text
    P = sc.crop_cloud(str(CLOUD), (x0 - PAD, y0 - PAD, x1 + PAD, y1 + PAD), M, 0.1)
    write_text_cloud(P, w / f"{bid}.txt")
    res["crop_points"] = int(len(P))

    # 2. PDAL: documented-default pipeline
    pipe = {"pipeline": [
        {"type": "readers.text", "filename": f"{bid}.txt", "header": "X Y Z"},
        {"type": "filters.outlier"},
        {"type": "filters.expression", "expression": "Classification != 7"},
        {"type": "filters.smrf"},
        {"type": "filters.assign", "value": "Classification = 6 WHERE Classification == 1"},
        {"type": "writers.las", "filename": f"{bid}.las"}]}
    (w / "pipeline.json").write_text(json.dumps(pipe, indent=1))
    rc, out, err, wall = run([MM, "run", "-p", PDALENV, "pdal", "pipeline", "pipeline.json"], 600, cwd=w)
    res["pdal"] = {"rc": rc, "wall_s": wall, "err": err[-400:]}
    counts, n_las = pdal_counts(w / f"{bid}.las")
    res["las"] = {"points": int(n_las), "class_counts": counts,
                  "ground_pts": counts.get(2, 0), "building_pts": counts.get(6, 0)}
    if counts.get(2, 0) == 0:
        notes.append("zero ground points after SMRF")

    # 3. footprint from the drone's own wall planes (unpadded box)
    Pu = sc.crop_cloud(str(CLOUD), box, M, 0.1)
    geo, src, ground, n_wall, rp_body = footprint(bid, box, Pu)
    (w / f"{bid}_footprint.geojson").write_text(json.dumps(geo))
    res["footprint"] = {"source": src, "ground_z": round(ground, 3), "wall_band_pts": n_wall,
                        "rp_walls": len(rp_body["walls"]), "rp_closed": rp_body["floor_polygon_closed"],
                        "rp_reason": rp_body["reason"]}
    if src == "rectangle":
        notes.append("wall polygon did not close -> min-area rectangle")

    # 4. roofer, documented defaults, one run
    ro = w / "roofer-out"
    if ro.exists():
        for f in ro.rglob("*"):
            if f.is_file():
                f.unlink()
    env = {"GDAL_DATA": GDAL_DATA, "PROJ_DATA": PROJ_DATA}
    rc, out, err, wall = run(["timeout", str(ROOFER_TIMEOUT), ROOFER, "--id-attribute", "bid",
                              f"{bid}.las", f"{bid}_footprint.geojson", "roofer-out"],
                             ROOFER_TIMEOUT + 30, cwd=w, env=env)
    (w / "roofer.log").write_text(out + "\n=== stderr ===\n" + err)
    status = "timeout" if rc == 124 else ("success" if rc == 0 else "fail")
    res["roofer"] = {"rc": rc, "status": status, "wall_s": wall}
    header, feats = parse_cjseq(ro) if status != "timeout" else (None, [])
    attrs = roofer_attrs(feats[0], bid) if feats else {}
    res["roofer"].update(attrs)
    rings = []
    for ft in feats:
        rings += roof_rings(ft, header)
    if status == "timeout":
        notes.append(f"roofer timeout {ROOFER_TIMEOUT}s")
    elif status == "fail":
        notes.append("roofer exit " + str(rc))

    # 5. our finder: baseline card (read-only) + structure_card.py defaults on the same cloud/box/align
    base_card = SCENE / bid.lower() / "structure.json"
    if base_card.exists():
        c = json.load(open(base_card))
        res["baseline_card"] = {"parts": [(p["id"], p["kit"]) for p in c["parts"]],
                                "needs_review": c.get("needs_review", [])}
    else:
        res["baseline_card"] = None
        notes.append("no baseline card")
    sc_py = SKILLS / "360-outline-fit" / "scripts" / "structure_card.py"
    fc = w / "finder_structure.json"
    rc, out, err, wall = run([RWQA, str(sc_py), "--cloud", str(CLOUD),
                              "--box", f"{x0},{y0},{x1},{y1}", "--id", bid,
                              "--align", str(ALIGN), "--out", str(fc)], FINDER_TIMEOUT)
    (w / "finder.log").write_text(out + "\n=== stderr ===\n" + err)
    if fc.exists():
        card = json.load(open(fc))
        res["finder"] = {"rc": rc, "wall_s": wall,
                         "planes": len(card.get("graph", {}).get("planes", [])),
                         "parts": [(p["id"], p["kit"]) for p in card["parts"]],
                         "fit_share": card.get("fit", {}).get("roof_points_in_planes"),
                         "needs_review": card.get("needs_review", [])}
        finder_parts = card["parts"]
    else:
        res["finder"] = {"rc": rc, "wall_s": wall, "error": (err or out)[-300:]}
        finder_parts = []
        notes.append("finder produced no card")

    # 6. overlays (QA only)
    if not skip_overlays:
        IMG_DIR.mkdir(exist_ok=True)
        top_overlay(bid, box, P, ground, rings, geo["features"][0]["geometry"]["coordinates"][0],
                    finder_parts, IMG_DIR / f"{bid}_top.jpg")
        names, cands = pick_frames(bid, box, ground + 3.0)
        res["photo_frames"] = names
        if len(names) < 2:
            notes.append("fewer than 2 valid frames found")
        photo_overlays(bid, box, rings, IMG_DIR, names)

    res["notes"] = notes
    (w / "result.json").write_text(json.dumps(res, indent=1))
    return res


CSV_COLS = ["id", "footprint_source", "points", "ground_pts", "building_pts", "roofer_status",
            "run_time_s", "roofer_roof_planes", "roofer_roof_type", "rmse_lod22", "finder_planes",
            "finder_kits", "notes"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids")
    ap.add_argument("--skip-overlays", action="store_true")
    a = ap.parse_args()
    ids = a.ids.split(",") if a.ids else list(BOXES)
    rows = []
    for bid in ids:
        print(f"=== {bid} ===", flush=True)
        r = process(bid, a.skip_overlays)
        ro = r["roofer"]
        rows.append([r["id"], r["footprint"]["source"], r["crop_points"], r["las"]["ground_pts"],
                     r["las"]["building_pts"], ro["status"], ro.get("wall_s"),
                     ro.get("roof_planes"), ro.get("roof_type"), ro.get("rmse_lod22"),
                     (r.get("finder") or {}).get("planes"),
                     ";".join(k for _, k in (r.get("finder") or {}).get("parts", []) if k),
                     "; ".join(r["notes"])])
        print(json.dumps({k: v for k, v in r.items() if k != "baseline_card"}, indent=1)[:1500], flush=True)
    with open(RESULTS, "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(CSV_COLS)
        wr.writerows(rows)
    print(f"wrote {RESULTS}")


if __name__ == "__main__":
    main()