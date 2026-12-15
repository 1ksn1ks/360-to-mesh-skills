# Plane finding: third root-cause rewrite (after k-planes failed CI)

Status: method chosen, not implemented. Research only: no finder code and no threshold change on this branch. Section 7 (after the section-6 run) adds M4 and M5 for the two failures M1 exposed and corrects the last bullet of 1.5.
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
- **Hypothesis membership** (`po:338`). It is distance-only too, but k-planes takes only (n, d, band) from each hypothesis (`po:252`). n and d are refit on the normal-checked core (`po:332-337`), so the strip does not reach the plane equations. Only the final labels need the fix. **Corrected in 7.2:** the search also decides which planes exist, through the points it removes from the pool, so `po:338` is a second site of the same defect (M4).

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

## 7. After the section-6 run: the two failures M1 exposed

Written after the Ubuntu verification run (`origin/plane-rootcause-3-verify`, 9ce654d, settings-log row 102) and the prior-art run (`origin/plane-rootcause-3-prior-art`, 94c33ab). Research only: no code, test or threshold change on this branch. Code lines are still at 05fab10. The open-items branch `plane-rootcause-3-openitems` was not on origin when this was written, so none of its numbers are used.

### 7.1 What the runs measured

- With M1, the four CI failures pass. The sweep is 20/20 for every fixture at σ ≤ 0.07, and the outshot at 0.10 is 20/20 with no valley. P1, P2 and P3 held at their stated scope; P4 failed ("M1 is incomplete").
- The M1 suite still prints `FAILED: 2`:
  - **(e)** `test_noise_sweep`: outshot at σ 0.15 gives `['building.gable']` with `needs_review` empty.
  - **(f)** `test_shapes_on_five_seeds`: stepped seed 0 at σ 0.02 gives a flat with yaw 87.0, length 8.251 and width 8.483. The fixture is 8 × 8, so the width is 0.083 m over the 0.4 m limit.
- Open at σ 0.15: outshot sweep seed 14 reads `['building.shed', 'building.shed']`.
- Still open: the 14 `eave_over` misses at σ 0.05, the same seeds in A2, in k-planes and with M1.
- Prior art (94c33ab). None of roofer, City3D, PolyFit or CGAL KSR reproduces the label failures, and none does better on these clouds. The two tools whose segmentation checks normals before a face takes points keep the lean-to as a face of its own: City3D at 0.07 and 0.10, and PolyFit with the Open3D front end. KSR fails both outshot clouds. roofer splits the lean-to only because it is given two footprints.

### 7.2 Root cause of (e): the lean-to never gets a hypothesis

**Measured** (`diag3.txt` on the current code; `r1-m1.txt`).
- Noise-sweep cloud at σ 0.15 (test rng 1034/2034). The south 40° face holds 4336 points. 1474 of them lie below y = −3.5, with median y −5.04, so the face holds the whole lean-to.
- The face's smaller extent is 8.00 m (the true face is 4.44 m). The gable width is 9.267 and cy −1.445. No 15° plane is in the card.
- Sweep seeds 2, 3, 7, 11, 15 and 19 at σ 0.15 show the same pattern: 4333–4391 face points and 1463–1551 below y −3.5. Every other seed there has a lean-to plane: its card is needs-review (a valley), or a gable plus a shed.
- On the current code the noise-sweep card also has "plane labels did not settle" (`diag3.txt`, labels unsettled True). That flag puts the card in `needs_review`, and the 0.15 branch of the test accepts any card with a review flag. With M1 the labels settle, the flag goes, and the same gable-only card fails.

**Why no label rule can fix it.** Neither k-planes nor M1 can give a point to a plane that does not exist. With no lean-to plane, M1's fallback (3.1 step 4) hands every lean-to point inside the face's band to the face, by distance. The refit then tilts the face and widens its MAD band. That takes in more of the lean-to, round after round, until the face holds all of it, as the 1474 points below y −3.5 show.

**Why the lean-to has no plane (derived, `po:330-358`).** The hypothesis search removes members from the pool by distance only:

```python
# planes_o3d.py:338
members = remaining[np.abs(pts[remaining] @ n + d) <= b_p]
# planes_o3d.py:357-358
drop[members] = True
remaining = remaining[~drop[remaining]]
```

1. The south face is drawn before the lean-to, because it has more points. Its members are every pool point within b_p ≈ 3σ of the face plane. At σ 0.15, b_p ≈ 0.45 m.
2. A lean-to point lies 0.438·|y + 4.70| m from the face plane (1.2). So the face takes |y + 4.70| ≤ 0.45 / 0.438 = 1.03 m: y in [−5.73, −3.67], which is 61 % of the lean-to's 3.4 m.
3. That strip is 0.27 m from the eave (y −3.4). DBSCAN (`eps` 1.0) keeps it with the face, and it leaves the pool.
4. What remains of the lean-to is two pieces:
   - y in [−6.5, −5.73], which is 0.80 m in plan and 0.83 m in-plane;
   - y in [−3.67, −3.4], about 0.27 m (`top_points` already dropped y −3.4 to −3.1 under the eave).
5. Both pieces are under `min_edge` 1.0 m. The first lean-to candidate is rejected at `po:352`, and the `break` at `po:353` ends the search.

