# Tree recipe calibration: card numbers → TreeGen recipe factors, measured per profile class

Date: 2026-12-14 (18-preset sample grid); **revised 2026-12-15 with the full-coverage grid** (every
preset in every profile class). Branch: `tree-calibration`. Research/measurement job only — no
pipeline code changed.

`docs/research/tree-source.md` §e says the card→recipe mapping factors must be **measured once per
profile class** (universal, never per tree). This note does that measurement over the **whole
preset catalogue** and states how step 5 (`site_kit.py`) should use the factors. Raw data:
`/tmp/treecal/results.csv` (1,134 runs, one row per run; committed copy
`docs/research/data/tree-calibration.csv`); fitted numbers in `/tmp/treecal/factors_full.json`.
The settings-log entry is at the end. It was proposed as 83 and applied as row 93 of
`docs/SETTINGS_AND_EXPERIMENTS_LOG.md` at merge (83 was already taken), as results only:
tree presets and budgets are still open decisions.

## 1. Sources and environment

- TreeGen Studio v2.14.0 (ProcThreeTree), MIT. Kits from release v2.14.0; sha256 re-verified
  2026-12-15 against the release `SHA256SUMS` (`TreeGen-Blender.zip` 70957acf…,
  `TreeGen-Engines.zip` 976ced66…, both OK). Generator: `/tmp/treegen/blender/dist/blender/generator.cjs`;
  add-on measurement driver: `/tmp/treecal/measure_tree.py`. Preset catalogue metadata
  (names/kinds/tags) parsed from a checkout of the MIT repo at commit `bcd4ba2` "Release v2.14.0"
  (`/tmp/treegen/repo`).
- Blender 5.3.1 background mode only (`blender -b --factory-startup`), Node v22.22.1. No bridge
  (9876/9877/47831), no browser, no WebGL2, no network by the generator.
- Recipe fields used: `species`, `height`, `spread`, `start`, `seed`. Everything else default,
  including `lod.profile` = `game` (the default) and species-default `radius`/`branches`/colours.
- **Seed rule:** fixed per preset — the 18 sample presets keep their 2026-12-14 seeds (1001–1018);
  every new preset gets 2001+ in (class, alphabetical) order. Pitfall found while building the
  full-coverage runner: the generator rejects a non-integer seed with `Invalid seed` — seeds must
  be JSON ints, not strings.

## 2. Profile classes

Class = leaf type × crown shape — the two axes the card fit exposes (`site_card.py` `fit_tree`:
leaf_type broadleaf/conifer/bare; profile round/conical/columnar). TreeGen presets were classified
from the catalogue rows in the repo checkout (`[name, latin, kind, regions, habitats, tags]` string
arrays under `src/`), intersected with the generator's `species.json` keys (1,362 names).
Kind → leaf type: Broadleaf → broadleaf, Conifer → conifer, Palm → palm. Tag → shape: `conical` →
conical, `columnar` → columnar, everything else (spreading, rounded, arching, weeping, flat-topped,
irregular, tiered, pendulous, …) → round. **All 168 classified presets are measured** (the
remaining 1,194 species.json keys have no catalogue row with a tree kind and stay unclassified).

| class | presets | runs |
|---|---|---|
| broadleaf-round | 108 | 683 |
| conifer-round | 33 | 233 |
| conifer-conical | 11 | 101 |
| palm-round | 10 | 60 |
| conifer-columnar | 3 | 39 |
| broadleaf-columnar | 2 | 12 |
| broadleaf-conical | 1 | 6 |
| **total** | **168** | **1,134** |

## 3. Grid (full coverage + legacy rows)

- Full pass (2026-12-15): every preset × `height` ∈ {4, 8, 12} m × `spread` ∈ {0.25, 0.55},
  `start` = 0.3 → 168 × 6 = **1,008 combos** (882 new runs; 126 combos already present in the CSV
  and skipped: 108 from the sample grid, 18 from the pre-flight smoke test).
- Legacy sample rows (2026-12-14, kept in the same CSV): 18 presets × 13 runs = 234 rows —
  {4, 8, 12} m × {0.25, 0.40, 0.55} at start 0.3 (108 of which are the full-pass combos above)
  plus a start sweep {0.1, 0.2, 0.4, 0.5} at h 8, spread 0.4 (126 rows). These remain in the fit
  as the only start-variation evidence.
