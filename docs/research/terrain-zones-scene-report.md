# Terrain-zones scene report — the test scene, 2026-12-15

Report-only run of the `terrain-zones` chain (steps 2-7 + measure-from-grid) on the test scene.
No code was changed, no thresholds tuned, no rules set, nothing merged.
No Blender and no bridge were used: the whole chain is numpy/scipy/Pillow.

Sections 1-10 describe the first run, when only 194 of the 1502 posed frames were on disk (191
pass the <=20 deg-up filter). Section 11 is the rerun after the full frame set was copied in
(1502 on disk, 1492 pass the filter): same commands, same defaults, outputs regenerated in place.

Scripts: `.claude/skills/360-terrain-materials/scripts/` (`terrain_obs.py`, `terrain_sun.py`,
`terrain_zones.py`, `terrain_paths.py`, `terrain_materials_measure.py`).
HANDOFFs read first: `360-terrain/HANDOFF.md` (all steps DONE 2026-12-14) and
`360-terrain-materials/HANDOFF.md` (terrain-zones section: steps 0-3 done, 4-7 written not
calibrated, texture bug open).

## Environment

- Python 3.14.4, numpy 2.3.5, scipy 1.16.3, Pillow 12.1.1 (system python).
- Scene: the test scene folder; DTM `terrain/dem.npz` (503x466, G 1.0174 m, 170,966 covered
  cells), bases `terrain/bases.json` (84 boxes, xxyy order), frames `data/transforms.json`
  (1502 frames; **194 have images on disk in `data/images/`, 191 pass the <=20 deg-up filter**).
- Occluder cloud: `data/splat_full.ply` + `data/world_align.json` (1,863,954 splats at the default
  min-opacity 0.2). **Cloud decision:** the reference numbers (38 % of mesh observed / 54 % of
  ground cells) imply a ground share of 38/54 = 0.70 of the mesh; `splat_full.ply` reproduces that
  exactly (ground share 0.707, dsm-dem p50 0.06 m). The first attempt with `data/points.ply`
  (1.38 M world points) gave ground share 0.375 and dsm-dem p50 1.59 m — its sparse per-cell 95th
  percentile sits above the soil, marks 60 % of covered cells as occluders and blocks 96 % of the
  sight lines of the closest frame (0 visible of 963). `points.ply` is the colour source of the
  older classification runs, not the occluder DSM. The `points.ply` attempt was overwritten by the
  splat run; nothing else was kept from it.

## Commands (all defaults unless shown; run from the test scene folder)

```bash
S=/path/to/repo/.claude/skills/360-terrain-materials/scripts
python3 $S/terrain_obs.py --frames data/transforms.json --dem terrain/dem.npz \
    --cloud data/splat_full.ply --align data/world_align.json --bases terrain/bases.json \
    --out terrain_zones/obs.npz --preview terrain_zones/obs_preview.png
python3 $S/terrain_sun.py --obs terrain_zones/obs.npz --dem terrain/dem.npz \
    --out terrain_zones/sun.npz
python3 $S/terrain_zones.py --obs terrain_zones/obs.npz --sun terrain_zones/sun.npz \
    --dem terrain/dem.npz --inspect --out /tmp/zones_inspect_dummy.npz
python3 $S/terrain_zones.py --obs terrain_zones/obs.npz --sun terrain_zones/sun.npz \
    --dem terrain/dem.npz --out terrain_zones/zones.npz --preview terrain_zones/zones_preview.png
python3 $S/terrain_paths.py --zones terrain_zones/zones.npz --bases terrain/bases.json \
    --out terrain_zones/zones_paths.npz --preview terrain_zones/zones_paths_preview.png
python3 $S/terrain_materials_measure.py --zones terrain_zones/zones_paths.npz \
    --obs terrain_zones/obs.npz --sun terrain_zones/sun.npz \
    --out terrain_zones/materials_obs.json
```

`--inspect` needs `--out` (it returns before writing; the dummy path stays empty). No `--rules` was
passed: `DEFAULT_RULES` in `terrain_zones.py` were used as-is.

## 1. Evidence grid (`terrain_zones/obs.npz`, 24.7 s)

191 frames, 1,933,840 ground sub-cells of 0.254 m (120,865 of 170,966 DTM cells are ground,
42,994 occluder cells). Checks (`obs.json`):