At σ 0.10 the same steps leave an outer piece of 1.12 m in plan (1.16 m in-plane), which passes. That fits the 20/20 at 0.10 with M1. At 0.15 the outer piece sits on the `min_edge` line, so a seed's noise decides it. That fits 7 of 21 clouds losing the lean-to.

**Does it share the M1 defect? Yes, at a second site.** It is the same defect: points join a plane by distance to an infinite plane, whatever their normal.
- M1 fixed it in the label step (`po:172`).
- The hypothesis search has it at `po:338`.
- Section 1.5 ruled `po:338` out because k-planes only reuses each hypothesis's (n, d, band). **That was wrong.** The search also decides *which* planes exist, through the points it removes from the pool. A face that loses its support to an earlier face's extension never becomes a hypothesis, and no label rule can bring it back.

**A second defect makes it final.** Rootcause-2 section 3.2 chose "a rejected candidate does not end the search". That rule was never implemented: `po:316`, `322`, `335`, `340`, `346`, `349` and `353` are still `break`s at 05fab10. On its own it would not save the lean-to here, because both leftover pieces fail `min_edge` anyway. It matters for the fix: once M4 (7.4) leaves points in the pool, one rejected leftover must not stop the search before a real face is tried.

**The label cap was masking (e) on the current code.** The cap is a runtime bound (3.1). It must not choose a kit. Here it did the opposite: its flag was the only thing that made a wrong card pass. B17 (7.7) closes that gap.

### 7.3 Root cause of (f): the neighbour's walls widen a stepped flat

**Not the finder, and not parallel planes.** The two flats are 3 m apart in height, and no plane's band reaches the other roof, so labels play no part. The verify README already noted that M1 gives the identical card.