- **1,134 runs total, every run `status=ok`** (no generate/import failures, no timeouts).

## 4. Measurement

One Blender background process per run imports the PTT via the add-on's `grow()` (module import,
no add-on registration, no save) and measures mesh vertices transformed by `matrix_world`:

- `bark_height` = max z of `bark_LOD0`; `total_height` = max z over all meshes (leaf tips included)
- `crown_base` = min z of `leaf_LOD0`; `crown_radius` = max horizontal distance from the Z axis
  over `leaf_LOD0` vertices; triangles per part (bark/leaf/other) and total

Driver (`/tmp/treecal/measure_tree.py`):

```python
import importlib.util, json, sys
import bpy, numpy as np
src = sys.argv[sys.argv.index("--") + 1]
spec = importlib.util.spec_from_file_location("treegen", "/tmp/treegen/blender/plugins/blender/treegen.py")
tg = importlib.util.module_from_spec(spec); spec.loader.exec_module(tg)
bpy.ops.wm.read_factory_settings(use_empty=True)
tg.grow(open(src, "rb").read())
parts = {}
for o in bpy.data.objects:
    if o.type != "MESH": continue
    me = o.data; n = len(me.vertices)
    co = np.empty(n * 3, dtype=np.float32); me.vertices.foreach_get("co", co); co = co.reshape(n, 3)
    mw = np.array(o.matrix_world); w = co @ mw[:3, :3].T + mw[:3, 3]
    parts[o.name] = {"tris": sum(len(p.vertices) - 2 for p in me.polygons),
                     "zmin": float(w[:, 2].min()), "zmax": float(w[:, 2].max()),
                     "rmax": float(np.hypot(w[:, 0], w[:, 1]).max())}
print("TREEJSON:" + json.dumps(parts))
```

Exact commands per run:

```bash
node /tmp/treegen/blender/dist/blender/generator.cjs out.ptt recipe.json   # recipe: species/height/spread/start/seed
blender -b --factory-startup --python-exit-code 1 --python /tmp/treecal/measure_tree.py -- out.ptt
```

Orchestrator `/tmp/treecal/run_full.py` (this job; rows append to `/tmp/treecal/results.csv`,
resume skips combos already `ok`, each PTT deleted after its run, recipes kept); refit
`/tmp/treecal/fit_full.py` (least squares + medians + outliers + the one-factor flag).

## 5. Results (full coverage, 1,134 runs)

### 5.1 Per-class factors (the calibration table)

`kH` = median of total_height/height (leaf tips included); `kB` = median of bark_height/height;
radius model `crown_radius = a·(spread×height) + b` (least squares, metres); crown base
`crown_base = c1·(start×height) + c0` (least squares, metres).

| class | kH (median, p10–p90) | kB (median) | radius a | radius b (m) | crown base c1 | crown base c0 (m) | tris bark/leaf/total (game, median) | one factor? |
|---|---|---|---|---|---|---|---|---|
| broadleaf-round | 1.023 (0.92–1.12) | 0.990 | 1.093 | 0.55 | 1.058 | +0.05 | 9,644 / 12,166 / 22,056 | **no** (§5.3) |
| conifer-round | 1.075 (1.01–1.21) | 1.004 | 1.009 | 1.25 | 0.953 | −0.36 | 11,738 / 9,388 / 26,178 | **no** (§5.3) |
| conifer-conical | 1.073 (1.04–1.19) | 0.995 | 0.976 | 1.34 | 0.887 | −0.83 | 18,766 / 13,516 / 32,860 | yes |
| conifer-columnar | 1.073 (1.04–1.13) | 0.985 | 0.823 | 0.79 | 0.983 | −0.12 | 11,530 / 7,102 / 18,632 | yes |
| palm-round | 0.932 (0.85–1.09) | 0.878 | 0.972 | 0.38 | 1.005 | 0.00 | 3,190 / 4,912 / 7,862 | **no** + height rule differs |
| broadleaf-columnar | 1.059 (1.03–1.12) | 1.034 | 0.983 | 0.38 | 1.958 | 0.00 | 8,666 / 8,194 / 16,860 | n=2 presets, see §5.3 |
| broadleaf-conical | 1.093 | 1.062 | 1.148 | 0.41 | 1.142 | 0.00 | 11,534 / 15,254 / 26,788 | single preset |

