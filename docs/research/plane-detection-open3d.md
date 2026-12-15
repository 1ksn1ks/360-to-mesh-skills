# Plane finding with Open3D instead of hand-written RANSAC

Status: superseded by [plane-detection-rootcause.md](plane-detection-rootcause.md). Code below is a3b5eb600e508029dd0efdb6c4574af036678624, then 941b28ace24e59403c559e742e77f878547dacae, then bd41ba36616e3b0f367f8a0040adba2f9ead9f5d. Run 49409886034 failed. Implementation spec: [card-shell-spec.md](card-shell-spec.md), part A.
Fix attempts: the hand-written roof RANSAC had six CI rounds (settings log 74, 74b–74f), which is why this note replaced it. The Open3D finder then had two failed fixes (normal split, run 49408202802; full-cloud inliers, run 49409886034). The root cause is rewritten in plane-detection-rootcause.md. That note chooses the next change. The thresholds in this file are not retuned.

Line numbers are at main f064657.

## 1. Root cause

**Seen.**
- Two independent reviews (2026-12-14) ran `structure_card.py` on the repo's synthetic house cloud with about 7 cm of noise: **0 planes**. Open3D `detect_planar_patches` on the same cloud found both roof slopes. This was measured by the reviews, not on this PC; Ubuntu test U1 below reproduces it.
- Real clouds are noisier than 5 cm. Settings log 66 measured a ~0.16 m offset of splat centres against the building surfaces. The RealityScan dense mesh of the reference scene has wavy walls.
- Six CI rounds (log 74b–74f) each fixed one synthetic fixture and broke another:
  - a hip came out as hip + flat (an eave ring);
  - one slope came out as a third shed;
  - a lean-to came out as flat + needs-review;
  - the gable overhang came out 0.124 m and 0.001 m instead of 0.4 m.

**Cause.** Plane votes come from a per-cell normal with a fixed residual limit, so noise above that limit silences every cell.

```python
# structure_card.py:51  DEFAULTS
ransac_thr=0.12, ransac_iter=400, min_plane_pts=40, ..., normal_deg=12.0, normal_rms=0.05,
# structure_card.py:189-195  cell_normals: a cell gets no normal when ...
        if sv[1] < 0.05:                                     # a line: the normal is not observable
            continue
        ...
        if np.sqrt(np.mean((pts @ n - float(n @ c)) ** 2)) > planar_rms:   # planar_rms = normal_rms = 0.05
            continue
# structure_card.py:209-210  with_normal: a cell with no normal does not vote
    known = np.isfinite(cn[idx, 0])
    return idx[known & (np.abs(dots) >= cos_thr)]
# structure_card.py:239-243  the plane's score is that vote count, so with no voters the loop stops
            score = len(with_normal(cn, dist_inl, n, cos_thr))
        ...
        if best is None or best[0] < o["min_plane_pts"]:
            break
```

Why this gives 0 planes:
1. The RMS of n points about their own best-fit plane is about σ·√((n−3)/n) for Gaussian noise σ. That is arithmetic, not a measurement.
2. In a 0.5 m cell with 20 points, σ = 0.07 m gives an RMS of about 0.064 m. That is above 0.05, so the cell gets NaN. At that noise almost every cell gets NaN.
3. Every hypothesis then scores 0 (`:239`), and the loop ends at `:242` with no plane.

Three more fixed numbers have no source:
- **Inconsistent limits.** The distance band accepts points within 0.12 m (`ransac_thr`), but a cell may vote only at RMS ≤ 0.05 m. Noise between 5 and 12 cm makes planes the distance test would accept but nobody votes for.
- **Density-dependent line test.** `sv[1] < 0.05` (`:189`) compares a singular value in metres, which grows with √(point count), with a fixed number. A dense cell and a sparse cell with the same shape are judged differently.
- **Fixed sampling.** `ransac_iter = 400` (`:223`) and seeds within 3 m (`:225`) are fixed. Fischler & Bolles give the number of draws from the inlier share and the wanted confidence: k = log(1−p) / log(1−w³).

