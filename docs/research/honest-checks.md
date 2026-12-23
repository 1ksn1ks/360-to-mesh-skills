# Honest checks: no silent PASS, no PASS on texture

Status: implemented on branch `021b-honest-checks`. **The line check (B3) was removed later on the same branch**, with the
contact rule of `support.py`: [repo-cleanup.md](repo-cleanup.md), section 5. B1, B2 and the newest .blend stay. Everything below
about B3 is history.
Fix attempts: 1 for B2 and B3, 2 for the .blend comparison in B1. The first designs passed on synthetic scenes and failed on
real models; sections 1 and 3 are rewritten.

Spec: [specs/021b-honest-checks](../../specs/021b-honest-checks/spec.md). `edge_gate_mode` stays `warn`.

Three checks could print PASS on a wrong model, a check that crashed was a PASS, and one rule could pick an old model file.
The measurements come from three test beds. Every limit has its reason in section 3; none was moved to make a model pass or
fail. One value was compared on real data, the picture resolution of the line check (B3, step 1).

- **Capture:** one object in a real capture, 4,392 solved views, 220,615 sparse points.
- **Real scene:** six buildings of a real drone scene with their finished fits, 13 to 24 views each. The pictures are renders
  of the scene's trained splat at the solved cameras, not the original photos.
- **Synthetic:** shaded boxes with noise and regular texture, a ring of cameras.

"Cameras moved" means that every solved camera is moved by the same 1 m, so the model stands 1 m off in every photo.

## 1. Root cause

### B1. A check that did not run passes

**The input is missing.**

Measured on the capture: `support_paths` returned `points: None`, `dem: None`, `bases: None`, although
`raw/reconstruction/points.ply` was there. The photo-coverage check never ran and nothing said so.

```python
# .claude/skills/360-build-factory/scripts/artifact_gate.py:270   (support_paths)
"points": _first_file(roots, ("raw/reconstruction/points.npz", "raw/points.npz")),
# .claude/skills/360-outline-fit/scripts/sparse_to_frames.py:320   writes only
# raw/reconstruction/points.ply
# .claude/skills/360-staged-modelling/scripts/support.py:1058   (check_mesh)
if frames and points is not None:          # no cloud: no check, no failure, no note
```

- The repo's own converter writes `.ply`; the gate looks only for `.npz`. `support.load_points` (support.py:851) cannot
  read `.ply` either, while `pflib.load_points` (pflib.py:77) can. On a file that ends inside its header it loops forever
  (pflib.py:51).
- The note that the terrain is missing exists (support.py:1055), but `artifact_gate.mesh_line` (334) keeps only `FAIL`
  lines, so it never reaches the report.
- Nothing compares the .blend with the fitted numbers. `pf_fit` scores `model.py`; the gate scores the .blend; the two meet
  only in `card_check` (0.6 m and 0.4 m). A mesh moved away from its fit keeps the fit's PASS. This is read from the code.

**The check crashes.** Measured on the real scene: `mesh_check` stopped with a `TypeError` on three of the six finished
buildings, and the gate read that as PASS. `card_check` does the same with a `structure.json` that is cut off.

```python
# .claude/skills/360-build-factory/scripts/artifact_gate.py:332   (run_mesh_check; run_card_check:366 is the same)
return r.returncode == 0, mesh_line(out) or f"exit {r.returncode}", passed
# .claude/skills/360-staged-modelling/scripts/support.py:558   worst = (roof name, (kind, amount))
if worst is None or err[1] > worst[1]:     # two roofs over one wall point, both off: a number against a tuple
```

Blender ends with exit code 0 when a `--python` script raises, unless `--python-exit-code` is set. Nine of the pipeline's
twelve Blender calls did not set it. So a crash skipped every rule of the check. A re-audit could also judge the pictures of
its last run as new ones: `reaudit.py:262` counts them in a folder that is kept.

A crash inside the line check was no PASS, but it was blamed on the object: `line_edges.py:1348` turned it into "no edge
overlay", a failure that starts a repair session.

### B2. The edge score cannot tell a right model from a wrong one on texture