Through-origin LS slopes agree with the medians (kH: 1.024 / 1.077 / 1.074 / 1.068 / 0.957 / 1.067 /
1.093 in the same class order). For every tree class recipe `height` **is** the bark height
(kB 0.985–1.034); the card's height (cloud top − DTM) is the **total** height, so the correction
applies to `total_height` via kH. **Palm is the exception**: its bark is 0.88× and its tips 0.93×
the recipe height — the recipe height overestimates a palm; the card vocabulary has no palm
profile, so palm factors are reference-only.

### 5.2 The radius factor is affine in spread×height, not constant

`kR = crown_radius / (spread×height)` falls as spread grows in every class (0.40 column from the
legacy sample rows only; the full pass used 0.25 and 0.55):

| class | kR at 0.25 | at 0.40* | at 0.55 | affine max resid (m) | best constant max resid (m) |
|---|---|---|---|---|---|
| broadleaf-round | 1.45 | 1.27 | 1.15 | 4.31 | 4.00 |
| conifer-round | 1.80 | 1.51 | 1.26 | 3.61 | 3.27 |
| conifer-conical | 1.78 | 1.38 | 1.24 | 1.22 | 1.67 |
| conifer-columnar | 1.44 | 1.12 | 1.01 | 1.05 | 1.52 |
| palm-round | 1.16 | – | 1.06 | 2.55 | 2.54 |
| broadleaf-columnar | 1.25 | – | 1.04 | 0.43 | 0.54 |
| broadleaf-conical | 1.43 | – | 1.21 | 0.44 | 0.56 |

The affine model captures the spread trend everywhere. For broadleaf-round and conifer-round the
max residuals are **not** spread-driven — they are species-level crown-width outliers (§5.4) that
no spread×height shape can absorb; that is exactly what §5.3 flags.

### 5.3 Classes too varied for one factor

Flag rule: (max − min of per-preset kR medians) / class kR median > 0.5.

| class | per-preset kR medians (min–max) | spread vs class median |
|---|---|---|
| broadleaf-round | Silver Birch 0.96 – Lenga Beech 2.06 | 84 % of the 1.31 median |
| conifer-round | Rocky Mountain Juniper 1.08 – Monterey Cypress 2.23 | 82 % of the 1.42 median |
| palm-round | California Fan Palm 0.84 – Açaí Palm 1.50 | 60 % of the 1.11 median |

Conifer-conical (Tamarack 1.29 – Norfolk Island Pine 1.69, 28 %) and conifer-columnar (Italian
Cypress 0.91 – Black Spruce 1.15, 21 %) pass the flag but note conifer-conical's wide species sit
uniformly ~2.0–2.4 kR against a 1.42-class median pulled down by Tamarack — the class factor sits
low for most of its presets. broadleaf-columnar (2 presets) is below the 3-preset minimum anyway,
and its crown base varies 2.45 m between them (Grandidier's Baobab 6.31 m vs Lombardy 3.09 m at
start 0.3, h 8) — one crown-base factor cannot cover both.

**For flagged classes the class factor gives the trend only; the step-5 post-build ±15 % radius
check (§6.5) is the guard — a miss goes `needs_review`, never a stretched species.**

### 5.4 Outliers (>20 % off the class median; per-row counts)

broadleaf-round 149/683 (22 %), conifer-round 106/233 (45 %), conifer-conical 26/101 (26 %),
conifer-columnar 10/39 (26 %), palm-round 32/60 (53 %), broadleaf-columnar 0/12, broadleaf-conical
0/6. Species standouts (kR at the grid spreads):

- **Wide crowns:** Monterey Cypress 3.29, Italian Stone Pine 2.74, Gray Pine 2.63, West Himalayan
  Spruce 2.57, Mexican Weeping Pine 2.53, Sitka Spruce 2.50, Radiata Pine 2.48, Ponderosa Pine 2.43
  (conifer-round); Blue Spruce 2.40, Douglas Fir 2.38, Norway Spruce 2.33, Siberian Fir 2.33, Coast
  Redwood 2.32, European Larch 2.25, Japanese Umbrella Pine 2.23 (conifer-conical); Mountain Birch
  2.35, Lenga Beech 2.28, Cabbage Tree 2.17, Joshua Tree 2.03, Sea Grape 1.98, Ghaf Tree 1.85
  (broadleaf-round); Black Spruce 1.91 (conifer-columnar, at low spread).
