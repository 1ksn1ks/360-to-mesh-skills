# Plane finding: root cause rewritten after two failed fixes

**Superseded for A2's failures:** the root cause of the three CI failures in run 49527839864 (flat yaw, hip steps, a gable read as two sheds) and the next method are in [plane-detection-rootcause-2.md](plane-detection-rootcause-2.md). Sections 1.1–1.5 and 2 of this note still stand.

Status: A2 (512e1ce, seeded Open3D `segment_plane`, section 3.3) failed CI run 49527839864. Linux, Windows and the Blender job each failed the same three structure-card tests (section 1.0). Research-first passed. G5 passed. The Blender card check on built models passed. `test_scene_classify.py` did not run, because the Linux job stops at the structure-card step. Thresholds were not retuned. No third finder. A1 (44b883d) is the harness: a private generator per fixture, five seeds per shape, roof width (q98−q2)/0.96, and a cross-OS compare of kits and numbers. A1 CI runs 49525431199 and 49525418836 failed on the old finder. B4 passed (`test_gable_numbers`). B6, B7, B8, the hip kit, G2 and G3 failed. G5 agreed on run 49525431199 and disagreed on run 49525418836 (hip kits). Grok implements (brief in section 5); Qwen runs the Ubuntu block (section 6).
Fix attempts: 2 on the Open3D finder (PR 23: normal split, run 49408202802; full-cloud gather, run 49409886034). Both are recorded in [plane-detection-open3d.md](plane-detection-open3d.md) on branch `card-shell-impl` (commit f7dc894b2e1297507f7ff9dbb5b8bd23dc67e0eb). This note is the rewrite that AGENTS.md requires before a third attempt. It replaces section 1 of that note. The rest of that note still applies (voxel, normal radius, MAD band, DBSCAN, missing-Open3D exit 2).

Code read: `planes_o3d.py`, `structure_card.py` and `tests/test_structure_card.py` at bd41ba36616e3b0f367f8a0040adba2f9ead9f5d, `.github/workflows/ci.yml` at the same commit, and Open3D v0.20.0 C++ sources. Line numbers below are at bd41ba3 unless marked "Open3D".

The job logs of runs 49408202802, 49409886034, 49409892442, 49411368058 and 49411380700 need repository admin rights to download. The values below come from the log lines quoted in f7dc894 and from the jobs API (job names, runner labels, failed steps), which is public.

## 1. Root cause

### 1.0 What A2 measured (512e1ce, CI run 49527839864)

The finder in section 3.3 ran. It is not accepted. Each of the three jobs printed `FAILED: 3`. The other structure-card tests passed on all three, including B4, B6, B8, G1, G3, G4, the hip kit, and the gable and hip rows of G2. The three failures are the card graph and one yaw tie on planes this finder returned. G4 passed, so the call is seeded and stable inside one process. They are not a crash or a bad index.

1. **Flat yaw, G2, seed 0, σ = 0.02 m.** All three jobs: `yaw_deg` 100, length 7.036, width 9.022, `wall_h` 3.891. The fixture is yaw 10, length 9, width 7. The sides match with the axes swapped. `min_area_yaw` (structure_card.py:433 at 512e1ce) keeps the first yaw in 0..179 whose 2–98 box area is strictly smaller. A 9×7 rectangle has the same area at yaw 10 and yaw 100, and 0.02 m of noise picks one of them. Section 5 left `min_area_yaw` unchanged. G5 passed because both operating systems wrote this same card.

2. **Hip edges, B7, seed 0, σ = 0.10 m.** The test requires one ridge and four hip edges. Linux and Blender: edges `['step']`, kits `['building.shed', 'building.shed']`. Windows: edges `['step', 'step', 'ridge', 'step', 'hip']`, kits `['building.shed', 'needs-review']`. That same seed at σ ≤ 0.07 m passed on every job. `edge_type` (structure_card.py:270 at 512e1ce) returns `step` when the median height gap on the shared boundary is above `step_m` 0.35 m. `components` joins ridge, hip, valley and coplanar only, so a step splits volumes (structure_card.py:392). A group of one sloped plane is a shed (structure_card.py:464). A hip needs four planes, at least one ridge and at least two hips (structure_card.py:471). The two operating systems disagree on the graph, which section 1.2 already says follows from `std::uniform_int_distribution`. Both graphs fail the hip edge count.

