# Plane finding: second root-cause rewrite (after A2 failed)

Status: the Ubuntu diagnostic has run. D1, the overreach gap and D4 held. D2's trace and D5 did not hold, so sections 3.2 and 3.3 are not implemented. The flat convention (1.1) and the reassign-and-refit loop (3.1) are in the finder. No threshold was changed. CI run 49539261877 then failed four structure-card tests. No third change. Measurements are in "Ubuntu results".

Why this note exists: AGENTS.md says that after two failed fix attempts, stop and redo the root cause. The plane-finding fixes have now failed twice:
- A1 + the old `detect_planar_patches` finder (CI runs 49525431199, 49525418836);
- A2, seeded Open3D `segment_plane` (512e1ce, CI run 49527839864).

[plane-detection-rootcause.md](plane-detection-rootcause.md) section 1.0 records what A2 measured. This note explains why, failure by failure.

Code read at 8cab892 (branch `card-shell-impl`, PR #23). Line numbers are at that commit:
- `.claude/skills/360-outline-fit/scripts/structure_card.py` (written `sc` below);
- `.claude/skills/360-outline-fit/scripts/planes_o3d.py` (`po`);
- `tests/test_structure_card.py` (`T`).

Labels used in this note: "measured" means a value printed by CI and quoted in section 1.0 of the first note. "Derived" means geometry from the code. "Inferred" means not yet measured: section 6 measures it.

## 0. What A2 did not test

Each looping test stops at its first failing case, so under A2 these cases never ran. They are **unknown**, not known-good:
- G2 (`T:496-506`, loop order shape → seed → σ): the flat failed at seed 0, so the flat seeds 1–4, the outshot and the stepped flats never ran.
- The noise sweep (`T:426-440`, loop order shape → σ): the gable failed at σ = 0.15 m, so the hip, flat, outshot and stepped rows never ran.
- B7 (`T:583-597`, loop order seed → σ): failed at seed 0, σ = 0.10 m, so seeds 1–4 never ran.

The R2 sweep in section 6 runs every one of them.

## 1. Root cause

### 1.1 Failure (a): flat yaw 100 instead of 10. A convention gap, not a finder bug

**Measured.** G2 flat, seed 0, σ = 0.02 m. Every job wrote `yaw_deg` 100, `length` 7.036, `width` 9.022. The fixture is yaw 10, 9 × 7 m (`T:459-461`).

**The code.**
- The flat branch takes its yaw from `min_area_yaw` (`sc:457-459`).
- `min_area_yaw` (`sc:433-442`) scans yaw 0..179 on a 1° grid. It keeps a yaw only when its 2–98 box area is **strictly** smaller than the best so far (`sc:440`).
- `length` is then the extent along `yaw` and `width` the extent across it (`sc:484-488`, `sc:500-501`).

**Derived.** The rectangle (L, W, ψ) is the same as (W, L, ψ + 90°). Its box area at ψ and at ψ + 90° is equal up to sampling noise. So the scan's answer for a non-square flat is decided by 2 cm of noise between two equal minima. Nothing in the card says which side is the "length", so the yaw is defined only up to 90°.

The card is not geometrically wrong: yaw 100 with length 7.036 and width 9.022 is the fixture's rectangle. What the code lacks is a **canonical form**. The test assumes one without saying so: length is the longer side and yaw is its direction (`T:487-489` checks yaw mod 180 and compares length with the 9 m side).

Gable, hip and shed do not have this gap:
- gable and hip take their yaw from the ridge line (`sc:476-478`);
- a shed takes its yaw from the uphill direction (`sc:467-468`).

**Not OS-dependent.** All three jobs wrote the same card. `min_area_yaw` runs in NumPy on the plane points, and the flat's points do not depend on RANSAC draws.

**How the established tools handle it** (read in their own sources; section 2):
- OpenCV `minAreaRect` (4.x, `rotcalipers.cpp`) returns `size.width` and `size.height` in hull-edge order, not longest first, with the angle in [−90, 0). Callers must sort width and height themselves. OpenCV's own bug tracker (issue 3735) notes that the angle alone does not give an object's orientation without the size.
- Shapely `oriented_envelope` / `minimum_rotated_rectangle` returns only a polygon: no angle and no length. The convention is left to the caller.
- Open3D `OrientedBoundingBox::CreateFromPoints` canonicalises. It swaps the eigenvector columns so the eigenvalues are in descending order (largest spread first) and forces a right-handed frame.
- Freeman & Shapira 1975: the minimum-area rectangle has one side on a convex-hull edge, so two orientations 90° apart describe it equally well.

**Root cause (a):** `volume_part` has no canonical (length, width, yaw) for `building.flat`. A tie between two equal areas is broken by noise. Also, the `min_area_yaw` docstring (`sc:434`) says "rotating calipers over the hull directions", but the code is a 1° grid over every direction. The docstring needs fixing.

**Fix rule (convention, not tuning):** after `min_area_yaw`, if the width across the yaw is larger than the length along it, swap them and add 90° to the yaw. Then reduce the yaw to [0, 180). Open3D's ordering is the precedent: the longest axis comes first.

A square has no unique yaw. When |L − W| is at most the card's own length tolerance (`card_check` `len_m` 0.6 m), the card records `fit.yaw_period = 90`. G5 and the tests then compare that yaw mod 90. The fixture test already skips yaw on near-squares (`T:487`).

The flat kit builds the same box from either form, so the built model does not change.

### 1.2 Failures (b) and (c): the shared boundary moves into the later plane, so a ridge reads as a step

**Measured.**
- (b) Hip, B7, seed 0, σ = 0.10 m:
  - Linux and Blender: edges `['step']`, kits two sheds.
  - Windows: edges `step, step, ridge, step, hip`, kits shed + needs-review.
  - σ ≤ 0.07 m passes.
- (c) Gable, noise sweep, σ = 0.15 m: two sheds on every job. The old finder passed this case.

**The code path.**
1. `po.detect` is sequential. Each kept plane takes **every remaining point within its band b_p, by distance only** (`po:216-217`). Those points are then removed from the pool (`po:235-237`). The full-cloud labels are exclusive too: each point takes the single plane that owns its nearest detection point (`po:239-244`).
2. `sc.label_grid` gives each 0.5 m cell the label most of its points carry (`sc:252-263`). A boundary sample sits at the midpoint of the edge between two differently labelled cells (`sc:299`).
3. `sc.edge_type` calls the pair a **step** when the median |z_a − z_b| of the two plane equations at those samples is above `step_m` = 0.35 m (`sc:270`).
4. A step does not join volumes (`sc:392`). One sloped plane alone is a shed (`sc:464-465`).
5. The only rescue is `ridge_pairs`/`ridge_ok` (`sc:313-347`). It takes each plane's top 5 % of points by height (`sc:342`) and asks that both plane equations agree there within 0.4 m (`sc:345`).

**Derived: the overreach.** Let plane A be kept first and B be its neighbour. A point of B at plan distance x from the A∩B line lies at perpendicular distance x·|Δg|·cos θ_A from plane A. Here:
- Δg is the difference of the two planes' height gradients;
- θ_A is A's tilt.

A takes every such point out to its band b_p. So A's labels reach a strip of width

  x₀ = b_p / (|Δg| · cos θ_A)

into B. That strip is connected to A, so DBSCAN keeps it (`po:220-228`). The cell vote moves the labelled boundary to x₀, and the two plane equations differ there by

  gap = |Δg| · x₀ = **b_p / cos θ_A** ≈ **3σ / cos θ_A**

This does not depend on the dihedral angle: a ridge and a hip give the same gap. The boundary moves in one direction only, toward the plane found later.

The old finder did not do this. At bd41ba3, `planes_o3d.py:226-229` gave every point to the **nearest** plane within its band (`owner = dist.argmin(1)`). That keeps the boundary on the line, and the old finder passed (c). A2 replaced that step with first-come, exclusive membership. So A2 removed a correct step together with the wrong detector: the nearest-plane rule was not the fault in the first two attempts.

| σ (m) | b_p ≈ 3σ | gap, θ = 30° (hip) | gap, θ = 35° (gable) | vs `step_m` 0.35 |
|---|---|---|---|---|
| 0.02 | 0.06 | 0.07 | 0.07 | far below |
| 0.05 | 0.15 | 0.17 | 0.18 | below |
| 0.07 | 0.21 | 0.24 | 0.26 | below: passes, as measured |
| 0.10 | 0.30 | **0.346** | 0.366 | **at the threshold** |
| 0.15 | 0.45 | 0.52 | **0.55** | far above: always a step |

The step fires when σ > 0.35·cos θ / 3: 0.101 m at 30° and 0.096 m at 35°.

**Why the rescue fails.** B lost its top strip of width x₀ to A, so B's top 5 % of points lie about x₀ from the ridge line. There the two plane equations differ by about b_p / cos θ_A again:
- 0.55 m at σ = 0.15 m and 35°, above `ridge_ok`'s 0.4 m. So (c) stays two sheds.
- 0.35–0.37 m at σ = 0.10 m, so a rescue at 0.10 m is a coin toss.

**The signature matches all three measurements:**
- (c) sits far above the threshold. Every OS gives the same two sheds, whichever RANSAC draws it got.
- (b) sits on the threshold. Each OS draws different hypotheses (`std::uniform_int_distribution` is library-defined; first note, section 1.2), so it keeps the planes in a different order. Which boundary moves, and whether it crosses 0.35 m, differs between operating systems. That is the Linux/Windows split.
- σ ≤ 0.07 m passes everywhere.

**Where the noise sweep stops.** The noise sweep fails at line 434 (`_no_wrong_kit`): "shed" is not an allowed kit. That check runs before the needs-review alternative at line 440. So it is not known whether `opposed_sheds` (`sc:558-573`) flagged the pair. Section 6 prints `needs_review`. Either way, a visible ridge must not become two sheds. Opposed sheds are the fallback for an **unseen** ridge (`T:246-252`).

**Root cause (b, c).** The step test assumes the labelled boundary lies on the plane intersection. Greedy, exclusive, distance-only membership breaks that assumption: it shifts the boundary by b_p/(|Δg| cos θ). That turns a noise-proportional quantity into a height gap, and the gap is compared with a fixed 0.35 m. The threshold is not wrong. Membership is.

### 1.3 Failure (b), second part: one rejected candidate ends the whole search (inferred)

On Linux, the hip produced one edge and two sheds. The two hip ends do not appear in the graph: there are no hip edges, and two triangles would add edges. Every rejection in `po.detect` is a `break`, not a skip: `po:200-201`, `213-214`, `218-219`, `224-225`, `227-228` and `231-232`. So the first candidate that fails the core, DBSCAN, `min_edge` or point checks stops the search, and every plane after it is lost.

This is a plausible candidate on a hip. A2 left its numbers unchanged (σ = 0.10 m, b0 ≈ 0.3 m). After the two main faces are removed, the remaining points of both hip-end eaves lie in one level band about 0.5 m wide. That band can out-poll one hip-end triangle, which has lost about a 0.4 m strip along each hip line to the overreach (1.2). A level candidate on 30° slopes has almost no normal-compatible core, so it is rejected, and `break` ends the loop. Windows drew other hypotheses and kept four planes.

This is **inferred**: the CI log does not list the planes. Section 6 (D2) traces every candidate and prints its inliers and smaller extent, and which check stopped the loop. Either way, a search that a single bad candidate can end depends on the order, and so on the OS. That is a defect on its own.

**Not held.** The D2 trace kept both hip ends: four planes, tilts about 30°, smaller extents about 4 m and 6 m. A fifth RANSAC call was a 24-point leftover. The search did not stop on a rejected candidate. Section 3.2 is not implemented.

### 1.4 A latent fault the fixtures do not reach: grid quantisation on steep roofs

Even with the boundary exactly on the line, its samples sit on cell edges. For an intersection line at plan angle φ, a cell-edge midpoint can be up to

  q(φ) = cell · (|cos φ| + |sin φ|) / 2

from the line: 0.25 m when the line is along a grid axis, 0.354 m at 45°. The height gap there is |Δg|·q. For a gable, |Δg| = 2 tan θ, so a median offset of about q/2 at yaw 30° gives:
- 0.41 m at 50°
- 0.59 m at 60°

Both are above `step_m`. B6 passes at 50° only because its ridge lies on a cell edge (yaw 0, centred at the origin). This is **derived, not measured**. Section 6 (D5) checks it.

**Not held.** D5 stayed `building.gable` with one ridge at pitch 50° and 60°, yaw 30°, σ 0.02 m, on all five seeds. Section 3.3 is not implemented. Those gables stay known-good.

## 2. Prior art

Licences were read from each project's own LICENSE file on 2026-12-15, unless marked otherwise.

| Source | Link | Licence (as read) | What it does | What we take |
|---|---|---|---|---|
| OpenCV `minAreaRect` (`modules/imgproc/src/rotcalipers.cpp`) | https://github.com/opencv/opencv | Apache-2.0 (`LICENSE`, 4.x) | rotating calipers; width and height in hull-edge order; angle in [−90, 0) | the known pitfall: the orientation needs a size convention. Code copied: no |
| Shapely `oriented_envelope` / `minimum_rotated_rectangle`, on GEOS | https://github.com/shapely/shapely ; https://github.com/libgeos/geos | BSD-3-Clause (`LICENSE.txt`); GEOS LGPL-2.1 (`COPYING`) | returns a polygon only | confirms the convention belongs to the caller. Not used |
| Open3D `OrientedBoundingBox::CreateFromPoints` (`cpp/open3d/geometry/BoundingVolume.cpp`) | https://github.com/isl-org/Open3D | MIT (`LICENSE`) | eigenvectors in descending eigenvalue order, right-handed frame | the canonical form: longest first (1.1). Open3D is already a dependency |
| Freeman & Shapira 1975, "Determining the minimum-area encasing rectangle for an arbitrary closed curve", CACM 18(7):409–413 | — | journal paper | the minimum-area rectangle has a side on a hull edge | why the yaw is defined only up to 90° |
| Schnabel, Wahl & Klein 2007, "Efficient RANSAC for point-cloud shape detection", CGF 26(2); CGAL Shape Detection manual (6.2.1) | https://doc.cgal.org/latest/Shape_detection/index.html ; https://github.com/CGAL/cgal | GPL-3.0-or-later (CGAL package `license.txt`, first note) | an inlier is within `epsilon` **and** its normal agrees (`normal_threshold`, e.g. 0.9); keeps the largest connected cluster; ends on `min_points`, not on the first rejection | the stopping rule (3.2); "a rejection is not an end". Comparison only on Ubuntu (R3). Never vendored |
| Bradley & Mangasarian 2000, "k-Plane Clustering", J. Global Optimization 16(1):23–32, doi 10.1023/A:1008324625522 | — | journal paper | alternates: each point to its nearest plane, each plane refit by the smallest eigenvector; finite termination | the re-estimation loop (3.1), and that it terminates |
| Isack & Boykov 2012, "Energy-based geometric multi-model fitting" (PEARL), IJCV 97(2):123–147 | https://link.springer.com/doi/10.1007/s11263-011-0474-7 | journal paper (abstract read; the full text host was unreachable) | "generalizations of RANSAC greedily search for models with most inliers … ignoring overall classification of points"; propose → label → re-estimate | the diagnosis of 1.2 (greedy, exclusive labels) and the "hypotheses first, labels second" structure. The smoothness term is not taken (3.4) |
| Oude Elberink & Vosselman 2009, Sensors 9(8):6101–6118 | https://www.mdpi.com/1424-8220/9/8/6101 | CC BY 3.0 (MDPI page footer; read second-hand by the fetch, recheck before quoting) | roof topology graph with intersection-line and height-jump edges; 0.20 m growing acceptance height | the edge vocabulary. The readable text gives **no** numeric step-versus-intersection rule, so no number is taken from it |
| Verma, Kumar & Hsu 2006 (CVPR); Xiong, Oude Elberink & Vosselman 2014 (ISPRS J. 93) | — | papers | roof topology graph; graph errors from segmentation errors | already the design of `sc.roof_graph`. Xiong 2014: a wrong segment boundary gives a wrong edge, which is the failure in 1.2 |
| City3D, PolyFit, roofer (3DBAG) | https://github.com/tudelft3d/City3D ; https://github.com/LiangliangNan/PolyFit ; https://github.com/3DBAG/roofer | GPL-3.0 (each `LICENSE`) | reconstruct from detected planes | considered. They start after plane detection, and GPL code cannot enter this MIT repo. Not used |

No code was copied from any source.

## 3. Method (one method: hypotheses first, labels second)

Name: **sequential RANSAC hypotheses + k-planes label re-estimation**, plus the flat convention of 1.1. Sections 3.2 and 3.3 were predictions. The Ubuntu run did not hold them, so they are not part of the method.

### 3.1 Labels by nearest plane, refit, repeat (fixes 1.2)

Keep A2's hypothesis stage: seeded `segment_plane`, probability 1, k = 36,840, normal-checked core, SVD refit, band b_p. Then:
1. **Hypotheses only.** During the search a kept plane removes its points from the **sampling pool**, so later hypotheses come from new points. That removal is no longer its final membership.
2. **Assign** (E-step). Every roof point (full cloud R) is a candidate for each kept plane with |r| ≤ b_p. It takes the candidate with the smallest |r| / b_p. An exact tie goes to the lower plane index, using the existing stable order (`po:251-254`). A point with no candidate is unassigned, as today. Normals are not used here: blended ridge normals are the reason (first note, 1.4c). Near the line, distance is symmetric, so the label boundary stays on the line with no shift in either direction.
3. **Refit** (M-step). For each plane: SVD on its assigned points, then b_p = max(3 · 1.4826 · MAD, 0.02 m). DBSCAN (`eps` unchanged) keeps the component with the most points.
4. Repeat 2–3 until no label changes. Bradley & Mangasarian prove this terminates. **Cap 10 rounds.** The cap bounds runtime only: reaching it adds the needs_review line "plane labels did not settle", so the cap can never pick a kit by itself.

After the loop, the output is the same `{n, d, idx, sigma, band}` as today. `roof_planes`, `drop_under`, `absorb_on_larger` and `merge_coplanar` stay unchanged.

### 3.2 A rejected candidate does not end the search (not held; not implemented)

A candidate that fails the core, DBSCAN, `min_edge` or point checks is **not kept**. Its RANSAC inliers leave the sampling pool, and the loop goes on. The loop ends when:
- the pool holds fewer than `MIN_PLANE_PTS` points, or
- RANSAC's best consensus is under `MIN_PLANE_PTS`, or
- `max_planes` planes are kept.

This is the CGAL / Schnabel stopping rule (`min_points`). Each rejection removes at least 3 points, so the loop always ends. No new number.

### 3.3 Edge test aware of the grid (not held; not implemented; `step_m` stays)

  step  ⇔  median |z_a − z_b| over the boundary samples > step_m + |Δg| · q(φ)

where q(φ) = cell · (|cos φ| + |sin φ|) / 2 and φ is the plan direction of the planes' intersection line.
- For level or parallel planes, |Δg| ≈ 0 and the rule is exactly today's `step_m`.
- The added term is the largest height gap that grid placement alone can produce at a true intersection (1.4). It is geometry, not a fit to a test.
- `ridge_ok` and its 0.4 m stay unchanged. After 3.1 both planes reach the line, so the top-point gap is about |Δg| times the spread of the top points, not b_p / cos θ.

Real steps must stay steps. Check on the outshot fixture (`T:136-138`):
- The gable face (40°) and the shed (15°) both slope in y, so φ = 0, |Δg| = 0.839 − 0.268 = 0.571 and q = 0.25 m.
- Tolerance: 0.35 + 0.571 × 0.25 = **0.49 m**.
- Their boundary is at y ≈ −3.5 m, where the plane equations give 3.58 m and 2.90 m: a **0.69 m** gap. Still a step.
- Stepped flats: 3 m against 0.35 m. Still a step.

### 3.4 Why this method, and not the alternatives

- **Normal-checked membership for every point** (Schnabel / CGAL inlier rule). This stops the overreach, but it leaves the blended-normal band at a ridge unassigned. That hole puts the boundary off the line again, and it was the cause of the ridge strips in the first attempt.
- **CGAL region growing / efficient RANSAC.** GPL, no wheel above cp312. Kept as the R3 comparison.
- **PEARL with a smoothness term.** Needs a graph-cut library. The 0.5 m cell vote already smooths the labels, and the assignment step alone removes the bias of 1.2.
- **Raising `step_m` or `ridge_ok`'s 0.4 m.** That is tuning: any fixed value fails at some σ by the 1.2 table.
- **A third finder.** Not needed: the hypotheses were not the fault, the labels were. 3.1 restores the nearest-plane rule the old finder had (bd41ba3 `planes_o3d.py:226-229`) and adds the refit loop. Its other parts stay retired: boxes as membership, and the normal split.

### 3.5 Thresholds and where each comes from

| Number | Value | Source |
|---|---|---|
| band b_p | 3 · 1.4826 · MAD, floor 0.02 m | unchanged (first note 3.5) |
| assignment | min \|r\| / b_p among planes with \|r\| ≤ b_p | k-planes (Bradley & Mangasarian 2000). No new number |
| round cap | 10, plus a needs_review flag when reached | runtime bound only. It cannot choose a kit |
| stop rule | pool or consensus < `MIN_PLANE_PTS` (40), or `max_planes` (12) | not implemented: D2 did not hold. A rejected candidate still ends the search |
| step test | `step_m` + \|Δg\| · q(φ) | not implemented: D5 did not hold. The test stays `step_m` |
| flat convention | length ≥ width, yaw in [0, 180); `yaw_period` 90 when \|L − W\| ≤ `len_m` (0.6 m) | Open3D descending-axis order; `card_check` length tolerance |

Nothing here was fitted to a fixture. Every prediction in section 6 was written before the run.

### 3.6 Determinism across operating systems

- **Within one wheel:** the seed and probability 1 already make a card byte-identical (G4). The assignment loop is pure NumPy with a fixed tie order.
- **Across operating systems:** the hypotheses differ (first note, 1.2), but the final planes are least-squares fits to a partition fixed by the geometry. Two different hypotheses of one face converge to the same partition, up to points within noise of the bisector. So G5 must show the same kits, pitch within 0.5°, yaw within 1° (mod 90 when `yaw_period` is 90) and lengths within 0.05 m. Byte identity across operating systems is not claimed.
- **If G5 still disagrees on kits:** the remaining OS dependence is which faces get a hypothesis at all. The next step would then be to draw the hypotheses with a NumPy `Generator`, which NEP 19 keeps the same across platforms for one NumPy version, and to score them with NumPy. That is written here as a contingency, not chosen.

### 3.7 What it will not handle

- Two faces that meet at under about 2σ/|Δg| of plan distance over their whole boundary. Those are coplanar in practice, and `merge_coplanar` decides them.
- A small face whose hypothesis is never drawn (about 1 % per round; first note, 3.6).
- Curved roofs: still needs-review.

## 4. Tests

The rules are general. None of them names a building.

**Known-good** (must pass once 3.1 and the 1.1 convention are in):
- G1, G4, G6: kept.
- G2: every kit on 5 seeds at σ 0.02 and 0.07 m. Flat yaw follows the 1.1 convention.
- G3: kept.
- G5: as in 3.6.
- **G7.** The noise sweep's every row (gable, hip, flat, outshot, stepped). At σ ≤ 0.10 m, the expected kits. At 0.15 m, the right kit or needs-review, never a wrong kit. Outshot at σ 0.07 m is an open item (Ubuntu results): 13 of 20 seeds on the pre-change finder.
- Steep gables at pitch 50° and 60°, yaw 30°, σ 0.02 m, five seeds, stay `building.gable` with one ridge. B6 already covers pitch 50° at yaw 0.

**Known-bad** (must fail: the finder must never produce these):
- B1–B8: kept.
- The three CI failures stay known-bad, as general rules, until the method fixes them:
  - **B10. Flat yaw by tie** (the measured failure (a)). A non-square flat whose card has length < width, or a yaw outside [0, 180). Five seeds, σ 0.02 m.
  - **B11. A ridge or hip read as a step because of noise** (measured failure (b)). A hip at σ ≤ 0.10 m whose edges are not exactly one ridge and four hips, over 5 seeds (the B7 rule, seeds 1–4 included).
  - **B12. A visible ridge split into two sheds** (measured failure (c)). A gable with a sampled ridge, at σ ≤ 0.15 m, giving `building.shed` (with or without the opposed-shed flag).
- **B9 is not a known-bad.** D5 did not hold. Steep gables stay known-good, above.
- **B13 is not a known-bad.** D2's trace did not hold: both hip ends were detected.

Each row goes into `tests/known_bad/README.md` when it is coded.

## 5. Implementation brief (superseded)

Only 1.1 and 3.1 were implemented. 3.2 and 3.3 were not, because D2 and D5 did not hold. The list below is the brief as it stood before that run.

Do not edit `kit_checkers.py`, `roof_kit.py`, `artifact_gate.py` or `mesh_check.py`.
1. `planes_o3d.py`:
   - 3.2: replace the six `break`s with "drop the candidate's inliers from the pool and continue".
   - 3.1: after the search, the assign/refit loop on the full cloud.
2. `structure_card.py`:
   - 3.3 in `edge_type`;
   - the 1.1 convention in `volume_part` for `building.flat`;
   - fix the `min_area_yaw` docstring.
3. Tests and the README:
   - add B9–B13 and G7;
   - G5 compares yaw mod 90 when `yaw_period` is 90.
4. A settings-log row.

## 6. Run on Ubuntu

The same block is in `HANDOFF.md`. It needs Python 3.12. It is a diagnostic of the A2 code on this branch, and it changes no repository file.

**Predictions, fixed before the run:**
- **D1.** The flat's box areas at yaw 10 and yaw 100 differ by under 0.5 %. The card's yaw is 100, its length about 7.0 m and its width about 9.0 m.
- **D2 and D3.**
  - On the pair that went `step`, the larger of the two shares "own points closer to the other plane" is at least 3 %, and the smaller is about 0.
  - The median boundary gap lies within 0.1 m of b/cos θ of the plane that holds the overreach.
  - For D3, the gap is above 0.4 m at the rescue points.
- **D2 trace.** On Linux, the trace ends on a rejected candidate, with no plane kept for the hip ends.
- **D4** (diagnostic re-assignment only, applied to A2's planes):
  - the gable at 0.15 m becomes `['building.gable']`;
  - every true ridge or hip pair gives a median gap ≤ |Δg| · q(φ) + 0.1 m.
  - If the hip ends are missing (1.3), the hip stays wrong in D4. That is expected and shows that 3.2 is needed too.
- **D5.** The steep gables at yaw 30° are not predicted for every seed. Any `step` or shed there confirms 1.4.

If D1–D4 contradict these predictions, the root cause in section 1 is wrong. Stop, and send the outputs back.

```bash
REPO=${REPO:-$HOME/360-to-mesh-skills}   # your clone of this repository
OUT=$HOME/pr2-out
mkdir -p "$OUT"
cd "$REPO" && git fetch origin && git checkout plane-rootcause-2 && git pull --ff-only
python3.12 -m venv "$HOME/venv-pr2" && . "$HOME/venv-pr2/bin/activate"
pip install -q -r requirements.txt

cat > "$OUT/diag.py" <<'PY'
"""Diagnostic for docs/research/plane-detection-rootcause-2.md section 6. Writes nothing in the repo."""
import math
import sys
from pathlib import Path

import numpy as np

REPO = Path(sys.argv[1])
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import structure_card as sc  # noqa: E402
import planes_o3d as po  # noqa: E402

TRACE = []
_real_cloud, _real_ext = po._cloud, po._smaller_extent


class Logged:
    def __init__(self, pcd):
        self._pcd = pcd

    def __getattr__(self, name):
        return getattr(self._pcd, name)

    def segment_plane(self, *a, **kw):
        model, inl = self._pcd.segment_plane(*a, **kw)
        TRACE.append(("ransac", "pool", len(self._pcd.points), "inliers", len(inl),
                      "model", [round(float(v), 3) for v in model]))
        return model, inl

    def cluster_dbscan(self, *a, **kw):
        lab = np.asarray(self._pcd.cluster_dbscan(*a, **kw))
        TRACE.append(("dbscan", "members", int(lab.size), "clusters", int(lab.max()) + 1 if lab.size else 0))
        return lab


def logged_extent(Q, n, *a, **kw):
    v = _real_ext(Q, n, *a, **kw)
    TRACE.append(("candidate", "points", len(Q), "tilt", round(sc.tilt_deg(np.asarray(n)), 1),
                  "smaller_extent", round(v, 3)))
    return v


po._cloud = lambda o3d, X: Logged(_real_cloud(o3d, X))
po._smaller_extent = logged_extent


def boundaries(R, planes, cell):
    lab, lo = sc.label_grid(R, planes, cell)
    pairs = {}
    for di, dj in ((1, 0), (0, 1)):
        a = lab[: lab.shape[0] - di, : lab.shape[1] - dj]
        b = lab[di:, dj:]
        m = (a >= 0) & (b >= 0) & (a != b)
        for i, j in zip(*np.nonzero(m)):
            k = tuple(sorted((int(a[i, j]), int(b[i, j]))))
            pairs.setdefault(k, []).append((np.array([i + lo[0], j + lo[1]]) + 0.5 + 0.5 * np.array([di, dj])) * cell)
    return {k: np.array(v) for k, v in pairs.items() if len(v) >= 2}


def top_gap(R, planes, a, b):
    (na, da, ia, _), (nb, db, ib, _) = planes[a], planes[b]
    out = []
    for idx in (ia, ib):
        Q = R[idx]
        top = Q[Q[:, 2] >= np.percentile(Q[:, 2], 95)]
        out.append(round(float(np.median(np.abs(sc.plane_z(na, da, top[:, :2]) - sc.plane_z(nb, db, top[:, :2])))), 3))
    return out


def pair_report(R, planes, o):
    for (a, b), xy in sorted(boundaries(R, planes, o["cell"]).items()):
        na, da, ia, ba = planes[a]
        nb, db, ib, bb = planes[b]
        gap = float(np.median(np.abs(sc.plane_z(na, da, xy) - sc.plane_z(nb, db, xy))))
        dg = float(np.linalg.norm(-na[:2] / na[2] + nb[:2] / nb[2]))
        line = np.cross(na, nb)
        phi = math.atan2(line[1], line[0])
        q = o["cell"] * (abs(math.cos(phi)) + abs(math.sin(phi))) / 2
        a_near_b = float((np.abs(R[ia] @ nb + db) < np.abs(R[ia] @ na + da)).mean())
        b_near_a = float((np.abs(R[ib] @ na + da) < np.abs(R[ib] @ nb + db)).mean())
        et = sc.edge_type((na, da, R[ia].mean(0)), (nb, db, R[ib].mean(0)), xy, o)
        print(f"  pair {a}-{b}: edge {et}, median gap {gap:.3f} m, |dg| {dg:.3f}, plan offset {gap / max(dg, 1e-9):.3f} m, "
              f"q {q:.3f} m, |dg|*q {dg * q:.3f} m, b/cos a {ba / abs(na[2]):.3f} b {bb / abs(nb[2]):.3f} m, "
              f"share {a} closer to {b} {a_near_b:.3f}, {b} closer to {a} {b_near_a:.3f}, "
              f"ridge_ok {sc.ridge_ok(R, planes, a, b, o)}, top gaps {top_gap(R, planes, a, b)}")


def reassign(R, planes, rounds=10):
    """Diagnostic only: nearest plane by |r|/band, refit by SVD. Not the implementation."""
    planes = [list(p) for p in planes]
    lab = None
    for r in range(rounds):
        D = np.column_stack([np.abs(R @ p[0] + p[1]) / p[3] for p in planes])
        new = np.where(D.min(1) <= 1.0, D.argmin(1), -1)
        if lab is not None and np.array_equal(new, lab):
            break
        lab = new
        for k in range(len(planes)):
            idx = np.flatnonzero(lab == k)
            if len(idx) < 3:
                continue
            n, d = sc.fit_plane(R[idx])
            res = R[idx] @ n + d
            band = max(3 * 1.4826 * float(np.median(np.abs(res - np.median(res)))), 0.02)
            planes[k] = [n, d, idx.astype(np.int64), band]
    return [p for p in planes if len(p[2]) >= 3], r + 1


def kits_from(P, R, planes, ground, o):
    edges = sc.roof_graph(R, planes, o)
    out = []
    for g in sc.components(range(len(planes)), edges):
        idx = np.concatenate([planes[k][2] for k in g])
        area = len(np.unique(np.floor(R[idx, :2] / o["cell"]).astype(np.int64), axis=0)) * o["cell"] ** 2
        if area >= o["min_part_m2"]:
            out.append(sc.volume_part("x", R, P, planes, g, edges, ground, o)["kit"] or "needs-review")
    return sorted(out), [e["type"] for e in edges]


def cloud_report(name, P, o):
    TRACE.clear()
    ground = sc.ground_level(P)
    R = sc.top_points(P, ground, o)
    raw = po.detect(R, "roof", split_deg=o["merge_deg"], seed=o["seed"])
    print(f"{name}: roof points {len(R)}, sigma_hat {po.noise_sigma(R):.4f}, planes from detect {len(raw)}")
    for t in TRACE:
        print("  trace", t)
    planes = sc.merge_coplanar(R, sc.roof_planes(R, o), o)
    for k, (n, d, idx, band) in enumerate(planes):
        print(f"  plane {k}: points {len(idx)}, tilt {sc.tilt_deg(n):.1f}, band {band:.3f}, "
              f"smaller extent {_real_ext(R[idx], n):.3f}")
    pair_report(R, planes, o)
    card = sc.build_card(P, "b01", o)
    print("  card kits", T.kits(card), "edges", [e["type"] for e in card["graph"]["edges"]],
          "needs_review", card["needs_review"])
    planes2, rounds = reassign(R, planes)
    kits2, types2 = kits_from(P, R, planes2, ground, o)
    print(f"  D4 [diagnostic only] nearest-plane labels, {rounds} rounds: kits {kits2}, edges {types2}")
    pair_report(R, planes2, o)


def flat_report(P, o):
    card = sc.build_card(P, "b01", o)
    p = card["parts"][0]["params"]
    ground = sc.ground_level(P)
    R = sc.top_points(P, ground, o)
    planes = sc.merge_coplanar(R, sc.roof_planes(R, o), o)
    XY = R[np.concatenate([pl[2] for pl in planes]), :2]

    def area(y):
        ax, ay = sc.frame_of(y)
        (u0, u1), (v0, v1) = sc.extent(XY, ax, ay)
        return (u1 - u0) * (v1 - v0)
    a10, a100 = area(10), area(100)
    print(f"flat: area yaw 10 {a10:.3f}, yaw 100 {a100:.3f}, rel diff {abs(a10 - a100) / a10:.4%}, "
          f"min_area_yaw {sc.min_area_yaw(XY)}, card yaw {p['yaw_deg']} length {p['length']} width {p['width']}")


o = dict(sc.DEFAULTS)
print("== D1 flat yaw: G2 flat, seed 0, sigma 0.02")
flat_report(T.scene(*T._kit_fixtures()[2][1](T._rng(2200)), rng=T._rng(3200), sigma=0.02), o)
print("== D2 hip: B7, seed 0, sigma 0.10")
cloud_report("hip", T.scene(T.house(0, 0, -20, 12, 7, 3.0, 30, kind="hip", rng=T._rng(8000)),
                            rng=T._rng(8103), sigma=0.10), o)
print("== D3 gable: noise sweep, sigma 0.15")
cloud_report("gable", T.scene(*T._fixture_clouds()[0][1](np.random.default_rng(1004)),
                              rng=np.random.default_rng(2004), sigma=0.15), o)
print("== D5 steep gables at yaw 30, sigma 0.02")
for pitch in (50, 60):
    for s in range(5):
        P = T.scene(T.house(0, 0, 30, 10, 6, 3.0, pitch, rng=T._rng(9500 + s)), rng=T._rng(9600 + s), sigma=0.02)
        c = sc.build_card(P, "b01", dict(sc.DEFAULTS))
        print(f"  pitch {pitch} seed {s}: kits {T.kits(c)}, edges {[e['type'] for e in c['graph']['edges']]}")
PY

# D1-D5: the diagnostic (about a minute)
python "$OUT/diag.py" "$REPO" 2>&1 | tee "$OUT/diag.txt"
# R1: the whole card suite on A2 as it is (expected: FAILED: 3, the same three as CI)
python tests/test_structure_card.py --dump "$OUT/cards-linux.json" 2>&1 | tee "$OUT/r1.txt"
# R2: every fixture, every sigma, 20 seeds, so the rows A2 never reached (section 0) are measured
python tests/plane_finder_sweep.py --finder segment_plane --seeds 20 --out "$OUT/sweep-sp.json" 2>&1 | tee "$OUT/sweep-sp.txt"
python tests/plane_finder_sweep.py --table "$OUT/sweep-sp.json" 2>&1 | tee "$OUT/sweep-table.txt"
ls -l "$OUT"
```

Send back: `diag.txt`, `r1.txt`, `sweep-sp.txt`, `sweep-table.txt` and `cards-linux.json`. Mark which predictions held.

## Ubuntu results

Measured on the A2 finder, before the flat convention and the reassign step. Files: `docs/research/data/plane-rootcause-2-ubuntu/`. Nothing here was re-run for this note.

- **D1 held.** The 9 by 7 box has equal area at yaw 10 and yaw 100 (58.042 both, relative difference 0). The card stored yaw 100, length 7.036 m, width 9.022 m.
- **Overreach held.** Hip boundary gaps were 0.388, 0.334, 0.284, 0.394 and 0.351 m, against b/cos of about 0.34–0.37 m. The gable median gap was 0.530 m, against b/cos 0.524 and 0.523 m.
- **D4 held.** Reassign-and-refit turned the failing gable into `building.gable` in 6 rounds (edge `ridge`, gap 0.154 m) and the hip into `building.hip` in 8 rounds (edges hip, hip, ridge, hip, hip). The hip gaps after that step were 0.068, 0.105, 0.111, 0.068 and 0.089 m, all under `step_m` 0.35 m and inside the step band.
- **D2's trace did not hold.** Both hip ends were detected on that seed (four planes kept, tilts about 30°, smaller extents about 4 m and 6 m). The fifth RANSAC call was a 24-point leftover. The card before the reassign step was `building.shed` plus needs-review, edges step, hip, ridge, step, step. Section 1.3 and method 3.2 are not confirmed.
- **D5 did not hold.** Steep gables at pitch 50 and 60, yaw 30, σ 0.02 m, all five seeds, stayed `building.gable` with edges `['ridge']`. Section 1.4 and method 3.3 are not confirmed. Those gables stay known-good.
- **R1** still failed 3, as expected: hip seed 0 at σ 0.10 m (edges `['step']`, two sheds), gable at 0.15 m (two sheds), and the flat yaw above. The other structure-card tests passed.
- **Sweep.** `segment_plane` was 20/20 on every row except outshot at 0.07 m noise, which was 13/20. That row is an open item. The cause is not diagnosed.

After 1.1 and 3.1 were implemented, CI run 49539261877 failed four structure-card tests on Linux, Windows and Blender. The hip, the gable at 0.15 m and the flat yaw passed, and G5 passed. A chimney lid and another small level patch became `building.flat` (119 points, tilt 0.5°, no minor patch). Outshot seed 2 at 0.07 m kept the kits and stored gable width 7.06 m. Outshot at 0.10 m was a valley. The loop keeps every refit hypothesis that still has three points, so a small level plane can grow to a part. No third change.
