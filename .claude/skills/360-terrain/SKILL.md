---
name: 360-terrain
description: Universal terrain stage - a game-ready ground mesh around and under the buildings of a drone-to-mesh scene, from the drone's own data only (GPS-scaled sparse point cloud + cameras; no city/GIS/DEM downloads, no photo-projected textures). Ground points -> DTM -> mesh + measured PBR colour -> numeric checks (holdout, base gaps, spikes/slope) -> renders -> attach into the village. Use when a scene needs its terrain, or before a merge that should include ground.
---

# 360-terrain (universal terrain from drone data only)

One collection `Terrain`, one file per scene, nothing invented outside the data. Runs on any scene with the GPS-scaled sparse
point cloud (or a 3DGS splat PLY) and camera frames; a reference scene is only the test set.
Full CLI recipes: [README.md](README.md). Pipeline order and the rules below are the checklist.

## Pipeline (scripts/, run in order)
1. `terrain_ground.py` - sparse cloud -> ground cells: per-cell densest height (the validated `ground.py` rule,
   histogram mode + median in bin), PMF/SMRF-family median-deviation passes (local r=4 dev 0.5 for cars/people,
   regional r=15 dev 1.0 for trees/roofs, low-side dev_low 3.0 for strays), median/MAD range guard, 10 % hashed
   holdout -> `ground.npz`. `--footprints` is opt-in: loose inventory boxes would mask real ground.
2. `terrain_dtm.py` - ground cells -> height grid: holes (under buildings/trees) filled as a Laplace membrane
   from the nearest valid cells within `--max-fill` (farther holes stay empty and trim the mesh), spike guard,
   normalised Gaussian, slope limit, refinement pass (cells contradicting the membrane = vegetation/stray ->
   drop, rebuild) -> `dem.npz`; `--footprints` also writes per-zone base heights `bases.json`.
3. `terrain_color.py` - measured ground colour per the materials rule: median of whole-area averages over the
   `--best` (5) frames with the most ground pixels (cameras raycast against the DTM; footprint-box hits dropped
   as facade) -> `ground_material.json` (sRGB, roughness 0.9, metallic 0) + a `materials.md` row.
4. `terrain_mesh.py` (Blender) - grid -> game-ready mesh over COVERED cells only (nothing invented), quads per
   2x2 block, planar decimate then collapse to `--max-tris`; `--pad-fix --bases` sets terrain to each zone base
   under its box (boxes sorted largest-first: the most specific zone wins at its own wall line); clean PBR
   material via `color_mgmt.apply_measured_color` -> versioned `terrain_vN.blend`, collection `Terrain`.
5. `terrain_check.py` - numeric, generic: holdout RMS/max vs the ground points the DTM never saw; per-zone base
   gap (interior median vs ring median, target 5 cm); spikes vs 3x3 median; slope percentiles -> `check.json/md`.
6. `terrain_render.py` (Blender) - top-down ortho + 4 corner eye-level views with a red Freestyle edge overlay
   (base contact), Standard view transform; also the final-mesh wall-line gap per zone and a building-derived
   base check (footprint + lowest grounded geometry from the appended building blend) -> `qa/` images +
   `base_gaps_mesh.json`.
7. `terrain_attach.py` (Blender) - append the `Terrain` collection into a village .blend -> new versioned file
   (merge keeps per-file Site/Terrain/Ground out of the village, so terrain travels as its own file).

## Rules
- Drone data only. No city/GIS/DEM downloads; the grid interface is swappable for PDAL SMRF / CSF later.
- Holdout cells are excluded from the DTM fit and used only for scoring - the RMS is honest.
- No photo-projected or baked textures: procedural PBR only, colour = measured median (step 3).
- Never overwrite: every .blend output is versioned (`_vN`).
- Everything generic: no location- or user-specific paths/names in the scripts; pass scene paths as arguments.
- Log every settings change in `docs/SETTINGS_AND_EXPERIMENTS_LOG.md`.

## Known limits (village test set)
- Splat centres sit ~0.16 m above the surface, so base gaps carry that systematic offset; the 5 cm target is
  effectively ~0.21 m on this dataset. Contact (no floating) is what the renders verify.
- Loose inventory boxes overlap; zone base gaps above 5 cm are mostly zone ambiguity (a wall line inside a
  larger zone), not terrain error. The building-derived check is authoritative for the rendered building.
- Holdout tail (max ~6 m) is intrinsic: grass-top points vs soil-level DTM across large filled holes.
## Sources (algorithms cited, no code copied)
- PMF: K. Zhang et al., "A progressive morphological filter for removing nonground measurements from airborne
  LIDAR data", IEEE TGRS 41(4), 2003 - the windowed median-deviation passes.
- SMRF: T. J. Pingel, K. C. Clarke, W. A. McBride, "An improved simple morphological filter for the terrain
  classification of airborne LIDAR data", ISPRS J. 77, 2013 (PDAL `filters.smrf`) - the swap-in target.
- CSF: W. Zhang et al., "An easy-to-use airborne LiDAR data filtering method based on cloth simulation",
  Remote Sensing 8(6), 2016 - the other swap-in target.
- Densest height per cell: this repo's `360-outline-fit/scripts/ground.py`.