3. **Gable at σ = 0.15 m, noise sweep.** All three jobs: kits `['building.shed', 'building.shed']`. The test allows the gable kit or needs-review at 0.15 m, and it rejects a set kit outside the gable. Two sheds are two groups of one sloped plane (structure_card.py:464). They were not one group joined by one ridge (structure_card.py:469). On the old finder this assertion did not fail: A1's noise-sweep failure was the hip at 0.10 m, later in the same test.

`step_m`, the band, `min_edge`, k and `min_area_yaw` stay as specified in section 3. Changing them to pass these three checks would be tuning. A third finder is not the next step.

Sections 1.1–1.5 below are the earlier defects. A1 and A2 were written from them. They are not the failure in run 49527839864.

Five separate defects. Two are in the tests, two in the finder, one in a measurement. Each symptom is assigned to one of them below.

### 1.1 The two jobs test different clouds (test harness, not Open3D, not the platform)

**Seen.** In every one of the five runs, the two failing jobs are `compile, lint, gate (no Blender)` and `Blender 4.2 LTS`, and both run on `ubuntu-latest`. The Windows job (`swarm safety on Windows`) passed every time and never runs the structure-card tests. Both failing jobs run the same file. The only difference is `--blender`:

```yaml
# .github/workflows/ci.yml:89-90 (no-Blender job)
run: python tests/test_structure_card.py
# .github/workflows/ci.yml:177-178 (Blender job)
run: python tests/test_structure_card.py --blender ~/blender/blender
```

So the "Linux and Windows disagree" symptom is really two Linux jobs disagreeing, and the cause is in the test file:

```python
# tests/test_structure_card.py:31
RNG = np.random.default_rng(1)
# :36, :53, :93 sample_quad / house / scene fall back to it
rng = RNG if rng is None else rng
# :446 tests run in name order
tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
# :198-203 first test by name; it draws from RNG only when Blender is given
def test_card_check_on_built_models():
    if not BLENDER:
        print("    (skipped: no --blender)")
        return
    ...
    c = card_of(scene(house(2, 1, 30, 12, 6, 3.0, 35)))
```

`test_card_check_on_built_models` sorts before every other test. With `--blender` it draws a whole house and scene from `RNG` before `test_gable_numbers`, `test_hip_and_flat`, the outshot, the L-plan, the opposed sheds and the chimney run. Without `--blender` it draws nothing. Every test that uses the shared `RNG` therefore gets a different cloud in each job.

**Evidence that this is the whole cross-job story.**

| Test | Uses | Jobs agree? (run 49409886034) |
|---|---|---|
| `test_gable_numbers`, `test_hip_and_flat`, `test_small_patches_are_not_parts` | shared `RNG` | no: gable vs needs-review, needs-review vs hip, pass vs `building.flat` + gable |
| `test_noise_sweep` (hip at 0.07 m) | private `default_rng(1000+…)` | yes: 5 planes, edges hip ×4, ridge ×2, on both |
| `test_deterministic`, `test_known_bad_noise_above_fixed_limit_finds_planes` | private | yes (pass on both) |

Every disagreement is on a shared-`RNG` test. Every private-rng test agrees. The same file layout dates from 3c6f260, so the two-job splits in settings log 74–74f (for example 74f: hip passed on the Blender job, lean-to failed on the other) are the same defect.

**Inferred, not measured.** The finder's result changes between two random samples of the same house at the same noise. That instability is real and is section 1.4. The harness only made it look like a platform difference.

### 1.2 Open3D is deterministic in one build, but not identical across operating systems

Checked in the Open3D v0.20.0 source:
- `detect_planar_patches` has no random numbers. Neighbour search runs in parallel, but each point writes its own slot (Open3D `PointCloudPlanarPatchDetection.cpp:996-1010`). Growing sorts the planes with `std::sort` on a float key (Open3D `:785`). `std::sort` is not stable, so the order of equal keys depends on the C++ standard library. That can differ between the Linux wheel (libstdc++) and the Windows wheel (MSVC). It cannot differ between two runs of one wheel. This matches G4, which compares two calls in one process and passed on both jobs.
- `segment_plane` draws its samples with `std::uniform_int_distribution` over a global `std::mt19937` (Open3D `PointCloudSegmentation.cpp:31-55`; `utility/Random.cpp:30-49`). Since 0.19 it draws all samples before the parallel loop, so the result no longer depends on thread scheduling (Open3D `:183-190`; absent in 0.18.0). Early stopping still depends on which iterations finish first (`:234-246`) unless `probability=1.0`, which makes every iteration run. The engine is seeded by `o3d.utility.random.seed(n)`, and otherwise by `std::random_device`.
- `std::uniform_int_distribution` maps engine output to integers with an algorithm the C++ standard leaves to each library (ISO C++ [rand.dist.general]). The same seed therefore gives different samples on Linux and Windows.
- `OMP_NUM_THREADS=1`, which `planes_o3d.require_open3d` sets (`planes_o3d.py:28`), does not control these loops, because they run on TBB.

