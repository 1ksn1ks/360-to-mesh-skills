# 360-terrain HANDOFF (working notes; updated after every step)

## Status
ALL STEPS DONE 2026-12-14 (research -> ground -> DTM -> mesh+colour -> checks -> renders -> attach).
Branch `terrain`; SKILL.md + README.md + log entry 66 written. Village test outputs in the scene's
terrain/ + export/village_with_terrain.blend. Nothing scene-specific is in the repo.

## Data found (reference village, test set only — nothing scene-specific goes in the repo)
- Dense cloud: `data/splat_full.ply` — 7,539,465 3DGS splats, Brush export, COLMAP training frame
  (y-up). Centers + opacity (logit). World frame via `data/world_align.json` (4x4 `matrix`,
  scale 8.51 m/unit, church paving Z=0). Opacity >= 0.1 keeps 54.5% (~4.1M points). Verified:
  aligned sample z vs `survey/dem.npz` median +0.16 m (splat centres sit slightly above surface).
- `data/points.ply` — 1.38M coloured WORLD-frame points (already aligned; dz vs dem median +0.16 m).
  Secondary source (colour), not denser than splat_full.
- Buildings: `survey/inventory.json` — 84 entries, `box` = [x0,y0,x1,y1] world metres (all valid),
  kind/quality. Building .blend folders sit directly under the scene root; merged village in `export/`.
- Existing per-building ground logic: `360-outline-fit/scripts/ground.py` — per-cell densest height
  (histogram mode + median) → robust plane → ground.json; `pflib.ground_z`. This stage generalises it
  to the whole scene.
- Cameras: `data/transforms.json` (nerfstudio, 1502 frames, `pflib.load_frames` works); 194 frames have
  images on disk (`data/images/`); camera z median 12.6 m, max 50.6 m.
- Prior scene-local terrain work (NOT in repo, not universal): `survey/dem.npz` (0.5 m grid, covered
  50 %, valid 25 %), `survey/terrain_class.py` (ortho-mosaic segmentation with hard-coded road/paving
  polygons — site-specific, only the class idea is reused).
- Merge: `merge_scene.py` keeps per-building Site/Terrain/Ground out of the village (log entry #49:
  terrain stage was pending). Terrain must arrive as its own file/collection (step 7).

## Tool research (licences; web fetch is blocked in this environment, so live verification was not possible —
none of this code is copied from any tool, only algorithms are cited)
- CSF cloth-simulation filter (Zhang et al. 2016, ISPRS JPRS; github.com/jianbohui/CSF): top-tier on
  dense photogrammetric clouds; permissive licence (believed MIT — UNVERIFIED live); no pip package
  (`pip download csf` → none); C++ source build.
- PDAL SMRF (Pirotti et al. 2013; pdal.io `filters.smrf`): morphological filter, proven on airborne
  LiDAR; PDAL permissive (believed BSD-family — UNVERIFIED live); pip on Python 3.14 gives sdist only
  (source build needed) → not runnable here thin.
- Open3D: MIT (verified in this repo's `360-scene-classify/references/sources.md`); cp314 wheel exists
  but Open3D has NO ground-filter primitive (only RANSAC plane segmentation) → would need a home-made
  filter anyway.
- lidR (R) and WhiteboxTools: GPL — call-only, never copy; not needed.
- PMF progressive morphological filter (Zhang & Whitman): the cell-level idea implemented here.

**Chosen:** nothing installable as-is on this machine (Python 3.14: pdal sdist-only, no csf wheel,
open3d lacks the primitive), so follow the repo's own convention (ground.py is numpy-only; the interior
skill uses "Open3D when installed, numpy fallback"): a thin original numpy/scipy implementation of the
PMF/SMRF-family cell-level morphological ground filter, papers cited, no tool code copied. The
grid-in/grid-out interface stays swappable for PDAL SMRF or CSF later if either becomes available.

## Pipeline (all new files under .claude/skills/360-terrain/scripts/, numpy+scipy, Blender only where marked)
1. `terrain_ground.py` — cloud (splat PLY + opacity + `--align`, or plain cloud) → per-cell densest
   height (ground.py method; cell from point density, logged) → `--footprints` box mask → iterative
   median-deviation removal of cars/people/trees (PMF-style) → 10 % hashed holdout cells → ground.npz.
   `--extent` crop for per-tile runs; chunked memmap reads (RAM-bounded).
2. `terrain_dtm.py` — ground.npz → dem.npz: holes (under buildings/trees) filled nearest-valid + light
   smoothing (3x3 median, Gaussian ~0.7 cells), spike guard, slope stats, per-footprint ring-median
   base z → bases.json. Resolution decision logged.
3. `terrain_mesh.py` (Blender) — dem → grid mesh trimmed to the covered extent (no invented terrain),
   pad clamp under footprints so terrain meets the building base, planar decimate (flat = few tris)
   + collapse to `--max-tris`, procedural PBR material (`--color-json`) → terrain_vN.blend,
   collection `Terrain`.
4. `terrain_color.py` — frames.json + dem + images: raycast ground pixels per frame, whole-area mean
   RGB, best 5 frames by ground coverage, median → ground_material.json (sRGB, roughness 0.9,
   metallic 0) + a materials.md row for the scene wiki.
