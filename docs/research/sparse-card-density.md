# Sparse-cloud structure card

Copy of [TEMPLATE.md](TEMPLATE.md). Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: implemented in `efc1ffc` (CI run 50625688431 green). The real cloud rerun on `efc1ffc` meets the pass rule: no box exits 2, and 4 of 8 exit 0, where 0 of 8 did before
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

The code follows section 3. `ransac_thr` stays 0.12 m and `normal_rms` stays 0.05 m. The dense path is the one that runs when the median occupied cell holds at least 6 points.

Evidence: `origin/pano-sparse-roof-test` at `1019f9c`, `docs/research/data/pano-sparse-roof-test/results.md` and `c01`–`c08_structure.json`. Those files are not copied here. They name a machine path. The numbers below are the measurements.

## 1. Root cause

`structure_card.py` was run, unchanged, on a georeferenced panorama sparse cloud. Measured:

| quantity | value |
|---|---|
| points | 220,615 |
| core extent (0.5–99.5 pct) | 888.17 × 691.71 m, 216,866 points, **0.353 pts/m²** |
| occupied 0.5 m cells in the core | 111,371; median **1.0 pt/cell** |
| cells with ≥ 6 points | 4,376 (**3.9%**) |
| cells with ≥ 40 points | 209 |
| elevated clusters tested | 8, each with 403–3,816 roof points after the top-band cut |
| result | **0/8** exit 1, 0 planes, 0 parts, no kit, `fit.roof_points_in_planes = 0.0` |

Every card's `needs_review` line is `parts explain only 0% of the roof points`. That line is written only after RANSAC returns (`structure_card.py` around the `min_explained` check). The early exit `no roof surface found in the box` was not the one taken: each cluster had more than 40 roof points. Crop and the ground level did run. One card, `c08`, records `points.roof = 403`, `graph.planes = []`, `roof_points_in_planes = 0.0`.

A separate probe in that note, 200 three-point hypotheses per cluster: median score 0, best score 28 at the 0.12 m band (cluster `c01`), and 40 at a 0.5 m band on that same cluster only. The others stayed at or below 9.

Two gates, then two more that the same spacing will hit once a plane is accepted. File `.claude/skills/360-outline-fit/scripts/structure_card.py`.

**Vote.** A normal exists only for a 0.5 m cell with at least 6 points, and only when that cell's own plane RMS is ≤ `normal_rms` (0.05 m). A hypothesis is scored only on points that have such a normal. The winner is kept only when that score is ≥ `min_plane_pts` (40).

```python
# structure_card.py:184
        if len(sel) < 6:
            continue
```

```python
# structure_card.py:238-242
            dist_inl = np.flatnonzero(np.abs((Q - tri[0]) @ n) < o["ransac_thr"])
            score = len(with_normal(cn, dist_inl, n, cos_thr))       # a cell with no normal does not vote
            if best is None or score > best[0]:
                best = (score, n, dist_inl)
        if best is None or best[0] < o["min_plane_pts"]:
```

`DEFAULTS` (`structure_card.py:50`) sets `cell=0.5`, `ransac_thr=0.12`, `min_plane_pts=40`, `normal_rms=0.05`. At 0.353 pts/m² a 0.5 m cell covers 0.25 m² and expects 0.088 points. The measured median is 1.0 point in the cells that are occupied, and 96.1% of those cells never reach 6. `with_normal` (`structure_card.py:200-210`) drops every point whose normal is missing. The score is a count of a few percent of the points, so it stays under 40. That is the measured failure. It is not a kit bug: the kits never run.

**Spacing is not the noise.** The 0.12 m band is the existing inlier distance, inside the 10–20 cm build tolerance. A point on a plane is an inlier at any spacing. The low scores above are what the normal-gated count produced. Widening the band to 0.5 m, which is outside that tolerance, still left seven of the eight clusters at a score ≤ 9. This note does not change `ransac_thr` or `normal_rms`.