`grid_components` (`:158-166`) splits each plane into 8-connected 0.5 m cells. It is correct, but it is home-made code for what DBSCAN does.

The interior script has the same class of problem:

```python
# room_planes.py:111  global RANSAC, fixed band, no normals, largest plane first
def ransac_planes(points, iterations=400, thresh=0.02, min_inliers=80, seed=0):
# room_planes.py:7-8  its own docstring
RANSAC planes (the same family as Open3D PointCloud.segment_plane; this file is the numpy fallback
```

With noise σ, a band of ±0.02 m keeps about erf(0.02/(σ√2)) of a plane's points. At σ = 0.02 that is 68 %, so a third of every wall is left over. Those leftover points form parallel slabs, which `merge_coplanar` (`:151-171`) must then stitch back. This is inferred from the formula; no real room has failed on it yet.

Row 66 of the settings log says Open3D had no wheel for Python 3.14. That is out of date: PyPI lists open3d 0.20.0 (licence MIT) with wheels cp310–cp314 for manylinux_2_35 x86_64/aarch64, win_amd64 and macOS arm64 (read 2026-12-14).

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Open3D `PointCloud.detect_planar_patches` | https://github.com/isl-org/Open3D (`cpp/open3d/geometry/PointCloudPlanarPatchDetection.cpp`) | MIT (`LICENSE`: "The MIT License (MIT) ... Copyright (c) 2018-2026 www.open3d.org") | Splits the cloud in an octree. A node is planar when a **robust statistics** test on its points and normals passes: median and spread, outlier share ≤ `outlier_ratio`. Then it grows and merges patches. It needs normals and raises an error without them. It returns `OrientedBoundingBox` objects whose `R[:, 2]` is the patch normal. Defaults: 60°, 75°, 0.75; `min_plane_edge_length` 1 % of the cloud extent; `min_num_points` max(10, 0.1 % of the points). | The detector, as a dependency. No noise limit is typed in: the test adapts to the spread of each patch. |
| Araújo & Oliveira, *A robust statistics approach for plane detection in unorganized point clouds*, Pattern Recognition 100:107115, 2020 | https://www.inf.ufrgs.br/~oliveira/pubs_files/RE/RE.html | paper | The method Open3D implements: the planarity test (Sec. 3.2, Fig. 4), and the default thresholds from their experiments. | The default thresholds and the reason they need no tuning. |
| Open3D `estimate_normals`, `remove_statistical_outlier`, `voxel_down_sample`, `cluster_dbscan`, `segment_plane` | same repo, `cpp/pybind/geometry/pointcloud.cpp` | MIT (same file) | Normals by local PCA (hybrid radius / k-NN), statistical outlier removal, voxel grid, DBSCAN, RANSAC plane. | Normals (required by the detector), outlier removal before detection, DBSCAN in place of `grid_components`. |
| Rusu, Marton, Blodow, Dolha, Beetz, *Towards 3D point cloud based object maps for household environments*, Robotics and Autonomous Systems 56(11), 2008; PCL `StatisticalOutlierRemoval` | https://github.com/PointCloudLibrary/pcl | PCL: BSD (`LICENSE.txt`, "Software License Agreement (BSD License)") | Drop a point whose mean distance to its k neighbours is more than `std_ratio` standard deviations above the mean. | The rule (Open3D has the same filter). PCL itself is not used: C++ with no maintained Python binding. |
| Mitra & Nguyen, *Estimating surface normals in noisy point cloud data*, SoCG 2003 | https://doi.org/10.1145/777792.777840 | paper | The error of a PCA normal grows with noise / neighbourhood radius. The radius must grow with the noise. | The normal radius rule r ≥ 10·σ̂ (below). |
| CGAL Shape Detection (Efficient RANSAC, Schnabel et al. 2007; Region Growing) | https://github.com/CGAL/cgal (`Shape_detection/include/CGAL/Shape_detection/Efficient_RANSAC.h`) | `SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-Commercial` (header); `Installation/LICENSE`: GPL or LGPL per file | Mature multi-shape RANSAC and region growing. | Not chosen: it needs a compiled CGAL or SWIG bindings, and as GPL it would be a separate install for a job the MIT dependency already does. |
| pyRANSAC-3D | https://github.com/leomariga/pyRANSAC-3D | Apache-2.0 (`LICENSE`) | Plain RANSAC primitives in numpy. | Not chosen: the same fixed-band failure class as our code. |
| Ester, Kriegel, Sander, Xu, *A density-based algorithm for discovering clusters*, KDD 1996 | https://dl.acm.org/doi/10.5555/3001460.3001507 | paper | DBSCAN. | Splitting one plane's inliers into connected pieces (the job of `grid_components`). |

