# street-measure scene report — brezovica dense splat (report only)

Date: 2026-12-15. Scene: `~/church_test/brezovica`. Cloud: `data/splat_full.ply`
(7,539,465 vertices, "Exported from Brush", "Vertical axis: y"). Code under test:
`site/street_measure.py` at branch `street-report` commit `5963b0f`. Rules:
`docs/research/street-measure.md` (settings-log entry 88). This report changes no code,
no threshold and no settings log; the proposed log entry is at the end.

## 1. Environment and exact commands

Open3D lives in `~/.venvs/rwqa` (python 3.12, open3d 0.20.0); system python has none.
Blender 5.3.1 background mode was used only to read the built W1 wall model bounds.

```
~/.venvs/rwqa/bin/python tests/test_street_measure.py          # ALL PASSED
~/.venvs/rwqa/bin/python -c "import street_measure as sm; sm.perceive_frame('<frame>')"
    # RuntimeError: groundingdino is not installed (Apache-2.0). This repo does not download it.
# scratch scripts, /tmp/street_report/ (deleted after the report):
#   parse_splat.py   binary PLY -> x,y,z float32 (59 floats/vertex, xyz last)
#   axis_test.py, dem_test2.py, occ_test.py, conv_test.py   frame-convention checks
#   scan.py, scan2.py   above-ground cluster scan (0.25 m and 0.10 m grids)
#   camlib.py          camera helper; proj()/ray() per w01/scripts/frame.py (c2w, OpenGL-style)
#   measure.py, measure2.py   the five fitters on the real cloud
#   boxes.py           %-boxes; sign refit with confirmed evidence only
#   overlay.py         red model edges drawn on the original frames
#   contact_sheet.py   sheets for every visual judgement
blender -b ~/church_test/brezovica/w1/w1_v5.blend --python-expr "<read W1_* mesh bounds>"
```

`perceive_frame` cannot run on this PC: no venv has `torch`, `groundingdino` or `sam2`
(`~/.venvs/rwqa`, `~/.venvs/p2c_drone`, system python all checked) and no weight file
exists under `$HOME`. The module raises by design ("Nothing is downloaded"), so detection
was substituted, not faked: a 0.10 m-grid cluster scan of above-ground cloud points
(0.20 m < h < 3.2 m over the DEM, x −32..46, y −32..32) plus full-frame and crop
inspection of the 194 frames in `data/images`. Every candidate below was screened
visually; nothing was measured that a frame does not show.

## 2. Cloud frame and camera convention (verified, not assumed)

`splat_full.ply` is Y-up. Metric = (x, z, −y) of the raw triple: in-image points sit
+0.35 m median above `terrain/dem.npz` (p5 −0.10, p95 +1.55, 1.5 % below −1 m) under
this mapping, versus −0.58 m median and 14 % below −1 m under the unflipped swap. A
projected-cloud occupancy grid matches the 00389 layout (church left, cemetery right).
`transforms.json` is c2w and OpenGL-style, exactly as `w01/scripts/frame.py` projects:
`q = p @ R_w2c + t_w2c`, depth `−q_z`, `u = cx + fx·q_x/depth`, `v = cy − fy·q_y/depth`.
Camera positions are metric (x −184..249, y −196..117, z 0.36..45.4 m), inside the
`survey/detect.json` metric grid. `data/images` holds 194 of the 1502 frames.

## 3. Per-class results

%-box = [cx %, cy %, w %, h %] of the 1999×1999 frame, Grounding-DINO box convention.
"Overlay" = red measured edges drawn on the original frame (`overlay.py`), judged by eye.

### 3.1 Low wall — site.wall — 3 runs measured, thickness under-measured

Corridors: `w1/trace.json` centreline ± 0.45 m, height −0.35..2.6 m above DEM; evidence
frames = every frame whose projection sees run start, mid and end at 3..60 m; share 1.0.

| run | points | height | thickness | yaw | residual | gap | sections | needs_review | %-box (frame) |
|---|---|---|---|---|---|---|---|---|---|
| wallE (19.38,−18.29)→(19.52,12.27) | 16500 | 1.441 | 0.107 | 89.70 | 0.025 | −0.359 | 62 | none | [52.0, 81.9, 3.1, 35.3] (00414) |
| wallS (−10.32,−21.07)→(4.85,−24.81) | 19448 | 1.282 | 0.202 | 165.17 | 0.025 | −0.300 | 32 | none | [80.3, 72.0, 32.0, 34.0] (00797) |
| wallN (19.52,12.27)→(−6.98,15.38) | 29308 | 0.866 | 0.140 | 171.91 | 0.025 | −0.444 | 54 | none | [76.8, 66.8, 34.8, 23.7] (01459) |

