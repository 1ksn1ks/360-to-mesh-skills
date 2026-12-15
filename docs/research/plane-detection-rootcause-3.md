# Plane finding: third root-cause rewrite (after k-planes failed CI)

Status: method chosen, not implemented. Research only: no finder code and no threshold change on this branch.
Fix attempts on this method: 2. Rootcause-2 chose the longer-side/yaw convention plus k-planes reassign-and-refit (fd62687, ece5420, b173dae). It fixed the hip, the gable at 0.15 m and the flat yaw. CI run 49539261877 then failed four other structure-card tests on Linux, Windows and Blender. By AGENTS.md, this note redoes the root cause before a third attempt.

Code read at 05fab10 (branch `card-shell-impl`, PR #23). Line numbers are at that commit:
- `.claude/skills/360-outline-fit/scripts/planes_o3d.py`, written `po`;
- `.claude/skills/360-outline-fit/scripts/structure_card.py`, written `sc`;
- `tests/test_structure_card.py`, written `T`.

Labels:
- **Measured:** printed by CI run 49539261877, or by the Ubuntu A2 sweep in `docs/research/data/plane-rootcause-2-ubuntu/sweep-sp.txt`.
- **Derived:** fixture geometry worked out from the code.
- **Inferred:** not yet measured. Section 6 measures it.

The Ubuntu data branch `plane-rootcause-3-data` was not on origin when this note was written, so none of its numbers are used here. Section 6 lists what it must confirm.

## 0. Summary

| Failure | Test | Cause | Kind |
|---|---|---|---|
| (a) chimney lid becomes `building.flat` | `test_known_bad_chimney_is_not_a_part` (B8) | a level plane's infinite extension takes a strip of the slope, and the part-size test then counts the cells the strip touches (1.1). DBSCAN reach lets the strip stay (1.3) | finder (main cause), kit decision (part size) |
| (b) small patch becomes `building.flat` | `test_small_patches_are_not_parts` | same as (a), on a different seed | finder, kit decision |
| (c) outshot at σ 0.10 m reads as a valley | `test_noise_sweep` | the gable face's infinite extension takes a strip through the middle of the lean-to (1.2). The valley test is right about the labels it is given | finder |
| (d) outshot gable width 7.06 m at σ 0.07 m | `test_shapes_on_five_seeds` (G2) | the same strip, too thin to win a cell, still widens the gable's extent and pulls the lean-to's walls into its footprint (1.2) | finder |
| yaw 180.0 in (d) | none fails on it | the yaw is rounded **after** the reduction to [0, 180) (1.4) | convention |

**Common thread, checked rather than assumed.** It is not kit ambiguity. Each volume goes through an `if/elif` chain with disjoint conditions (`sc:513-530`), so one volume never has two kits. "flat and gable" in (a) and (b) means two volumes: the lid became a separate part.

The cause is one finder defect. **k-planes assigns points to infinite planes.** Assignment uses only the distance ratio `|r|/band`. Any point within a plane's band is a candidate for it, anywhere in plan, whatever its normal (`po:172`):

```python
# planes_o3d.py:172
ratio = np.column_stack([np.abs(X @ p["n"] + p["d"]) / float(p["band"]) for p in planes])
```

Wherever one face's extension crosses another face, the points along the crossing line lie on both planes. Distance cannot tell them apart. DBSCAN with `eps` 1.0 m (`po:186-190`, `ROOF` at `po:23`) then keeps that strip whenever it lies within 1 m of the plane's own support. Bradley and Mangasarian's k-planes is defined for unbounded planes. Roof faces are bounded patches, and that mismatch is the root cause.

The normals that would separate the two faces are already computed (`po:298-303`). They are used only for the hypothesis core (`po:332`), never for the final labels.

## 1. Root cause

### 1.1 (a), (b): a level lid takes a strip of the slope

**Measured.**
- B8, seed 0: kits `['building.flat', 'building.gable']`, `minor_patches` empty.
- `test_small_patches_are_not_parts`: the same two kits. Planes 0 and 1 are the two 35° faces (about 2564 and 2676 points), plus a level plane.
- Row 100 of the settings log records that level plane: 119 points, tilt 0.5°.

**Derived** (fixture `T:255-260`, `T:600-607`).
- The gable `house(0, 0, 0, 10, 6, 3.0, 35)` has roof height z = 5.101 − 0.700·|y|.
- The lid is at z = 4.6 over x, y in [1, 2.2]. That is 1.44 m² and about 86 points at 60 points/m².
- The lid's plane z = 4.6 cuts both slopes along the lines |y| = 0.715 m. Each line runs the full roof length, x in [−5.4, 5.4].

**Why the lid gets the strip.** A slope point on that line lies on both planes. Its ratio to the lid's plane and its ratio to the slope's plane are both of noise size, so noise decides which plane takes it. About half go to the lid.

The strip at y = +0.715 is 0.285 m from the lid's edge (y = 1.0). That is inside DBSCAN's 1.0 m, so the refit keeps lid and strip as one component (`po:186-190`). The strip at y = −0.715 is 1.43 m further away and is dropped.

119 − 86 = 33 strip points, which matches the measured count. This explains why A2 kept the lid minor and k-planes did not:
- In A2 the two slopes were kept first. They took every point in their band out of the pool (`po:338`, `356-358`), so the lid never saw the strip.
- k-planes re-opens that choice and decides it by noise.

The lid's plane barely moves, because the strip points lie on it (tilt 0.5°).

**Why it becomes a part (kit decision, `sc:692-694`).**

```python
# structure_card.py:693
area = len(np.unique(np.floor(R[idx, :2] / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
```

The area counts every 0.5 m cell that any member point touches.
- The lid touches 3 × 3 cells, which is 2.25 m².
- The strip lies along one row of cells (y in [0.5, 1.0)) over x in [−5.4, 5.4]: 22 cells, which is 5.5 m².
- Together they make 7.75 m², which is over `min_part_m2` 6. So the lid becomes a volume.

The roof graph uses a different measure: the label grid, where each cell goes to the plane that holds most of its points (`sc:260-271`). The slopes win every strip cell, because 33 points are spread over 22 cells. In the graph's own terms the lid owns only its 9 cells (2.25 m²).

So the size test and the graph disagree about what the part is. That is a kit-decision defect on its own: one sparse strip of noise can turn any patch into a part.

The lid's edge to the slope is a `step`: the median gap is about 0.5 m, over `step_m` 0.35 m, so it is not joined to the gable. Its group is therefore `building.flat` (`sc:513-515`).

### 1.2 (c), (d): the gable face's extension crosses the lean-to

**Measured.**
- (c) `test_noise_sweep`, outshot at σ 0.10 m: needs-review with "valley: L/T plan or crossing roofs (not a kit shape)".
- (d) G2, outshot seed 2 at σ 0.07 m: gable cx −0.006, cy −0.529, yaw 180.0, length 10.053, width 7.062, pitch 40.07, eave_over 0.436. The fixture has cy 0 and width 6, so `T:489` fails on the width (7.062 − 6 > 0.4). Yaw 180 ≡ 0 passes `yaw_near`.

**Derived** (fixture `T:462-467`).
- The gable `house(0, 0, 0, 10, 6, 4.0, 40)` south face is z = 6.517 + 0.839·y for y in [−3.4, 0].
- The lean-to `house(0, −4.6, 0, 8, 3, 2.2, 15, kind="shed")` is z = 3.834 + 0.268·y for y in [−6.5, −3.1]. `top_points` removes its part under the gable eave, y in [−3.4, −3.1].
- The two planes meet at **y = −4.70 m**, in the middle of the lean-to.
- A lean-to point at y lies 0.438·|y + 4.70| m from the gable plane.

With a band b, the gable plane's candidate strip is |y + 4.70| ≤ b / 0.438.

**This is not new in k-planes.** A2's distance-only membership (`po:338`) already gave the whole strip to the gable face, which was kept first. The strip joined the face whenever its upper edge came within DBSCAN's 1.0 m of the eave at y = −3.4. The A2 sweep on Ubuntu measured exactly this.

The table compares the derived in-plane extent of the south face, from the ridge to the strip's lower edge, with the measured extent of the grown 40° face. The true face is 3.4 / cos 40° = 4.44 m.

| σ (m) | b ≈ 3σ | strip edge (y) | derived extent (m) | measured, A2 sweep (m) | lean-to points, measured |
|---|---|---|---|---|---|
| 0.05 | 0.15 | −5.04 (gap to eave 0.96 m, at `eps`) | 4.44 (not joined) | 4.25–4.56 (the 14 seeds printed for an eave miss) | 1637–1681 |
| 0.07 | 0.21 | −5.18 (gap 0.82 m, joined) | 6.76 | 6.72–6.83 (7 of 7 failing seeds) | 1108–1177 |
| 0.10 | 0.30 | −5.38 | 7.03 | 6.96–7.36 (19 seeds) | 831–948 |
| 0.15 | 0.45 | −5.73 | 7.47 | 7.51–7.96 (20 seeds) | 227–403 |

The derived edge matches the measured extent to within 0.1 m at σ 0.07 and 0.10, and to within 0.5 m at 0.15, where the band itself is noisier. As σ grows, the lean-to loses the strip's points. So A2's open item "outshot at 0.07 m is 13/20, cause not diagnosed" (rootcause-2, Ubuntu results) is this defect. It was never a known-good row.

**What k-planes changed.** k-planes decides the strip point by point between the two planes. Near the crossing line both ratios are noise-sized, so the strip ends up shared, and its boundary sits on the true crossing line at y = −4.70:
- (c) σ 0.10 m: the strip is wide enough to win cells. The gable-labelled strip sits between lean-to cells, with the 15° lean-to below it in y and the 40° face above. The slope rises across that line, so `edge_type` calls it concave, and the gap at the line is about 0. The edge is a `valley` (`sc:289-294`), the valley joins the lean-to into the gable's volume, and `sc:518-519` returns needs-review. Given these labels, the valley test is correct. The labels are wrong.
- (d) σ 0.07 m: the strip is too thin to win cells, so there is no valley. Its points are still in the gable plane's `idx`, and `volume_part` measures the extent from every member point (`sc:503-504`, `546`). The 2nd percentile in v moves into the lean-to, so cy becomes −0.53. The wall points are then taken inside that larger box (`sc:551-554`). They include the lean-to's side walls down to y ≈ −4.1, and the wall extent becomes 7.06 m. That is within `roof_wid + reach`, so it is used as the width (`sc:561-562`).

  The wall numbers are derived. Section 6 measures them.

**Root cause (c, d).** This is the same finder defect as 1.1: membership by distance to an infinite plane. It is a finder bug, not a valley-test bug and not a size bug.

### 1.3 Contributing, not a cause: DBSCAN reach is a grid reach, not a sampling reach

Schnabel et al. 2007 (section 4.4.1) set the connectivity bitmap's pixel size β to the sampling distance. Our `eps` of 1.0 m is the reach of the 8-connected 0.5 m grid (plane-detection-open3d.md threshold table). At 1.0 m, a strip up to 1 m from a face's support stays connected to it.

This is why the strip survives the refit. It is not the cause: with membership right, there is no strip to connect. `eps` stays as it is (section 3.4 lists it as the contingency).

### 1.4 Yaw 180.0: rounding after the modulo

```python
# structure_card.py:534
yaw = math.degrees(math.atan2(line[1], line[0])) % 180.0
# structure_card.py:594
"yaw_deg": round(float(yaw), 2)
```

A ridge yaw in [179.995, 180) rounds to 180.0, which is outside the agreed [0, 180) of rootcause-2 section 1.1. The flat yaw has the same order: `orient_longer` reduces (`sc:461`), and `sc:594` rounds afterwards.

The shed yaw (`sc:524`) is never reduced. It lies in (−270, 90]. A shed's yaw is a direction (uphill), so its range is [0, 360), not [0, 180).

This is a convention bug. It fails no test today, because `yaw_near` is periodic (`T:112-114`). It does break the stored convention, and G5 compares stored cards.

### 1.5 What was checked and ruled out

- **Kit tie-break.** There is none to break: `sc:513-530` is disjoint. See section 3.3 for the rule that keeps it so.
- **Valley test** (`sc:289-294`, `518-519`). It types the labelled boundary correctly.
- **Minimum part size `min_part_m2`** (6 m²). The number is fine. Its measure is wrong (1.1).
- **Label-loop cap** (`po:214`). No "plane labels did not settle" line was reported in the four failures, so this is inferred. Section 6 prints it.
- **Hypothesis membership** (`po:338`). It is distance-only too, but k-planes takes only (n, d, band) from each hypothesis (`po:252`). n and d are refit on the normal-checked core (`po:332-337`), so the strip does not reach the plane equations. Only the final labels need the fix.

## 2. Prior art

Licences were read on 2026-12-15 from each project's own licence file, unless marked otherwise.

| Source | Link | Licence (as read) | What it does about small structures and model choice | What we take |
|---|---|---|---|---|
| Schnabel, Wahl & Klein 2007, "Efficient RANSAC for point-cloud shape detection", CGF 26(2) | https://cg.cs.uni-bonn.de/publications/schnabel-2007-efficient (open copy; text read) | journal paper | Score (section 4.4): P̂ψ = {p : d(ψ, p) < ε **and** arccos(\|n(p)·n(ψ, p)\|) < α}, then the largest connected component on a bitmap of pixel size β, "the distance between neighboring points". Stops at a user minimal shape size τ | **the membership rule (3.1): distance and normal.** β as the contingency (3.4). Code copied: no |
| CGAL Shape Detection 6.2.1: Efficient RANSAC and Region Growing | https://doc.cgal.org/latest/Shape_detection/index.html ; https://github.com/CGAL/cgal | GPL-3.0-or-later (`Shape_detection/package_info/Shape_detection/license.txt`: "GPL (v3 or later)") | Efficient RANSAC: `epsilon`, `normal_threshold` (example: 0.9 < dot), `cluster_epsilon`, `min_points` ("controls the termination"). Shapes are kept to "one connected component … covering the largest number of inliers". Region Growing: `maximum_distance`, `maximum_angle`, `minimum_region_size`, growth through neighbours only. The Region Growing details come from a summary of the page, not verbatim | confirms that both standard finders gate membership on the normal angle as well as distance. Comparison only on Ubuntu (rootcause-1 R3). Never vendored |
| roofer (3DBAG) | https://github.com/3DBAG/roofer ; docs http://innovation.3dbag.nl/roofer/cli_application.html | GPL-3.0 (`LICENSE`, main branch) | region-growing plane detection with `--plane-detect-k` 15, `--plane-detect-min-points` 15, `--plane-detect-epsilon` 0.3 m; `--lod11-fallback-planes` 900. Its docs name no chimney or dormer rule beyond min points | a production roof pipeline sizes planes by member points, not by touched area. No number taken (its 0.3 m and 15 points are tuned to AHN lidar). Not used |
| City3D; PolyFit | https://github.com/tudelft3d/City3D ; https://github.com/LiangliangNan/PolyFit | GPL-3.0 (each `LICENSE`) | reconstruct from planes that are already detected | considered again and not used: they start after this step, and GPL code cannot enter this MIT repo |
| Bradley & Mangasarian 2000, "k-Plane Clustering", J. Global Optimization 16(1):23–32 | doi 10.1023/A:1008324625522 | journal paper | each point goes to its nearest **unbounded** plane; finite termination | the diagnosis: the model has no support region (section 0). The loop structure stays |
| Rabbani, van den Heuvel & Vosselman 2006 (already cited at `sc:362`) | — | paper | smoothness-constrained segmentation: neighbours join a segment only when their normals agree | supports the normal condition on the label step |
| Xiong, Oude Elberink & Vosselman 2014 (ISPRS J. 93); 2015 "Flexible building primitives" (ISPRS J. 101) | doi 10.1016/j.isprsjprs.2014.04.008 ; 10.1016/j.isprsjprs.2014.11.007 | papers | roof topology graphs and their errors | **Not read this time**: the publisher returned 403 and there was no open copy. Nothing is taken from them beyond what rootcause-2 already cites (a wrong segment boundary gives a wrong edge, which is exactly 1.2) |

No code was copied from any source.

**How these tools keep chimneys and dormers from becoming parts.** Not by a special rule. Efficient RANSAC and region growing drop a lid's strip because the strip's normals do not match the lid. They size a shape by its own compatible, connected points (`min_points`, `minimum_region_size`, roofer's min points), not by the area its noise touches. No source read here gives an L/T rule. Our valley rule (`sc:518`) stays, because the valley was a symptom.

## 3. Method: bounded k-planes (Schnabel compatibility in the label step)

One method in three rules. M1 is the fix. M2 and M3 are the two downstream rules that let the defect, or the next one like it, change a card.

### 3.1 M1 (finder): a point takes the nearest plane its normal agrees with

In the assign step of `_reassign_and_refit` (`po:215`), for point i with normal m_i and plane k with normal n_k:
1. **Candidates:** C_i = {k : |r_ik| ≤ b_k}. This is unchanged.
2. **Compatible:** K_i = {k ∈ C_i : |m_i · n_k| ≥ cos(`split_deg`)}. `split_deg` is the 15° core angle detect already uses (`po:310`, `po:332`; structure_card `merge_deg`).
3. If K_i is not empty, the label is the k in K_i with the smallest |r|/b.
4. Otherwise, if C_i is not empty, the label is the k in C_i with the smallest |r|/b. This is the **fallback**, for points whose normal agrees with no plane: the blended normals at ridges, hips and steps.
5. Otherwise the point is unassigned.
6. An exact tie goes to the lower index, as today.

m_i is the normal of point i's nearest detection point (`nearest`, `po:307`), already computed and oriented up (`po:298-303`). The refit (SVD, MAD band, DBSCAN) is unchanged. Rooms are unchanged.

**Why the fallback.** Schnabel leaves incompatible points unassigned. The first note (1.4c) and rootcause-2 (3.4) showed that an unassigned band of blended normals at a ridge moves the label boundary off the line, and that was the ridge-strip failure. The fallback gives those points to the nearest plane by distance, as k-planes does today, so the D4 result of rootcause-2 (boundary on the line, hip and gable at 0.10 and 0.15 m) is kept wherever normals do not decide.

**What M1 does to each failure (derived):**
- **Chimney strip.** Its points have the slope's normal, 35° from the lid's. The lid is not compatible, so the slope keeps them. The lid keeps its 86 points: 2.25 m², a minor patch.
- **Lean-to strip.** Normals at 15° are 25° from the 40° face. The face is not compatible, so the lean-to keeps them. There is no valley, and the gable's extent and walls are those of the gable.
- **Ridges and hips.**
  - A gable ridge at pitch 35° has a dihedral of 70° between face normals. A hip line at 30° has 41°.
  - Points well inside a face agree only with their own face.
  - Points in the blend zone agree with neither, or with both. Either way they fall back to the distance ratio, which is symmetric about the line.
- **Steps between level roofs.** Both normals agree with both planes, so it is distance only, as today.

**Termination.** Bradley and Mangasarian's proof covers a fixed objective over unbounded planes. With M1, a point's compatible set can change when a plane's normal moves across the 15° cone. So the cap of 10 rounds and the "plane labels did not settle" line (`po:37`, `sc:682-683`) remain the guard, and the cap still cannot choose a kit.

### 3.2 M2 (kit decision): a part's size is the area it wins in the label grid

In `build_card` (`sc:692-694`): area = (number of label-grid cells whose winning plane is in the group) × cell². Use the same `label_grid` the roof graph uses (`sc:260-271`). `min_part_m2` stays at 6.

**Reason:** one partition for every decision. The graph already decides edges on won cells, so the size test must not use another one. A plane that wins no cell is not on the roof graph at all. Counting its touched cells is what turned 33 noise points into 5.5 m² (1.1).

M2 alone would make the lid minor (derived: 2.25 m² owned). M1 removes the strip itself. Each rule catches what the other misses:
- M1 misses whatever leaks through noisy normals at high σ.
- M2 misses the extent and wall effect of (d), because a thin strip changes `volume_part` without winning cells.

Neither one is a number change.

### 3.3 M3 (convention): round first, then reduce

`yaw_deg = round(yaw, 2) % 180.0` for axis yaws: flat, gable and hip. `round(yaw, 2) % 360.0` for direction yaws: shed and outshot, whose uphill direction matters.

Then 180.0 cannot be written. rootcause-2's convention gains the shed's [0, 360). `yaw_period` 90 is unchanged.

### 3.4 How a tie between two kits is resolved

By rule, never by a score.
1. **Within a volume** the kit conditions in `volume_part` stay mutually exclusive (`sc:513-530`). A new kit must add a condition that is disjoint from the others. If two kits ever both accept a volume, the part is **kit null with needs_review naming both kits**. The card does not choose.
2. **Across volumes** (a gable and a separate flat or shed): that is not a tie but two parts. When two parts are two readings of one surface, the existing precedent applies. `opposed_sheds` (`sc:640-655`) flags "unseen ridge (gable) or split roof", because "the card cannot tell, so a person decides". The same applies to any future pair rule.
3. **Small parts** never compete with a volume. Under 6 m² of won cells (M2), a group is a minor patch before any kit is tried (`sc:694-696`).

### 3.5 Thresholds and where each comes from

| Number | Value | Source |
|---|---|---|
| compatibility angle α | 15° (`split_deg` = `merge_deg`, `CORE_DEG`) | the same angle that already defines the hypothesis core (`po:310`, `332`). Schnabel's α; CGAL `normal_threshold` 0.9 ≈ 25.8° is an example value, not a default. **No new number** |
| band b | 3 · 1.4826 · MAD, floor 0.02 m | unchanged (rootcause-1 3.5) |
| `min_part_m2` | 6 m² | unchanged. Only the measure changes (won cells) |
| round cap | 10 | unchanged. Runtime bound only |
| DBSCAN `eps` | 1.0 m | unchanged. Schnabel's β (sampling distance) is the contingency in 3.6 and would need its own note |

No number in this note was fitted to a fixture. Section 6's predictions were written before any run.

**Is 15° safe with noise?** This is derived. Section 6 (P3) measures it.

The normal comes from at most 30 neighbours (`po:298`, `max_nn` 30). On the 0.1 m voxel cloud that is a disk of r ≈ 0.36 m, so the per-axis angle error is about σ / (√30 · r/2):

| σ (m) | per-axis error | median angle |
|---|---|---|
| 0.02 | 1.2° | about 1.4° |
| 0.07 | 4.1° | about 4.8° |
| 0.10 | 5.8° | about 6.8° |

At 0.10 m, a lean-to normal reaches the 40° face's 15° cone (10° of the 25° gap) about 4–8 % of the time. Those few points do not win cells and stay under the 2 % extent cut.

At σ 0.15 m the error is about 8.7° per axis, so more points fall back to distance. The noise sweep already allows needs-review at 0.15 m.

The effective radius is the 30-neighbour radius, not `clip(10σ̂, 0.3, 1.2)`: `max_nn` caps it. That is a latent gap in the normal-radius row of plane-detection-open3d.md. It is not changed here.

### 3.6 Why this method and not the alternatives

- **Normal-checked membership with no fallback** (pure Schnabel or CGAL). This brings back the ridge hole that broke attempt 1 (rootcause-1 1.4c).
- **Smaller DBSCAN `eps`** (Schnabel's β of about 0.1–0.2 m). This would cut both strips off at σ ≤ 0.07 m. It is a threshold change, and it splits real faces wherever the cloud has a gap. **Contingency only**: if P4 shows strips still joining after M1, it needs its own note with a sampling-distance measurement.
- **Region growing in plan** (a point joins only through 8-connected cells the plane already owns). This does not help: the strip is already in round 0's region through `eps`.
- **A superstructure rule** (a part inside another part's footprint is not a volume). It would also hide (a) and (b). It is a new rule with a new share threshold and it does not touch (c) or (d). Open item: see 3.7.
- **A third finder** (CGAL Efficient RANSAC, region growing). GPL, never vendored. Still the R3 comparison on Ubuntu.
- **Raising `min_part_m2`, `step_m` or the valley test.** Tuning. The defect is in the labels, not those numbers.

### 3.7 What it will not handle

- **Faces whose normals are within 15° and whose extensions cross inside one of them**, for example a 25° roof meeting a 15° lean-to. Both planes stay compatible, so the strip returns. Contingency: 3.6, β.
- **σ ≥ 0.15 m**: normals are too noisy to decide most points, so the result there is distance-only, as today.
- **Superstructures of 6 m² or more on a volume** (a large flat dormer, a roof terrace). They become their own volume. A containment rule is an open item for a later note.
- **Curved roofs**: still needs-review.

## 4. Tests

The rules are general. None of them names a building.

**Known-good** (must pass after M1–M3; all pass at 05fab10 unless marked):
- G1, G3, G4, G5 and G6, kept.
- B1–B7, kept. That includes the hip at σ 0.10 m (B7, the B11 rule of rootcause-2) and the opposed-shed flag.
- `test_gable_numbers`, `test_hip_and_flat`, `test_gable_with_outshot_and_stepped_flats` and `test_l_plan_is_needs_review` (an L-plan valley stays needs-review).
- The flat yaw convention (rootcause-2 B10) and the gable at σ 0.15 m never two sheds (B12).
- G2 on every fixture and seed. **Outshot seed 2 at σ 0.07 m is known-bad until M1 lands (B15).**
- G7, every row of the noise sweep. **Outshot at σ 0.10 m is known-bad until M1 lands (B15).**
- Steep gables at pitch 50° and 60°, yaw 30°, stay `building.gable` with one ridge.

**Known-bad** (real failures from CI run 49539261877; they must fail on 05fab10 and stay in the suite):
- **B14. A small level plane takes no slope points through its plane's extension** (failures (a) and (b)).
  - Rule: a lid of at most 1.5 m² on a sloped roof stays a minor patch and the kit stays; checked over 5 seeds at σ 0.02 m (B8, and `test_small_patches_are_not_parts`).
  - Finder-level form: no final plane holds a point whose normal is more than `split_deg` off it while another in-band plane is within `split_deg` of that normal.
  - Card-level form (M2): a group's part area is its won cells.
- **B15. A face's extension crossing another face is neither a valley nor part of the face** (failures (c) and (d)).
  - Rule: gable plus lean-to at σ ≤ 0.10 m has no valley edge.
  - The gable's width and cy are within the existing 0.4 m of the fixture, on G2 seeds 0–4 and in the noise sweep.
  - On Ubuntu, the 20-seed sweep at σ ≤ 0.10 m.
- **B16. A stored yaw lies in its range.** Every gable, hip and flat `yaw_deg` is in [0, 180). Every shed and outshot `yaw_deg` is in [0, 360). Checked over G2 and the noise sweep.

Each row goes into `tests/known_bad/README.md` when it is coded. B8 is already there. B14 tightens it with the finder-level form.

## 5. Implementation brief (for the next attempt; not done here)

Do not edit `kit_checkers.py`, `roof_kit.py`, `artifact_gate.py` or `mesh_check.py`.
1. `planes_o3d.py`:
   - M1 in `_assign_nearest` and `_reassign_and_refit`. Pass the per-point normals `normals[nearest]` and `split_deg` from `detect`.
   - Room mode is unchanged.
2. `structure_card.py`:
   - M2 in `build_card` (won cells).
   - M3 at the `yaw_deg` write.
   - Update the `build_card` and module docstrings.
3. Tests: B14–B16. G2 and the noise sweep stay as they are.
4. A settings-log row and the README index rows.
5. Before pushing, read P1–P4 from the Ubuntu data. If P1 or P2 does not hold, the root cause is wrong: stop.

## 6. Run on Ubuntu

The block is at the end of this section. The same block is in the local `HANDOFF.md` under "Run on Ubuntu", which is gitignored. It runs on this branch, writes only to `$HOME/pr3-out`, and changes no repository file. M1 is applied as a diagnostic patch on a copy of the scripts, or at run time, as D4 was in rootcause-2.

**Predictions, fixed before the run:**
- **P1 (chimney, B8 seeds 0–4 and the small-patch fixture, current code).**
  - Wherever the card has a flat, the level plane holds points outside the lid box. Their median |y| is within 0.15 m of 0.715.
  - Its group's touched-cell area is at least 6 m².
  - Its won-cell area is under 6 m² in every case.
- **P2 (outshot, current code: G2 seeds, the noise-sweep cloud, and 20 sweep seeds × 5 σ).**
  - Wherever the kits are wrong or the gable width is more than 0.4 m off, the south 40° face holds points below y = −3.5. Their median y is within 0.3 m of −4.70.
  - Every valley edge's boundary samples have a median y within 0.5 m of −4.70.
  - A card yaw of 180.0 occurs only where the unrounded ridge yaw is at least 179.995.
- **P3 (normals on the outshot, seeds 0–4).** Two figures are printed per σ: the median angle between a point's normal and its true face normal, and the share of lean-to points within 15° of the gable face's normal.
  - The median angle is at most 3° at σ 0.02, and at most 10° at σ 0.10.
  - The lean-to share is at most 10 % at σ ≤ 0.10.
- **P4 (M1 as a diagnostic patch).**
  - The full card suite passes, the four failures included.
  - On the sweep, every row at σ ≤ 0.07 is at least 19/20.
  - The outshot at 0.10 is at least 19/20, with no valley.
  - There is never a wrong kit.

If P1 or P2 fails, the root cause in section 1 is wrong. Stop and send the outputs back. If P4 fails while P3's share is over 10 %, the cause is normal noise and section 3.6's contingency applies. If P4 fails while P3 holds, M1 is incomplete. Stop.

**What the data branch `plane-rootcause-3-data` must confirm, when it exists:**
- per round, the label counts of the level plane and of the south face, as P1 and P2 report them;
- which check accepted the flat in (a) and (b), expected to be the area at `sc:694`;
- the valley edge's position in (c);
- whether "plane labels did not settle" appears.

Its outshot sweep (0.03–0.10, 20 seeds) is compared against the strip-edge table in 1.2.

### The run

Send back `r0.txt`, `diag3.txt`, `r1-m1.txt`, `sweep-m1.txt`, `sweep-m1-table.txt` and `cards-linux.json`, and mark which of P1–P4 held. It takes about 30–60 minutes.

```bash
REPO=${REPO:-$HOME/360-to-mesh-skills}   # your clone of this repository
OUT=$HOME/pr3-out
mkdir -p "$OUT"
cd "$REPO" && git fetch origin && git checkout plane-rootcause-3 && git pull --ff-only
python3.12 -m venv "$HOME/venv-pr3" && . "$HOME/venv-pr3/bin/activate"
pip install -q -r requirements.txt

cat > "$OUT/m1_patch.py" <<'PY'
# M1 as a diagnostic patch: plane-detection-rootcause-3.md section 3.1. Not repository code.
# Appended to a copy of planes_o3d.py, or exec'd into its namespace. A point takes the nearest
# in-band plane whose normal is within CORE_DEG of its own; a point no in-band plane agrees with
# falls back to the nearest in-band plane by |r|/band (today's rule).
_M1_COS = math.cos(math.radians(CORE_DEG))


def _m1_normals(o3d, X, up):
    """Each point takes the normal of its nearest detection point, computed as detect() computes it."""
    det = _detection_cloud(o3d, X, ROOF["voxel"])
    sig = noise_sigma(X, k=20)
    radius = float(np.clip(10.0 * sig, 3.0 * float(ROOF["voxel"]), float(ROOF["r_max"])))
    det.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=30))
    if up is not None:
        det.orient_normals_to_align_with_direction(np.asarray(up, dtype=np.float64))
    pts = np.asarray(det.points, dtype=np.float64)
    nrm = np.asarray(det.normals, dtype=np.float64)
    _d, nn = cKDTree(pts).query(X, k=1)
    return nrm[np.asarray(nn, dtype=np.int64)]


def _m1_assign(X, M, planes):
    if not planes:
        return np.full(len(X), -1, dtype=np.int64)
    ratio = np.column_stack([np.abs(X @ p["n"] + p["d"]) / float(p["band"]) for p in planes])
    agree = np.column_stack([np.abs(M @ p["n"]) >= _M1_COS for p in planes])
    inband = ratio <= 1.0
    comp = inband & agree
    use = np.where(comp.any(axis=1)[:, None],
                   np.where(comp, ratio, np.inf),
                   np.where(inband, ratio, np.inf))
    best = np.argmin(use, axis=1)
    ok = np.isfinite(use[np.arange(len(X)), best])
    return np.where(ok, best, -1).astype(np.int64)


def _reassign_and_refit(o3d, X, planes, up, eps, rounds=LABEL_ROUNDS):
    planes = [dict(p) for p in planes]
    if not planes:
        return [], True
    M = _m1_normals(o3d, X, up)
    lab = None
    settled = False
    for _ in range(int(rounds)):
        new = _m1_assign(X, M, planes)
        if lab is not None and np.array_equal(new, lab):
            settled = True
            break
        lab = new
        for k in range(len(planes)):
            refit = _refit_assigned(o3d, X, np.flatnonzero(lab == k), up, eps)
            if refit is not None:
                planes[k] = refit
    out = []
    for k, p in enumerate(planes):
        if "idx" not in p or len(p["idx"]) < 3:
            continue
        if lab is not None and int(np.count_nonzero(lab == k)) < 3:
            continue
        out.append(p)
    return out, settled
PY

cat > "$OUT/m1_tests.py" <<'PY'
"""Card suite with M1 patched in at run time (plane-detection-rootcause-3.md P4). Writes nothing in the repo."""
import sys
from pathlib import Path

REPO, PATCH = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import planes_o3d as po  # noqa: E402

exec(compile(PATCH.read_text(encoding="utf-8"), str(PATCH), "exec"), po.__dict__)
sys.argv = [sys.argv[0]]
raise SystemExit(T.main())
PY

cat > "$OUT/diag3.py" <<'PY'
"""Diagnostic for docs/research/plane-detection-rootcause-3.md section 6 (P1-P3). Writes nothing in the repo."""
import math
import sys
from pathlib import Path

import numpy as np

REPO, PATCH = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import structure_card as sc  # noqa: E402
import planes_o3d as po  # noqa: E402

O = dict(sc.DEFAULTS)
CELL = O["cell"]
SIGMAS = (0.02, 0.05, 0.07, 0.10, 0.15)
NS = dict(po.__dict__)
exec(compile(PATCH.read_text(encoding="utf-8"), str(PATCH), "exec"), NS)   # P3 reads its normals; po is unchanged
SOUTH_N = np.array([0.0, -math.sin(math.radians(40)), math.cos(math.radians(40))])
LEAN_N = np.array([0.0, -math.sin(math.radians(15)), math.cos(math.radians(15))])


def planes_of(P):
    ground = sc.ground_level(P)
    R = sc.top_points(P, ground, O)
    raw = sc.roof_planes(R, O)
    unsettled = bool(getattr(raw, "labels_unsettled", False))
    return R, sc.merge_coplanar(R, raw, O), unsettled


def boundaries(R, planes):
    lab, lo = sc.label_grid(R, planes, CELL)
    pairs = {}
    for di, dj in ((1, 0), (0, 1)):
        a = lab[: lab.shape[0] - di, : lab.shape[1] - dj]
        b = lab[di:, dj:]
        m = (a >= 0) & (b >= 0) & (a != b)
        for i, j in zip(*np.nonzero(m)):
            k = tuple(sorted((int(a[i, j]), int(b[i, j]))))
            pairs.setdefault(k, []).append((np.array([i + lo[0], j + lo[1]]) + 0.5 + 0.5 * np.array([di, dj])) * CELL)
    return {k: np.array(v) for k, v in pairs.items() if len(v) >= 2}


def group_areas(R, planes, edges):
    lab, _lo = sc.label_grid(R, planes, CELL)
    out = []
    for g in sc.components(range(len(planes)), edges):
        idx = np.concatenate([planes[k][2] for k in g])
        touched = len(np.unique(np.floor(R[idx, :2] / CELL).astype(np.int64), axis=0)) * CELL ** 2
        won = int(np.isin(lab, list(g)).sum()) * CELL ** 2
        out.append((list(g), round(touched, 2), round(won, 2)))
    return out


def chimney_report(tag, P):
    R, planes, unsettled = planes_of(P)
    edges = sc.roof_graph(R, planes, O)
    print(f"{tag}: planes {len(planes)}, edges {[e['type'] for e in edges]}, labels unsettled {unsettled}")
    for k, (n, _d, idx, band) in enumerate(planes):
        Q = R[idx]
        t = sc.tilt_deg(n)
        line = f"  plane {k}: points {len(idx)}, tilt {t:.1f}, band {band:.3f}"
        if t < O["flat_deg"]:
            box = (Q[:, 0] > 0.75) & (Q[:, 0] < 2.45) & (Q[:, 1] > 0.75) & (Q[:, 1] < 2.45)
            far = Q[~box]
            line += f", in lid box {int(box.sum())}, outside {len(far)}"
            if len(far):
                line += (f", outside median |y| {np.median(np.abs(far[:, 1])):.3f}"
                         f", x span {far[:, 0].min():.2f}..{far[:, 0].max():.2f}")
        print(line)
    for g, touched, won in group_areas(R, planes, edges):
        print(f"  group {g}: touched-cell area {touched} m2, won-cell area {won} m2 (min_part_m2 {O['min_part_m2']})")
    c = sc.build_card(P, "b01", O)
    print(f"  card kits {T.kits(c)}, minor {c['minor_patches']}")


def outshot_report(tag, P):
    R, planes, unsettled = planes_of(P)
    edges = sc.roof_graph(R, planes, O)
    bnd = boundaries(R, planes)
    c = sc.build_card(P, "b01", O)
    faces = []
    for k, (n, _d, idx, _band) in enumerate(planes):
        Q = R[idx]
        if 30.0 < sc.tilt_deg(n) < 50.0 and float(Q[:, 1].mean()) < 0.0:
            low = Q[Q[:, 1] < -3.5]
            s = f"south face {k}: points {len(Q)}, below y -3.5: {len(low)}"
            if len(low):
                s += f" (median y {np.median(low[:, 1]):.2f})"
            s += f", smaller extent {po._smaller_extent(Q, n):.2f}"
            faces.append(s)
    valleys = []
    for e in edges:
        if e["type"] == "valley":
            xy = bnd.get((min(e["a"], e["b"]), max(e["a"], e["b"])))
            valleys.append(None if xy is None else round(float(np.median(xy[:, 1])), 2))
    raw_yaw = None
    for e in c["graph"]["edges"]:
        if e["type"] == "ridge":
            line = np.cross(planes[e["a"]][0], planes[e["b"]][0])
            raw_yaw = round(math.degrees(math.atan2(line[1], line[0])) % 180.0, 4)
            break
    gp = next((p["params"] for p in c["parts"] if p["kit"] == "building.gable"), {})
    print(f"{tag}: kits {T.kits(c)}; {'; '.join(faces) or 'no south face'}; valley sample median y {valleys}; "
          f"gable width {gp.get('width')} cy {gp.get('cy')} yaw {gp.get('yaw_deg')} raw ridge yaw {raw_yaw}; "
          f"labels unsettled {unsettled}")


def normal_report(tag, P):
    ground = sc.ground_level(P)
    R = sc.top_points(P, ground, O)
    M = NS["_m1_normals"](po.require_open3d(), R, np.array([0.0, 0.0, 1.0]))
    lean = (np.abs(R[:, 0]) < 4.0) & (R[:, 1] < -3.7) & (R[:, 1] > -6.2)
    face = (np.abs(R[:, 0]) < 4.8) & (R[:, 1] < -0.6) & (R[:, 1] > -3.2)

    def ang(m, n):
        return np.degrees(np.arccos(np.clip(np.abs(m @ n), 0.0, 1.0)))
    a_face = ang(M[face], SOUTH_N)
    a_lean = ang(M[lean], LEAN_N)
    near_face = ang(M[lean], SOUTH_N) <= 15.0
    print(f"{tag}: south face median angle {np.median(a_face):.1f} deg (p95 {np.percentile(a_face, 95):.1f}); "
          f"lean-to median {np.median(a_lean):.1f} (p95 {np.percentile(a_lean, 95):.1f}); "
          f"lean-to points within 15 deg of the face normal {near_face.mean():.1%} of {int(lean.sum())}")


print("== P1 chimney: B8 seeds 0-4 and the small-patch fixture, sigma 0.02")
for s in range(5):
    chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(9000 + s))
    h = T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(9100 + s))
    chimney_report(f"B8 seed {s}", T.scene(h, chim, rng=T._rng(9200 + s)))
chim = T.sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=T._rng(83))
chimney_report("small patch", T.scene(T.house(0, 0, 0, 10, 6, 3.0, 35, rng=T._rng(84)), chim, rng=T._rng(85)))

name, make = T._kit_fixtures()[3][:2]
assert name == "outshot", name
print("== P2 outshot: G2 seeds 0-4")
for s in range(5):
    for k, sigma in enumerate((0.02, 0.07)):
        P = T.scene(*make(T._rng(2300 + s)), rng=T._rng(3300 + 10 * s + k), sigma=sigma)
        outshot_report(f"G2 seed {s} sigma {sigma}", P)
fname, fmake = T._fixture_clouds()[3][:2]
assert fname == "outshot", fname
print("== P2 outshot: the noise-sweep clouds")
for j, sigma in enumerate(SIGMAS):
    P = T.scene(*fmake(np.random.default_rng(1030 + j)), rng=np.random.default_rng(2030 + j), sigma=sigma)
    outshot_report(f"noise sweep sigma {sigma}", P)
print("== P2 outshot: the 20-seed sweep clouds")
for si, sigma in enumerate(SIGMAS):
    for s in range(20):
        P = T.scene(*make(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50300 + 10 * si + s), sigma=sigma)
        outshot_report(f"sweep seed {s} sigma {sigma}", P)
print("== P3 normals on the outshot sweep clouds, seeds 0-4")
for si, sigma in enumerate(SIGMAS):
    for s in range(5):
        P = T.scene(*make(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50300 + 10 * si + s), sigma=sigma)
        normal_report(f"sigma {sigma} seed {s}", P)
PY

rm -rf "$OUT/m1-scripts" && cp -r "$REPO/.claude/skills/360-outline-fit/scripts" "$OUT/m1-scripts"
cat "$OUT/m1_patch.py" >> "$OUT/m1-scripts/planes_o3d.py"

# R0: the card suite as it is (expected: FAILED: 4, the four of CI run 49539261877)
python tests/test_structure_card.py --dump "$OUT/cards-linux.json" 2>&1 | tee "$OUT/r0.txt"
# P1-P3: strips, areas, valleys, raw yaw and normal noise on the current code
python "$OUT/diag3.py" "$REPO" "$OUT/m1_patch.py" 2>&1 | tee "$OUT/diag3.txt"
# P4: M1 patched in at run time, the whole card suite
python "$OUT/m1_tests.py" "$REPO" "$OUT/m1_patch.py" 2>&1 | tee "$OUT/r1-m1.txt"
# P4: M1 on every fixture, sigma and 20 seeds
python tests/plane_finder_sweep.py --finder current --scripts "$OUT/m1-scripts" --seeds 20 --out "$OUT/sweep-m1.json" 2>&1 | tee "$OUT/sweep-m1.txt"
python tests/plane_finder_sweep.py --table "$OUT/sweep-m1.json" 2>&1 | tee "$OUT/sweep-m1-table.txt"
ls -l "$OUT"
```