No code was copied from any source. Open3D is called as a library.

## 3. Method

One shared module, `360-outline-fit/scripts/planes_o3d.py`, used by `structure_card.py` (roofs) and `room_planes.py` (rooms). It returns planes in the form each caller already uses. The roof-type, roof-graph, volume, outshot and room-polygon logic stays as it is.

Steps, for a point array `X` (the roof skin from `top_points`, or the levelled room cloud):
1. **Down-sample for detection only:** `voxel_down_sample(v)`, with v = 0.1 m for roofs and 0.02 m for rooms. The final inliers are always taken from the full `X` (step 7), so down-sampling never moves a plane.
2. **Remove outliers for detection only:** `remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)`.
3. **Noise estimate σ̂:** the median over points of √λ_min of the 20-nearest-neighbour covariance. This is the surface-variation measure (Pauly, Gross & Kobbelt 2002) in metres.
4. **Normals:** `estimate_normals(KDTreeSearchParamHybrid(radius=r, max_nn=30))` with r = clamp(10·σ̂, 3·v, r_max). For roofs, orient them up (`orient_normals_to_align_with_direction([0,0,1])`). For rooms, leave them as they are: `room_planes.orient_inward` orients the planes later.
5. **Detect:** `detect_planar_patches(normal_variance_threshold_deg=60, coplanarity_deg=75, outlier_ratio=0.75, min_plane_edge_length=L, min_num_points=0, search_param=KDTreeSearchParamKNN(30))`. L is 1.0 m for roofs and 0.3 m for rooms.
6. **Plane per patch:** n = `obb.R[:, 2]`, c = `obb.center`, d = −n·c, with n flipped so n_z ≥ 0 for roofs.
7. **Inliers from the full cloud:**
   - Copy the box with its thickness widened to 6·σ_p, so it is at least ±3σ_p. Take the points inside it with `get_point_indices_within_bounding_box`.
   - σ_p = 1.4826·MAD of those points' plane distances, computed in a first pass with the box as returned.
   - Keep the points within 3·σ_p of the plane. Refit by SVD (the existing `fit_plane`), then recompute the distances once.
   - A point claimed by two patches goes to the nearer plane.
8. **Split** each plane's inliers with `cluster_dbscan(eps=e, min_points=3)` and keep the largest cluster, as the current code does at `structure_card.py:250-252`. The other clusters go back to unassigned. Roofs only, with e = 1.0 m. Rooms are not split, because `room_planes.wall_segments` already handles doorway gaps.
9. **Roof filter:** a plane steeper than `max_slope_deg` is dropped. This is the existing rule at `:257`.

Each roof plane is returned as `[n, d, idx, band]`, where `band = 3·σ_p`, so `drop_under`, `absorb_on_larger`, `merge_coplanar` and `roof_graph` run unchanged. `absorb_on_larger` uses the plane's own `band` where it used `ransac_thr` (`:283`). Each room plane is returned as the existing dict `{normal, d, centroid, inliers, points}`.

**Removed:**
- From `structure_card.py`: `cell_normals`, `with_normal`, `ransac_planes`, `grid_components`, and the DEFAULTS `ransac_thr`, `ransac_iter`, `normal_deg`, `normal_rms`.
- From `room_planes.py`: `ransac_planes`.

The `--seed`, `--iterations` and `--thresh` flags of `room_planes.py` stay accepted, so callers do not break. `--thresh` still sets the merge offset; the other two are printed as "no effect".