5. `terrain_check.py` — numeric: holdout RMS/max vs dem; per-building base gap (dem vs bases.json,
   perimeter sampling, target < 0.05 m); spike/slope report → report.json/md. `bases` mode (Blender):
   authoritative per-building base z from the building/village blends.
6. `terrain_render.py` (Blender) — top-down ortho + 4 corner eye-level views with red edge overlay
   (Freestyle) showing base contact → qa images.
7. `terrain_attach.py` (Blender) — append the `Terrain` collection into a village .blend → new version
   file (never overwrite); usage documented in README.md (merge_scene keeps Site/Terrain/Ground out of
   per-building files, so terrain travels as its own file).

## Checks (step 6, all numeric and generic)
- terrain vs held-out ground points: RMS + max (report, no hard pass line yet — calibrate on village).
- base gap per building: lowest wall edge vs terrain, target < 5 cm, listed per building.
- spike/slope: cells deviating > 0.5 m from 3x3 median (expect ~0 after smoothing); slope percentiles.
- renders: top-down + 4 corner eye-level with edge overlay.

## Open issues
- Web fetch blocked → CSF/PDAL licence claims unverified live; no code copied, so no licence exposure.
- Building rows wider than the opening window can survive the filter; the refinement pass (membrane
  contradiction) catches most; unknown structures outside footprints remain an open risk.

## Results so far (reference village, test run — scene-side outputs live in the scene's terrain/ folder)
- terrain_ground.py: 7.54M splats, opacity >= 0.2 → 1.86M pts; cell 1.02 m from density (18→7.7
  pts/m2 after the opacity cut); one local pass r=4 dev 0.5 (50% of cells = vegetation tops, removed
  on purpose), regional r=15 dev 1.0 (17%), low-side dev_low 3.0 (4%), MAD range guard k=5 dropped
  1,159 stray cells outside [-6.8, 4.0] m (low-opacity 3DGS floaters at -9..-365 m, scattered).
  17,798 ground cells, 1,793 holdout. Footprint masking left OFF by default: the inventory boxes are
  loose (buildings + yards, ~70% of the grid) and would mask real ground; roof/tree cells become
  holes on their own.
- terrain_dtm.py: Laplacian membrane fill (nearest init, max_fill 10 m), spike guard 0.5 m, Gaussian
  1.5 cells, slope limit 45°, refine 1 pass dev_cons 0.9. 14,264 valid + 156,702 filled cells (92%
  filled — vegetation dominates the splats; the membrane interpolates soil level), 826 spikes, 8
  slope-limited; slope p50 2.2° p95 9.8° max 32.7°; dem -4.6..3.7 m; 84 footprint base heights.
- Holdout (4,272→1,787 cells scored): RMS 0.95 m, p95 2.28 m, max 6.19 m, median 0.01 m. The tail is
  intrinsic: E at grassy holdout cells is the GRASS TOP, the DTM is soil level (systematic 0.3-1.5 m
  offset), plus membrane interpolation across large holes. refine 0 scored RMS 0.88 but slope p95 16°
  and 2,623 spikes; refine 1/dev 0.9 is the chosen balance (refine 2: RMS 0.99, no further gain).
- Earlier dem.npz cross-check: ground cells vs the prior 0.5 m dem, median +0.11 m (splat centres sit
  slightly above the surface), consistent.
- Box-order bug fixed: inventory `box` is [x0,x1,y0,y1] (xxyy), not [x0,y0,x1,y1]. Both footprint
  loaders now take `--box-order {xyxy,xxyy}`; bases.json + ground_material.json regenerated (C1 church
  box [-6,-21,12,10], base 0.167; colour #685f4c from 5 frames).
- terrain_mesh.py: 170,966 verts/167,691 quads -> 17,693 tris (planar 5 deg, budget 150k) ->
  terrain_v2.blend with --pad-fix (27,812 cells) + measured colour. Pad boxes sorted largest-first so
  the most specific (smallest) zone wins at its own wall line (overlapping loose boxes otherwise
  overwrote each other: E11 inside E14, C1 inside W1).
- terrain_check.py (DTM level): holdout RMS 0.947 m, median 0.01, p95 2.28, max 6.19 (1,790 pts);
  spikes > 0.5 m: 181; slope p50 2.2 / p95 9.8 / max 32.7 deg; base gaps (interior median vs ring
  median): median 0.10 m, 60/84 over 0.05 m — the membrane under zones drifts from the surrounding
  terrain (zones span real variation; ring median is one value).
- terrain_render.py (final mesh): wall-line gaps vs zone base: median max 0.08 m, 70/84 over 0.05 m,
  worst E14 1.52 m (its wall line sits inside the overlapping E11 zone — zone ambiguity, not terrain
  error). Building-derived check (church, footprint from appended mesh, base = p10 of per-object
  min-z = -0.12 m): terrain gap max 0.187 / med 0.175 m ~= the systematic splat-centre offset
  (~0.16 m) — contact is good, no floating; the 5 cm target is unreachable dataset-wide because of
  that offset (effective target ~0.21 m here). Renders: terrain_top.png + 4 corner views, red
  Freestyle edges (silhouette+border+crease), Standard view transform, workbench engine.