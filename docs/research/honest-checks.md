# Honest checks: no silent PASS, no PASS on texture

Status: method chosen
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

Spec: [specs/021b-honest-checks](../../specs/021b-honest-checks/spec.md). `edge_gate_mode` stays `warn`.

Three checks can print PASS on a wrong model, and one helper can pick an old model file. Measured on a real capture
(4,392 solved views, 220,615 sparse points, one building) and on synthetic scenes; no fix below depends on that capture.

## 1. Root cause

### B1. A check whose input is missing passes

Measured: on the real capture `support_paths` returned `points: None`, `dem: None`, `bases: None`, although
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
  read `.ply` either, while `pflib.load_points` (pflib.py:77) can.
- The note that the terrain is missing exists (support.py:1055), but `artifact_gate.mesh_line` (334) keeps only `FAIL`
  lines, so it never reaches the report.
- Nothing compares the .blend with the fitted numbers. `pf_fit` scores `model.py`; the gate scores the .blend; the two meet
  only in `card_check` (0.6 m and 0.4 m). A mesh moved away from its fit keeps the fit's PASS. This is read from the code.

### B2. The edge score cannot tell a right model from a wrong one on texture

Measured on the real capture: with all cameras moved by (+0.7, +0.7) m, 12 of 24 frames still had an edge median of
4 px or less (median of medians 4.06 px). Only the outline overlap (IoU 0.58) refused the model. A part has no IoU.

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:816-821   the only number a part gets
r["parts"][pn] = [round(float(np.median(dor[k])), 2), int(k.sum()), round(float((dor[k] <= 4).mean()), 3)]
# .claude/skills/360-build-factory/scripts/parts_gate.py:273   (part_fit) passes it when the median is <= 4 px
```

The distance is to the nearest Canny edge of a similar direction. Where photo edges are dense (tiles, planks, leaves), the
nearest one is a few pixels away from any line, so 4 px says nothing. The score has no reference value.

### B3. The line check goes blind, then prints PASS

Measured on the real capture: 24 views, all "triangulated", 0 unmatched lines. With all cameras moved 1 m: again 0
unmatched and `line_edges: PASS`, 4 views with no photo line at all. Measured on synthetic scenes: a missing wing, tower or
upper storey gives 0 unmatched lines with 3, 8 and 24 views. The causes, all in
`.claude/skills/360-outline-fit/scripts/line_edges.py`:

| Lines | Code | Effect |
|---|---|---|
| 434, 442 | `if not all(_supported(A, B, other) for other in per_view)` | every camera has a veto. One view where the line is hidden drops it. With 24 views almost nothing is left |
| 630 | `_mask_segments`: photo lines only inside the model's own outline | a missing part lies outside the outline, so its lines are never read |
| 207 | `inside_volume`: only lines inside the model's box + 0.5 m | the same blindness in 3D |
| 273 | `best = min(best, ...)` in `_pixel_gap` | one camera that looks along the offset has no gap there, and that one camera explains the line |
| 193 | `dist = min(...)` over the ends in `edge_relation` | a line that touches a model edge with one end counts as explained |
| 836 | `_lift_2d`, used when no 3D line is left | lifts photo lines onto the model's own faces: it cannot disagree with the model |
| `stage_sessions.py:614-619` | `log=lambda *a: None`, `or "edges: overlay drawn"` | the counts are thrown away; no result looks like a good result |

### Newest .blend

Measured: a fresh git clone gives all files the same time, and the gate picked `b01_v1.blend` over `b01_v3.blend`.

```python
# .claude/skills/360-build-factory/scripts/artifact_gate.py:435, and five copies of the same rule
newest = max(ready, key=lambda p: p.stat().st_mtime)
```

Copies: `judge_evidence.py:244`, `review_common.py:197`, `repair_loop.py:533`, `stage_sessions.py:631`,
`judge_gpu.py:707`, `exempt.py:48`.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| LIMAP (Liu et al., CVPR 2023) | https://github.com/cvg/limap | BSD-3-Clause | 3D line maps from many photos: 2D lines vote for 3D candidates, tracks need several images | ideas: one 3D line per 2D segment, a refit on all votes, at least 4 images per track; code copied: no |
| OpenCV | https://github.com/opencv/opencv | Apache-2.0 | LSD line detector, Canny, distance transform | already a dependency; no new code |
| Open3D | https://github.com/isl-org/Open3D | MIT | point-to-surface distances, reads `.ply` | idea: sample one shape, measure to the surface of the other; code copied: no |
| doit | https://github.com/pydoit/doit | MIT | task runner that reports a missing input as an error, not as "up to date" | idea: missing input is its own state; code copied: no |
| Desolneux, Moisan, Morel 2000; von Gioi et al. 2010 (LSD) | papers | papers, no code | a-contrario detection: accept a match only if at most one such match is expected by chance | rule: expected false alarms <= 1 |
| Barnard 1963; Phipson and Smyth 2010 | papers | papers, no code | Monte-Carlo test against random copies | formula: p = (1 + copies as good) / (1 + copies) |
| Shotton, Blake, Cipolla 2008 | paper | paper, no code | truncated chamfer matching | the distance is cut at a limit, so clutter far away cannot dominate |

## 3. Method

### B1. "Not run" is a result of its own

- The gate accepts `points.npz` and `points.ply`; `support.load_points` uses the reader that pf_fit already uses.
- Each check ends as PASS, FAIL or NOT RUN. Photos present but no readable cloud: NOT RUN, and the final gate fails.
  Optional input missing (terrain, survey heights): a warning that names the check. Never a bare PASS.
- Coverage needs to know which points belong to the object. The card volumes or the base footprint say so. With neither,
  uncovered points are a warning ("no object region"), because a neighbour or a tree may own them. Spec 022 brings the region.
- An unfinished model has uncovered points by nature, so coverage blocks from the last mesh stage on. Before that it is a
  note.
- New check, .blend against fit: points along the fitted edges that pf_fit scored, distance to the nearest .blend surface,
  median per part. A part without straight edges uses its fitted faces. Limit: 2 % of the object's longest side, at most 0.20 m
  (the accuracy this repo states for its models). Fit files older than their parameters: NOT RUN.

### B2. A displaced-copy test beside the 4 px limit

- Score = mean of min(distance, 4 px) over the visible samples of a part, all frames together.
- 99 copies: in every frame each edge moves along its own normal by 8 to 24 px. 8 px is twice the 4 px limit, so a model
  inside the limit has only copies outside it. 24 px is pf_fit's first search radius. Per edge the better of the two
  directions counts, which favours the copies.
- p = (1 + copies with a score as good) / 100. The part passes when p <= 0.05, the usual level, fixed and not tuned; the seed
  is fixed. The 4 px limit stays. Both must hold.
- The fit chose its position on the proof frames, so p is optimistic there. The held-out frames are the fair test.
- A score file without the test: NOT RUN ("score again with `--eval-only`"), never PASS.

### B3. Votes, not vetoes; a region that can grow; "not tested"

1. Collinear pieces of one photo line are joined first (a detector cuts an edge at other places in every photo).
2. Each candidate 3D line collects one segment per camera. Candidates are taken in order of camera count; a segment votes
   once. A line needs 4 camera positions (LIMAP's rule) and at most 1 expected chance match: the number of segment pairs
   times a binomial tail, with the chance rate measured on copies of the line moved 8 to 24 px. Regular texture raises that
   rate and so removes its own false lines.
3. The line is refitted to all its votes. If two standard errors exceed 0.30 m (the offset the check looks for), it is dropped.
4. A line belongs to the object when it is within 0.5 m (the margin of the old box) of the model, or of a line that already
   belongs. So a whole missing part counts, and a neighbour that stands apart does not. Ground lines connect nothing.
5. The part of a line that runs along a parallel model edge or in a model face is explained. The rest counts when it is as
   long as the old length limit. The pixel gap is the median over the cameras that show the line, not the best one.
6. `_lift_2d` is removed. No 3D line, or fewer than 4 camera positions: "not tested". That is a warning in `warn` mode and a
   failure in `block` mode. The stage line and the report carry the counts.

### Newest .blend

One shared helper replaces the copies: files within the gate's existing 5 s time slack of the newest are a tie, and the
highest `_v<N>` wins it.

### Prototype results

Box scenes, 1200 x 900 px, noise added, camera ring. "Flagged" = unexplained lines.

| Scene | 8 views | 24 views |
|---|---|---|
| correct model, plain / planked walls | 0 / 0 | 0 / 0 |
| neighbour 3 m / 1 m away | 0 / 0 | 0 / 0 |
| missing wing / tower / upper storey | 7 / 6 / 6 | 7 / 8 / 6 |
| model too short / one roof half too high | 3 / 1 | 3 / 1 |
| cameras moved 1 m, plain / planked | 6 / 6 | 6 / 6 |
| cameras moved 0.5 m | 6 | 6 |

B2, 5 texture levels, 3 frames: the correct model has p = 0.01 for every part at every level. Of 60 random wrong models per
level (0.5 to 1.5 m, 10 degrees), 0 passed for the roof and for the whole model, 1 to 3 for the walls (5 % is expected).

### Limits

- A low eave drawn on a taller model wall looks like a painted line and stays explained.
- With 6 views the too-high roof half is missed; with fewer than 4 camera positions nothing is tested.
- An invented extra part has no photo lines and is not found by the line check. The outline and coverage checks own that.
- Extra .blend geometry that the fit does not contain is not found by the .blend check.
- A shift under 0.30 m, or under 4 px, is inside the tolerance.

## 4. Tests

Known-good (must pass):
- a correct model, plain and with regular texture, at 8 and 24 views: 0 unexplained lines, displaced-copy p <= 0.05
- a neighbour that stands apart from the object
- a scene whose cloud is `.ply` runs the coverage check; a covered model passes
- a .blend built from the fitted numbers

Known-bad (real failures, must fail; each one also goes in `tests/known_bad/`):
- every camera moved 1 m: the line check must not print PASS, and the edge score must not pass on texture
- a missing volume beside, on top of, or on the roof of the model, at 8 and 24 views
- no photo lines, or fewer than 4 camera positions: "not tested", never PASS
- photos without a readable cloud; a score file without the displaced-copy test
- a .blend part moved away from its fit
- files with equal times: an older version must not win

Changed test: `tests/test_line_edges.py` used 3 cameras for its roof-step case, below the new minimum. It gets a ring of 8; the
defect and the verdict stay the same.

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu": the full suite, then the moved-camera runs of the line check and of
`pf_fit --eval-only`. Pass rule: the moved cameras give no PASS, and the unmoved ones no new failure without a visible cause.
