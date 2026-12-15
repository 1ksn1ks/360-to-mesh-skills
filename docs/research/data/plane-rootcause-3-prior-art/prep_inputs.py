#!/usr/bin/env python3
"""Per-tool inputs for the prior-art comparison. Run with the polyfit venv python
(~/tools/prior-art/venv-polyfit/bin/python), which has laspy.

For every case in manifest.json, next to the canonical float32 PLY:
  <case>.las        LAS for roofer: class 2 for z < 0.3 (ground), class 6 above (building).
                    No CRS on either input, so roofer cannot reproject anything.
  <case>.vg         ASCII VertexGroup for PolyFit. The 1.6.0 wheel reads only vg/bvg
                    (code/model/point_set_io.cpp at tag v1.6.0); PLY, LAS and XYZ are
                    rejected with "unknown file format" and read_point_set returns None.
  <case>.xyz        plain text xyz for the CGAL KSR example (CGAL reads off/xyz/ply for
                    point sets; the .ply attempt failed with "cannot open file", .xyz works).
  footprints_<case>.geojson  roofprint polygons for roofer, taken from the fixture
                    parameters without the eave overhang (roofer expects the building
                    outline, not the roof edge). The outshot cases get two polygons,
                    main and shed, mirroring the card's two parts.

Footprints (L x W, centre, yaw deg), from the fixture calls in export_clouds.py:
  gable    10 x 6 @ (2, 1) yaw 30
  hip      12 x 7 @ (0, 0) yaw -20
  chimney  10 x 6 @ (0, 0) yaw 0   (the lid lies inside this footprint)
  patch    10 x 6 @ (0, 0) yaw 0
  outshot07/10  10 x 6 @ (0, 0) yaw 0  and  8 x 3 @ (0, -4.6) yaw 0
"""
import json
import math
from pathlib import Path

import laspy
import numpy as np
from laspy.point.record import ScaleAwarePointRecord

HERE = Path(__file__).resolve().parent
WORK = Path.home() / "tools" / "prior-art" / "work"

FOOTPRINTS = {
    "gable": [(10, 6, 2, 1, 30)],
    "hip": [(12, 7, 0, 0, -20)],
    "chimney": [(10, 6, 0, 0, 0)],
    "patch": [(10, 6, 0, 0, 0)],
    "outshot07": [(10, 6, 0, 0, 0), (8, 3, 0, -4.6, 0)],
    "outshot10": [(10, 6, 0, 0, 0), (8, 3, 0, -4.6, 0)],
}


def read_ply(path):
    raw = Path(path).read_bytes()
    header_end = raw.index(b"end_header\n") + len(b"end_header\n")
    n = int(raw[raw.index(b"element vertex ") + 15:raw.index(b"\n", raw.index(b"element vertex "))])
    return np.frombuffer(raw[header_end:header_end + 12 * n], dtype="<f4").reshape(n, 3).astype(np.float64)


def rect(L, W, cx, cy, yaw):
    a = math.radians(yaw)
    c, s = math.cos(a), math.sin(a)
    pts = []
    for u, v in ((-L / 2, -W / 2), (L / 2, -W / 2), (L / 2, W / 2), (-L / 2, W / 2)):
        pts.append([cx + u * c - v * s, cy + u * s + v * c])
    pts.append(pts[0])
    return pts


def main():
    manifest = json.loads((HERE / "manifest.json").read_text())
    for case in manifest:
        P = read_ply(HERE / f"{case}.ply")
        w = WORK / case
        w.mkdir(parents=True, exist_ok=True)

        # LAS for roofer: ground class 2 below 0.3 m, building class 6 above. No CRS.
        las = laspy.create(point_format=1, file_version=laspy.header.Version(1, 4))
        rec = ScaleAwarePointRecord.zeros(len(P), header=las.header)
        rec.x, rec.y, rec.z = P[:, 0], P[:, 1], P[:, 2]
        rec.classification = np.where(P[:, 2] < 0.3, 2, 6).astype(np.uint8)
        las.points = rec
        las.write(w / f"{case}.las")

        # ASCII VertexGroup for PolyFit (loader: "num_points: N" + points, then 0-count blocks).
        with open(w / f"{case}.vg", "w", encoding="utf-8") as fh:
            fh.write(f"num_points: {len(P)}\n")
            for row in P:
                fh.write(f"{row[0]:.6f} {row[1]:.6f} {row[2]:.6f}\n")
            fh.write("num_colors: 0\nnum_normals: 0\nnum_groups: 0\n")

        # plain xyz for the CGAL KSR example.
        np.savetxt(w / f"{case}.xyz", P, fmt="%.6f")

        # Roofprint GeoJSON for roofer.
        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"id": f"{case}_{i}"},
             "geometry": {"type": "Polygon", "coordinates": [rect(*fp)]}}
            for i, fp in enumerate(FOOTPRINTS[case])]}
        (w / f"footprints_{case}.geojson").write_text(json.dumps(fc), encoding="utf-8")
        print(case, "prepared:", sorted(p.name for p in w.iterdir()))


if __name__ == "__main__":
    main()