Rule that follows: within one OS and wheel the card must be byte-identical (G4). Across operating systems only the kits and the numbers within tolerance must agree (G5 below), never the bytes.

### 1.3 The eave check measures a trimmed width, not the eave (measurement)

**Seen.** `eave_over` was 0.231 m (run 49408202802), then 0.241 m (run 49409886034). `gable_over` was 0.164 m, then 0.142 m. The pitch was 34.98° against 35°, which is correct and is not a symptom.

**Cause.** The roof width is a 2–98 percentile range and the wall width is a 5–95 percentile range:

```python
# structure_card.py:413-415
def extent(XY, ax, ay, lo=2, hi=98):
    u, v = XY @ ax, XY @ ay
    return (np.percentile(u, lo), np.percentile(u, hi)), (np.percentile(v, lo), np.percentile(v, hi))
# :470 roof, :481 walls, :490 overhang
(u0, u1), (v0, v1) = extent(XY, ax, ay)
(wu0, wu1), (wv0, wv1) = extent(W[:, :2], ax, ay, 5, 95)
ov_side = max(0.0, (roof_wid - width) / 2)
```

A roof that covers a rectangle in plan, sampled per unit of surface, projects onto either plan axis as a uniform distribution (every face of a gable or hip with one pitch has the same plan density). The p-th percentile of a uniform distribution on [a, b] is a + p(b − a). The 2–98 range is therefore 0.96 of the true width. Each side loses 0.02 × (W + 2·ov).

The wall points are different: most of them sit on the two long walls, at the extremes. The 5th percentile falls inside the near wall's mass (31 % of the points for a 10 × 6 m plan). It lands at Φ⁻¹(0.05/0.31) ≈ −1.0 σ from that wall, so the wall width reads about 2σ too wide.

Predicted for the fixture house (10 × 6 m, ov 0.4 m, σ 0.02 m, `tests/test_structure_card.py:118`):
- roof width 0.96 × 6.8 = 6.528 m;
- wall width 6 + 2 × 0.99 × 0.02 = 6.040 m (the card reported 6.041 m);
- `eave_over` = (6.528 − 6.040) / 2 = **0.244 m** (seen 0.241 m and 0.231 m);
- `gable_over` = (0.96 × 10.8 − 10.04) / 2 = **0.164 m** (seen 0.164 m in run 49408202802).

The roof points reach the eave. The estimator removes 0.136 m of overhang by construction, so B4 (`near(p["eave_over"], 0.4, 0.1)`, test line 124) cannot pass with any plane finder. The value 0.124 m that B4 was written against came from the old numpy finder, whose eave strip really was missing. Fix attempt 2 ("gather the eave from the whole cloud") was judged against this test. Its eave result is what an unbiased finder plus this estimator should give.

### 1.4 `detect_planar_patches` is the wrong tool for a roof: it returns boxes, and 60° accepts a fold (finder)

**Seen.** The clean gable is sometimes `building.flat` (run 49406002470) or needs-review (Blender job, run 49409886034). A hip at 0.07 m has 5 planes with two ridges on both jobs. A chimney gives a level plane of 120 points that becomes a `building.flat` part.

**Cause, part a: no point membership.** `PointCloud::DetectPlanarPatches` returns oriented bounding boxes only (Open3D `:971-1044`). The points each plane grew over are not returned. `planes_o3d.detect` therefore rebuilds membership as "inside the box and within 3 × MAD of the box plane":

```python
# planes_o3d.py:150-151, 163, 172-177
patches = det.detect_planar_patches(
    60, 75, 0.75, float(cfg["min_edge"]), 0, o3d.geometry.KDTreeSearchParamKNN(30))
idx0 = np.asarray(obb.get_point_indices_within_bounding_box(full.points), dtype=np.int64)
idx = np.asarray(wide.get_point_indices_within_bounding_box(full.points), dtype=np.int64)
idx = idx[np.abs(X[idx] @ n + d0) <= limit]
```