**Why this beats the alternatives:**
- Open3D's planarity test is robust statistics on each patch: median and spread of the point distances and normal angles, with an outlier share. No residual limit is typed in. That is exactly what fails today at 7 cm.
- It is MIT, so it may be a normal dependency.
- Its C++ and TBB core replaces about 150 lines of Python loops.
- CGAL is GPL and needs a compiler; PCL has no maintained Python binding; pyRANSAC-3D has our failure.

**Thresholds and where each comes from:**

| Number | Value | Source |
|---|---|---|
| `normal_variance_threshold_deg`, `coplanarity_deg`, `outlier_ratio` | 60, 75, 0.75 | Open3D defaults = Araújo & Oliveira 2020 |
| `search_param` | KNN 30 | Open3D default |
| `min_num_points` | 0 → max(10, 0.1 % of points) | Open3D default |
| `min_plane_edge_length` (roof) | 1.0 m | Two 0.5 m cells. `roof_graph` drops a shared boundary of fewer than 2 cells (`structure_card.py:390`), so a shorter patch can never join the graph. |
| `min_plane_edge_length` (room) | 0.3 m | `room_planes.wall_segments(min_len=0.3)` (`:238`) |
| outlier removal | k = 20, std_ratio = 2.0 | Rusu et al. 2008 rule. With these values it drops the ~2.3 % one-sided Gaussian tail. Detection only. |
| normal radius r | clamp(10·σ̂, 3·v, r_max) | Mitra & Nguyen 2003: the angle error is about σ/r. 10·σ̂ keeps it near 6°, half the 12° that `normal_deg` used. 3·v keeps ≥ ~28 neighbours on the voxel grid. r_max is 1.2 m for roofs (half the side of the smallest volume, √`min_part_m2` 6 m² ≈ 2.45 m) and 0.25 m for rooms (half of `--gap` 0.5). |
| inlier band | 3·σ_p, with σ_p = 1.4826·MAD | The 3-sigma rule with a robust scale (Rousseeuw & Leroy 1987). Measured per plane, never typed. |
| DBSCAN eps (roof) | 1.0 m | The reach of the current 8-connected 0.5 m grid (`grid_components`): points in neighbouring cells are up to ~1 m apart along an axis. |
| voxel v | 0.1 m (roof), 0.02 m (room) | Roof: 25 samples per 0.5 m cell, still ≥ 6 per cell. Room: the old `--thresh`. Speed only; inliers come from the full cloud. |

**What it will not handle:**
- **Sparse roofs.** A roof with fewer than about 30 points within r gets no stable normals and so no plane. The card then explains less than `min_explained` and is flagged for review. That is the existing route, not a guess.
- **Very high noise.** Above σ̂ ≈ r_max/10 (0.12 m on roofs) normals are unreliable. Rule: the card may lose a volume to review; it must never name a wrong kit (test G2).
- **Curved roofs** (domes, barrel vaults) become many small patches or none, and the card says needs-review. Same as today.
- **Old Linux.** The Linux wheels need glibc ≥ 2.35 (Ubuntu 22.04 or newer). Windows and macOS are fine. If `import open3d` fails, the scripts exit 2 with the install line. There is no silent numpy fallback, so there is one plane finder to test.
- **Thread order.** Normals and neighbour search run on TBB threads. G4 compares two calls in one process and passed on both jobs of run 49409886034. The same commit still disagrees between the no-Blender job and the Blender job. `OMP_NUM_THREADS=1` and `set_verbosity_level(Error)` do not remove that. See the stop section.
- **A symmetric fold.** The planarity test can accept a whole gable as one plane. A normal split and a later gather from the whole cloud were both tried. Run 49409886034 is still red. Rooms are not split.

### Correction after CI run 49406002470

The spec's step 5 calls `detect_planar_patches(60, 75, 0.75, ...)`. That call is still made. It is not a sufficient segmentation for a roof.

**Seen.** Run 49406002470, Blender job, `tests/test_structure_card.py --blender` (Open3D imported; the no-Blender job did not, see below):
- `test_gable_numbers` (σ = 0.02 m) returned `['building.flat']`.
- `test_hip_and_flat` returned `['building.flat']`.
- `test_gable_with_outshot_and_stepped_flats` returned `['building.flat', 'building.outshot']`.
- `test_known_bad_noise_above_fixed_limit_finds_planes` (σ = 0.07 m, same gable) returned `building.gable`.
- `test_deterministic` passed.