- **Narrow crowns:** Rocky Mountain Juniper 0.90, Subalpine Fir 0.95, Patagonian Cypress 0.97,
  Western Hemlock 0.99 (conifer-round); Silver Birch 0.91, Broad-leaved Paperbark 0.85
  (broadleaf-round); California Fan Palm 0.68, Windmill Palm 0.73 (palm-round).
- **Height extremes (total/h):** Valley Oak 0.83 and Kentucky Coffeetree 1.24 (broadleaf-round);
  Japanese Black Pine 0.90 and Paraná Pine 1.21 (conifer-round).
- **Crown base below ground:** Himalayan Blue Pine (legacy sweep, start 0.3 h 8: −0.45 m) —
  pendulous foliage hangs below the `start` line; the affine crown-base model breaks for it.
- **Palms:** recipe height overestimates bark (kB 0.878) — the height rule differs from tree
  classes; kR spread 0.68–1.59 across the 10 presets.

### 5.5 Sample → full-coverage factor movement

| class | kH | radius a | radius b | crown base c1 | crown base c0 |
|---|---|---|---|---|---|
| broadleaf-round | 1.026 → 1.023 | 1.122 → 1.093 | 0.43 → 0.55 | 0.897 → 1.058 | +0.48 → +0.05 |
| conifer-round | 1.101 → 1.075 | 1.019 → 1.009 | 1.36 → 1.25 | 0.806 → 0.953 | −0.58 → −0.36 |
| conifer-conical | 1.073 → 1.073 | 0.980 → 0.976 | 1.25 → 1.34 | 0.919 → 0.887 | −0.87 → −0.83 |
| conifer-columnar | unchanged (same 3 presets; the full pass added no new combos for it) | | | | |

The crown-base factors moved most: the 5-preset samples were not representative of crown-base
behaviour; the full fit lands c1 ≈ 0.89–1.06 and c0 ≈ −0.83…+0.05 for the tree classes. Height
factors barely moved (≤ 0.03).

### 5.6 What this says about the tree-source.md §e guesses

| §e claim | measured (full coverage) |
|---|---|
| bark top ≈ height × 0.97–1.06 | kB 0.985–1.034 for tree classes (palm 0.878 exception) — holds |
| leaf tips overshoot ≈ height × 1.05–1.14 | kH 1.023–1.075 for tree classes (palm 0.932) — broadleaf overshoot is below the 1.05 floor; "pine worst" holds within conifers (Ponderosa preset 1.21) |
| crown radius ≈ spread × height × 1.15–1.3 | only near spread 0.4 for round classes; the factor falls 1.45→1.15 (broadleaf) / 1.80→1.26 (conifer-round) across the spread range — use the affine model |
| leaf base z-min ≈ start × height × 0.6–1.2 | wrong shape: crown_base = c1·(start×height) + c0, affine, c1 0.89–1.06, c0 −0.83…+0.05 (tree classes) |

### 5.7 Triangle load (game profile)

Game-profile medians: 16.9k–32.9k for the six tree classes, 7.9k for palms. **Every tree class
exceeds the 15k `high` budget**, so step 5 keeps the `mobile` profile decision from
`tree-source.md` §f; mobile counts were not re-measured in this job.

## 6. How step 5 uses the factors

Per tree, from the card (`height` H, sector-mean crown radius R, `crown_base_height` B, leaf_type,
profile → class) — universal per class, never per tree:

1. `recipe.height = H / kH_class` (kH from §5.1: broadleaf-round 1.023, conifer-round 1.075,
   conifer-conical 1.073, conifer-columnar 1.073; broadleaf-columnar 1.059 and broadleaf-conical
   1.093 are below the 3-preset minimum — `needs_review` there until more presets exist; palm
   reference-only).
2. `recipe.spread = (R − b_class) / (a_class × recipe.height)`, clamped to [0.10, 0.80]
   (a, b from §5.1). If R falls below the class floor `b + a×0.10×height`, the crown cannot be
   built that narrow → `needs_review`, never a wrong species stretched.
3. `recipe.start = (B − c0_class) / (c1_class × recipe.height)`, clamped to [0.02, 0.60].
4. `recipe.seed` = fixed per object id (deterministic regeneration, per §e); species from the §d
   selection rule of tree-source.md; colours from measured medians (never TreeGen defaults).