**Derived** (`sc:544-562`; fixture `T:468-473`).
- The high flat covers x in [−8, 0]. The low flat covers x in [0.5, 8.5], so the gap is 0.5 m.
- `volume_part` takes facade points from the **whole cloud**: every point with z in (0.4, 1.8) inside the roof box widened by 0.5 m on each side (`sc:551-554`).
- With the 2–98/0.96 box (A1), the high flat's box edge is at x ≈ 0, so the band reaches x < 0.5. The low flat's west wall is at x = 0.5, and about half its points (σ noise) fall inside.
- That is about 4 m of wall against 32 m of the flat's own walls, which is 11 %. That is more than the 5 % the `extent(W, …, 5, 95)` cut leaves out (`sc:557`). So the 95th percentile lands on the neighbour's wall, and the side across the gap becomes ≈ 8.0 + 0.5.
- 8.5 is within `roof_wid + reach` (`sc:561-562`), so it is used as the width. Measured: 8.483.
- The low flat has the same geometry in the other direction (its box reaches x > 0.0 and the high flat's east wall at x = 0). (f) shows only the first flat because the test stops at its first failed assertion.

**Contributing, not the cause: a square's yaw is noise.** An 8 × 8 flat has no unique yaw. `min_area_yaw` then picks 87° from percentile noise, and G2 does not test yaw for squares.

In a frame turned 3°, a wall 8 m long spans 8·sin 3° = 0.42 m across. About a quarter of the wall points sit in that span, so the 5–95 extent grows by about 0.25 m (derived 8.26). That accounts for the length 8.251, and for about half of the width's excess.

Without the neighbour's wall the width would be about 8.26, inside the 0.4 m limit. So this is recorded as a limit (7.6), not fixed.

**Root cause (f).** A facade point is credited to every volume whose box it falls in, not to the volume it belongs to. This is a separate defect from M1, in the card (`sc:551-554`). It also feeds the wall half of (d) (1.2), where the lean-to's side walls fell inside the gable's box.

### 7.4 Method change: M4 and M5 (bounded k-planes, extended)

M1–M3 stay as in section 3. Two additions follow, each the smallest rule that removes one cause.

**M4 (finder, hypothesis search): a hypothesis takes out of the pool only the points that agree with it, and a rejection does not end the search.** In `detect` (`po:330-358`), for a candidate with core-refit (n, d, b_p):
1. In-band: B = {i in pool : |r_i| ≤ b_p}. This is unchanged.
2. Compatible: C = {i ∈ B : |m_i · n| ≥ cos `split_deg`}. This is M1's test, with the same angle and the same normals (`normals[...]`, `po:298-303`).
3. DBSCAN (`eps` unchanged) runs on C, and the best-core cluster S is kept. Before, it ran on B.
4. Blended points: the points of B \ C that lie within r_n of S also join. r_n is the radius the normal estimate really used: min(`radius`, median distance to the 30th detection neighbour), because `max_nn` is 30 (`po:298`; the latent gap noted in 3.5).
   - A point within r_n of the face's support has a normal blended with that support (a ridge, an eave or a step), so it belongs to the face as today.
   - A point further away has its own surface's normal. When that normal disagrees, it belongs to another surface and stays in the pool.
5. Members = S plus the blended points. `min_edge`, `MIN_PLANE_PTS` and the removal from the pool apply to these members, as today.
6. Rejection (rootcause-2 3.2, now required):
   - A rejected candidate is not kept. Its RANSAC inliers leave the pool, and the search goes on.
   - It ends when the pool or RANSAC's best consensus is under `MIN_PLANE_PTS`, or when `MAX_PLANES` planes are kept.
   - Each rejection removes at least `MIN_PLANE_PTS` points, so the search always ends.
7. Room mode is unchanged.

**What M4 does to (e)** (derived). The lean-to strip has normals 25° from the face, so it is not in C. It is 0.27 m or more from the face's support and outside r_n's reach except for a sliver, so it stays in the pool. The lean-to then has its whole 3.4 m of support, it passes `min_edge`, and M1 labels the rest.

At σ 0.15 about 7–11 % of the lean-to's normals fall inside the face's cone (P3). Those few points go with the face, but they do not take the lean-to's support away.

**Prior art.**
- Schnabel, Wahl and Klein 2007 (CGF 26(2), sections 4.3–4.4) count a point in a shape's score and remove it from the pool only when it is within ε **and** its normal is within α. CGAL Shape Detection's `normal_threshold` is the same test (GPL; licence recorded in rootcause-2's prior-art table). M4 adopts that rule for the pool, as M1 adopted it for the labels.
- Their stopping rule is `min_points`, not the first rejection (rootcause-2 3.2).
- In the prior-art run, the tools whose segmentation checks normals (City3D, and PolyFit's Open3D front end) are the ones that keep the lean-to (7.1).
- Nothing is copied. The blended-point rule (step 4) is the one custom piece: none of these tools uses a fallback, because none feeds a k-planes label step afterwards.

**M5 (card, walls): a facade point counts for one volume, the one whose roof is nearest in plan.**
1. In `build_card`, after the volume groups are formed and before `volume_part`, every facade-band point (z in (`wall_band`, `min_roof_h` − 0.2)) gets one owner: the volume whose roof points (its group's `idx`) are nearest in plan.
   - A cKDTree over the volumes' roof XY does this.
   - An exact tie goes to the lower part index.
   - Minor patches are not owners.
2. `volume_part` then uses only its own facade points. The box test `sc:551-554` stays as a second guard.
3. With one volume, nothing changes.

**Prior art.** Nearest-model assignment is the k-planes and Schnabel rule ("a point belongs to the nearest shape") applied to facade points and volumes. roofer and City3D need building footprints as input; roofer split the outshot only because it was given two (7.1). No tool in the prior-art set attributes walls from the cloud alone, so M5 is custom and small.

**What M5 does to (f)** (derived). The low flat's west wall is 0.5 m from the high roof's edge and directly under the low roof, so it is the low flat's. The high flat's side across the gap returns to about 8.0 (8.26 with the 3° yaw), and the low flat's likewise.

### 7.5 Thresholds

| Number | Value | Source |
|---|---|---|
| compatibility angle in M4 | `split_deg` 15° | the same angle as M1 and the hypothesis core (3.5). **No new number** |
| r_n in M4 | min(`radius`, median 30th-neighbour distance) | the neighbourhood the normal estimate already uses (`po:298`, `max_nn` 30). Measured per cloud, not set |
| stopping rule in M4 | `MIN_PLANE_PTS`, `MAX_PLANES` | unchanged (rootcause-2 3.2) |
| M5 | none | nearest roof in plan; the tie goes to the lower index |

Nothing was fitted to a fixture. The predictions in 7.8 were written before any run.

### 7.6 The open items: fix now or needs-review

- **(e): fix now, with M4.** Same defect class as M1, at the second site.
- **(f) stepped-flat width: fix now, with M5.** The square-yaw part is a **limit, flagged, not fixed**: on a near-square flat, a noise-chosen yaw of δ widens a 5–95 wall extent by about (1/4)·L·sin δ. That is 0.25 m at 3° on 8 m, within the 0.4 m tolerance. A fix would need a separate rule for square footprints.
- **Outshot seed 14 at σ 0.15: needs-review, with a justified limit.** At σ 0.15, neither normals nor distance decide most of the lean-to:
  - Normals: P3 measured the face's own p95 normal error at 23–28°, above α = 15°, and 7–11 % of lean-to normals inside the face's cone.
  - Distance: the band (≈ 0.45 m) covers 61 % of the lean-to across the 25° crossing (7.2).
  - 3.7 already scopes M1 to σ ≤ 0.10.
  
  M4 brings back the lean-to's hypothesis, so seed 14 may change, but no prediction is made. If it still gives a wrong kit after M4 and M5, it stays known-bad B19 for a σ ≥ 0.15 note, with P9's fallback shares as its input. No rule is invented for it here.
- **`eave_over` misses at σ 0.05: needs-review, measured first.**
  - Derived: `eave_over` = (roof width − wall width)/2 (`sc:566`, `sc:603`).
  - The fixture builds the lean-to with four walls. Its back wall stands at y −3.1, 0.1 m outside the house's south wall (y −3.0) and under the gable's own eave. It holds about 20 % of the facade points in the gable's box, so the 5th percentile lands on it. That makes the wall width ≈ 6.1, plus the noise spread of a percentile inside a wall cluster (about 0.67σ per side).
  - Expected bias: −(0.05 + 0.03) ≈ −0.08 m at σ 0.05. Measured: −0.10 to −0.13.
  - No plan attribution can separate a wall under a roof's own eave, so M5 does not change this (P8 checks it).
  - A scan cannot see a lean-to's back wall, because it is the house's wall. Whether the fixture should sample it is a fixture-realism question for the owner. It is not changed here, and no tolerance is widened.

### 7.7 Tests

**Known-good** (must pass after M1–M5):
- Everything in section 4's known-good list.
- B14, B15 and B16 (M1–M3).
- G2 stepped on every seed once M5 lands.
- Stepped gap family at σ 0.02, seeds 0–4: two 8 × 8 flats with gaps of 0.0, 0.25 and 1.0 m. Each side is within 0.4 m. Derived: these pass today, because the neighbour wall is either outside the box (1.0), on the shared line (0.0), or inside the 0.4 m (0.25). P7 measures them.

**Known-bad** (real failures; each must fail at 05fab10 with M1 and stays in the suite):
- **B17. A face whose own support is at least `min_edge` wide is found, and the label cap never excuses a card** (failure (e)).
  - Cloud: the noise-sweep outshot at σ 0.15 (rng 1034/2034).
  - Finder form: `detect` keeps a plane within 2° (the G2 pitch tolerance) of the 15° lean-to.
  - Card form: the kits are the expected ones, or the card is needs-review for a reason other than "plane labels did not settle".
  - It fails today (only the cap flag excuses the card) and with M1 (no flag).
- **B18. A facade point counts for one volume** (failure (f)).
  - G2 stepped seed 0 at σ 0.02, plus the gap family at 0.5 m.
  - Every flat side is within 0.4 m, and no volume's wall extent includes another volume's facade points.
- **B19 (Ubuntu sweep row, not CI).** Outshot seed 14 at σ 0.15 gives a wrong kit. This is the regime limit of 7.6.
- **B20 (Ubuntu sweep row, not CI).** `eave_over` misses at σ 0.05 on 14 outshot seeds. Needs-review (7.6).

Each row goes into `tests/known_bad/README.md` when it is coded.

### 7.8 Predictions (fixed before the run)

- **C0 (the diagnostic is today's code).** M4's detect with both switches off gives a card byte-identical to today's on all 21 outshot clouds at σ 0.15. If not, the diagnostic is wrong: stop.
- **C1.** Today's noise-sweep σ 0.15 card is `['building.gable']` with `needs_review` = ["plane labels did not settle"]. With M1 it has the same kits and an empty `needs_review`.
- **P5 (root cause of (e), today's search).** On every one of the 21 clouds whose card today is gable-only:
  - no kept hypothesis is within 2° of 15°;
  - the search ends on a rejection (`min_edge` or `points`);
  - the kept south-face hypothesis has members below y −3.5, with median y within 0.3 m of −4.70.
  
  Wherever today's search keeps a lean-to hypothesis, the card is not gable-only.
- **P6 (M4).** With M1 and M4, on all 21 clouds:
  - a hypothesis within 2° of 15° is kept;
  - the 40° hypotheses' members below y −3.5 are at most 10 % of today's count;
  - no card is gable-only without a review flag. The noise-sweep card is the expected kits or needs-review.
  
  No prediction is made for seed 14.
- **P7 (M5).** Today, on G2 stepped seeds 0–4 at σ 0.02, the side across the gap is 8.40–8.55 for each flat. With M5, every length and width is within 8.0 ± 0.4 at σ 0.02 and 0.07, and that side is at most 8.30. Gap family: today, widths are about 8 + gap for gaps up to 0.5 (8.4 or more only at 0.5), and 8.0 at gap 1.0. With M5, all are within 8.0 ± 0.3.
- **P8 (`eave_over`).** On the 14 miss seeds at σ 0.05, the gable width is 6.10–6.20 today. M1 + M4 + M5 moves `eave_over` by at most 0.02 m. If instead the misses go away, the item closes with M5.
- **P9 (measurement only).** The M1 fallback share (in-band roof points whose normal agrees with no in-band plane) on the outshot, seeds 0–4, per σ. It rises with σ. This is the input for a σ ≥ 0.15 note; there is no pass or fail.
- **P10 (suite and sweep).**
  - Suite with M1 + M4: `FAILED: 1`, the stepped test only.
  - With M1 + M4 + M5: `FAILED: 0`.
  - Sweep with M1 + M4 + M5:
    - every fixture is at least 19/20 at σ ≤ 0.07;
    - the outshot at 0.10 is at least 19/20, with no valley;
    - there is no wrong kit at σ ≤ 0.10;
    - the outshot's expected-kit count at 0.15 is at least today's 3/20.
  - The sweep's own `pass` stays False while the B20 eave misses remain. That is expected.

**Stop rules.**
- If C0 fails, fix the diagnostic first.
- If P5 fails, 7.2 is wrong: stop and send the outputs.
- If P5 holds and P6 fails, M4 is incomplete: stop.
- If P7 fails, 7.3 is wrong: stop.
- If any test that passes in `r1-m1.txt` fails with M1 + M4 + M5, M4 or M5 regresses: stop.

### 7.9 Implementation brief (after P5–P10 hold; not done here)

Do not edit `kit_checkers.py`, `roof_kit.py`, `artifact_gate.py` or `mesh_check.py`.
1. `planes_o3d.py`:
   - M1 in `_assign_nearest` and `_reassign_and_refit` (section 5).
   - M4 in `detect`: compatible members, blended points within r_n, and rejection → drop the inliers and continue.
   - Room mode is unchanged.
2. `structure_card.py`:
   - M2 and M3 (section 5).
   - M5: one facade owner per point in `build_card`, passed to `volume_part` in place of the whole cloud's facade band.
3. Tests: B14–B18. G2 and the noise sweep stay as they are. B19 and B20 are listed in `tests/known_bad/README.md` as Ubuntu sweep rows.
4. A settings-log row and the README index rows.

### 7.10 Run on Ubuntu

It runs on this branch, writes only to `$HOME/pr3-out7`, and changes no repository file. M1 comes from the verify branch's copy of section 6's patch. M4 and M5 are applied as diagnostic patches at run time, or on a copy of the scripts for the sweep. It takes about 60–90 minutes.

Send back `diag4.txt`, `r2-m14.txt`, `r2-m145.txt`, `sweep-m145.txt` and `sweep-m145-table.txt`, and mark which of C0, C1 and P5–P10 held.

```bash
REPO=${REPO:-$HOME/360-to-mesh-skills}   # your clone of this repository
OUT=$HOME/pr3-out7
mkdir -p "$OUT"
cd "$REPO" && git fetch origin && git checkout plane-rootcause-3 && git pull --ff-only
if [ -x "$HOME/venv-pr3/bin/python" ]; then . "$HOME/venv-pr3/bin/activate"; else python3.12 -m venv "$HOME/venv-pr3" && . "$HOME/venv-pr3/bin/activate" && pip install -q -r requirements.txt; fi
git show origin/plane-rootcause-3-verify:docs/research/data/plane-rootcause-3-verify/m1_patch.py > "$OUT/m1_patch.py"

cat > "$OUT/m4_patch.py" <<'PY'
# M4 as a diagnostic patch: plane-detection-rootcause-3.md section 7.4. Not repository code.
# exec'd into planes_o3d's namespace after m1_patch.py. M4_COMPAT: a roof hypothesis takes out of the
# pool only the in-band points whose normal agrees with it, plus the disagreeing in-band points within
# one normal radius of those (blended normals). M4_CONTINUE: a rejected candidate's RANSAC inliers leave
# the pool and the search goes on (rootcause-2 section 3.2). Both False is today's detect (check C0).
M4_COMPAT = True
M4_CONTINUE = True
DETECT_TRACE = []


def _m4_normal_radius(pts, radius):
    """The neighbourhood a normal really used: min(radius, median distance to the 30th neighbour)."""
    k = min(30, len(pts))
    dist, _i = cKDTree(pts).query(pts, k=k)
    dist = np.asarray(dist)
    far = dist[:, -1] if dist.ndim == 2 else dist
    return float(min(float(radius), float(np.median(far))))


def _m4_candidate(o3d, X, pts, normals, nearest, remaining, inl, n, d, up, cos_t, eps, r_n, min_edge,
                  compat, row):
    nrm = normals[inl]
    ok = np.isfinite(nrm).all(1) & (np.abs(nrm @ n) >= cos_t)
    core = inl[ok]
    row["core"] = int(len(core))
    if len(core) < 3:
        return "core", None
    n, d = _fit_svd(pts[core], up)
    row["tilt"] = round(float(np.degrees(np.arccos(min(1.0, abs(float(n[2])))))), 1)
    b_p = max(3.0 * _robust_sigma(pts[core] @ n + d), BAND_FLOOR)
    row["b_p"] = round(float(b_p), 3)
    inband = remaining[np.abs(pts[remaining] @ n + d) <= b_p]
    if compat:
        nb = normals[inband]
        agree = np.isfinite(nb).all(1) & (np.abs(nb @ n) >= cos_t)
        members, other = inband[agree], inband[~agree]
    else:
        members, other = inband, inband[:0]
    if len(members) < 3:
        return "members", None
    if eps:
        labels = np.asarray(_cloud(o3d, pts[members]).cluster_dbscan(
            eps=float(eps), min_points=3, print_progress=False))
        lab = _best_cluster(labels, members, core)
        if lab is None:
            return "dbscan", None
        members = members[labels == lab]
        if len(members) < 3:
            return "dbscan", None
    row["kept_out"] = 0
    if len(other):
        dist, _i = cKDTree(pts[members]).query(pts[other], k=1)
        near = other[np.asarray(dist) <= r_n]
        row["kept_out"] = int(len(other) - len(near))
        members = np.union1d(members, near).astype(np.int64)
    row["members"] = int(len(members))
    row["xyz"] = pts[members]
    n_full = int(np.count_nonzero(
        nearest_isin(nearest, members, len(pts)) & (np.abs(X @ n + d) <= b_p)))
    ext = _smaller_extent(pts[members], n)
    row["extent"] = round(float(ext), 2)
    row["n_full"] = n_full
    if ext < float(min_edge):
        return "min_edge", None
    if n_full < MIN_PLANE_PTS:
        return "points", None
    return "", {"n": np.asarray(n, float), "d": float(d), "members": np.asarray(members, np.int64),
                "b_p": float(b_p)}


def detect(X, mode, split_deg=None, seed=0):
    """Today's detect with M4 (section 7.4) behind M4_COMPAT and M4_CONTINUE. Roof mode only."""
    if mode not in _MODES:
        raise ValueError("mode is 'roof' or 'room'")
    if split_deg is None:
        split_deg = CORE_DEG
    o3d = require_open3d()
    cfg = _MODES[mode]
    X = np.asarray(X, np.float64)
    if len(X) < 3:
        return []
    det = _detection_cloud(o3d, X, cfg["voxel"])
    if len(det.points) < 3:
        return []
    sigma_hat = noise_sigma(X, k=20)
    band0 = max(3.0 * sigma_hat, BAND_FLOOR)
    radius = float(np.clip(10.0 * sigma_hat, 3.0 * float(cfg["voxel"]), float(cfg["r_max"])))
    det.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=30))
    up = None if cfg["up"] is None else np.asarray(cfg["up"], dtype=np.float64)
    if up is not None:
        det.orient_normals_to_align_with_direction(up)
    pts = np.asarray(det.points, dtype=np.float64)
    normals = np.asarray(det.normals, dtype=np.float64)
    if len(pts) < 3 or normals.shape[0] != len(pts):
        return []
    tree = cKDTree(pts)
    _dist, nearest = tree.query(X, k=1)
    nearest = np.asarray(nearest, dtype=np.int64)
    remaining = np.arange(len(pts), dtype=np.int64)
    cos_t = float(np.cos(np.deg2rad(float(split_deg))))
    k_iter = ransac_iterations()
    eps = cfg["eps"]
    compat = bool(M4_COMPAT) and mode == "roof"
    go_on = bool(M4_CONTINUE) and mode == "roof"
    r_n = _m4_normal_radius(pts, radius) if compat else 0.0
    floor = MIN_PLANE_PTS if go_on else 3
    kept, attempts = [], 0
    DETECT_TRACE.clear()
    while len(kept) < MAX_PLANES and len(remaining) >= floor:
        if not go_on and attempts >= MAX_PLANES:
            break
        attempts += 1
        o3d.utility.random.seed(int(seed))
        model, inliers = _cloud(o3d, pts[remaining]).segment_plane(
            float(band0), 3, int(k_iter), probability=1.0)
        inliers = np.asarray(inliers, dtype=np.int64)
        if len(inliers) < floor:
            break
        raw = np.asarray(model, dtype=np.float64).reshape(4)
        scale = float(np.linalg.norm(raw[:3])) or 1.0
        n = raw[:3] / scale
        d = float(raw[3] / scale)
        if up is not None and float(n @ up) < 0.0:
            n = -n
            d = -d
        inl = remaining[inliers]
        row = {"attempt": attempts, "inliers": int(len(inl))}
        why, hyp = _m4_candidate(o3d, X, pts, normals, nearest, remaining, inl, n, d, up, cos_t, eps,
                                 r_n, cfg["min_edge"], compat, row)
        row["verdict"] = why or "kept"
        DETECT_TRACE.append(row)
        drop = np.zeros(len(pts), dtype=bool)
        if hyp is None:
            if not go_on:
                break
            drop[inl] = True
        else:
            kept.append(hyp)
            drop[hyp["members"]] = True
        remaining = remaining[~drop[remaining]]

    if mode == "roof":
        hypotheses = _order_hypotheses(X, kept, nearest, len(pts))
        out, settled = _reassign_and_refit(o3d, X, hypotheses, up, eps)
        unsettled = not settled
    else:
        unsettled = False
        owner = np.full(len(pts), -1, dtype=np.int64)
        for i, p in enumerate(kept):
            owner[p["members"]] = i
        out = []
        for i, p in enumerate(kept):
            take = (owner[nearest] == i) & (np.abs(X @ p["n"] + p["d"]) <= p["b_p"])
            idx = np.flatnonzero(take).astype(np.int64)
            if len(idx) < 3:
                continue
            sigma = _robust_sigma(X[idx] @ p["n"] + p["d"])
            out.append({"n": np.asarray(p["n"], float), "d": float(p["d"]), "idx": idx,
                        "sigma": float(sigma), "band": float(p["b_p"])})
    out.sort(key=lambda p: (round(float(X[p["idx"]].mean(0)[0]), 4),
                            round(float(X[p["idx"]].mean(0)[1]), 4),
                            round(float(X[p["idx"]].mean(0)[2]), 4),
                            -int(len(p["idx"]))))
    flagged = _PlaneList(out)
    flagged.labels_unsettled = bool(unsettled)
    return flagged
PY

cat > "$OUT/m5_patch.py" <<'PY'
# M5 as a diagnostic patch: plane-detection-rootcause-3.md section 7.4. Not repository code.
# exec'd into structure_card's namespace. A facade-band point counts only for the volume whose roof
# points are nearest in plan; volume_part is otherwise unchanged. One volume: nothing changes.
from scipy.spatial import cKDTree as _m5_tree

_m5_volume_part = volume_part


def _m5_volumes(R, planes, edges, o):
    vols = []
    for group in components(range(len(planes)), edges):
        idx = np.concatenate([planes[k][2] for k in group])
        area = len(np.unique(np.floor(R[idx, :2] / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
        if area >= o["min_part_m2"]:
            vols.append((sorted(int(k) for k in group), idx))
    return vols


def volume_part(pid, R, P, planes, group, edges, ground, o):
    vols = _m5_volumes(R, planes, edges, o)
    mine = [i for i, (g, _idx) in enumerate(vols) if g == sorted(int(k) for k in group)]
    if len(vols) > 1 and mine:
        band = (P[:, 2] > ground + o["wall_band"]) & (P[:, 2] < ground + o["min_roof_h"] - 0.2)
        rows = np.flatnonzero(band)
        xy = np.concatenate([R[idx, :2] for _g, idx in vols])
        who = np.concatenate([np.full(len(idx), i) for i, (_g, idx) in enumerate(vols)])
        _d, nn = _m5_tree(xy).query(P[rows, :2], k=1)
        keep = np.ones(len(P), dtype=bool)
        keep[rows[who[np.asarray(nn)] != mine[0]]] = False
        P = P[keep]
    return _m5_volume_part(pid, R, P, planes, group, edges, ground, o)
PY

cat > "$OUT/m45_tests.py" <<'PY'
"""Card suite with M1 and M4, and M5 when the third argument is m5 (section 7.10). Writes nothing in the repo."""
import sys
from pathlib import Path

REPO, OUT = Path(sys.argv[1]), Path(sys.argv[2])
WITH_M5 = len(sys.argv) > 3 and sys.argv[3] == "m5"
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import structure_card as sc  # noqa: E402
import planes_o3d as po  # noqa: E402

for name in ("m1_patch.py", "m4_patch.py"):
    exec(compile((OUT / name).read_text(encoding="utf-8"), name, "exec"), po.__dict__)
if WITH_M5:
    exec(compile((OUT / "m5_patch.py").read_text(encoding="utf-8"), "m5_patch.py", "exec"), sc.__dict__)
sys.argv = [sys.argv[0]]
raise SystemExit(T.main())
PY

cat > "$OUT/diag4.py" <<'PY'
"""Diagnostic for plane-detection-rootcause-3.md section 7 (C0, C1, P5-P9). Writes nothing in the repo."""
import sys
from pathlib import Path

import numpy as np

REPO, OUT = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import structure_card as sc  # noqa: E402
import planes_o3d as po  # noqa: E402


def load(name, ns):
    path = OUT / name
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)


ORIG = (po.detect, po._reassign_and_refit, sc.volume_part)
load("m1_patch.py", po.__dict__)
M1 = po._reassign_and_refit
load("m4_patch.py", po.__dict__)
M4 = po.detect
load("m5_patch.py", sc.__dict__)
M5 = sc.volume_part
O = dict(sc.DEFAULTS)
SIGMAS = (0.02, 0.05, 0.07, 0.10, 0.15)


def use(v):
    """today, m4off (M4 code, both switches off), m1, m14, m145, m5 (today plus M5)."""
    po.detect = M4 if v in ("m4off", "m14", "m145") else ORIG[0]
    po._reassign_and_refit = M1 if v in ("m1", "m14", "m145") else ORIG[1]
    po.M4_COMPAT = po.M4_CONTINUE = v != "m4off"
    sc.volume_part = M5 if v in ("m5", "m145") else ORIG[2]


def card(P, v):
    use(v)
    return T.card_of(P)


def show_parts(c):
    for p in c["parts"]:
        q = p["params"]
        print("    %s cx %s cy %s yaw %s L %s W %s eave %s roofW %s" % (
            p["kit"], q.get("cx"), q.get("cy"), q.get("yaw_deg"), q.get("length"), q.get("width"),
            q.get("eave_over"), p["fit"].get("roof_width")))


def lean_to_kept():
    return any(r["verdict"] == "kept" and r.get("tilt") is not None and abs(r["tilt"] - 15.0) <= 2.0
               for r in po.DETECT_TRACE)


def show_trace(tag):
    for r in po.DETECT_TRACE:
        low = ""
        xyz = r.get("xyz")
        if xyz is not None:
            below = xyz[:, 1] < -3.5
            med = round(float(np.median(xyz[below, 1])), 2) if below.any() else None
            low = "; members below y -3.5: %d (median y %s)" % (int(below.sum()), med)
        print("   %s #%d tilt %s inliers %d core %s b_p %s members %s kept_out %s extent %s n_full %s -> %s%s" % (
            tag, r["attempt"], r.get("tilt"), r["inliers"], r.get("core"), r.get("b_p"), r.get("members"),
            r.get("kept_out"), r.get("extent"), r.get("n_full"), r["verdict"], low))


OUT_FIX = T._fixture_clouds()[3][1]
OUT_KIT = T._kit_fixtures()[3][1]
STEP_KIT = T._kit_fixtures()[4][1]

print("== C0, C1, P5, P6: outshot at sigma 0.15 (noise-sweep cloud, sweep seeds 0-19)")
clouds = [("noise sweep 0.15", T.scene(*OUT_FIX(np.random.default_rng(1034)),
                                       rng=np.random.default_rng(2034), sigma=0.15))]
clouds += [("sweep seed %d 0.15" % s, T.scene(*OUT_KIT(np.random.default_rng(10300 + s)),
                                              rng=np.random.default_rng(50340 + s), sigma=0.15))
           for s in range(20)]
for tag, P in clouds:
    today = card(P, "today")
    off = card(P, "m4off")
    print("%s: C0 same card %s" % (tag, T._card_bytes(today) == T._card_bytes(off)))
    print("  today kits %s needs_review %s lean-to kept %s" % (T.kits(today), today["needs_review"], lean_to_kept()))
    show_trace("today")
    m1 = card(P, "m1")
    print("  M1 kits %s needs_review %s" % (T.kits(m1), m1["needs_review"]))
    m14 = card(P, "m14")
    print("  M1+M4 kits %s needs_review %s lean-to kept %s" % (T.kits(m14), m14["needs_review"], lean_to_kept()))
    show_trace("m14")
    m145 = card(P, "m145")
    print("  M1+M4+M5 kits %s needs_review %s" % (T.kits(m145), m145["needs_review"]))
    show_parts(m145)

print("== P7: stepped flats, G2 seeds 0-4")
for s in range(5):
    for k, sigma in enumerate((0.02, 0.07)):
        P = T.scene(*STEP_KIT(T._rng(2400 + s)), rng=T._rng(3400 + 10 * s + k), sigma=sigma)
        for v in ("today", "m5", "m145"):
            c = card(P, v)
            print("stepped seed %d sigma %.2f %s: kits %s" % (s, sigma, v, T.kits(c)))
            show_parts(c)

print("== P7: gap family, sigma 0.02, seeds 0-4")
for gi, gap in enumerate((0.0, 0.25, 0.5, 1.0)):
    for s in range(5):
        vols = (T.house(-4, 0, 0, 8, 8, 6.0, 0, kind="flat", rng=T._rng(7000 + 10 * gi + s)),
                T.house(4 + gap, 0, 0, 8, 8, 3.0, 0, kind="flat", rng=T._rng(7100 + 10 * gi + s)))
        P = T.scene(*vols, rng=T._rng(7200 + 10 * gi + s), sigma=0.02)
        for v in ("today", "m5"):
            c = card(P, v)
            print("gap %.2f seed %d %s: kits %s" % (gap, s, v, T.kits(c)))
            show_parts(c)

print("== P8: eave_over, outshot sweep sigma 0.05, seeds 0-19")
for s in range(20):
    P = T.scene(*OUT_KIT(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50310 + s), sigma=0.05)
    for v in ("today", "m145"):
        c = card(P, v)
        for p in c["parts"]:
            if p["kit"] == "building.gable":
                q = p["params"]
                print("seed %d %s: eave_over %s width %s roof_width %s" % (
                    s, v, q.get("eave_over"), q.get("width"), p["fit"].get("roof_width")))

print("== P9: M1 fallback share with M1+M4, outshot sweep seeds 0-4")
o3d = po.require_open3d()
up = np.asarray(po.ROOF["up"], float)
for si, sigma in enumerate(SIGMAS):
    shares = []
    for s in range(5):
        P = T.scene(*OUT_KIT(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50300 + 10 * si + s),
                    sigma=sigma)
        use("m14")
        R = sc.top_points(P, sc.ground_level(P), O)
        planes = sc.roof_planes(R, O)
        if not planes:
            shares.append(None)
            continue
        M = po._m1_normals(o3d, R, up)
        inband = np.column_stack([np.abs(R @ p[0] + p[1]) <= p[3] for p in planes])
        agree = np.column_stack([np.abs(M @ p[0]) >= po._M1_COS for p in planes])
        fallback = inband.any(1) & ~(inband & agree).any(1)
        shares.append(round(100.0 * float(fallback.sum()) / max(1, int(inband.any(1).sum())), 1))
    print("sigma %.2f: fallback share %% of in-band roof points, seeds 0-4: %s" % (sigma, shares))
PY

rm -rf "$OUT/m145-scripts" && cp -r "$REPO/.claude/skills/360-outline-fit/scripts" "$OUT/m145-scripts"
cat "$OUT/m1_patch.py" "$OUT/m4_patch.py" >> "$OUT/m145-scripts/planes_o3d.py"
cat "$OUT/m5_patch.py" >> "$OUT/m145-scripts/structure_card.py"

# C0, C1, P5-P9: traces, cards and measurements
python "$OUT/diag4.py" "$REPO" "$OUT" 2>&1 | tee "$OUT/diag4.txt"
# P10: the card suite with M1+M4, then with M1+M4+M5
python "$OUT/m45_tests.py" "$REPO" "$OUT" 2>&1 | tee "$OUT/r2-m14.txt"
python "$OUT/m45_tests.py" "$REPO" "$OUT" m5 2>&1 | tee "$OUT/r2-m145.txt"
# P10: the 20-seed sweep with M1+M4+M5
python tests/plane_finder_sweep.py --finder current --scripts "$OUT/m145-scripts" --seeds 20 --out "$OUT/sweep-m145.json" 2>&1 | tee "$OUT/sweep-m145.txt"
python tests/plane_finder_sweep.py --table "$OUT/sweep-m145.json" 2>&1 | tee "$OUT/sweep-m145-table.txt"
ls -l "$OUT"
```