**Cause.** Open3D `PointCloud::DetectPlanarPatches` (`cpp/open3d/geometry/PointCloudPlanarPatchDetection.cpp`):
- `IsNormalValid` keeps a patch when the lower tail of |n · n_plane| is above `cos(normal_variance_threshold_deg)`. Both slopes of a symmetric gable make the same angle with the horizontal, so a single horizontal fit has |n · up| = cos(pitch) for every slope point. At pitch 35°, that is about 0.82, which is above cos(60°) = 0.5. The patch passes.
- `IsDistanceValid` keeps it when thickness / edge is below the value set by `cos(coplanarity_deg)`. cos(75°) is about 0.26. A 10 m gable's rise fits under that.
- At σ = 0.07 m the normal tail falls through 0.5, the single patch is rejected, and the two slopes are found. That is why the 7 cm case passed and the clean gable failed.

`planes_o3d.detect` then fits one plane to that patch. The least-squares plane of a symmetric gable is level, so the card says `building.flat`.

**Change.** Do not retune 60 or 75. After the nearer-plane step, a roof patch is split by its point normals. Two points stay in one group when |n_a · n_b| ≥ cos(split_deg). split_deg is `structure_card` `merge_deg` (15°), the cap that already keeps a hip and a lean-to from becoming one surface. Each group is refit, its own band is 3 × 1.4826·MAD of that group, then DBSCAN keeps the largest cluster as before. Rooms are not split. No new number.

**Also seen.** The no-Blender job printed `pip install open3d` and exited 2 in the first `detect` call. `import open3d` raises `ImportError` when `libGL.so.1` is missing. The Blender job installs `libgl1` and `libegl1` (ci.yml, the Blender apt line). The no-Blender job did not. Run 49406266079 on main failed the same way on `libEGL.so.1`, and Open3D 0.20 also loads `libusb-1.0`. The spec said CI needed no workflow change. That is wrong on this runner image: the no-Blender job installs `libegl1`, `libgl1`, `libusb-1.0-0` and `libglib2.0-0` before pip. `require_open3d` prints the `ImportError` text and then `pip install open3d`.

### Correction after CI run 49408202802

The normal split is necessary and not sufficient. This is the second fix. 60, 75 and `merge_deg` stay as they are.

**Seen.** Run 49408202802, Blender job (Open3D imported). The no-Blender job exited 2 on `libEGL.so.1`; that library is installed by the merge with main.
- `test_gable_numbers` named `building.gable` at pitch 34.99° and yaw 30.01°. `eave_over` was 0.231 m (the 0.1 m check wants 0.4 m). `gable_over` was 0.164 m.
- `test_gable_with_outshot_and_stepped_flats`, `test_opposed_sheds_are_flagged` and `test_known_bad_noise_above_fixed_limit_finds_planes` passed. `test_deterministic` passed.
- `test_hip_and_flat` returned four planes joined only by hip edges, so the kit was needs-review. `ridge_ok` (`structure_card.py`) did not add a ridge.
- `test_l_plan_is_needs_review` returned two gables joined by step edges.
- `test_noise_sweep` at 2 cm returned three planes and two ridges.
- `test_small_patches_are_not_parts` named the gable and left `minor_patches` empty.

**Cause.** `detect_planar_patches` still returns one thick patch for a symmetric fold. The split fits each face on that patch's points only (`planes_o3d.py`, the piece loop). The patch's in-plane extent is the region that satisfied the horizontal planarity test. The eaves are on the slope and outside that region, so they never enter the face. `volume_part` then measures the overhang from a roof that stops short of the eave (`structure_card.py`, `extent` on the face points). The same missing strip is the ridge and the valley: `ridge_ok` (`structure_card.py`) requires the top of each face to reach the intersection within 0.4 m, and a hip with no ridge is not a hip. Points whose normals fall between the faces become a third plane; when it survives, the gable has two ridges. A chimney inside the thick patch is grouped with those normals and dropped when DBSCAN keeps the largest cluster. Run 49409886034 disproved the missing-strip account of the eave: gathering the whole cloud left `eave_over` at 0.241 m. See the stop section.

