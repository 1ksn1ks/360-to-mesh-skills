# 360-terrain-materials HANDOFF (working notes; updated after every step)

## Status
Steps 1-3 DONE 2026-12-14 (classify, measure, library + self-test). Branch `terrain-materials`.
Real-scene run on ~/church_test/brezovica DONE 2026-12-14 (see below). Next: fix the lighting-driven
split (see Open) before handing materials.json to the terrain branch's `terrain_mesh.py`.

## Files (all new; nothing of the terrain branch touched)
- `scripts/terrain_materials_classify.py` — coloured cloud (+ optional `360-terrain` ground.npz) ->
  zones.npz/zones.json: per-cell median RGB, texture, plane normal; seeded k-means + centroid naming;
  3x3 majority filter; unclassified stays unclassified.
- `scripts/terrain_materials_measure.py` — zones + cloud + frames.json -> materials.json: the 5-photo
  rule per class (sample_materials conventions), nearest-hit occlusion, cloud-median fallback flagged.
- `scripts/terrain_materials_lib.py` — Blender (bridge `BL_PORT=9877`): `tm_<class>` materials via
  `color_mgmt.apply_measured_color` + Noise->Bump, optional grass cross-cards (4 tris each), optional
  sun+sky swatch preview (Standard view transform); saves via `save_new.save(dir, "terrain_materials")`.
- `scripts/terrain_materials_selftest.py` — synthetic patch, no Blender: known-good passes, injected
  wrong colours fail (recall collapse), grey patch refuses to guess.
- `scripts/terrain_materials_render.py` — Blender: zone mesh (quad per classified cell, `tm_<class>`
  per face, heights from `--dem`) + top-down ortho and two eye-level renders, sun+sky, Standard view.
- `references/sources.md` — research citations with licences (AmbientCG/Poly Haven CC0 verified live;
  Semantic3D CC BY-NC-SA verified; nothing copied).

## Real-scene run (~/church_test/brezovica, 2026-12-14)
- Inputs: `data/points.ply` (coloured world cloud) + `terrain/ground.npz` (terrain stage) +
  `data/transforms.json` (194 frames on disk). Outputs in `terrain_materials/`.
- Classes: soil 5808 cells (18%, cloud [135,114,86]), grass 6490 (20%, [94,91,43]),
  asphalt 20502 (63%, [88,82,55]). 32800 classified cells of 234398; concrete/gravel/paving
  clusters never got named (merged into soil/asphalt by the rules).
- Photo measurement converged: #9e918f / #827770 / #92867b with MAD 11.1 / 14.8 / 23.5 warnings —
  the zones mix shadow and sun, so per-class photo averages cannot separate.
- Misclassification (lighting-driven, not material-driven): shadowed ground of any material ->
  "asphalt"; sunlit warm ground -> soil or grass. Paving-like cells (light neutral, 501): 311 ->
  asphalt, 189 -> soil (largest blobs x[29,34] y[22,84] asphalt; x[28,29] y[41,45] soil).
  Dirt-like cells (warm brown, 4931): only 921 -> soil; 1489 -> grass (blobs x[202,206] y[-110,-103],
  x[78,82] y[0,8]); 2521 -> asphalt (blobs x[-18,-2] y[-81,-77], x[211,215] y[-110,-99]).
- Renders: `terrain_materials/renders/zones_top.png` (zone shapes readable, colours converged),
  `zones_eye_a/b.png` (sparse quads at 1.7 m — weak by nature, the zone map covers ~14% of the extent).
- Fix applied en route: per-class stats now use cells with ground data only (the 3x3 majority filter
  spreads labels into no-data cells; the median over those was [0,0,0]).

## Verified runs (2026-12-14)
- Self-test: 21/21 PASS (recall 1.00 per class; colours within 14/255 of truth; swapped grass/asphalt
  recall collapses to 0.00 and is caught; grey patch exits "every cluster stayed unclassified").
- Bridge 9877: reset -> plane -> library: 5 materials, 200 cards = 800 tris on a 10x10 m plane,
  `terrain_materials_v1.blend` via save_new, preview sheet with correct swatch colours + bump.
  Preview sky at Background strength 0.2 (Nishita at 1.0 washes swatches out under Standard).

## Decisions
- Files live under `.claude/skills/360-terrain-materials/` (repo convention; the brief's `skills/` and
  `tools/` paths do not exist in this repo — every script sits in its skill's `scripts/`).
- Grass in Lab is `a* < 0` (first naming draft had the sign wrong and named grass "soil").
- `360-terrain`'s planned `terrain_color.py` (one ground colour) is superseded by step 2 here.

## Open
- Naming thresholds are synthetic-calibrated defaults; calibrate on the real scene's zones (`--rules`).
- Soil/paving/concrete can merge in deep shadow — honest compromise, shown in the preview.
- Real scene shows the rules split by LIGHTING (shadow -> asphalt, sun -> soil/grass), so roads and
  dirt paths get no material of their own. Fix globally (not per site): shade-normalise cell colours
  before k-means (divide by an estimated local illuminance), or classify in a lighting-invariant space.
  Not done yet; owner said do not change the method per building or per area.