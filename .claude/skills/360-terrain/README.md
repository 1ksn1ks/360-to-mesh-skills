# 360-terrain - usage

Universal terrain stage: a game-ready ground mesh around and under the buildings, from the drone's own data
only. One collection `Terrain` per scene, shipped as its own file (the merge keeps per-file ground out of the
village; `terrain_attach.py` puts it back). See [SKILL.md](SKILL.md) for the pipeline rules.

Inputs (scene-side, never in the repo): the GPS-scaled sparse point cloud from the GLOMAP alignment
(or a 3DGS splat PLY + `world_align.json`), camera frames (`transforms.json` + images), optionally an inventory of footprint boxes.

## 1. Ground points
```bash
python3 scripts/terrain_ground.py --cloud data/splat_full.ply --align data/world_align.json \
    --min-opacity 0.2 --out terrain/ground.npz
```
Per-cell densest height (the `360-outline-fit/ground.py` rule), then PMF/SMRF-style median-deviation passes
(local r=4 dev 0.5, regional r=15 dev 1.0, low-side 3.0) and a median/MAD range guard. 10 % of cells are
hashed into a holdout and kept out of the DTM. `--extent x0,x1,y0,y1` crops for per-tile runs;
`--footprints inventory.json --box-order xxyy` masks boxes (opt-in: loose boxes hide real ground).
Cell size comes from point density (`--pts-per-cell`, `--cell-min/max`); deviations: `--dev-spike`,
`--dev-regional`, `--dev-low`, `--range-k`, `--regional-radius`, `--holdout`.

## 2. DTM (height grid)
```bash
python3 scripts/terrain_dtm.py --ground terrain/ground.npz --footprints survey/inventory.json \
    --box-order xxyy --out terrain/dem.npz --bases terrain/bases.json
```
Holes (under buildings/trees) fill as a Laplace membrane from the nearest valid cells within `--max-fill 10`;
farther holes stay empty and trim the mesh (nothing invented). Spike guard `--spike-dev 0.5`, Gaussian
`--smooth 1.5` cells, slope limit `--max-slope 45`, refinement `--refine 1 --dev-cons 0.9` (cells
contradicting the membrane are vegetation/stray -> dropped, rebuilt). `--bases` writes per-zone ring-median
base heights. Holdout cells are excluded from the fit.

## 3. Measured ground colour
```bash
python3 scripts/terrain_color.py --frames data/transforms.json --dem terrain/dem.npz \
    --footprints survey/inventory.json --box-order xxyy --out terrain/ground_material.json
```
Materials rule: median of whole-area averages over the 5 best frames. Here the area is ground: cameras are
raycast against the DTM, ground pixels averaged per frame, best `--best 5` frames by ground-pixel count give
the median. Footprint-box hits are dropped (facade). Prints a `materials.md` row. `--min-px 500`, `--stride 4`,
`--max-depth 30`.

## 4. Game-ready mesh (Blender)
```bash
blender -b --python scripts/terrain_mesh.py -- --dem terrain/dem.npz --bases terrain/bases.json \
    --color-json terrain/ground_material.json --pad-fix --out terrain/terrain.blend
```
Quads over covered cells only, planar decimate (`--planar-angle 5`) then collapse to `--max-tris 150000`.
`--pad-fix` sets terrain to each zone base under its box, blended over `--pad-margin 1.5` m (boxes sorted
largest-first so the most specific zone wins at its own wall line). Material: measured sRGB through
`color_mgmt.apply_measured_color` (roughness/metallic from the JSON), else neutral default. Never overwrites:
`terrain.blend` -> `terrain_v1.blend` -> ... Collection `Terrain`, object `Terrain`.

## 5. Numeric checks
```bash
python3 scripts/terrain_check.py --dem terrain/dem.npz --ground terrain/ground.npz \
    --bases terrain/bases.json --out terrain/check.json
```
Holdout RMS/max vs the ground points the DTM never saw; per-zone base gap (interior median vs ring median,
target `--gap-limit 0.05` m); spikes vs 3x3 median (`--spike-dev 0.5`); slope percentiles. Writes `check.json`
+ `check.md`.

## 6. Renders + final-mesh base check (Blender)
```bash
blender -b --python scripts/terrain_render.py -- --terrain terrain/terrain_v1.blend \
    --buildings buildings/b01/b01_v3.blend --bases terrain/bases.json --building B01 --out terrain/qa
```
Top-down ortho (`--res-top 720x720`) + 4 corner eye-level views (`--res 960x600`, `--eye 1.6`, `--cam-dist 6`)
with a red Freestyle edge overlay, Standard view transform. Target box: `--building ID`, else the largest box
in `--bases`. Also measures wall-line gaps per zone and a building-derived base check (footprint from the
appended meshes, base = p10 of per-object lowest z) -> `qa/base_gaps_mesh.json`.

## 7. Attach into the village (Blender)
```bash
blender -b --python scripts/terrain_attach.py -- --village export/village_v1.blend \
    --terrain terrain/terrain_v1.blend --out export/village_with_terrain.blend
```
Appends the `Terrain` collection into the village and saves a new versioned file (never overwrites).

## Village test results (reference scene, 2026-12-14)
Ground 17,798 cells (opacity >= 0.2, cell 1.02 m); DTM 14,264 valid + 156,702 filled (92 %), slope p95 9.8°;
holdout RMS 0.947 m / max 6.19 m; mesh 17,693 tris (budget 150k) with pad-fix + colour #685f4c; zone base
gaps median 0.08 m (worst = overlapping-zone ambiguity); reference building-derived gap max 0.187 m ~= the
systematic splat-centre offset (~0.16 m) - contact good, no floating.