**Connectivity, inferred from the code plus the measured spacing, not yet the exit reason on these eight cards.** After a plane is accepted, `grid_components` (`structure_card.py:250-254`) keeps only the largest 8-connected group of 0.5 m cells. Two points more than `cell * sqrt(2)` ≈ 0.71 m apart in both axes land in different components. At 0.35 pts/m² a square lattice is 1.69 m apart, so each inlier would be its own component and the plane would be dropped at the `< min_plane_pts` test on line 253. The eight cards died at the vote, before this line. A fix that only restores normals still fails a lattice this sparse. Cluster plan densities in the same note range from 0.83 to 13.64 pts/m² (spacing about 1.1 m down to 0.27 m). The coarser ones hit this split; the finer ones do not.

**Part area, same inference.** A volume's area is the count of occupied 0.5 m cells times 0.25 m² (`structure_card.py:678`). At one point per cell that reports about `n * 0.25` m², not the roof. A real face can fall under `min_part_m2` (6 m²) and be stored as a minor patch, which is still zero parts.

**Negative box.** `--box -68.41,...` exited 2 on the first pass for the six boxes whose first number is negative. `argparse` (`structure_card.py:716` and `:732`) treats a token that starts with `-` as a flag. A single negative number can be a value. A comma-separated list is not a number, matches no option, and is an error. The `=` form `--box=-68.41,...` is what the rerun used. Python's own docs say a value that starts with `-` is not accepted as an option argument when it looks like another option (`argparse` manual, "arguments containing `-`"; the 3.15 manual also says the library does not accept option values that start with `-` when they correspond to another defined option).

Measured: the table, the eight JSON cards, and the exit 2 note in `results.md` at `1019f9c`. Inferred: the connectivity split and the cell-area under-count. They follow from the spacing and the lines above. They were not the line that returned on these eight runs.

## 2. Prior art

At about 0.3–1 pt/m² the roof face is still a plane in the point cloud when the face holds enough points and those points lie within the noise band. The tools below already estimate a normal from neighbours and fit a plane with a metric inlier band. The eight clusters have 403–3,816 roof points, so the cloud is not empty. The failure is that a fixed 0.5 m cell throws those points away before the fit.

Image lines are the other family. They matter when a face holds fewer than a normal sample (under about 6 / 0.35 ≈ 17 m² at this density). That is not what these eight runs died on. No dense multi-view stereo step: the pipeline does not build one (settings log row 106).

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| SciPy `scipy.spatial.cKDTree` | https://github.com/scipy/scipy/blob/main/LICENSE.txt | BSD-3-Clause. The file is the three-clause BSD: retain the copyright, reproduce it in binaries, do not use the SciPy name to endorse. Copyright (c) 2001-2002 Enthought, Inc. 2003, SciPy Developers. | k nearest neighbours on a point set. Already required by this repo (`requirements.txt`). | The query. Normals and the sparse connectivity are thin glue over `query` and `query_pairs`. No SciPy code is copied. |
| Open3D `estimate_normals`, `KDTreeSearchParamKNN`, `KDTreeSearchParamHybrid`, `segment_plane` | https://github.com/isl-org/Open3D/blob/main/LICENSE | MIT. `SPDX-License-Identifier: MIT`. "The MIT License (MIT)", copyright (c) 2018-2026 www.open3d.org. | kNN or radius-capped normals, then RANSAC with a distance threshold. `detect_planar_patches` is a different algorithm and already failed this card (settings log rows 92 and 97). | The idea: a normal from k neighbours, not from a fixed metric cell, and an inlier test in metres. Open3D is not imported. Its patch detector is not used. No code is copied. |
| PCL `NormalEstimation` (`setKSearch`, `setRadiusSearch`) and `SACSegmentation` (`setDistanceThreshold`) | https://github.com/PointCloudLibrary/pcl/blob/master/LICENSE.txt | BSD-3-Clause. "Software License Agreement (BSD License)", three conditions, including "Neither the name of the copyright holder(s) nor the names of its contributors may be used to endorse". Copyright (c) 2009-2012 Willow Garage, Inc. and (c) 2012- Open Perception, Inc. | The same split: neighbourhood normals, then a RANSAC distance. | The idea only. PCL is not linked. No code is copied. |
| CGAL Shape Detection (efficient RANSAC and region growing) | https://github.com/CGAL/cgal/blob/v6.0.1/Installation/include/CGAL/license/Shape_detection.h | The header reads `SPDX-License-Identifier: LGPL-3.0-or-later OR LicenseRef-Commercial`. The same file's warning text says use without the commercial macro is "under the terms of the GPLv3+". Both sentences are in that file. | Planes from oriented normals, with a neighbour radius and a minimum support. | Not used. The licence lines disagree, and a copyleft library is not copied into this repo. A fixed neighbour count does not remove the need to scale the neighbourhood to the local spacing. |
| LIMAP | https://github.com/cvg/limap/blob/main/LICENSE | BSD-3-Clause. "BSD 3-Clause License", copyright (c) Shaohui Liu, three conditions ending in the no-endorsement clause. | 3D lines, planes and vanishing points from calibrated views, on top of a SfM model. | Not used for this fix. The eight clusters already have hundreds of roof points; the vote gate dropped them. LIMAP is the tool when a face has fewer than a normal sample. It is not run, and nothing is copied. The card does not read `frames.json`. |
| CPython `argparse` | https://github.com/python/cpython/blob/v3.12.7/LICENSE | Python Software Foundation License Version 2. The LICENSE file says "Python software and documentation are licensed under the Python Software Foundation License Version 2." | Option parser. A token that starts with `-` is a flag, except a single negative number when no option looks like one. | The documented `=` form. Before `parse_args`, a following coordinate list or negative number is joined onto the option. No CPython code is copied. |