| check | value |
|---|---|
| observed_share_of_mesh | 0.180 |
| observed_share_of_ground | 0.254 |
| ground_share_of_mesh | 0.707 |
| median_obs_per_seen_cell | 1 |
| split_half_dE76 (71,011 cells) | median 6.01, p90 16.75 |
| gains | off (default); p5/p95 1.00/1.00 |

Reference (log 72 / HANDOFF): 38 % of mesh observed, 54 % of ground, dE76 median 3.77 / p90 11.12.
Ground share matches (0.707); coverage and split-half agreement are worse here because only 191 of
the reference's 1502 frames have images on this machine — a data limit, not a code difference.

## 2. Sun / shadow / white balance (`terrain_zones/sun.npz`, `sun.json`)

Fitted sun **az 196.0, el 21.0, corr 0.538** — same direction as the reference (az 196, el 21,
corr 0.36-0.51). Telemetry: none supplied (no SRT on this machine), source `fit`, hard shadows on.

Grey-card / white-balance values (the chain's only grey reference is the gray-edge illuminant; the
physical grey card of HANDOFF TODO step 9 is **not implemented anywhere in the chain**):

| value | R | G | B |
|---|---|---|---|
| shadow ratio (lit/shadow, paired edge cells) | 5.544 | 3.358 | 1.992 |
| gray-edge illuminant (`illuminant_rgb`) | 1.232 | 0.945 | 0.767 |
| white-balance gains (`wb`, luminance-preserving inverse) | 0.7930 | 1.0339 | 1.2739 |

Checks: IoU(predicted shadow, dark cells) 0.504; paired cells 7,459; global lit/shadow luminance
ratio 4.133; ratio_red_ge_blue true; shadow share of observed cells 0.474. Reference illuminant was
1.22/0.94/0.79 — the same golden-hour tint.

## 3. Zones, inspect (`terrain_zones/zones_inspect.log`)

k = 8 by BIC (2: 1,851,863.4 ... 8: 1,627,247.3). Centres after shade-ratio + white-balance
correction (Lab of corrected colour, tex = log(luminance spread / mean)):

| cluster | share | L | a | b | tex | name (DEFAULT_RULES) |
|---|---|---|---|---|---|---|
| 0 | 0.13 | 50.2 | -13.3 | 32.7 | -2.04 | grass |
| 1 | 0.24 | 44.0 | -4.0 | 11.7 | **-6.91 (floor)** | grass |
| 2 | 0.14 | 35.5 | -10.2 | 20.3 | -1.55 | grass |
| 3 | 0.08 | 78.5 | -3.6 | 52.6 | -3.08 | paving |
| 4 | 0.11 | 64.3 | 5.1 | 24.2 | -2.51 | paving |
| 5 | 0.02 | 99.2 | -5.0 | 15.2 | -3.92 | grass |
| 6 | 0.13 | 62.5 | -1.3 | -0.3 | -2.91 | concrete |
| 7 | 0.15 | 38.9 | -0.8 | 9.5 | -1.49 | gravel |

No unclassified cluster in this run. The HANDOFF trial cluster "neutral grey road L58 a-1 b2
unclassified" does not exist here; the nearest neutral cluster (6: L 62.5, a -1.3, b -0.3) is named
`concrete` (L >= 60, chroma 1.3 <= 12). Cluster 1 sits at the tex floor — the texture bug (below).

## 4. Zones, full run (`terrain_zones/zones.npz`, `zones.json`, `zones_preview.png`)

Classes: concrete, grass, gravel, paving (8 clusters, no merges triggered: all `groups` distinct).

Checks: observed 0.180 / inferred 0.289 / **inferred_far 0.532** of the mesh (over half the mesh is
more than `--max-fill` 10 m from any observation and takes the main non-path class `grass`);
components concrete 112, grass 140, gravel 215, paving 248; islands under min area 1; jaggedness
1.357; **holdout accuracy 0.616 vs nearest-neighbour 0.665** (the mean-field fill is worse than the
plain nearest-neighbour it is meant to replace on this scene); class shares concrete 0.055,
grass 0.786, gravel 0.068, paving 0.091.

Per-class corrected sRGB of the observed, non-far cells (`zones.json` stats): concrete [151,154,153],
grass [96,102,56], gravel [99,92,75], paving [199,169,98].

## 5. Paths (`terrain_zones/zones_paths.npz`, `paths.json`, `zones_paths_preview.png`)