Cross-check against the built model (`w1/w1_v5.blend`, Blender background): wallA body
top 1.52 m, coping 1.64 m; wallB body top 0.97 m, coping 1.06 m; `w1/wall_params.json`
thickness 0.613 m (seg 1) and 0.733 m (seg 2). Heights and yaw agree with the model;
thickness does not: `_best_pair` returned 0.107–0.238 m. Diagnostic on wallE: 12 planes
kept, all facade planes (tilt 78–87°) clustered in one 1.6 m patch at y ≈ −7.5 with
centroids x 19.05–19.81; the winning pair is two near-parallel slices inside one face,
not the two true faces 0.61–0.73 m apart. The corridor recovers only part of each face
(cemetery-side faces sit behind gravestone rows), so the anti-parallel true pair loses
the inlier-count score. Overlay: wallE 00414 follows the top, 01456 zigzags above it;
wallS 00797 follows, 00829 zigzags; wallN 00464 and 01459 follow. True hits: 3 runs.
False hits: none. Misses: none, but thickness is wrong by 0.4–0.6 m on all three.

### 3.2 Sign — site.sign — geometry measured, evidence fails the 3-frame rule

Candidate: two white notice boards on a post by the tree at the cemetery path, world
≈ (0.6, 12.8, 1.4), cloud cluster 371 points, bbox 1.40 × 1.34 × 1.40 m.
`fit_sign` on the 11 near frames (00389, 00498, 00503, 00525, 00536, 00550, 00553,
00586, 01459, 01488, 01491): needs_review `['licence', 'gap']`; largest plane 1.293 ×
1.402 m (both boards plus the post are near-coplanar), yaw 1.98°, residual 0.022 m,
gap 0.471 m (the face starts 0.47 m above ground — the check is for parts seated on
their support), position (0.522, 12.911, 0.707).
Visual screening of the 11 crops: only **00389** shows the boards; the other ten crops
show wall, paving or gravestones with the boards occluded or out of frame. Refit with
the confirmed evidence only (1 frame): needs_review `['frames', 'positions', 'licence']`
— the ≥ 3-frame floor and the 2-positions-5-m rule both fail, as designed.
%-box 00389: [52.9, 52.5, 4.8, 4.5]. Overlay on 00389: the red face rectangle covers
the board assembly but sits low-left over the white crate beside the post — the plane
is not a tight single-board face. True hits: 0 (rule fails). False hits: 0. Miss: the
sign exists but one frame cannot measure it. Scene note: the built W1 model also holds
two sign-like objects not run here — `W1_npass_noticeboard` bounds
(−6.46, 14.30, −0.17)..(−5.50, 14.52, 1.98) and `W1_segate_noticebox`
(14.29, −22.73, 0.64)..(14.61, −22.50, 1.09).

### 3.3 Bollard — site.bollard — 0 true, 2 false

0.10 m-grid scan yielded two post-like clusters; both rejected visually.

| candidate | world | cloud | fit_bollard | visual verdict |
|---|---|---|---|---|
| postA | (−6.90, −17.86, 1.2) | 43 pts, tilt 26.2°, r 0.277, review `['gap']` | crops 00783, 00797, 00872, 00600 show plain wall / roof / paving, no post | not a bollard |
| postB | (10.08, −13.20, 0.8) | 3018 pts, tilt 23.1°, r 0.162, review none | crops 00409, 00197, 00148, 00192 show hedge / roof / paving | shrub, not a bollard |

postB returned a clean card (needs_review none) from a shrub: a clean card is not proof
of an object; the tilt (23°) and the crops refute it. True hits: 0. False hits: 2.
Misses: no bollard in the scene.

### 3.4 Bench — site.bench — 0 true, 1 false

The only bench-like cloud patch is the stacked marble slabs by the church east door
(00389, %-box [34.6, 55.2, 7.6, 4.1]). `fit_bench` on a 1.6 m sphere around the patch
returned height 0.176 m with review none — the sphere is paving-dominated (15864 pts),
so the numbers are meaningless. Crops show stacked marble slabs (quarry offcuts), not
seating. `w1/HANDOFF.md` part 5 flags "the lamp posts / benches / water tap area are
site work": those benches are not in the photographs. True hits: 0. False hits: 1.
Misses: no bench in the scene.

### 3.5 Kerb ramp — site.ramp — 0 true, miss by scene

Four road frames (00041, 01368, 00255, 01235) show asphalt edges flush with grass: no
0.06–0.30 m kerb step exists anywhere in the village, so no kerb station and no drop-
within-3 m bridge can occur. `fit_ramp` was run on a road strip picked by two ground
rays of 00041 (pixels (999,1250) and (999,1600) → (20.81,−46.01) and (20.63,−52.21)):
the strip caught 1 cloud point (the rays miss the paved surface in the cloud), 0
sections, needs_review `['drop']` — the code's verdict for a cloud with no kerb. Even
a correctly picked strip on a flush edge yields no kerb station. True hits: 0.
False hits: 0. Miss: no kerb ramp in the scene.

