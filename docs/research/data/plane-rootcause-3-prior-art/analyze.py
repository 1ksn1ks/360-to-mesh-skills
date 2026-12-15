#!/usr/bin/env python3
"""Collect every tool's output on the six clouds into one JSON per case. Run with any python3.

Reads the work folder ~/tools/prior-art/work/<case>/ written by run_tools.sh,
make_polyfit_groups*.py and the City3D run, and writes <case>.json next to this
script. Mesh outputs (OBJ/OFF) are parsed into faces, plane clusters (normal within
7 deg, plane offset within 0.15 m, cluster area >= 0.4 m^2) and two case probes:
  lid:   a small near-horizontal cluster over the 1.2 x 1.2 m patch area (chimney/patch cases)
  shed:  a sloped cluster below 3.8 m over y < -3 m (outshot cases, the shed roof zone)
"""
import json
import math
import re
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
WORK = Path.home() / "tools" / "prior-art" / "work"
CASES = ("chimney", "patch", "outshot07", "outshot10", "gable", "hip")


def rel(p):
    """A work-folder path with the home directory replaced by ~ (results stay generic)."""
    s = str(p)
    home = str(Path.home())
    return s.replace(home, "~", 1) if s.startswith(home) else s


def read_obj(path):
    V, F = [], []
    for line in Path(path).read_text().splitlines():
        if line.startswith("v "):
            V.append([float(x) for x in line.split()[1:4]])
        elif line.startswith("f "):
            F.append([int(t.split("/")[0]) - 1 for t in line.split()[1:]])
    return np.array(V), F


def read_off(path):
    lines = [l for l in Path(path).read_text().splitlines() if l.strip() and not l.strip().startswith("#")]
    n, m = (int(x) for x in lines[1].split()[:2])
    V = np.array([[float(x) for x in l.split()[:3]] for l in lines[2:2 + n]])
    F, i = [], 2 + n
    while i < len(lines) and len(F) < m:
        k = int(lines[i].split()[0])
        F.append([int(x) for x in lines[i].split()[1:1 + k]])
        i += 1
    return V, F


def face_plane(V, F):
    out = []
    for f in F:
        Q = V[f]
        if len(Q) < 3:
            continue
        c = Q.mean(0)
        A = Q - c
        cr = np.zeros(3)
        for k in range(len(Q)):
            cr += np.cross(A[k], A[(k + 1) % len(Q)])
        area2 = float(np.linalg.norm(cr))
        if area2 < 1e-12:
            continue
        out.append((cr / area2, float(cr @ c) / area2, area2 / 2, c))
    return out


def clusters(fps, min_area=0.4, n_deg=7.0, d_tol=0.15):
    groups = []
    for n, d, a, c in fps:
        for g in groups:
            if float(n @ g["n"]) >= math.cos(math.radians(n_deg)) and abs(d - g["d"]) <= d_tol:
                g["area"] += a
                g["faces"] += 1
                break
        else:
            groups.append({"n": n, "d": d, "area": a, "faces": 1, "c": c})
    keep = [g for g in groups if g["area"] >= min_area]
    keep.sort(key=lambda g: -g["area"])
    return [{"tilt_deg": round(float(np.degrees(np.arccos(min(1.0, abs(g["n"][2]))))), 1),
             "area_m2": round(g["area"], 2), "faces": g["faces"],
             "centroid": [round(float(x), 2) for x in g["c"]]} for g in keep]


def probes(case, cls):
    p = {}
    if case in ("chimney", "patch"):
        p["lid_cluster"] = any(g["tilt_deg"] < 10 and 0.4 <= g["centroid"][0] <= 2.8
                               and 0.4 <= g["centroid"][1] <= 2.8 and 4.2 <= g["centroid"][2] <= 5.4
                               and g["area_m2"] < 4 for g in cls)
    if case.startswith("outshot"):
        p["shed_cluster"] = any(g["centroid"][1] < -3.0 and g["centroid"][2] < 3.8
                                and 5 <= g["tilt_deg"] <= 30 for g in cls)
    return p