Checks: components before/after concrete 110/110, gravel 211/210, paving 242/242; **211 strips,
5,927.3 m of strip** (concrete 49, gravel 75, paving 87); 1 bridge (gravel, 1.3 m long, 0.61 m wide,
from [24.27,-169.62] to [24.02,-168.35]); bridged share 0.000; **252 dangling ends**; width CV
median 0.17; bridge cells inside base boxes 0. No `soil` class, so no `dirt_path` was produced.
Labels differ from `zones.npz` in 13 cells only (the bridge fill), so the path map is the zone map
plus strip/bridge bookkeeping.

## 6. Measure from the evidence grid (`terrain_zones/materials_obs.json`)

`--obs --sun` mode, 5 frames per class (the rule), white balance applied, lit interior eligible
cells, non-bridged:

| class | measured hex | as photographed | MAD (sRGB) | variation | eligible cells | frames (records) |
|---|---|---|---|---|---|---|
| concrete | #979999 | #a89789 | 1.0 | 0.254 | 43,046 | 01284 (10181), 00289 (4439), 00258 (4285), 00230 (4221), 00197 (3944) |
| grass | #666e37 | #726c30 | **13.1 warn** | 0.529 | 132,750 | 00768 (21237), 01005 (23970), 00280 (10477), 00271 (9487), 01216 (9358) |
| gravel | #716254 | #7e604b | 9.2 | 0.463 | 34,980 | 00546 (6188), 00415 (5916), 00445 (2194), 01255 (1516), 01005 (2887) |
| paving | #a28b69 | #b4895e | **13.0 warn** | 0.229 | 9,381 | 01420 (1660), 00445 (1654), 00715 (1368), 00768 (1101), 01249 (567) |

All four classes measured from photos (source `photos`, n=5 each); roughness/metallic are the
generic defaults (grass 0.9, gravel 0.95, concrete 0.8, paving 0.75; metallic 0). Two MAD warnings
above 12.0 (grass, paving) — the known lit/shade mix inside a frame.

## 7. Images

| file | what it shows |
|---|---|
| `terrain_zones/obs_preview.png` | evidence grid: per-cell corrected colour, black = unobserved |
| `terrain_zones/zones_preview.png` | zone map, class palette concrete red / grass green / gravel blue / paving yellow; dark green = inferred_far (half brightness); black = outside the DTM mesh |
| `terrain_zones/zones_paths_preview.png` | same map after the path step; bridged cells white (20 cells, 1 bridge) |

The observed part of the zone map is speckled (215 gravel / 248 paving components, jaggedness
1.357, holdout 0.616 < NN 0.665); the inferred_far halo (53 % of the mesh) is smooth by
construction.

## 8. Texture bug — exact symptoms and reproduction

Symptom (reproduced): `terrain_zones.py --inspect` puts cluster 1 (share 0.24, L 44.0 a -4.0
b 11.7) at **tex -6.91**, which is `log(1e-3)`, the floor of
`np.log(np.clip(tex/Lm, 1e-3, 10.0))` in `terrain_zones.py`. The reference run had two such
clusters (grass L39 and asphalt L38); here one cluster of share 0.24 — the second largest — sits at
the floor, and its name (`grass`, via a <= -4.0 + ExG) is decided by a/b alone because tex carries
no information. At the floor the tex gates of the rules are saturated: `asphalt` requires
tex <= -1.6 (passes), `soil`/`gravel` require tex >= -2.3 / -1.6 (fail), so any floor cluster can
only be named grass/paving/concrete/asphalt-on-chroma, never soil or gravel.

Mechanism (measured, `/tmp` analysis of `obs.npz` + `zones.npz`):

- Cell-level tex is **never NaN** for observed cells (0 of 491,539): the `nan_to_num(tex, 0)` path
  in `terrain_zones.py` never fires on this data. The HANDOFF's "keep_tex is 0/NaN" resolves to
  **0, not NaN**.
- **118,697 of 491,539 observed cells (24.1 %) have tex exactly 0**; only 146 cells lie in
  (0, 1e-3] and non-zero tex starts at p1 = 0.00309 — the distribution is bimodal, exact zero or
  >= 0.003. Zero tex -> log clip -> -6.91.
- For 99.5 % of those cells (118,107) the best-weight slot's own `keep_tex` is 0: the zero is in
  the observation, not in the slot bookkeeping. (The remaining 590 differ only because a float16
  re-read of `keep_w` can reorder near-tied weights; the cell tex from the original float32 argmax
  is still 0.) 67.8 % of all filled slots of affected cells are zero (vs 11.9 % for healthy cells).