Every later step (normal split, full-cloud gather, DBSCAN) repairs this box proxy, not the detector's own segmentation. Open3D issues 6550 ("detect_planar_patches fails with perfectly flat surfaces", closed) and 7003 ("More examples…", open: "absolutely unusable … on a relatively simple pointcloud") report the same kind of trouble. `site/street_measure.py` already avoids the method for that reason (settings log 88).

**Cause, part b: the planarity test accepts a symmetric fold.** In Open3D `RobustPlanarityTest` (`:588-633`):
- The plane normal is the median of the point normals.
- `min_normal_diff_` is the lower robust bound of |n_point · n_plane|. On a symmetric gable every point has |n · up| = cos(pitch), so the spread is near zero and the bound is about cos 35° ≈ 0.82.
- `IsNormalValid` (`:647-649`) only asks that this bound is above cos(60°) = 0.5. Any fold under about 60° passes as one patch.
- `Merge` (`:829-922`) joins neighbouring planes when each one's points lie within the other's own `min_normal_diff_`, so a loose patch also loosens its neighbours.

60/75/0.75 are Open3D's example values, not values derived for roofs.

**Cause, part c: the post-split invents ridge strips.** `_groups_by_normal` (`planes_o3d.py:86-115`) takes the first unused point in index order as a seed and groups every point whose normal is within 15° of the seed's normal, anywhere in the patch, with no spatial connection. Normals within one normal radius r of a ridge or hip are blends of both faces (r = clamp(10σ̂, 0.3, 1.2) m, `planes_o3d.py:145`; at σ = 0.07 m, r ≈ 0.7 m).
- When a blended point is a seed, its group is a strip along the ridge.
- The strip becomes its own plane after the gather (`:218-251`).
- Between two faces it creates two "ridge" edges (`structure_card.py:282-284`). That is the hip at 0.07 m: four hips and two ridges, so the kit is null (`:456-459`).
- On the chimney fixture, a near-level strip at the ridge joined with the chimney lid can cover more than `min_part_m2` (6 m², `:58`, `:593-596`), which is the 120-point flat part. This is inferred from the plane sizes in the log, not measured. R2 in section 6 prints it.

Which point is the first seed depends on the sample, which is why a different cloud of the same house (section 1.1) flips the kit.

### 1.5 The test clouds themselves

Checked line by line (`tests/test_structure_card.py:52-97`):
- Walls rise to `wall_h` on the footprint. The roof plane passes through the wall top and reaches `ov` beyond it (`ze = wall_h - ov·t`). Gable, hip (trapezoids trimmed to |u| ≤ r + |v|, the same plan as `roof_kit.gable_house(hip=True)`), shed and flat are geometrically correct. The noise is isotropic Gaussian on every point, including the ground.
- The gable-end triangles (wall from eave height to the ridge) are missing. `top_points` would drop them anyway, so they change nothing above. This is a realism gap, not a cause.
- The chimney is a horizontal lid of `sample_quad(..., 60)` over 1.2 × 1.2 m, which is about 86 points (the f7dc894 note says 60). The lid has no sides and sits 0.2–1.0 m above the slope. It is a fair "small level patch" case.
- **The real fixture defect is sampling.** Each shape is tested on one random sample only. One sample cannot show an instability that flips with the sample (1.4c). Known-good shapes must be tested over several seeds.

## 2. Prior art

