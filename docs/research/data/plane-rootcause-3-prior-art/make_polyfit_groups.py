#!/usr/bin/env python3
"""Segmentation front-end for the PolyFit 1.6.0 wheel. Run with ~/.venvs/rwqa/bin/python.

The PolyFit Python wheel does not segment: reconstruct() reads planar groups from the
input point cloud and prints "planar segments do not exist" without them (method/
reconstruction.cpp at tag v1.6.0). The groups here come from Open3D: voxel_down_sample
(0.1 m), estimate_normals(hybrid r 0.3, 30), detect_planar_patches(60, 75, 0.75,
min_edge 1.0, 0, KNN 30) on the full cloud, ground included. This measures PolyFit's
plane refinement, face hypotheses and face selection on top of that common
segmentation; the segmentation itself is Open3D's.

Writes work/<case>/<case>_groups.vg: the voxelized cloud plus one PLANE group per patch
(group_type 0, four plane parameters nx ny nz d, the patch point indices).
"""
import sys
from pathlib import Path

import numpy as np
import open3d as o3d

HERE = Path(__file__).resolve().parent
WORK = Path.home() / "tools" / "prior-art" / "work"


def read_ply(path):
    raw = Path(path).read_bytes()
    i = raw.index(b"end_header\n") + len(b"end_header\n")
    j = raw.index(b"element vertex ")
    n = int(raw[j + 15:raw.index(b"\n", j)])
    return np.frombuffer(raw[i:i + 12 * n], dtype="<f4").reshape(n, 3).astype(np.float64)


def write_vg(path, X, groups):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"num_points: {len(X)}\n")
        for row in X:
            fh.write(f"{row[0]:.6f} {row[1]:.6f} {row[2]:.6f}\n")
        fh.write("num_colors: 0\nnum_normals: 0\n")
        fh.write(f"num_groups: {len(groups)}\n")
        for k, (plane, idx) in enumerate(groups):
            fh.write("group_type: 0\nnum_group_parameters: 4\n")
            fh.write("group_parameters: " + " ".join(f"{v:.6f}" for v in plane) + "\n")
            fh.write(f"group_label: g{k}\ngroup_color: 0.5 0.5 0.5\n")
            fh.write(f"group_num_point: {len(idx)}\n")
            fh.write(" ".join(str(int(i)) for i in idx) + "\n")
            fh.write("num_children: 0\n")


def main():
    for case in ("chimney", "patch", "outshot07", "outshot10", "gable", "hip"):
        pcd = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(read_ply(HERE / f"{case}.ply")))
        pcd = pcd.voxel_down_sample(0.1)
        pcd.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=0.3, max_nn=30))
        patches = pcd.detect_planar_patches(60, 75, 0.75, 1.0, 0, o3d.geometry.KDTreeSearchParamKNN(30))
        X = np.asarray(pcd.points)
        groups = []
        for obb in patches:
            c0, R, ext = np.asarray(obb.center), np.asarray(obb.R), np.asarray(obb.extent) / 2
            idx = np.flatnonzero(np.all(np.abs((X - c0) @ R) <= ext + 1e-9, axis=1)).astype(np.int64)
            if len(idx) < 3:
                continue
            Q = X[idx]
            c = Q.mean(0)
            n = np.linalg.svd(Q - c, full_matrices=False)[2][-1]
            groups.append((np.concatenate([n, [-float(n @ c)]]), idx))
        out = WORK / case / f"{case}_groups.vg"
        write_vg(out, X, groups)
        tilts = [float(np.degrees(np.arccos(min(1.0, abs(p[0][2]))))) for p in groups]
        print(f"{case}: {len(X)} voxel points, {len(groups)} patches, "
              f"tilts {sorted(round(t, 1) for t in tilts)}")


if __name__ == "__main__":
    sys.exit(main())