## 4. Totals

| class | true hits | false hits (rejected visually) | misses | measured cards |
|---|---|---|---|---|
| low wall | 3 runs | 0 | 0 | 3, all `needs_review: none`, thickness wrong |
| sign | 0 | 0 | 1 (1 confirmed frame < 3) | 1 geometry, evidence fails |
| bollard | 0 | 2 | scene has none | 2 refuted (1 clean card from a shrub) |
| bench | 0 | 1 | scene has none | 1 meaningless (paving sphere) |
| kerb ramp | 0 | 0 | scene has none | 1 degenerate (n=1, `drop`) |

Unit test `tests/test_street_measure.py`: ALL PASSED under `~/.venvs/rwqa/bin/python`.
Detectors: run afterwards on the GPU, see §5. Overlays judged: 6 wall, 1 sign.

## 5. Detector run — real `perceive_frame` (Grounding DINO + SAM 2.1)

The substitute of §1 was replaced by the real detectors, installed outside this repo and
called through `site/street_measure.py` `perceive_frame` unmodified: prompt
`low wall . traffic sign . bollard . bench . kerb ramp .`, box 0.35, text 0.25, SAM 2 on
the same original frame. Nothing vendored, nothing committed.

**Install (all outside the repo).** venv `detect`, python 3.12 via uv; torch 2.6.0+cu124
and torchvision 0.21.0+cu124; open3d 0.20.0 (the measure module imports it at top level);
transformers pinned to 4.36.2 because newer releases removed
`BertModel.get_extended_attention_mask`, which the detector's BERT warper reads.
Grounding DINO: official repo `IDEA-Research/GroundingDINO`; its `LICENSE` read: Apache-2.0,
appendix "Copyright 2023 - present, IDEA Research."; installed editable with one
build-time-only patch to the clone's CUDA dispatch (`value.type()` → `value.scalar_type()`,
torch 2.6 removed the old conversion) — the clone is throwaway, the repo is untouched.
Checkpoint `groundingdino_swint_ogc.pth` from the repo's official release link; config
`GroundingDINO_SwinT_OGC.py` from the repo. SAM 2.1: official repo `facebookresearch/sam2`;
its `LICENSE` read: Apache-2.0, and its README states the checkpoints, demo and training
code are Apache-2.0. Checkpoint `sam2.1_hiera_base_plus.pt` from the README's official
link; config `configs/sam2.1/sam2.1_hiera_b+.yaml` from the repo. Weights live in a
`models/detect` folder outside the repo. GPU: the RTX 3060 only,
`CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=1`; no other GPU and no llama server
were touched. All 194 frames of `data/images`: 222 boxes, 0 errors, ~2 s per frame.
Every judged box below was drawn on its original frame and read by eye, the same rule as §3.

**Per class.** Counts are all boxes; the listed boxes are the ones read by eye. Boxes not
read by eye: 83 wall, 26 bollard, 23 bench, 65 ramp; the verified rows fix the pattern of
their class.

| class | boxes | true hits (frame, %-box) | false hits (frame, %-box) | misses |
|---|---|---|---|---|
| low wall | 91 | 8 verified: 00389 [77.7,75.8,44.2,48.0], 00797 [77.3,75.9,45.2,47.2], 01459 [80.1,76.6,39.5,43.6], 01456 [58.9,62.8,81.9,8.7], 01250 [15.2,85.5,30.2,28.6], 00464 [79.7,85.2,22.8,29.2], 00409 [16.5,81.6,32.8,35.9], 00383 [19.5,55.4,38.8,10.6] | 00239 [46.8,49.9,29.9,99.5] road and roofs, no wall; full-height strips of the same shape unverified | 00414: the substitute's wallE box [52.0,81.9,3.1,35.3] shows the wall; the detector returns nothing |
| sign | 5 | 2 verified: 00699 [17.1,66.5,1.5,5.4] road warning sign on a post; 00652 [81.4,96.1,9.6,7.6] banner board on a fence | 00619 [66.0,53.4,3.2,1.6] graffiti container; 01221 [32.8,55.9,3.6,2.8] and 01250 [48.3,77.2,2.6,3.4] small white objects on paving | the notice boards: no box on 00389 (substitute %-box [52.9,52.5,4.8,4.5]); `traffic sign` does not match a notice board |
| bollard | 30 | none | verified: 00797 [92.4,58.6,14.0,6.1] and 00409 [11.5,68.5,12.5,5.1] propane tank; 00503 [19.7,66.5,39.1,66.2] gravestone field; 01456 [47.5,92.0,29.0,15.8] stacked slabs | none: the scene has no bollard |
| bench | 27 | none | verified: 00383 [8.4,64.8,16.7,10.3] and [67.9,61.4,17.6,7.1] stacked marble slabs; 01459 [45.2,68.0,6.2,9.1] stacked boards; 00699 [10.9,74.7,6.8,5.4] hedge | none: the scene has no bench |
| kerb ramp | 69 | none | verified: 00041 [50.0,75.8,99.4,47.9] whole road; 00389 [35.5,75.8,70.5,48.0] entrance and paving; 00464 [22.3,47.9,44.2,29.0] and 00503 [76.2,75.0,47.1,49.4] roofs | none: the scene has no kerb ramp |