| Source | Link | Licence (read from its own file) | What it does | What we take |
|---|---|---|---|---|
| Open3D 0.20.0, `segment_plane`, `estimate_normals`, `cluster_dbscan`, `utility.random.seed` | https://github.com/isl-org/Open3D | MIT (`LICENSE`) | RANSAC plane with returned inlier indices; seeded sampler drawn before the parallel loop since 0.19 | the plane hypothesis and its inliers; the seed and `probability=1.0` rule (sections 1.2, 3). Code copied: no |
| Open3D `detect_planar_patches` (Araújo & Oliveira 2020, Pattern Recognition 100:107115) | same repo, `PointCloudPlanarPatchDetection.cpp`; paper DOI 10.1016/j.patcog.2019.107115 | MIT (code); paper: journal copyright | octree + robust planarity + grow/merge, returns boxes | the diagnosis only: no membership output, fold accepted under the normal threshold. Not used for roofs any more |
| CGAL Shape Detection: efficient RANSAC (Schnabel, Wahl & Klein 2007, CGF 26(2)) and region growing | https://github.com/CGAL/cgal (`Shape_detection/package_info/Shape_detection/license.txt`); Python bindings https://github.com/CGAL/cgal-swig-bindings (`LICENSE.GPL`) | GPL-3.0-or-later (CGAL package file); GPL-3.0 (bindings) | per-point plane labels; `epsilon`, `normal_threshold`, `cluster_epsilon`, min points; final assignment of leftover points | the method shape (normal-checked core, distance band, connectivity, leftovers assigned last). A comparison candidate on Ubuntu only, separately installed (`pip install cgal`, wheels cp38–cp312). Never vendored |
| PCL `RegionGrowing` (Rabbani, van den Heuvel & Vosselman 2006, IAPRS 36(5)) | https://github.com/PointCloudLibrary/pcl (`LICENSE.txt`) | BSD | smoothness-constrained region growing with curvature-stopped seeds | the warning that growing across a gradual normal change leaks (why the old greedy split failed). No maintained Python binding, so not used |
| pyRANSAC-3D | https://github.com/leomariga/pyRANSAC-3D (`LICENSE`) | Apache-2.0 | pure-numpy RANSAC plane | considered. No normal check, Python `random` state, slower than Open3D's C++. Not used |
| Fischler & Bolles 1981 (CACM 24(6)); Hartley & Zisserman 2004, *Multiple View Geometry*, §4.7.1 | — | papers / book | iteration count k = ln(1 − p) / ln(1 − w^s) | the formula and p = 0.99 |
| Tarsha-Kurdi, Landes & Grussenmeyer 2007, "Hough-transform and extended RANSAC algorithms for automatic detection of 3D building roof planes from lidar data", IAPRS 36(3/W52) | https://halshs.archives-ouvertes.fr/halshs-00264843 | paper (open archive) | sequential RANSAC on roofs; spurious planes that cut across faces | sequential extraction, largest first, plus a per-face connectivity check |
| Xu, Jiang, Shan, Zhang & Li 2016, Remote Sensing 8(1):5 | https://doi.org/10.3390/rs8010005 | CC BY 4.0 | RANSAC inlier = distance and normal angle both pass (10° in their Table 2) | the normal-checked core. We use the repo's existing `merge_deg` (15°) |
| David & Nagaraja 2003, *Order Statistics*, 3rd ed. | — | book | quantiles of the uniform distribution | the width correction (q_hi − q_lo) / (hi − lo) |
| NumPy `Generator` (NEP 19) | https://github.com/numpy/numpy (`LICENSE.txt`) | BSD-3-Clause | seeded, platform-independent streams within one NumPy version | one private generator per test fixture |

No code was copied from any source.

## 3. Method

### 3.1 Tests first: one private generator per fixture, several seeds per shape

- `sample_quad`, `sample_tri`, `house` and `scene` take `rng` as a required keyword. The module-level `RNG` is removed.
- Each test makes its own `np.random.default_rng(<constant>)`. No test can change another test's cloud.
- Each known-good shape is checked on 5 seeds at σ = 0.02 m and 0.07 m. A finder that flips with the sample fails in CI on the same job, instead of showing up as a disagreement between jobs.

### 3.2 Measurement: an unbiased roof width

Roof extent (`structure_card.py:470` only) becomes the uniform-quantile estimate:
- centre = (q_lo + q_hi) / 2;
- full width = (q_hi − q_lo) / ((hi − lo) / 100), with lo = 2 and hi = 98 unchanged.

This keeps the 2 % outlier tolerance on each side and removes the 0.96 shrink (section 1.3). The wall extent (`:481`) stays a plain 5–95 percentile. The walls are a two-wall mass, not uniform, and its remaining bias is −σ on each overhang (−0.02 m at σ = 0.02 m), which is inside the 0.1 m check and is written into the tests' tolerance rule (section 4).

### 3.3 Finder: sequential RANSAC with returned inliers (Open3D `segment_plane`)