## 3. Method

Keep sequential RANSAC, the roof graph and the five kits. On a cloud whose **median occupied 0.5 m cell holds fewer than 6 points**, the cell normal is undefined for a typical cell, so the normal comes from the 6 nearest points instead. Six is the count `cell_normals` already requires (`structure_card.py:184`), not a new sample size. The PCA, the line test (`sv[1] < 0.05`) and the RMS test (`normal_rms` 0.05 m) stay the ones the cell path uses. A neighbourhood that is not one plane does not vote. Xu et al. 2016 still applies: a missing normal is not a vote, and the winning plane still keeps every point within `ransac_thr` (0.12 m).

Dense clouds are untouched. The existing tests sample roofs at 60 pts/m², which is 15 points per 0.5 m cell, so the median stays at or above 6 and the cell path runs as it does today. That path is what rows 74b–74f settled. It is not replaced, and Open3D `detect_planar_patches` is not retried.

The support floor scales with the plan density and never moves the dense floor:

- λ is the roof-point count divided by the area of the 2D convex hull (SciPy `ConvexHull`; in 2D its `volume` is the area). A degenerate hull keeps the dense floor of 40, so a line cannot lower the bar.
- λ_cell = 6 / cell² = 24 pts/m². That is the lowest density at which one cell holds the 6 points the normal sample needs.
- support = min(40, max(6, ceil(40 × λ / λ_cell))).

At 0.353 pts/m², 40 × 0.353 / 24 = 0.59, so the floor is 6. At 60 pts/m² the floor is 40. Both ends use only the existing 6 and the existing 40. The early `len(R) < min_plane_pts` test uses the same floor, so a roof of 30 planar points is no longer rejected before RANSAC.

Connectivity on that same sparse path links points within `max(cell, spacing) × √2`, which is the diagonal of the cell the dense grid already uses, widened to the median nearest-neighbour spacing. A square lattice of that spacing stays one component. A gap larger than that spacing still splits two roofs.

Part area on that path is the convex hull of the volume's plan points. The occupied-cell area stays in place for dense clouds, so a chimney-sized patch is still minor.

Ridge confirmation (`ridge_ok`, tolerance 0.4 m) on the sparse path uses `max(0.4, tan(pitch) × spacing + ransac_thr)`. One sample step away from the ridge misses it by `tan(pitch) × spacing` in height, and the points still carry the 0.12 m band. On a dense cloud `link_spacing` is left unset, so the tolerance stays 0.4 m.

The `--box` value, and any other option value that is a negative number or a comma-separated list of numbers, is joined with `=` before `parse_args`. Positive values are left as they are.

Why this and not the alternatives:

- Importing Open3D or PCL would add a second geometry stack for a query SciPy already provides. `detect_planar_patches` already failed this card.
- CGAL is copyleft (and its own header disagrees about LGPL versus GPL) and would be a new program for a gate bug.
- LIMAP needs the calibrated views and a line map. It does not answer a vote that ignored points already in the box. Faces smaller than the 6-point sample stay needs-review; that is the limit, not a silent plane.
- Widening `ransac_thr` to 0.5 m or `normal_rms` past 0.05 m would accept structure outside the build tolerance. The failure note's own 0.5 m probe did not clear seven of the eight clusters.

What this will not handle:

- A face with no interior point whose 6 neighbours lie on that face. At 0.35 pts/m² the 6th neighbour on a square lattice is a diagonal, about 2.4 m away. A narrower face keeps a missing normal and does not become a plane.
- Points that are not within 0.12 m of a plane, or whose 6-point neighbourhood RMS is over 0.05 m. Vegetation and a height blob stay at zero planes. The eight clusters were cut by height alone; the source note says that cut does not separate a building from a tree. This fix does not label them.
- A ridge the samples never reach, beyond one spacing plus the 0.12 m band. The card then follows the existing opposed-shed rule instead of inventing a gable.
- Image lines, occlusion, and any face the cloud does not sample. No photo-projected texture, no generated view, no city or GIS outline.

## 4. Tests

General rules. No building, file or machine.

Known-good (must pass):

- The existing dense cards: gable, hip, flat, gable plus outshot, stepped flats, an L-plan that needs review, a chimney that stays a minor patch, opposed sheds that are flagged. Median cell count stays ≥ 6, so the cell path is the one that runs.
- A flat roof sampled as a square lattice at 0.35 pts/m², with 0.02 m noise (the same noise as the dense fixture) and a plan large enough that the hull is over 6 m² and each interior point has 6 neighbours on that plane. The card has a `building.flat` part and `roof_points_in_planes` above the existing 0.6.
- A gable at the same density, each face wider than the 6-neighbour span (half-width 8 m). The card has two planes and a `building.gable` part.
- `--box` followed by a coordinate list whose first number is negative, and the `--box=<list>` form. The process does not exit 2. A one-point cloud may still exit 1 for lack of a roof. That is a successful parse.

Known-bad (must fail; also indexed in `tests/known_bad/README.md`):

- Points drawn through a volume at the same plan density, with no plane. The card has no part and `roof_points_in_planes` is 0. A missing normal is still not a vote, and `normal_rms` is still 0.05 m.
- The eight real clusters are not in the repo. The volume cloud is the generated stand-in for "not a plane". The real cloud is the Ubuntu rerun below, and a cluster that is not planar within 0.12 m must still come back with no kit.

CI names, in `tests/test_structure_card.py`: `test_sparse_flat_is_a_roof`, `test_sparse_gable_is_a_roof`, `test_sparse_wave_is_not_a_roof`, `test_negative_box_is_a_value`. The wave and the negative box are indexed in `tests/known_bad/README.md`.

Where the heavy run goes: `HANDOFF.md`, "Run on Ubuntu". Pass rule: the bash block finishes without an argparse exit 2; CI's `test_structure_card.py` is green on the dense cases and on the two sparse lattices, and red would be a volume cloud that received a kit. Plane counts on the real cloud are recorded. A real cluster with no plane within 0.12 m stays at zero planes.

## 5. Real-data result

The owner reran the eight boxes on Ubuntu at `efc1ffc`. No box exited 2. 4 of 8 exited 0; before this change, 0 of 8 did.

| Box | Exit | Planes | Parts | Kit | Roof points in planes |
|---|---|---|---|---|---|
| c01 | 0 | 7 | 2 | none, none | 0.097 |
| c02 | 0 | 1 | 1 | `building.shed` | 0.112 |
| c03 | 0 | 8 | 6 | none, 5 × `building.shed` | 0.239 |
| c04 | 0 | 5 | 2 | `building.gable`, none | 0.158 |
| c05 | 1 | 4 | 0 | none | 0.0 |
| c06 | 1 | 0 | 0 | none | 0.0 |
| c07 | 1 | 0 | 0 | none | 0.0 |
| c08 | 1 | 0 | 0 | none | 0.0 |

These are recorded, not judged. Two things are left open for the card review:
- The four passing boxes have 0.10–0.24 of their roof points in planes. The synthetic flat lattice must reach 0.6.
- c05 found 4 planes and made no part from them.