**What changed vs the substitute.**

1. Walls. The detector confirms the churchyard walls on many frames, and its 00797 and
   01459 boxes sit where the substitute's wallS and wallN boxes sit, but it misses frame
   00414 (wallE) entirely and its boxes are loose: paving, lawn and gravestones inside.
   The full-height strips are road and roofs, not walls. The substitute's three measured
   runs stand; the detector adds evidence frames, not measurements.
2. Signs. No box lands on the notice boards in any frame, so the substitute's miss stands:
   one confirmed frame cannot measure them. The prompt word `traffic sign` matches a road
   sign and a banner, not a notice board.
3. Bollards, benches, ramps. 126 boxes where the substitute raised three candidates, all
   rejected. The verdict is unchanged — the scene has none of the three — and the detector
   adds noise: tanks, gravestone fields, stacked slabs, whole roads and roofs. The
   substitute's single bench false candidate (the marble slabs of 00389) is not returned
   as a bench box; the slabs come back under bench on other frames.
4. The measured cards of §3 are unchanged: the thickness-pair failure of the wall runs is
   not fixed here, and no card gained evidence from a detector box that a frame does not show.

## 6. Findings for a future note (general rules, no per-place exception)

1. Thickness pairing fails when a face is only partly recovered: `_best_pair` maximises
   inlier count, so two slices of one face beat the true anti-parallel pair. A thickness
   far below the scene's known wall thickness (here 0.107–0.238 m vs 0.613–0.733 m built)
   is a known-bad signal, not a measurement.
2. A clean `needs_review: none` from `fit_bollard` does not prove an object: a shrub
   passed with tilt 23°. The tilt and the frame crops are the refutation.
3. Evidence frames must be frames a viewer can actually see the object in; projection
   visibility alone listed 11 frames for the boards and 1 showed them.
4. `frames` entries are dicts with `xyz`; passing bare names silently fails the
   `positions` check (`_baseline` reads `frame["xyz"]`).
5. Flush asphalt edges produce no kerb station; `fit_ramp`'s `drop` review is the
   correct verdict for this scene's roads.

## 7. Proposed settings-log entry (proposed only; log not edited)

Number: next free at merge (89 is taken by another row).

| next free at merge | 2026-12-15 | Scene run of entry 88 on brezovica `data/splat_full.ply` (7.54 M pts, metric = (x, z, −y)). Detectors absent on this PC, so `perceive_frame` raised by design; detection substituted by a 0.10 m cluster scan plus frame screening. Three churchyard wall runs measured clean (heights 1.441 / 1.282 / 0.866 m, residual 0.025, yaw 89.7 / 165.2 / 171.9) but thickness 0.107–0.238 m against 0.613–0.733 m in the built W1 model: the winning anti-parallel pair is a slice of one face. Sign boards confirmed in 1 of 11 frames → `needs_review frames`, rule held. Two bollard candidates and one bench candidate rejected visually (shrub, marble slabs); a shrub returned a clean bollard card. No kerb step in the scene (flush asphalt) → ramp miss. Report: `docs/research/street-measure-scene-report.md`. Detector run afterwards on the GPU
(Grounding DINO swint + SAM 2.1 base_plus, both Apache-2.0, installed outside the repo,
`perceive_frame` unmodified, 194 frames, 222 boxes): walls confirmed on many frames but
frame 00414 missed; notice boards not detected (`traffic sign` prompt); 126
bollard/bench/ramp boxes false — the scene has none of the three (§5) | kept | No threshold
changed; thickness-pair and clean-card-from-shrub recorded as known-bad candidates for a
future note | street-measure |

HANDOFF: detector run appended as §5 on the RTX 3060 with the real `perceive_frame`
(Grounding DINO swint + SAM 2.1 base_plus, Apache-2.0, installed outside the repo); walls
confirmed on many frames, 00414 missed, notice boards not detected, 126
bollard/bench/ramp boxes false; measured cards unchanged; no code or settings touched.
Next: the thickness-pair note; a sign or bollard measure would still need a better prompt
or more evidence frames.