The same steps run for roofs and rooms, with the existing per-mode numbers:
1. Voxel downsample and statistical outlier removal (20, 2.0) on a detection copy. Unchanged.
2. Measure σ̂ = median √λ_min over k = 20 on the **full** cloud, not the voxel copy, because voxel averaging lowers it. Unchanged formula.
3. Band b = max(3 σ̂, 0.02 m). Normals: radius clamp(10 σ̂, 3·voxel, r_max), oriented up for roofs. Unchanged.
4. Repeat on the remaining detection points, at most `max_planes` (12) times:
   1. Call `o3d.utility.random.seed(seed)`, then `segment_plane(b, 3, k, probability=1.0)`.
   2. Core = the inliers whose normal is within `merge_deg` (15°) of the plane normal. If the core has fewer than 3 points, stop.
   3. Refit the plane by SVD on the core. The measured band is b_p = 3 × 1.4826 × MAD of the core residuals, floored at 0.02 m.
   4. Members = the remaining points within b_p of the refit plane, by **distance only**. Ridge points with blended normals lie on the face, so they join the face instead of forming a strip.
   5. Run DBSCAN (eps = `eps`, min 3) on the members. Keep the cluster holding the most core points.
   6. Reject the plane, and stop, when its smaller in-plane extent (uniform-quantile 2–98 as in 3.2) is under `min_edge` (1.0 m roof, 0.3 m room) or it has fewer than `min_plane_pts` full-cloud points. Otherwise keep it and remove its members from the remaining points.
5. Map back to the full cloud with a scipy `cKDTree` (BSD-3-Clause, already a dependency):
   - each full point takes the plane of its nearest detection point, if it lies within that plane's b_p;
   - otherwise it stays unassigned, and `absorb_on_larger` and `min_explained` handle it as today.
6. Output stays `{n, d, idx, sigma, band}`. `structure_card.roof_planes`, `merge_coplanar`, the roof graph and `room_planes` are unchanged.

### 3.4 Why this beats the alternatives

- It returns indices, so nothing is rebuilt from a box.
- The normal check only picks the core, and membership is by distance plus connectivity. That is the split Xu et al. 2016 and Schnabel et al. 2007 use, and it cannot create a strip of blended normals.
- It is Open3D (MIT), already a dependency. `site/street_measure.py` already uses `segment_plane`.
- CGAL region growing and efficient RANSAC do the same job but are GPL and have no wheel above cp312, so they are comparison candidates only (R3).
- Retuning `detect_planar_patches` (for example 15° instead of 60°) would keep the box proxy and would be a third attempt on the same mechanism.

### 3.5 Thresholds and where each comes from

| Number | Value | Source |
|---|---|---|
| band | 3 σ̂ (core: 3 × 1.4826 MAD) | Gaussian 99.7 %; Rousseeuw & Leroy 1987. Unchanged from the existing note |
| band floor | 0.02 m | `roof_logic` ridge tolerance (current-settings table): the smallest height step the builder rules treat as real. Needed only for noise-free synthetic clouds |
| core normal angle | 15° | existing `merge_deg`. Xu et al. 2016 use 10°; 15° is the repo's existing "one surface" cap |
| iterations k | 36,840 | ln(1 − 0.99) / ln(1 − 0.05³). w = `min_explained` / `max_planes` = 0.6 / 12: if a card explains at least 60 % of the points with at most 12 planes, the largest plane holds at least 5 % (pigeonhole). p = 0.99 from Hartley & Zisserman |
| `probability` | 1.0 | disables early stopping, so the result does not depend on thread timing (section 1.2) |
| seed | `DEFAULTS["seed"]` (0), set before every call | the existing card default |
| min_edge, eps, voxel, r_max, SOR, k = 20 | unchanged | existing threshold table in `plane-detection-open3d.md` |
| roof width | (q98 − q2) / 0.96 | quantile function of the uniform distribution (David & Nagaraja 2003) |

None of these was tuned against a fixture.

### 3.6 What it will not handle

- **Small faces late in the search.** A roof part smaller than about 5 % of the remaining roof points, next to a lot of clutter, can be missed by RANSAC with about 1 % probability per round. It then lands in `minor_patches` or under `min_explained`, and goes to review.
- **Faces narrower than `min_edge`** (dormer cheeks, a narrow ridge cap) are never planes. That is the same as today.
- **Curved roofs** stay needs-review.
- **Byte identity across operating systems** is not guaranteed (section 1.2). Only kits and numbers within tolerance must agree.
- **Uneven point density at the roof edge.** Thin coverage at the edge makes the corrected width read short. Overhangs can still read small on real clouds with sparse eaves, and the card check's tolerances absorb that.

## 4. Tests

Known-good (must pass):
- **G1.** Every fixture cloud comes from its own seeded generator. A fixture's card is byte-identical whether it is built first, last or after any other test. Rule: no test draws from module-level random state.
- **G2.** Every kit fixture (gable, hip, flat, gable + outshot, two stepped flats) on 5 seeds at σ = 0.02 m and 0.07 m:
  - the expected kits every time;
  - pitch within 2°, yaw within 3°, length and width within 0.4 m;
  - `eave_over` within 0.1 m at σ ≤ 0.05 m and within 0.25 m above.