Measured on the capture: with all cameras moved by (+0.7, +0.7) m, 12 of 24 frames still had an edge median of 4 px or less
(median of medians 4.06 px). Only the outline overlap (IoU 0.58) refused the model. A part has no IoU.

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:816-821   the only number a part gets
r["parts"][pn] = [round(float(np.median(dor[k])), 2), int(k.sum()), round(float((dor[k] <= 4).mean()), 3)]
# .claude/skills/360-build-factory/scripts/parts_gate.py:273   (part_fit) passes it when the median is <= 4 px
```

The distance is to the nearest Canny edge of a similar direction. Where photo edges are dense (tiles, planks, leaves), the
nearest one is a few pixels away from any line, so 4 px says nothing. The score has no reference value.

### B3. The line check goes blind, then prints PASS

Measured on the capture: 24 views, all "triangulated", 0 unmatched lines. With all cameras moved 1 m: again 0 unmatched and
`line_edges: PASS`, 4 views with no photo line at all. Synthetic: a missing wing, tower or upper storey gives 0 unmatched
lines with 3, 8 and 24 views. Real scene: PASS in all 12 runs (four buildings, unmoved and moved two ways). The causes, all
in `.claude/skills/360-outline-fit/scripts/line_edges.py`:

| Lines | Code | Effect |
|---|---|---|
| 434, 442 | `if not all(_supported(A, B, other) for other in per_view)` | every camera has a veto. One view where the line is hidden drops it. With 24 views almost nothing is left |
| 630 | `_mask_segments`: photo lines only inside the model's own outline | a missing part lies outside the outline, so its lines are never read |
| 207 | `inside_volume`: only lines inside the model's box + 0.5 m | the same blindness in 3D |
| 273 | `best = min(best, ...)` in `_pixel_gap` | one camera that looks along the offset has no gap there, and that one camera explains the line |
| 193 | `dist = min(...)` over the ends in `edge_relation` | a line that touches a model edge with one end counts as explained |
| 836 | `_lift_2d`, used when no 3D line is left | lifts photo lines onto the model's own faces: it cannot disagree with the model |
| `stage_sessions.py:614-619` | `log=lambda *a: None`, `or "edges: overlay drawn"` | the counts are thrown away; no result looks like a good result |

The first fix removed these and still found almost nothing in the real scene. Three more causes:

| Lines | Code | Effect |
|---|---|---|
| 772 | `detect_segments(gray[y0:y1, x0:x1])` at full resolution | tile ends, planks and leaves cut a real edge into short pieces, most of them under the length limit |
| 379-388 | `_pair_cost` compares the ends of two photo lines | the detector cuts the same edge at other places in every photo, so true pairs are rejected |
| 199-204, 1273 | `on_terrain` uses one ground height and the end nearest to the model | on a slope a path counts as a part of the object, and so does a shadow, because it starts at the wall |

### Newest .blend

Measured: a fresh git clone gives all files the same time, and the gate picked `b01_v1.blend` over `b01_v3.blend`.

```python
# .claude/skills/360-build-factory/scripts/artifact_gate.py:435, and more copies of the same rule
newest = max(ready, key=lambda p: p.stat().st_mtime)
```

Copies: `judge_evidence.py:244`, `review_common.py:197`, `repair_loop.py:533`, `stage_sessions.py:631`,
`judge_gpu.py:707`, `exempt.py:48`, `merge_scene.py:110`.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| LIMAP (Liu et al., CVPR 2023) | https://github.com/cvg/limap | BSD-3-Clause | 3D line maps from many photos: 2D lines vote for 3D candidates, tracks need several images | ideas: two planes meet in a line, one 3D line per 2D segment, a refit on all votes, at least 4 images per track; code copied: no |
| OpenCV | https://github.com/opencv/opencv | Apache-2.0 | LSD line detector, Canny, distance transform | already a dependency; no new code |
| Open3D | https://github.com/isl-org/Open3D | MIT | point-to-surface distances, reads `.ply` | idea: sample one shape, measure to the surface of the other; code copied: no |
| doit | https://github.com/pydoit/doit | MIT | task runner that reports a missing input as an error, not as "up to date" | idea: missing input is its own state; code copied: no |
| Desolneux, Moisan, Morel 2000; von Gioi et al. 2010 (LSD) | papers | papers, no code | a-contrario detection: accept a match only if at most one such match is expected by chance | rule: expected false alarms <= 1 |
| Barnard 1963; Phipson and Smyth 2010 | papers | papers, no code | Monte-Carlo test against copies | formula: p = (1 + copies as good) / (1 + copies) |
| Simes 1986 (Biometrika 73:751-754); Sarkar 1998 | papers | papers, no code | one test from several p values, also when they rise and fall together | rule: some k-th smallest p <= 0.05 k / m |
| Shotton, Blake, Cipolla 2008 | paper | paper, no code | truncated chamfer matching | the distance is cut at a limit, so clutter far away cannot dominate |

## 3. Method

### B1. "Not run" is a result of its own

- The gate accepts `points.npz` and `points.ply` and reads both with the reader that pf_fit already uses.
- Solved photos without a readable cloud (missing, cut off or empty): `infra_error`. The scene is broken, not the model, so
  the gate cannot pass, the status stays and no repair session starts.
- An optional input that is missing (terrain, height cloud, object region): a warning `NOTE ... not run` that names the check.
- Coverage needs to know which points belong to the object. The card volumes or the base footprint say so. With neither,
  uncovered points are a note, because a neighbour or a tree may own them. Spec 022 brings the region.
- An unfinished model has uncovered points by nature, so coverage blocks from the last mesh stage on. Before that it is a
  note.
- **A crash is "not run" too.** Every Blender call sets `--python-exit-code`, and only the check's own verdict line
  (`mesh_check: PASS`) is a pass. Without one it is an `infra_error`: a tool that broke says nothing about the model. The
  same for a line check that stops. A .blend that does not open stays a failure of the model.

New check, **.blend against fit** (`fit_distance.py`). Limit: 2 % of the object's longest side, at most 0.20 m (the accuracy
this repo states for its models).

1. **Which fit.** For each part the newest score that contains it, wherever the gate looks for scores: the object's folder in
   `work/planefit`, its part folders, and the object's own folder.
2. **Which edges.** Only those that the photos place: the median over the photos that show the edge is at most 4 px, and two
   of the photos within 4 px look at it from planes at least 15 degrees apart (the angle of the line check, B3 step 2).
   - Every fitted edge (first design): false alarm on the example, where one photo shows the far eave and the fit guessed it
     0.16 m off.
   - Every edge within 4 px in two photos (second design): false alarms on building D. One porch post matched in 4 of 17
     photos by luck, and two photos taken 1 degree apart matched a beam to the roof border. The finished model was right.
3. **What the .blend must have.** The edge itself. Each fitted face that meets in the edge is there with its own direction (25
   degrees, the crease angle of the line check). Where a fitted face ends, an object with that direction ends too, unless the
   fit hides the place beyond from the photos (a small roof may run on inside the main one). "A surface near the edge" (first
   design) is not enough: a part that is too long keeps its surface under the fitted edge. It accepted 14 of 72 wrong models.
4. **When a part fails.** When its missing edges add up to the length of a real line in the line check (1 m, or 10 % of the
   longest side), or to half of its own edges if that is less. A part without a measured edge uses its face corners.
5. **Not compared.** A note names the parts that the photos do not place. No score, or score files older than their
   parameters: a note says that the check did not run.

### B2. Displaced copies beside the 4 px limit

`displaced.py`. The 4 px limit stays; both must hold.

- Score = mean of min(distance, 4 px) over the visible samples, all frames together.
- Copies: the part moves as one piece along each direction that its own edges run in, 8 to 24 px to both sides, 99 copies per
  side. 8 px is twice the 4 px limit, so a model inside the limit has only copies outside it. 24 px is pf_fit's first search
  radius. The copies are evenly spread, not random: the same input gives the same p. A part whose edges have one direction
  (posts, a rail) is also moved across it. Samples that only slide along their own edge do not count.
- p = (1 + copies with a score as good) / 100, for the worst direction and side. Limit p <= 0.05, the usual level.
- Why not each edge along its own normal (the first design): a model moved along its ridge passed. Ridge and eaves still lie
  on their photo lines there, and they hold most of the samples.
- **The whole model decides.** p > 0.05 fails the fit. A single part above the limit is a warning with its name: 16 of 38
  parts of the six correct real models are above it, because they are half hidden or run beside a parallel line.
- **Parts only.** Without a whole-model score, all parts together must show the position (Simes' rule). One part of many
  passes by luck. A part counts with the worse p of its proof and held-out frames.
- A score file without the test: not run ("score again with `--eval-only`"), never PASS.

### B3. Votes, not vetoes; a region that can grow; "not tested"

1. **Photo lines.** Looked for in the model's box grown by its own size, at 0.10 m per pixel: a third of the 0.30 m offset
   that the check looks for. There an edge is one line and a tile end is not. Pieces on one straight line are joined.
   Measured on one real building with its correct model, the share of the true edges that photo lines cover: 4 % at full
   resolution, 19 % at 0.05, 21 % at 0.075 and 0.10, 17 % at 0.15 m per pixel. So the exact value matters little.
2. **3D lines.** A photo line and its camera span a plane, and two such planes (at least 15 degrees apart) meet in a line. No
   ends are compared.
3. **Votes.** The candidate that most camera positions show takes its photo lines first, and a photo line votes once. A line
   needs 4 camera positions and at most 1 expected chance line among all candidates. The chance is measured on copies of the
   line moved 4 to 24 px aside, so regular texture removes its own false lines. The two photo lines a candidate is made from
   always agree and are no evidence.
4. **Refit** to all votes. If two standard errors exceed 0.30 m, no offset could be told: dropped.
5. **Object.** A line belongs to the object when it is within 0.5 m (the margin of the old box) of the model, or of a line that
   already belongs. So a whole missing part counts, and a neighbour that stands apart does not. A level line within 0.40 m of
   the ground plane (`ground.json`, with its slope) that mostly runs away from the model is a path or a shadow.
6. **Explained** is only the stretch along a parallel model edge or in a model face. The rest counts when it is as long as the
   old length limit. The pixel gap is the median over the cameras that show the line, not the best one.
7. **Not tested.** No unexplained line is a pass only when the photo lines also run along at least 45 % of the model's own
   edges (those that 4 camera positions show). A box against a wall shows 5 edges, 3 on top and 2 upright. If each is found
   with 45 % probability, at least one is found with 95 %. Below that: "not tested", a warning in `warn` mode and a failure in
   `block` mode.
8. `_lift_2d` is removed. The stage line and the report carry the counts.

### Newest .blend

One shared helper (`newest_blend.py`) replaces the copies: files within the gate's existing 5 s time slack of the newest are a
tie, and the highest `_v<N>` wins it.

### Results

**.blend against fit, real scene.** Finished models against their own fits. Wrong models: moved 0.5 m (east, west, north,
south, up, down) or 0.42 m diagonally, 5 % too long in x or y, 5 % too large or too small, turned by 2 degrees.

| Building | Parts compared | Finished model | Not placed by the photos | Wrong models refused |
|---|---|---|---|---|
| A | 2 | agrees | | 11 of 12 |
| B | 2 | agrees | | 12 of 12 |
| C | 2 | agrees | | 12 of 12 |
| D | 3 | agrees | plinth, porch posts | 12 of 12 |
| E | 17 | agrees | cornice | 12 of 12 |
| F | 9 | 1 part differs: a wall in the fit, an open side in the model | | 12 of 12 |

The miss is 5 % across a short side, 0.28 m per side. F is a real difference, and the photos have to say which one is right.

**Line check, real scene.** All 18 runs with moved cameras are refused. No correct model gets a PASS either: two are "not
tested", four have a warning that a look at the pictures explains.

| Building | Views | Correct model: unexplained lines | Own edges confirmed | Cameras moved 1 m in 3 directions |
|---|---|---|---|---|
| A | 19 | 0 | 29 % (not tested) | 7 / 3 / 7 |
| B | 13 | 1: an eave that sags | 47 % | 8 / 7 / 3 |
| C | 22 | 2: a post and a beam | 27 % | 8 / 7 / 4 |
| D | 24 | 1: a cross roof that the fitted model lacks | 30 % | 14 / 13 / 7 |
| E | 24 | 0 | 33 % (not tested) | 32 / 37 / 15 |
| F | 24 | 2: ivy and a loose cable | 39 % | 9 / 7 / 6 |

**Line check, synthetic** (1200 x 900 px, noise). "Flagged" = unexplained lines.

| Scene | 8 views | 12 views | 24 views |
|---|---|---|---|
| correct model, plain / planked walls | 0 / 0 | 0 / 0 | 0 / 0 |
| neighbour 3 m / 1 m away | 0 / 0 | 0 / 0 | 0 / 0 |
| cameras moved 1 m / 0.5 m | 6 / 6 | 6 / 6 | 6 / 6 |
| step inside the outline (one roof half too high) | 0 (missed) | 3 | 1 |

A missing wing, tower or upper storey and a model that is too short are flagged with 8 and with 24 views (3 to 7 lines).

**Displaced copies, real scene.** 30 random wrong positions per building, 0.5 to 1.5 m away.

| | Correct model | Cameras moved 1 m | Random wrong positions accepted |
|---|---|---|---|
| whole model | p 0.01, all 6 pass | 18 of 18 refused | 1 of 180 (0.6 %) |
| single part | 22 of 38 pass | | 35 of 1,140 (3.1 %) |
| all parts together, all views | all 6 pass | | 2 of 180 (1.1 %) |
| all parts together, also with 4 views as held-out frames | 5 of 6 pass | | 0 of 180 |

Synthetic, 5 texture levels: correct p 0.01, moved p 0.48 to 1.0.

The outline overlap (IoU) is not part of these results. The cloud of this test bed is the centres of the splat, 2,100 to 13,300
points per building. Its outline has gaps, so the correct models also get a median overlap of only 0.47 to 0.75.

### Limits

- On the real scene the photo lines confirm only 27 to 47 % of the edges. So the line check mostly ends in "not tested" or in a
  warning, and a person or a reviewer has to look. That is one more reason to keep `warn`.
- A step inside the outline needs about 12 cameras. Fewer than 4 camera positions test nothing.
- An invented extra part has no photo lines, so the line check does not find it. The outline check owns that.
- Nothing lower than 0.40 m above the ground is judged. A low eave drawn on a taller model wall looks like a painted line.
- The displaced copies are not independent of each other, so p is not an exact error rate. The measured rates above count.
- An object scored only part by part, with few held-out frames, can be refused although it is right. Scoring the whole model
  decides then. A wall top under a roof is not visible: give it the group `roof_wall` and leave that group out of the score.
- The .blend check compares only what the photos place. It does not find extra .blend geometry that the fit does not contain,
  or an error on a side that no photo shows. When the .blend and the fit differ, it does not know which one is wrong.
- A copy that takes more than 5 s between two versions keeps its copy times, and the last one copied is the newest.
- A shift under 0.30 m, or under 4 px, is inside the tolerance.

## 4. Tests

`tests/test_honest_checks.py`. With each fix taken out in turn, its test fails (29 of 29). `tests/test_structure_card.py` runs
the crash in real Blender.

Known-good (must pass):
- a correct model with plain and with planked walls, and with a neighbour 1 m away: no unexplained line, 45 % confirmed
- a correct model on texture: displaced-copy p <= 0.05
- paths and shadows on level and on sloped ground are not parts of the object
- a scene whose cloud is `.ply` runs the coverage check; a covered model passes
- a .blend built from the fitted numbers, also with rafters that stick out, and a small roof that runs on inside a bigger one
- a wall under two roofs that meets one of them

Known-bad (real failures, must fail; each one also goes in `tests/known_bad/`):
- every camera moved 1 m: the line check must not print PASS, and the edge score must not pass on texture
- a missing volume beside or on top of the model
- empty photos, or fewer than 4 camera positions: "not tested", never PASS
- photos without a cloud, or with one that is cut off or empty; a score file without the displaced-copy test
- one lucky part of many; no part whose position the photos show
- a .blend part that is moved, lifted, 1 m too long, has 0.6 m more overhang, or lacks a wall
- an edge that 2 of 6 photos match, or two photos from one place: it must not count as measured
- a part that was fitted again, compared with its old fit; a fit in the object's own folder that nobody compared
- a check that crashes, in Blender or not; a Blender call without `--python-exit-code`; a wall under two roofs that both miss it
- files with equal times: an older version must not win

Changed tests: the roof-step case of `tests/test_line_edges.py` used 3 cameras, below the new minimum. It gets a ring of 12; the
defect and the verdict stay the same. `tests/test_view_budget.py` checks the new vote and pairing functions against plain code,
as it did for the old ones. Score files made up in other tests carry the displaced-copy table.

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu": the full suite, then the moved-camera runs of the line check and of
`pf_fit --eval-only`. Pass rule: the moved cameras give no PASS, and the unmoved ones no new failure without a visible cause.
