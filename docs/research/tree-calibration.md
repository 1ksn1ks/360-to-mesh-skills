# Tree recipe calibration: card numbers → TreeGen recipe factors, measured per profile class

Date: 2026-12-14. Branch: `tree-calibration`. Research/measurement job only — no pipeline code changed.

`docs/research/tree-source.md` §e says the card→recipe mapping factors must be **measured once per
profile class** (universal, never per tree). This note does that measurement and states how step 5
(`site_kit.py`) should use the factors. Raw data: `/tmp/treecal/results.csv` (234 runs, one row per
run), fitted numbers in `/tmp/treecal/factors.json`. The proposed settings-log entry is at the end —
`docs/SETTINGS_AND_EXPERIMENTS_LOG.md` was **not** edited by this job.

## 1. Sources and environment

- TreeGen Studio v2.14.0 (ProcThreeTree), MIT. Kits from release v2.14.0, sha256 verified in
  `tree-source.md` §c (`TreeGen-Blender.zip` 70957acf…, `TreeGen-Engines.zip` 976ced66…).
  Generator: `/tmp/treegen/blender/dist/blender/generator.cjs` (Blender kit); add-on:
  `plugins/blender/treegen.py`. Preset catalogue metadata (names/kinds/tags) parsed from a checkout
  of the MIT repo at commit `bcd4ba2` "Release v2.14.0" (`/tmp/treegen/repo`).
- Blender 5.3.1 background mode only (`blender -b --factory-startup`), Node v22.22.1. No bridge
  (9876/9877/47831), no browser, no WebGL2, no network by the generator.
- Recipe fields used: `species`, `height`, `spread`, `start`, `seed`. Everything else default,
  including `lod.profile` = `game` (the default) and species-default `radius`/`branches`/colours.
  Seed fixed per preset (1001–1018, assigned in selection order) so seed never drives a comparison
  inside one preset.

## 2. Profile classes

Class = leaf type × crown shape — the two axes the card fit exposes (`site_card.py` `fit_tree`:
leaf_type broadleaf/conifer/bare; profile round/conical; the doc adds columnar). TreeGen presets
were classified from the catalogue rows in the repo checkout (`[name, latin, kind, regions,
habitats, tags]` string arrays under `src/`), intersected with the generator's `species.json` keys
(1,362 names). Kind → leaf type: Broadleaf → broadleaf, Conifer → conifer, Palm → palm.
Tag → shape: `conical` → conical, `columnar` → columnar, everything else (spreading, rounded,
arching, weeping, flat-topped, irregular, tiered, pendulous, …) → round.

| class | presets | used | presets used (seed, catalogue tags) |
|---|---|---|---|
| broadleaf-round | 108 | 5 | African Baobab (1001, spreading), European Beech (1002, rounded), Loop-root Mangrove (1003, prop-roots), Scribbly Gum (1004, twisted), Yellow Box (1005, arching) |
| conifer-round | 33 | 5 | Aleppo Pine (1006, irregular), Himalayan Blue Pine (1007, pendulous), Lacebark Pine (1008), Ponderosa Pine (1009, tall), Western Hemlock (1010, drooping) |
| conifer-conical | 11 | 5 | Bald Cypress (1011), Coast Redwood (1012), Japanese Umbrella Pine (1013, whorled), Siberian Fir (1014), Tamarack (1015) |
| conifer-columnar | 3 | 3 | Black Spruce (1016), Chilean Cedar (1017), Italian Cypress (1018) |
| broadleaf-conical | 1 | 0 | Sweetgum — single preset, below the 3-preset minimum |
| broadleaf-columnar | 2 | 0 | Grandidier's Baobab, Lombardy — below the 3-preset minimum |
| palm-round | 10 | 0 | card vocabulary has no palm profile |

Selection rule (deterministic, reproducible): sort class names alphabetically, take indices
`round(i·(n−1)/4)` for i = 0..4 (all 3 for conifer-columnar). The chosen presets span the tag
vocabulary inside each class (spreading/rounded/twisted/arching; irregular/pendulous/drooping;
whorled/tall; columnar), so the fit sees real within-class variety.

## 3. Grid

Per preset, 13 runs:

- grid pass: `height` ∈ {4, 8, 12} m × `spread` ∈ {0.25, 0.40, 0.55}, `start` = 0.3 (9 runs)
- start sweep: `height` = 8, `spread` = 0.4, `start` ∈ {0.1, 0.2, 0.4, 0.5} (0.3 already in the
  grid → 4 new runs)

234 runs total (18 presets × 13); every run succeeded (`status=ok`, no generate/import failures).

## 4. Measurement

One Blender background process per run imports the PTT via the add-on's `grow()` (module import,
no add-on registration, no save) and measures mesh vertices transformed by `matrix_world`:

- `bark_height` = max z of `bark_LOD0`
- `total_height` = max z over all meshes (leaf tips included)
- `crown_base` = min z of `leaf_LOD0`
- `crown_radius` = max horizontal distance from the Z axis over `leaf_LOD0` vertices
- triangles per part (bark/leaf/other) and total

Driver (`/tmp/treecal/measure_tree.py`, inlined so it survives /tmp):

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
node /tmp/treegen/blender/dist/blender/generator.cjs out.ptt recipe.json
blender -b --factory-startup --python-exit-code 1 --python /tmp/treecal/measure_tree.py -- out.ptt
```

Orchestrator `/tmp/treecal/run_grid.py` (the grid above; rows append to `/tmp/treecal/results.csv`;
resumes by skipping existing species/height/spread/start combos); classifier
`/tmp/treecal/classify.py`; fit `/tmp/treecal/fit.py` (least squares + medians + outliers).

## 5. Results

### 5.1 Per-class factors (the calibration table)

All fits over the 39–65 runs of each class. `kH` = median of total_height/height (leaf tips
included); `kB` = median of bark_height/height; radius model `crown_radius = a·(spread×height) + b`
(least squares, metres); crown base `crown_base = c1·(start×height) + c0` (least squares, metres).

| class | kH (median, p10–p90) | kB (median) | radius a | radius b (m) | crown base c1 | crown base c0 (m) | tris bark/leaf/total (game, median) |
|---|---|---|---|---|---|---|---|
| broadleaf-round | 1.026 (0.95–1.12) | 1.018 | 1.122 | 0.43 | 0.897 | +0.48 | 8,210 / 9,774 / 17,984 |
| conifer-round | 1.101 (1.03–1.20) | 1.002 | 1.019 | 1.36 | 0.806 | −0.58 | 11,714 / 8,130 / 17,802 |
| conifer-conical | 1.073 (1.04–1.16) | 0.995 | 0.980 | 1.25 | 0.919 | −0.87 | 19,102 / 13,516 / 34,360 |
| conifer-columnar | 1.073 (1.04–1.13) | 0.985 | 0.823 | 0.79 | 0.983 | −0.12 | 11,530 / 7,102 / 18,632 |

Least-squares-through-origin slopes agree with the medians (kH: 1.037 / 1.092 / 1.078 / 1.068;
kB: 1.014 / 1.002 / 1.004 / 1.003). Recipe `height` **is** the bark height (kB ≈ 1.0 in every
class); the card's height (cloud top − DTM) is the **total** height, so the correction applies to
`total_height` via kH.

### 5.2 The radius factor is not a constant — it is affine in spread×height

`crown_radius / (spread×height)` falls as spread grows (and, for conifers, as height grows):

| class | kR at spread 0.25 | at 0.40 | at 0.55 | full range over the grid |
|---|---|---|---|---|
| broadleaf-round | 1.44 | 1.27 | 1.21 | 0.97–1.70 |
| conifer-round | 1.86 | 1.51 | 1.31 | 0.99–2.43 |
| conifer-conical | 1.75 | 1.38 | 1.24 | 1.11–2.33 |
| conifer-columnar | 1.44 | 1.12 | 1.01 | 0.80–1.91 |

The affine model (a, b in §5.1) captures this: max residual over all runs is 1.42 / 1.67 / 0.90 /
1.05 m, versus 1.73 / 2.53 / 1.33 / 1.52 m for the best through-origin constant. The intercept `b`
is the crown's minimum-width floor: below spread ≈ 0.1–0.2 a class cannot go narrower.

### 5.3 Per-preset medians (within-class spread)

| preset | total/h | kR at spread 0.4 | crown base at start 0.3, h 8 (m) |
|---|---|---|---|
| African Baobab | 1.12 | 1.15 | 2.48 |
| European Beech | 1.08 | 1.27 | 2.70 |
| Loop-root Mangrove | 1.00 | 1.42 | 1.67 |
| Scribbly Gum | 0.95 | 1.38 | 2.90 |
| Yellow Box | 1.03 | 1.04 | 3.37 |
| Aleppo Pine | 1.12 | 1.41 | 1.69 |
| Himalayan Blue Pine | 1.06 | 1.59 | −0.45 |
| Lacebark Pine | 1.12 | 1.51 | 2.54 |
| Ponderosa Pine | 1.19 | 1.75 | 1.07 |
| Western Hemlock | 1.03 | 1.10 | 1.53 |
| Bald Cypress | 1.06 | 1.38 | 1.20 |
| Coast Redwood | 1.07 | 1.39 | 1.16 |
| Japanese Umbrella Pine | 1.15 | 1.43 | 1.16 |
| Siberian Fir | 1.09 | 1.33 | 1.56 |
| Tamarack | 1.06 | 1.29 | 1.55 |
| Black Spruce | 1.06 | 1.14 | 1.83 |
| Chilean Cedar | 1.09 | 1.14 | 2.38 |
| Italian Cypress | 1.07 | 0.91 | 2.53 |

### 5.4 Outliers (species-level, beyond the class factor)

Flagged where a run deviates > 20 % from its class median (57 of 234 rows; most are spread-grid
corners from §5.2 nonlinearity). The species-level standouts:

- **Western Hemlock** (conifer-round): kR ≈ 1.0–1.1 at every spread — a compact, drooping crown
  ~25 % narrower than the class factor at spread 0.4.
- **Ponderosa Pine** (conifer-round): kR 1.75 at spread 0.4 and total/h 1.19 — widest crown and
  largest tip overshoot in the whole grid.
- **Himalayan Blue Pine** (conifer-round): crown base **−0.45 m** at start 0.3, h 8 — pendulous
  foliage hangs below the `start` line, below ground; the affine crown-base model breaks for it.
- **Japanese Umbrella Pine** (conifer-conical): total/h 1.15, kR 1.43 — flat umbrella crown.
- **Black Spruce / Chilean Cedar** (conifer-columnar): kR 1.4–1.9 at spread 0.25 — columnar
  species keep a minimum crown width the recipe's `spread` cannot shrink below.
- **African Baobab** (broadleaf-round): total/h 1.12 with a narrow crown (kR 1.15) — tall bare
  trunk, small flat canopy. **Yellow Box**: the opposite, kR 0.97–1.04.
- **Loop-root Mangrove / Scribbly Gum** (broadleaf-round): kR 1.4–1.7 at spread 0.25.

### 5.5 What this says about the tree-source.md §e guesses

| §e claim | measured |
|---|---|
| bark top ≈ height × 0.97–1.06 | kB median 0.985–1.018 per class (range 0.93–1.10) — consistent, slightly tighter |
| leaf tips overshoot ≈ height × 1.05–1.14, pine worst | kH: broadleaf-round 1.03, conical 1.07, columnar 1.07, conifer-round 1.10 (Ponderosa 1.19) — "pine worst" holds; broadleaf overshoot is below the 1.05 floor |
| crown radius ≈ spread × height × 1.15–1.3 | only true for broadleaf-round/columnar; conical/round conifers measure 1.24–1.75 at spread 0.4, and the factor falls with spread (§5.2) — use the affine model |
| leaf base z-min ≈ start × height × 0.6–1.2 | wrong shape: measured crown_base = c1·(start×height) + c0 with c1 0.81–0.98 and class intercepts −0.87…+0.48 m (affine, not multiplicative) |

### 5.6 Triangle load (game profile)

Game-profile totals: 17.8k–34.4k (§5.1) — **every class exceeds the 15k `high` budget**, so step 5
keeps the `mobile` profile decision from `tree-source.md` §f. `tree-source.md` §c's mobile probe
(oak) shows total height barely moves between profiles (leaf z-max 7.65 mobile vs 7.58 game) while
bark height drops ~6 % (7.01 vs 7.42): the kH factors here are safe for `mobile` height checks;
mobile triangle counts were not re-measured in this job.

## 6. How step 5 uses the factors

Per tree, from the card (`height` H, sector-mean crown radius R, `crown_base_height` B, leaf_type,
profile → class) — universal per class, never per tree:

1. `recipe.height = H / kH_class` (kH from §5.1: 1.026 / 1.101 / 1.073 / 1.073).
2. `recipe.spread = (R − b_class) / (a_class × recipe.height)`, clamped to [0.10, 0.80] (a, b from
   §5.1). If R falls below the class floor `b + a×0.10×height`, the crown cannot be built that
   narrow → `needs_review`, never a wrong species stretched.
3. `recipe.start = (B − c0_class) / (c1_class × recipe.height)`, clamped to [0.02, 0.60].
4. `recipe.seed` = fixed per object id (deterministic regeneration, per §e); species from the
   §d selection rule; colours from measured medians (never TreeGen defaults).
5. Verify on the generated mesh (the §h known-good check): re-measure the four quantities and
   require total height within ±10 % of the card height, crown radius within ±15 % of the sector
   fit, crown base within ±0.6 m; otherwise `needs_review`. The per-preset spread in §5.3 is why
   the ±15 % radius band is checked on the built tree, not assumed from the class factor.

## 7. What this does not cover

- **One seed per preset** (18 presets × 1 seed): within-preset seed variation is not quantified;
  §5.3's per-preset spread is the honest bound on species-level shape variety.
- **LOD profile `game` only.** Mobile triangle counts and mobile bark height were not measured
  here (tree-source.md §c/§f evidence noted in §5.6).
- **`irregularity`/`lean`/`bend` at defaults (0).** Asymmetric crowns stay out of scope
  (§g.1 of tree-source.md); the card's 8 sector radii cannot be represented by one symmetric
  envelope — the ±15 % check in §6.5 is the guard.
- **Grid ranges:** heights 4–12 m, spreads 0.25–0.55, starts 0.1–0.5. Outside these the factors
  are extrapolation (the spread floor `b` matters most below spread ≈ 0.1).
- **Class assignment is tag-based and coarse:** `conifer-round` mixes irregular/pendulous/tiered
  species; the card currently emits only round/conical (`site_card.py` `fit_tree`), so columnar
  presets have no card-side class yet; broadleaf-conical (1 preset) and broadleaf-columnar (2)
  are below the 3-preset minimum and uncalibrated — a card asking for them gets `needs_review`.
- **Bare/leafless trees** have no verified recipe path (§g.8) and palms have no card profile.
- **No real-scene holdout:** the grid is a synthetic sweep; step 5's silhouette-IoU and colour
  checks on real trees remain the end-to-end proof.

## 8. Proposed settings-log entry (not applied — for the next log edit)

```
| 83 | 2026-12-14 | Tree recipe calibration (tree-calibration, research only, no pipeline code): measured the card->TreeGen recipe factors per profile class (broadleaf-round, conifer-round, conifer-conical, conifer-columnar; 18 presets x {4,8,12} m x {0.25,0.4,0.55} spread at start 0.3 plus a start sweep 0.1-0.5 = 234 runs, generate -> PTT1 -> Blender background import -> vertex measurement, all ok). Per class: total height = 1.03-1.10 x recipe height (bark = 0.99-1.02 x), crown radius = a*(spread x height) + b with a 0.82-1.12 and b 0.43-1.36 m (affine beats a constant: the old 1.15-1.3 guess only fits broadleaf-round, conifers measure 1.24-1.75 and the factor falls with spread), crown base = c1*(start x height) + c0 with c1 0.81-0.98 and c0 -0.87..+0.48 m (affine, not multiplicative). Game-profile triangles 17.8k-34.4k: every class exceeds the 15k high budget, mobile profile stays. Step-5 formulas: height/kH, (R-b)/(a*h), (B-c0)/(c1*h), then re-measure against the +-10% / +-15% / +-0.6 m checks. Full write-up: docs/research/tree-calibration.md | Factors replace tree-source.md section e's multiplicative guesses; per-preset spread and outliers recorded (Western Hemlock narrow, Ponderosa wide, Himalayan Blue Pine crown base below ground) | kept | Universal per profile class, never per tree; synthetic sweep only - real-scene proof still at step 5 | tree-calibration (research) |
```