**Attempt (the second fix).** After each face is fit, its inliers are taken from the whole cloud passed into `detect`, within that face's own band (3 × 1.4826·MAD). A point inside two bands goes to the nearer plane. DBSCAN then keeps the largest cluster of that face, as before. The band is still measured, not typed. Rooms are unchanged. Run 49409886034 tested this attempt. It failed. The comment at `planes_o3d.py:218-220` still states the hypothesis. That comment stays, because a third edit of the file is not allowed.

### Stopped after CI run 49409886034

This is failed fix attempt 2. `planes_o3d.py` is left at bd41ba36616e3b0f367f8a0040adba2f9ead9f5d. 60, 75, `merge_deg` (15°), the 0.1 m overhang check, the measured band, min edge 1.0 m, voxel 0.1 m and DBSCAN eps 1.0 m are not retuned.

**Seen.** Push run [49409886034](https://github.com/1ksn1ks/360-to-mesh-skills/actions/runs/49409886034), commit bd41ba36616e3b0f367f8a0040adba2f9ead9f5d. Both jobs imported Open3D. Each failed three tests in `tests/test_structure_card.py`.

No-Blender job [152081963074](https://github.com/1ksn1ks/360-to-mesh-skills/actions/runs/49409886034/job/152081963074):
- `test_gable_numbers` named the gable. The assertion message is the params dict: `eave_over` 0.241 m, `wall_h` 2.753 m, `gable_over` 0.142 m, pitch 34.98°, yaw 29.98°, length 10.02 m, width 6.041 m. The 0.1 m check wants 0.4 m.
- `test_hip_and_flat` returned `['needs-review']`.
- `test_noise_sweep` failed on the hip at σ = 0.07 m: `5 planes with edges ['hip', 'hip', 'hip', 'hip', 'ridge', 'ridge']`.
- Passed on this job: `test_l_plan_is_needs_review`, `test_gable_with_outshot_and_stepped_flats`, `test_small_patches_are_not_parts`, `test_known_bad_noise_above_fixed_limit_finds_planes`, `test_opposed_sheds_are_flagged`, `test_deterministic`, `test_card_check_on_built_models`.

Blender job [152081962978](https://github.com/1ksn1ks/360-to-mesh-skills/actions/runs/49409886034/job/152081962978):
- `test_gable_numbers` returned `['needs-review']`. The log has no review reason and no overhang.
- `test_noise_sweep` failed with the same hip message: 5 planes, four hip edges and two ridges.
- `test_small_patches_are_not_parts` returned kits `['building.flat', 'building.gable']`. The third plane is tilt 0.4°, 120 points, normal about `[0.0008, -0.0067, 1.0]`. The two slopes are tilt 35.0° (2667 points) and 35.1° (2358 points).
- Passed on this job: `test_hip_and_flat`, `test_l_plan_is_needs_review`, `test_gable_with_outshot_and_stepped_flats`, `test_known_bad_noise_above_fixed_limit_finds_planes`, `test_opposed_sheds_are_flagged`, `test_deterministic`, `test_card_check_on_built_models`.

The two jobs disagree on the clean gable, the clean hip and the chimney. They agree on the hip at 0.07 m.

**Cause.** The second fix assumed the eave points were already on the face and only missing from the parent patch's index set. The code does what that assumption asked:

- `structure_card.build_card` passes `R = top_points(...)` into the roof finder (`structure_card.py:575`, `top_points` at `:133-147`).
- Each face is fit on the parent patch's points, and the band is 3 × 1.4826·MAD of that group only (`planes_o3d.py:218-223`).
- Inliers are then every point of that cloud inside the band; a point in two bands goes to the nearer plane (`planes_o3d.py:224-229`). DBSCAN keeps the largest cluster and the plane is refit (`:234-249`).
- `eave_over` is `(roof_wid - width) / 2` (`structure_card.py:490`). Roof extent is the 2–98 percentile (`extent` at `:413-415`). Wall extent is the 5–95 percentile (`:481`).

On the no-Blender job the named pitch is 34.98°. The short overhang is a short set of roof points, and the reported tilt is the fixture's pitch. `eave_over` moved from 0.231 m (run 49408202802) to 0.241 m. The gather added about a centimetre and left the value outside 0.4 ± 0.1 m. The log does not separate "the eave cell was dropped by `top_points`" from "the eave point sits outside the measured band". Both filters stay as they are. Widening either one would be a new number and a third attempt.

The hip at σ = 0.07 m is five planes on both jobs, so `volume_part` takes the final branch (`structure_card.py:458-459`) and the kit is null. A hip needs four planes, one ridge and two hips (`:456-457`). The clean hip is a hip on the Blender job and needs-review on the no-Blender job. G4 only compares two calls inside one process, and it passed on both jobs. A kit that is a gable on one runner and needs-review on the other is not a band to tighten.

The chimney fixture places 60 points (`tests/test_structure_card.py:256`). The Blender job kept a level plane of 120 points and a separate `building.flat` part beside the gable. Two kits means two components, and the flat one's cell area reached `min_part_m2` (`structure_card.py:591-598`, default 6.0 m² at `:58`) instead of staying in `minor_patches`. `absorb_on_larger` (`:177-195`) did not dissolve that level plane. The no-Blender job passed the same test. `step_m` (0.35 m) and `min_part_m2` stay.

**Superseded.** Further edits follow [plane-detection-rootcause.md](plane-detection-rootcause.md). The thresholds in this file are not retuned. Parts B and C do not start from this note.

## 4. Tests

Written as general rules.

**Known-good (must pass):**
- G1. Every existing case in `tests/test_structure_card.py` passes unchanged: gable numbers, hip, flat, gable + outshot, stepped flats, L-plan needs-review, opposed sheds flagged, chimney a minor patch, crop, schema. Their tolerances (pitch 2°, yaw 3°, footprint 0.4 m) are not changed.
- G2. Noise sweep, one rule. The same kit fixtures with Gaussian noise σ ∈ {0.02, 0.05, 0.07, 0.10} m must give the same kit and numbers within the G1 tolerances. At σ = 0.15 m each card must name the right kit or say needs-review, and never name a wrong kit.
- G3. Every room case in `tests/test_scene_classify.py` passes unchanged: rectangle, L and U rooms, the camera-oriented cases. The synthetic room at σ = 0.02 m must also close its polygon with an area within 2 % of the true area.
- G4. Determinism: two runs on the same input give the same `structure.json`, byte for byte.
- G5. Missing Open3D: `structure_card.py` and `room_planes.py` exit 2 with a message naming `pip install open3d`.

**Known-bad (real failures, must fail on the old code and pass on the new one):**
- B1. "Noise above a fixed residual limit must not silence the plane finder." A gable fixture at σ = 0.07 m must yield `building.gable`. The old code yields 0 planes (the review run). Test `test_known_bad_noise_above_fixed_limit_finds_planes`.
- B2. "A level eave ring is never a flat volume" (log 74c/74e): a hip fixture must give one `building.hip` and no `building.flat`. Already `test_hip_and_flat`; indexed.
- B3. "One slope split in two is never a third shed" (log 74b/74f): already `test_opposed_sheds_are_flagged`; indexed.
- B4. "The eave stays part of its slope": the gable overhang comes back within 0.1 m of the fixture's 0.4 m. The real failure was 0.124 m (log 74d). Added to `test_gable_numbers`.

Each B row goes in [tests/known_bad/README.md](../../tests/known_bad/README.md).

**Heavy runs** (Ubuntu, `HANDOFF.md` "Run on Ubuntu", also in [card-shell-spec.md](card-shell-spec.md)):
- U1 is the unit and noise suite above.
- U2 compares old and new cards on the reference village's labelled buildings, scored by kit agreement with the labels, explained share and run time. **Pass rule:** no labelled building gets a wrong kit; the number of right kits does not drop; the median card time does not grow.