- **G3.** Overhang sweep: a gable and a hip with ov ∈ {0, 0.4, 0.8} m at σ = 0.02 m give `eave_over` within 0.1 m of ov. The estimator is checked on three values, not one.
- **G4.** Two calls on one cloud in one process give identical bytes (except `timing_s`). Kept.
- **G5.** Cross-OS: the no-Blender Linux job and the Windows job produce the same kits on every fixture, with pitch within 0.5°, yaw within 1° and lengths within 0.05 m.
- **G6.** Missing Open3D exits 2 with the install line. Kept.

Known-bad (must fail, i.e. the finder must not produce them; each goes in `tests/known_bad/README.md` when coded):
- **B1.** Noise above a fixed residual limit silences the finder. The gable at σ = 0.07 m must still be found. Kept.
- **B2.** A level eave ring becomes a flat volume. Kept.
- **B3.** One slope split in two becomes a third shed. Kept.
- **B4.** The eave is lost from its slope: `eave_over` 0.4 ± 0.1 m at σ = 0.02 m. Kept, and now reachable (3.2).
- **B5.** A test fixture built without its own generator: `house()` or `scene()` without `rng` must raise `TypeError`.
- **B6.** A symmetric fold read as one plane. Gables at pitch 10°, 20°, 35° and 50°, σ = 0.02 m, must give two sloped planes and one ridge, never `building.flat`.
- **B7.** A ridge strip made of blended normals:
  - no returned plane has a smaller in-plane extent under `min_edge`;
  - a gable has exactly one ridge;
  - a hip has exactly one ridge and four hips, at σ ≤ 0.10 m, over 5 seeds.
- **B8.** A chimney-sized block (lid of at most 1.5 m²) becomes a part. Over 5 seeds it stays in `minor_patches` and the kits stay `["building.gable"]`.

Heavy runs: the Ubuntu block in section 6 and `HANDOFF.md`.

## 5. Implementation brief for Grok

Work on top of `card-shell-impl` (PR 23). Two commits, each pushed and checked by CI before the next. Do not edit `kit_checkers.py`, `roof_kit.py`, `artifact_gate.py` or `mesh_check.py`.

**Commit A1: harness and measurement (no finder change).** Purpose: see the current finder clearly before replacing it.
1. `tests/test_structure_card.py`:
   - Delete `RNG`. Make `rng` keyword-only and required in `sample_quad`, `sample_tri`, `house` and `scene`.
   - Give each test its own `np.random.default_rng(<constant>)`. `test_crop_reads_only_the_box` gets one too.
   - Add G2 (5 seeds), G3 and B5–B8 as above.
   - Add `--dump PATH`, which writes `{fixture: {kits, params, planes}}` for G5.
2. `structure_card.py`:
   - Add `extent_uniform(XY, ax, ay, lo=2, hi=98)` (the centre and width of 3.2).
   - Use it for the roof extent in `volume_part` (`:470`) only.
   - Record `fit["extent"] = "uniform-quantile 2-98"`.
   - `min_area_yaw` and the wall extent stay as they are.
3. `.github/workflows/ci.yml`:
   - In the Windows job, install the requirements and run `python tests/test_structure_card.py --dump cards-windows.json`, then upload it as an artifact.
   - In the no-Blender job, do the same with `cards-linux.json`.
   - Add a small job (`needs` both) that runs `python tests/compare_cards.py cards-linux.json cards-windows.json` with the G5 tolerances.
4. `docs/research/plane-detection-open3d.md`: in the status line, point to this note. Add a settings-log row with the A1 CI result. That result is expected, not tuned: B4 passes, while B6–B8 may still fail on the old finder. Record what fails.

**Commit A2: the finder (section 3.3).**
1. `planes_o3d.py`:
   - Replace the body of `detect` with 3.3. Delete `_groups_by_normal` and every OBB line.
   - Keep `require_open3d`, `noise_sigma` (call it on the full cloud; for more than 200,000 points use every ⌈N/200,000⌉-th point, which is deterministic), `_fit_svd` and `_robust_sigma`.
   - Add `ransac_iterations(p=0.99, w=0.05, s=3)`, which returns 36,840.
   - Pass `seed` through `detect(X, mode, split_deg=None, seed=0)`. Keep the `split_deg` name for the core angle, so callers are unchanged.