5. Verify on the generated mesh (the §h known-good check): re-measure the four quantities and
   require total height within ±10 % of the card height, crown radius within ±15 % of the sector
   fit, crown base within ±0.6 m; otherwise `needs_review`. For the flagged classes (§5.3) this
   post-build check is the only guard against species-level crown widths the class factor cannot
   represent — expect it to fire for wide/narrow outliers like Monterey Cypress or Silver Birch.

## 7. What this does not cover

- **One seed per preset** (legacy 1001–1018, new 2001+): within-preset seed variation is not
  quantified; §5.3's per-preset spread is the honest bound on species-level shape variety.
- **LOD profile `game` only.** Mobile triangle counts and mobile bark height were not measured
  here (tree-source.md §c/§f evidence noted in §5.7).
- **`irregularity`/`lean`/`bend` at defaults (0).** Asymmetric crowns stay out of scope
  (§g.1 of tree-source.md); the card's 8 sector radii cannot be represented by one symmetric
  envelope — the ±15 % check in §6.5 is the guard.
- **Grid ranges:** heights 4–12 m, spreads 0.25–0.55. Start variation exists only for the 18
  legacy presets (0.1–0.5 at h 8, spread 0.4); every full-pass preset sits at start 0.3, so the
  crown-base-vs-start slope rests on height variation at fixed start plus the legacy sweep. Outside
  these ranges the factors are extrapolation (the spread floor `b` matters most below spread ≈ 0.1).
- **Class assignment is tag-based and coarse:** `conifer-round` mixes irregular/pendulous/tiered
  species (hence its 45 % outlier rate and §5.3 flag); the card currently emits only round/conical
  profiles, so the columnar classes have no card-side class yet; broadleaf-conical (1) and
  broadleaf-columnar (2) are below the 3-preset minimum — a card asking for them gets
  `needs_review`.
- **Bare/leafless trees** have no verified recipe path (§g.8 of tree-source.md); palms have no card
  profile (palm factors reference-only).
- **No real-scene holdout:** the grid is a synthetic sweep; step 5's silhouette-IoU and colour
  checks on real trees remain the end-to-end proof.

## 8. Settings-log entry (applied as row 93, results only)

```
| 93 | 2026-12-15 | Tree recipe calibration (tree-calibration, research only, no pipeline code): measured the card->TreeGen recipe factors per profile class over the FULL preset catalogue (168 presets x {4,8,12} m x {0.25,0.55} spread at start 0.3 = 1,008 combos, plus 126 legacy start-sweep rows = 1,134 runs, all ok; generate -> PTT1 -> Blender background import -> vertex measurement). Per tree class: total height = 1.02-1.08 x recipe height (bark = 0.99-1.03 x; palm exception kB 0.88, kH 0.93 - recipe height overestimates a palm), crown radius = a*(spread x height) + b with a 0.82-1.15 and b 0.38-1.34 m (affine beats a constant for conical/columnar; for broadleaf-round and conifer-round the residuals are species-level crown-width outliers, not spread shape), crown base = c1*(start x height) + c0 with c1 0.89-1.06 and c0 -0.83..+0.05 m (affine, not multiplicative; the 18-preset sample had c1 0.81-0.98 - the full fit moved it). Flagged too varied for one factor: broadleaf-round (per-preset kR medians 0.96-2.06, 84 % of the class median), conifer-round (1.08-2.23, 82 %; Monterey Cypress widest, Rocky Mountain Juniper narrowest), palm-round (0.84-1.50, 60 %); step-5 post-build +-15 % radius check guards them -> needs_review on miss. Game-profile triangles 16.9k-32.9k per tree class: every class exceeds the 15k high budget, mobile profile stays. Step-5 formulas: height/kH, (R-b)/(a*h), (B-c0)/(c1*h), then re-measure against the +-10 % / +-15 % / +-0.6 m checks. Full write-up: docs/research/tree-calibration.md, data: docs/research/data/tree-calibration.csv | Factors replace tree-source.md section e's multiplicative guesses; full-coverage refit moved the crown-base factors most; height factors stable within 0.03 | results only: tree presets and budgets still open | Universal per profile class, never per tree; synthetic sweep only - real-scene proof still at step 5 | tree-calibration (research) |
```