- tex = sqrt(max(E[L^2] - E[L]^2, 0)) over the cell's pixel box, so tex == 0 exactly when every
  pixel in the box has the same 8-bit sRGB value. Affected cells are **dark**: median linear
  luminance 0.051 (p25 0.016) vs 0.132 (p25 0.070) for healthy cells; 2.6x darker. Dark smooth
  ground quantises to identical values inside the 3x3-7x7 px box, so the variance is exactly zero.
  The `terrain_obs.py` comment ">= 3x3 px, so texture is never 0" is false in practice: box size
  does not prevent quantisation-flat uniformity.
- Per class (observed, non-far): grass 32.5 % of cells at zero tex, concrete 20.5 %, gravel 14.8 %,
  paving 8.9 %. Spatially concentrated: of 1,783 20x20-cell tiles with >= 50 observations, 153 have
  a zero-tex share > 0.5 and 19 have > 0.8 (max 0.966), median 0.219.
- Not a grazing-angle or resolution artefact: best_cos median 0.656 (affected) vs 0.626 (healthy),
  best-slot keep_w median 0.346 vs 0.335.

Reproduction: run steps 1 and 3 above, then load `terrain_zones/obs.npz` and count
`obs["tex"][observed] == 0` (118,697 of 491,539), and compare per-class zero shares with
`terrain_zones/zones.npz` labels; `--inspect` shows the floor cluster directly. Analysis script used:
`/tmp/texbug_analysis.py` (temporary, not in the repo).

## 9. Comparison with the reference run (log 72 / HANDOFF)

| quantity | reference | this run | why different |
|---|---|---|---|
| occluder cloud ground share | implied 0.70 (38 %/54 %) | 0.707 | same (`splat_full.ply` + align) |
| frames with images | 1502 | 191 | only 194 frames on disk here |
| observed share of mesh | 0.38 | 0.180 | fewer frames |
| split-half dE76 median / p90 | 3.77 / 11.12 | 6.01 / 16.75 | 1 observation per cell median here |
| sun az / el | 196 / 21 | 196.0 / 21.0 | reproduced |
| illuminant R/G/B | 1.22 / 0.94 / 0.79 | 1.232 / 0.945 / 0.767 | reproduced |
| tex-floor clusters | 2 | 1 (share 0.24) | reproduced; fewer frames, different clusters |
| unclassified cluster | 1 (road grey L58 a-1 b2) | 0 | data differs (frame count) |

## 10. Open observations from this run (not acted on)

- Holdout accuracy 0.616 is below the nearest-neighbour 0.665 it is meant to beat; with 53 % of the
  mesh `inferred_far`, the mean-field + min-area stage mostly re-labels the halo.
- 252 dangling strip ends and 215/248 gravel/paving components: the observed part of the map is
  still speckled at this frame density.