2. `structure_card.py`: pass `o["seed"]` into `planes_o3d.detect`. Update the docstring step 4 to "Open3D segment_plane, sequential, seeded".
3. `room_planes.py`: no change beyond what `detect` now returns. Check that its tests still pass.
4. `requirements.txt`: `open3d>=0.19` (seeded samples drawn before the parallel loop).
5. `tests/known_bad/README.md`: add rows B5–B8. Add a settings-log row naming this note.
6. `tests/plane_finder_sweep.py` (for Ubuntu R2/R3, not run in CI):
   - Options: `--finder {current,segment_plane,cgal_region_growing,cgal_efficient_ransac}`, `--scripts DIR` (where to import `structure_card` from), `--seeds N`, `--out JSON`, and `--table JSON...` (prints a pass/fail table).
   - Both CGAL finders `import CGAL` lazily and use the same band, core angle (cos 15°), DBSCAN eps and min points as 3.3. Read their keyword names with `help(CGAL.CGAL_Shape_detection.region_growing)`.
   - A finder that cannot be imported is reported as `not installed`, never as a failure of the shape.
   - `tests/compare_cards.py A B` compares two dumps with the G5 tolerances and exits 1 on any difference.

A2 failed CI (section 1.0). This section 1 is the rewrite AGENTS.md requires before any further attempt. No third finder was started.

## 6. Run on Ubuntu

The same block is in `HANDOFF.md`. Python 3.12 venv. R3 installs a GPL package into a separate venv only.

```bash
set -euo pipefail
REPO=${REPO:-$HOME/360-to-mesh-skills}   # your clone of this repository
cd "$REPO" && git fetch origin && git checkout card-shell-impl && git pull --ff-only

# R1: the fixture suite after A1 and after A2 (no Blender, then with Blender)
python3.12 -m venv /tmp/venv-cs && . /tmp/venv-cs/bin/activate
pip install -q -r requirements.txt
python tests/test_structure_card.py --dump /tmp/cards-nob.json | tee /tmp/r1-nob.txt
python tests/test_structure_card.py --blender "${BLENDER:-$HOME/blender/blender}" --dump /tmp/cards-bl.json | tee /tmp/r1-bl.txt
python tests/compare_cards.py /tmp/cards-nob.json /tmp/cards-bl.json   # same OS: must be identical kits and params
# Pass: ALL PASSED in both, and compare_cards exits 0.

# R2: seed sweep, 20 seeds, every fixture and noise level (written by Grok as tests/plane_finder_sweep.py)
python tests/plane_finder_sweep.py --finder segment_plane --seeds 20 --out /tmp/sweep-sp.json
# the old finder from its own worktree; --scripts makes the sweep import structure_card from there
git worktree add -f /tmp/cs-old bd41ba36616e3b0f367f8a0040adba2f9ead9f5d
python tests/plane_finder_sweep.py --finder current --scripts /tmp/cs-old/.claude/skills/360-outline-fit/scripts \
  --seeds 20 --out /tmp/sweep-old.json
# Pass (fixed before the run): segment_plane gives the expected kits in >= 19 of 20 seeds
# at sigma <= 0.07 m, never a wrong kit at any sigma, eave_over within 0.1 m at sigma <= 0.05 m.
# The sweep prints, per failure, each plane's points, tilt and smaller extent (checks 1.4c).

# R3: GPL comparison candidates, separate venv, never copied into the repo
python3.12 -m venv /tmp/venv-cgal && /tmp/venv-cgal/bin/pip install -q cgal numpy scipy open3d
/tmp/venv-cgal/bin/python tests/plane_finder_sweep.py --finder cgal_region_growing --seeds 20 --out /tmp/sweep-cgal-rg.json
/tmp/venv-cgal/bin/python tests/plane_finder_sweep.py --finder cgal_efficient_ransac --seeds 20 --out /tmp/sweep-cgal-er.json
python tests/plane_finder_sweep.py --table /tmp/sweep-sp.json /tmp/sweep-old.json /tmp/sweep-cgal-rg.json /tmp/sweep-cgal-er.json
# Decision (fixed before the run): segment_plane stays the default unless a CGAL finder passes
# a known-good that segment_plane fails. Then write a note; never switch the default in code.

# R4: real clouds, the card-shell U1/U2 steps (docs/research/card-shell-spec.md), new finder
# Pass: no wrong kit against card_labels.json; every flip versus the old cards is listed.
```

Send back: `/tmp/r1-*.txt`, the four sweep JSONs, the table, and the R4 diff.
