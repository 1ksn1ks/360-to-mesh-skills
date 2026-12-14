# 360-terrain-materials HANDOFF (working notes; updated after every step)

## Status
Steps 1-3 DONE 2026-12-14 (classify, measure, library + self-test). Branch `terrain-materials`.
Next: run on the reference scene's coloured cloud + frames.json, calibrate the naming rules on the real
zones, then hand `materials.json` to the terrain branch's `terrain_mesh.py`.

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
- `references/sources.md` — research citations with licences (AmbientCG/Poly Haven CC0 verified live;
  Semantic3D CC BY-NC-SA verified; nothing copied).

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