- Two MAD warnings (grass 13.1, paving 13.0) above the 12.0 limit.
- `islands_under_min` 1 (must be 0 per the script's own check list).

## 11. Before/after — full frame set copied in (2026-12-15)

Verification first: all 194 frames already on disk are byte-identical (sha256) to the full frame
set, so nothing on disk was touched. The 1308 missing frames were copied in (existing files never
overwritten), EXIF stripped from every new frame (none carried EXIF), and afterwards all 1502 posed
names have a file. The chain was rerun with the exact same commands and defaults; all
`terrain_zones/*` outputs were regenerated in place.

| quantity | before (194 on disk / 191 filtered in) | after (1502 on disk / 1492 filtered in) |
|---|---|---|
| observed share of mesh | 0.180 | **0.382** (ref 0.38) |
| observed share of ground | 0.254 | **0.541** (ref 0.54) |
| median obs per seen cell | 1 | 9 |
| split-half dE76 median / p90 | 6.01 / 16.75 (71,011 cells) | **3.74 / 10.99** (944,026 cells; ref 3.77 / 11.12) |
| sun az / el / corr | 196.0 / 21.0 / 0.538 | 196.0 / 21.0 / 0.481 |
| gray-edge illuminant R/G/B | 1.232 / 0.945 / 0.767 | 1.216 / 0.947 / 0.791 |
| white-balance gains R/G/B | 0.7930 / 1.0339 / 1.2739 | 0.8052 / 1.0339 / 1.2374 |
| shadow ratio R/G/B (paired cells) | 5.544 / 3.358 / 1.992 | 3.139 / 2.456 / 1.877 |
| classes | 4: concrete, grass, gravel, paving | 6 + dirt_path: asphalt, concrete, grass, gravel, paving, soil |
| tex-floor (-6.91) clusters | 1 (share 0.24, named grass) | 2 (grass share 0.07, asphalt share 0.08) — reproduces the reference's two |
| inferred_far | 0.532 | 0.341 |
| holdout accuracy vs nearest-neighbour | 0.616 vs 0.665 | 0.619 vs 0.683 |
| jaggedness | 1.357 | 1.284 |
| islands under min area | 1 | 5 |
| path strips, total length | 211, 5,927.3 m | 341, 11,901.4 m (asphalt 40, concrete 42, gravel 119, paving 52, dirt_path 88) |
| dangling strip ends | 252 | 207 |
| bridges | 1 | 9 (16.2 m bridged, share 0.001) |
| MAD concrete / grass / gravel / paving | 1.0 / 13.1 / 9.2 / 13.0 | 5.0 / 1.1 / 7.3 / 4.5 |
| MAD asphalt / soil / dirt_path | — | 4.2 / 10.3 / 4.9 |
| MAD warnings above 12.0 | 2 (grass 13.1, paving 13.0) | 0 (paving instead warns "only 2 usable frames") |
| tex == 0 share of observed cells | 24.1 % (118,697 / 491,539) | **15.6 % (162,816 / 1,045,752)** |
| zero-tex share per class (observed, non-far) | grass 32.5, concrete 20.5, gravel 14.8, paving 8.9 (%) | asphalt 83.5, concrete 16.8, grass 12.5, gravel 15.1, paving 11.7, soil 4.5 (%) |
| zones vs paths label difference | 13 cells | 64,796 cells (the dirt_path strips) |

Notes:

- Coverage now matches the reference run (0.382 vs 0.38 of mesh, 0.541 vs 0.54 of ground cells,
  dE76 3.74/10.99 vs 3.77/11.12): the 191-frame gap behind sections 1-10 was a data limit, not a
  method difference. 10 of the 1502 frames are excluded by the <=20 deg-up filter (1492 used).
- Holdout accuracy is still below the nearest-neighbour baseline (0.619 < 0.683), the same pattern
  as the sparse run; `islands_under_min` rose 1 -> 5.
- The texture bug is unchanged and was not fixed here: tex is still exactly 0 on dark
  quantisation-flat pixel boxes (median linear luminance 0.046 for zero-tex cells vs 0.125 for
  healthy ones). The new asphalt cluster is 83.5 % zero-tex, so its naming rests on a/b alone.
- Corrected sRGB of the observed, non-far cells: concrete [151,152,152] (was [151,154,153]),
  grass [98,105,55] (was [96,102,56]), gravel [89,85,71] (was [99,92,75]), paving [255,234,204]
  (was [199,169,98]); new classes asphalt [37,43,37], soil [174,145,107].

## Proposed settings-log entry (NOT applied — `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` untouched)

| 73 | 2026-12-15 | Full terrain-zones chain (obs -> sun -> zones -> paths -> measure-from-grid) run on the test scene from this machine, report only (`docs/research/terrain-zones-scene-report.md`); occluder cloud settled as `splat_full.ply` + `world_align.json` (ground share 0.707 = the reference's implied 0.70; `points.ply` inflates the DSM +1.59 m and blocks 60 % of cells) | 191/1502 frames on disk: observed 0.18 of mesh (ref 0.38), dE76 6.01/16.75 (ref 3.77/11.1); sun az 196 el 21 corr 0.538 and illuminant 1.232/0.945/0.767 reproduce the reference; 8 clusters -> 4 classes, no unclassified; 211 strips / 5,927 m, 1 bridge, 252 dangling; 4 classes measured from photos, MAD 1.0/13.1/9.2/13.0; texture bug reproduced: tex exactly 0 on 24.1 % of observed cells (dark quantisation-flat pixel boxes; keep_tex is 0, never NaN), cluster share 0.24 at the -6.91 floor; holdout 0.616 < NN 0.665 | kept (run), no code or threshold change | the frame-count gap is a data limit of this machine, not a method difference; the tex zero is quantisation, so a fix belongs in `terrain_obs.py` texture (e.g. sRGB-space spread or a floor above the clip), owner decision | — |