def mesh_report(path, reader):
    if not Path(path).exists():
        return None
    V, F = reader(path)
    fps = face_plane(V, F)
    cls = clusters(fps)
    z = V[:, 2] if len(V) else np.array([0.0])
    return {"faces": len(F), "verts": len(V), "z_range": [round(float(z.min()), 2), round(float(z.max()), 2)],
            "clusters": cls, "probes": {}}


def main():
    manifest = json.loads((HERE / "manifest.json").read_text())
    for case in CASES:
        w = WORK / case
        res = {"case": case, **{k: manifest[case][k] for k in ("source", "seed", "sigma", "points", "bytes")},
               "tools": {}}
        # roofer
        ro = {"buildings": [], "log": rel(w / "roofer.log")}
        for jf in sorted(w.glob("roofer-out/*.city.jsonl")):
            for line in jf.read_text().splitlines():
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                for oid, obj in (chunk.get("CityObjects") or {}).items():
                    at = obj.get("attributes", {})
                    if not at:
                        continue
                    ro["buildings"].append({
                        "id": at.get("id"), "roof_type": at.get("rf_roof_type"),
                        "roof_planes": at.get("rf_roof_planes"), "ridgelines": at.get("rf_ridgelines"),
                        "h_roof_ridge": at.get("rf_h_roof_ridge"), "h_roof_max": at.get("rf_h_roof_max"),
                        "h_roof_min": at.get("rf_h_roof_min"), "rmse_lod22": at.get("rf_rmse_lod22"),
                        "nodata_frac": at.get("rf_nodata_frac"), "pt_density": at.get("rf_pt_density"),
                        "extrusion_mode": at.get("rf_extrusion_mode"), "force_lod11": at.get("rf_force_lod11"),
                        "success": at.get("rf_success"), "t_run_ms": at.get("rf_t_run"),
                        "geometry_surfaces": sum(len(g.get("boundaries", [])) for g in obj.get("geometry", [])
                                                if isinstance(g, dict))})
        res["tools"]["roofer"] = ro
        # PolyFit: raw (no groups), Open3D groups, repo planes
        pf = {"raw": "planar segments do not exist (wheel requires pre-segmented groups; work/polyfit.log)",
              "open3d_groups": mesh_report(w / f"{case}_polyfit_groups.obj", read_obj),
              "repo_planes": "variable set is empty; optimization failed: result has no face (work/polyfit_repo_groups.log)"}
        if pf["open3d_groups"]:
            pf["open3d_groups"]["probes"] = probes(case, pf["open3d_groups"]["clusters"])
        else:
            pf["note"] = "reconstruction returned a null mesh (work/polyfit_groups.log: 'Mesh is null', save=False)"
        res["tools"]["polyfit_wheel"] = pf
        # City3D
        c3 = {"model": mesh_report(w / f"{case}_ReconstructedModel.obj", read_obj),
              "footprint": mesh_report(w / f"{case}_GeneratedFootprint.obj", read_obj)}
        if c3["model"]:
            c3["model"]["probes"] = probes(case, c3["model"]["clusters"])
        res["tools"]["city3d"] = c3
        # KSR
        ksr = {"log": rel(w / "ksr.log"), "polylists": {}}
        log = (w / "ksr.log").read_text() if (w / "ksr.log").exists() else ""
        m = re.search(r"(\d+) regularized detected planar shapes", log)
        ksr["shapes"] = int(m.group(1)) if m else None
        m = re.search(r"(\d+) polygons, (\d+) vertices", log)
        ksr["log_polygons"] = [int(m.group(1)), int(m.group(2))] if m else None
        for off in sorted((w / "ksr").glob("polylist_*.off")):
            lam = off.stem.split("_")[1]
            rep = mesh_report(off, read_off)
            ksr["polylists"][lam] = rep
            if rep:
                rep["probes"] = probes(case, rep["clusters"])
        res["tools"]["ksr"] = ksr
        out = HERE / f"{case}.json"
        out.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
        print(case, "written", out.name)
        for tool, val in res["tools"].items():
            print("  ", tool, json.dumps(val)[:220])


if __name__ == "__main__":
    main()