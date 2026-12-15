# Tree source research: TreeGen Studio vs ez-tree vs CC0 library trees

Date: 2026-12-14. Branch: `site-objects`. Research only — no pipeline code changed in this job.

Owner decision behind this doc: **TreeGen Studio (ProcThreeTree v2.14.0) replaces "ez-tree at `high`,
CC0 library trees at `low`" as the default tree source for the site domain.** ez-tree stays only as the
fallback if TreeGen's headless generator does not work on a machine. This doc records the research
(a–h), the licence check, and the headless test actually run on this PC (Ubuntu, Blender 5.3.1,
Node 22.22.1). Rules carried over: universal settings only (never per-tree or per-area exceptions),
no city/GIS data, drone data and measured colours only, no photo-texture baking.

---

## a. How trees are made today

**In the repo (branch `site-objects`): no tree-build code exists yet.** Step 5 (`site_kit.py`) is not
started, so there is no generator call, no import and no tree mesh anywhere in the tree source today.
What exists is the fixture, the card fitter and its tests:

| file | lines | what it does with trees |
|---|---|---|
| `examples/synthetic_site/make_site.py` | 84–86 | `TREES`: tree_1 = round broadleaf, h 7.2 m, crown base 3.0, crown r 2.1; tree_2 = conical conifer, h 9.5 m, crown base 1.0, crown r 2.0 |
| `examples/synthetic_site/make_site.py` | 22, 25, 283–284 | builds trunk + crown primitives; the `wrong-tree-height` variant builds tree_2 at 12.5 m while truth says 9.5 m |
| `examples/synthetic_site/make_site.py` | 329–331 | truth entries for both trees (`kit: site.tree`) |
| `site/site_card.py` | 519–576 | `fit_tree`: clusters → trunk base, height, crown base, 8 sector radii, round/conical profile, leaf type (closed-choice VLM answer, `< 0.7` → unknown) |
| `site/site_card.py` | 82, 771, 846–848 | `TREE_CLUSTER_R = 0.6`; `KIT_ORDER` includes `site.tree`; dispatch to `fit_tree` |
| `tests/test_site_card.py` | 171–200 | per-tree checks: base ≤ 0.5 m, height ±10 %, crown base ±0.6 m, sector radii −0.1/+0.35, profile exact |
| `tests/test_site_card.py` | 296–299, 312–330 | leaf_type honestly `needs_review` when unanswered; mock `--types` answers fill broadleaf/conifer; confidence 0.5 stays unknown |
| `tests/test_site_card.py` | 333–339 | `wrong-tree-height` variant must fail on tree_2 height only |

**In the method file** (owner's copy `site_objects_method.md`, not committed; the repo holds no copy of
the method — a repo-wide grep for `ez-tree`/`TreeGen` finds nothing):

| location | content |
|---|---|
| line 11 | owner decision 2 (old): "ez-tree at detail `high`, CC0 library trees at `low`" — superseded by this task |
| lines 212–243 (§2.4 Trees) | detect/fit unchanged; **Build** block (221–237): ez-tree at `high` (222–228), CC0 library tree at `low` (229–232), Sapling not used (233–234), budget ≤ 3k/tree `low`, ≤ 15k `high`, cross-billboard far LOD (235) |
| lines 392–393 (§6) | ez-tree licences as recorded 2026-12-14: code + leaf images MIT (repo LICENSE, `src/app/public/textures/LICENSE.md`); bark normal/roughness maps CC0 1.0 (AmbientCG, per that file) |
| line 445 | ForestTools CHM reference for the fit (algorithm only) |

The fit side (detect/fit/checks in §2.4 and `fit_tree`) is unchanged by this research. Only the
**Build** side changes: TreeGen becomes the default generator.

## b. The three sources, licences read from the projects' own files

| source | licence as written, from which file | headless generator? | notes |
|---|---|---|---|
| **TreeGen Studio v2.14.0** (ProcThreeTree release artefacts `TreeGen-Blender.zip`, `TreeGen-Engines.zip`, tag v2.14.0) | **MIT** — `LICENSE` at the root of the repo checkout and of both kit zips (identical text; copyright line names the project authors). Bundled `dist/blender/NOTICE.txt` adds two more MIT components (three.js authors; one further MIT component). Embedded model `tree-prompt/english.bin`: **Apache-2.0** — `tree-prompt/NOTICE.md` + `tree-prompt/LICENSE-2.0.txt`: a modified Google BERT-Tiny (`bert_uncased_L-2_H-128_A-2`, rev 30b0a37), pruned, fine-tuned on generated recipe descriptions, int8-quantised | yes — verified (section c) | the BERT model and the Studio editor are browser-side; the headless path never loads them. `src/studies/NOTICE.md`: four field-reference data collections (Tallo allometry, AusTraits, wood density, …) under **CC BY 4.0** — data only, not consumed by the generator |
| **ez-tree** (Greenheck) | **MIT** code + leaf images under the repo licence; bark normal/roughness maps **CC0 1.0** (AmbientCG) per its `src/app/public/textures/LICENSE.md` — recorded in method §6 (lines 392–393), read from the project's own files on 2026-12-14; not re-downloaded for this job | yes (Node, writes GLB) | fallback only, per the owner decision |
| **CC0 library trees** (Quaternius Ultimate Nature Pack / Stylized Nature MegaKit, Kenney Nature Kit, Poly Haven) | **CC0 / CC0 1.0** per each asset page, recorded in method §6 on 2026-12-14 | no — fixed assets, scaled only | no longer the `low` default; TreeGen replaces that role |

All three are vendorable under the repo's licence rule (MIT / CC0; method §5). TreeGen is MIT, so its
generator and add-on can be vendored into the MIT repo like ez-tree.

**Comparison that matters for the site domain:**

| | TreeGen | ez-tree | CC0 trees |
|---|---|---|---|
| generation | procedural, recipe JSON → PTT1 | procedural, MCMC-style inverse fitting | none (asset scaling) |
| headless on Linux | verified (section c) | Node headless (per method) | n/a |
| crown control | single `spread` + global irregularity/lean/bend; **no per-sector radii** | per-sector envelope mapping was its design point | fixed shape |
| colour control | recipe hex colours (`leaf`, `bark`, `tips`, `underside`) → procedural maps; no photo projection | leaf images as alpha cut-out only; colour = measured median | reset to measured colour |
| measured triangle load (LOD0) | oak game 38,948 / oak mobile 11,464; pine game 26,208 (section f) | per its own output | per asset |
| licence friction | none (MIT) | none (MIT) | none (CC0) |

## c. Headless test on this PC — it works

Environment: Ubuntu, Blender 5.3.1 (hash 6dba84d904e6, built 2026-12-08), Node v22.22.1. All runs in a
scratch `/tmp` dir. **Blender background mode only — no bridge (9876/9877/47831), no browser, no
WebGL2, no `npm install`, no network calls by the generator** (it is a self-contained CJS bundle whose
only require is `node:fs`). The two kit zips' `generator.cjs` are byte-identical (`cmp`).

Downloads (release v2.14.0; sha256 verified against the release `SHA256SUMS`):

```
TreeGen-Blender.zip  524,093 B   sha256 70957acf7c48a1c07836ba00483bc1fd36c6f88881d1cd062ddac8db00850e9f  OK
TreeGen-Engines.zip  30,178,297 B sha256 976ced668932aa54e2ea33d4d9400fec1de85c0162bde82e45aeb48bf9424e34  OK
```

Kit contents used: `TreeGen-Blender.zip` → `dist/blender/generator.cjs`, `dist/blender/species.json`,
`dist/blender/NOTICE.txt`, `plugins/blender/treegen.py` (227 lines; CLI takes `src.ptt dst.blend` after
`--`). The engines kit adds `scripts/bridge.js` (loopback port 47831, `X-TreeGen` header), the Studio
editor `dist/TreeGen.html` and `tree-prompt/` — none of it needed headless.

Exact commands and results:

```bash
# 1. generate (default profile = "game")
node <kit>/dist/blender/generator.cjs t1.ptt t1-recipe.json      # {"species":"English Oak","height":7.2,"seed":17}
node <kit>/dist/blender/generator.cjs t2.ptt t2-recipe.json      # {"species":"Scots Pine","height":9.5,"seed":23}
# -> t1.ptt 5,682,585 B, t2.ptt 4,266,179 B; PTT1 = magic "PTT1" + uint32 header size + recipe JSON + zlib body

# 2. import into Blender (background only)
blender -b --factory-startup --python-exit-code 1 --python <kit>/plugins/blender/treegen.py -- t1.ptt t1.blend
# -> "Info: Saved as t1.blend", exit 0; one harmless DeprecationWarning (Material.use_nodes, removed in Blender 6.0)

# 3. measure what landed
# t1 (oak, game):      bark_LOD0 13,922 tris  z[0.00,7.42]   leaf_LOD0 25,026 tris  dims 10.2 x 9.66 x 6.47
# t2 (pine, game):     bark_LOD0 12,746 tris  dims 7.28 x 7.92 x 10.05   leaf_LOD0 13,462 tris
# bad species:         node generator.cjs bad.ptt bad-recipe.json  -> "Unknown species", exit 1
```

Mapping probes (same pipeline, override fields only), measured from the imported meshes:

| recipe | profile | bark tris | leaf tris | bark z | leaf z | leaf x-span |
|---|---|---|---|---|---|---|
| oak h7.2, defaults | game | 13,922 | 25,026 | 0–7.42 | — | ~10.2 |
| oak h7.2, `spread:0.3`, `start:0.4`, custom hex colours | game | 13,874 | 25,026 | 0–7.43 | 2.18–7.58 | ~5.25 |
| oak h7.2, `spread:0.6`, `start:0.2` | game | 13,922 | 25,026 | 0–7.42 | 0.91–7.57 | ~10.04 |
| pine h9.5, defaults | game | 12,746 | 13,462 | 0–10.05 | — | 8.4 |
| pine h9.5, `spread:0.28`, `start:0.15` | game | 12,770 | 13,462 | 0–10.00 | 1.68–10.80 | 6.87 |
| oak h7.2, `lod.profile:"mobile"` | mobile | 1,746 | 9,718 | 0–7.01 | 1.20–7.65 | ~10.1 |

Custom hex colours (`leaf`, `bark`) are accepted by the recipe and drive the generated maps — verified
in the `spread:0.3` probe, which set `leaf:#5a7d2a`, `bark:#6b5a45`.

**Node 22.12+ / WebGL2 requirements:** the repo README states "Use Node.js 22.12+ or 24 and a browser
with WebGL2" — that is for the Studio editor and building from a source checkout. The engines README
says the live bridge needs "Node 20 or newer". **The headless path needs neither a browser nor
WebGL2**: generator + add-on import are file-in/file-out, verified above on Node 22.22.1 (≥ 22.12) and
Blender 5.3.1 on Linux. The add-on's CLI path is file-only; the live bridge panel and the Studio editor
are the only parts that would use the loopback server or WebGL2, and this pipeline does not run them.

**Verdict: the headless BlenderCLI generator works on this PC.** ez-tree's fallback condition
("does not work on this PC") is not met.

## d. How the species preset is picked

- The library holds **1,362 presets** — `species.json` in the kit has exactly 1,362 entries (names
  only), matching the README's "1,362 plant presets".
- Catalogue filters (Studio side, documented in the kit's `docs/countries.md` and `docs/studio.md`):
  country collections; **"Native range · Kew"** (botanical species with a native-distribution record);
  "Country additions" (67 groups from 448 new models); Brazil's six biome domains; habitat groups per
  country (e.g. 15 for Brazil, 12 each for Madagascar and Ecuador); regional palettes. The rich
  metadata (native ranges per botanical name, habitat, traits) lives in the MIT repo source
  (`src/plants/countries/*.js`, `nativeCountries()` in `src/plants/countries.js` line 33) — country-level
  botanical records, **not city/GIS data**, so the native-range filter is within the rules.
- **Selection rule for step 5 (universal — per card measurement and the scene's region only, never
  per-tree or per-area exceptions):**
  1. Take the card's `leaf_type` (broadleaf / conifer / bare) and `profile` (round / conical / columnar)
     plus the measured height and crown size.
  2. Restrict presets to the scene region's native list (country-level records from the catalogue data)
     and to the matching kind/foliage class.
  3. Among survivors pick deterministically: nearest recipe `leaf`/`bark` colours (Lab) to the measured
     medians, then nearest crown aspect ratio to the measured envelope.
  4. Nothing within tolerance → the tree is `needs_review`, never stretched into a wrong species.
- Gap to close at step 5: the kit ships names only; the native-range/habitat metadata is in the repo
  source. Step 5 needs a small derived index (species → native countries, kind, crown class) built
  offline from the MIT source and committed, or a vendored subset. Decision recorded when step 5 starts.

## e. Inputs: card numbers → recipe (measured mapping)

| card field (site card, drone data only) | TreeGen recipe field | measured behaviour (section c) |
|---|---|---|
| `height` (cloud top − DTM) | `height` (absolute m) | sets bark/trunk height: bark top ≈ height × 0.97–1.06; leaf tips overshoot to ≈ height × 1.05–1.14 (pine worst). Recipe height = card height ÷ a per-profile-class factor, **calibrated once on the synthetic fixture** (universal per profile class, not per tree) |
| `crown_radius_sectors` (8) | `spread` (relative; crown radius ≈ spread × height × 1.15–1.3 measured) | one symmetric envelope: fit the sector mean; **per-sector asymmetry is not representable** (see g); global `irregularity`/`lean`/`bend` may shape it |
| `crown_base_height` | `start` (fraction of height) | leaf base tracks `start` monotonically (measured leaf z-min ≈ start × height × 0.6–1.2 across the tested presets); calibrate the offset once per profile class |
| `leaf_type` | species filter (d) | broadleaf/conifer presets; bare → see g |
| measured bark / leaf medians | `leaf`, `bark`, `tips`, `underside` hex | **measured medians only, never TreeGen defaults**; sRGB hex from `sample_materials.py --regions` on the tree's own polygon; custom hexes verified accepted |
| — (card does not fit trunk radius) | `radius` (absolute m, species default 0.36 base) | keep the species default |
| object id | `seed` | fixed per object → deterministic regeneration |
| — | `lod.profile` | `mobile` for the triangle budget (f) |

No photo texture baking: TreeGen generates procedural maps from the recipe colours; nothing projects
drone pixels (consistent with the repo's clean-PBR rule). `colour_check` keeps reading Base Color, so a
wrong colour still fails in code.

## f. Foliage poly budget, LODs, impostors, instanced export

- Measured LOD0 loads (bark + leaf triangles): oak game **38,948**, oak mobile **11,464**, pine game
  **26,208**. Profile factors in the source: game ×0.12, mobile ×0.028, balanced/closeup/full ×1;
  default profile is `game`.
- Method budget: ≤ 3k/tree at `low`, ≤ 15k/tree at `high`.
  - `high` ≤ 15k: **mobile profile fits** (oak 11.5k); game does not (39k). Use `mobile` at `high`;
    verify per species at step 5.
  - `low` ≤ 3k: **no TreeGen profile reaches it** — mobile oak is 11.5k and the smallest presets are
    ~5k. Open item for step 5 (owner call): relax the 3k bar for TreeGen trees, decimate, or keep a
    CC0 asset for `low` only. Recorded, not decided here.
- LODs: the headless generator writes **one mesh level per PTT1** ("One zlib-compressed mesh level");
  the 1–6-level engine files (`.treegen`) are a Studio-side export. Near/mid detail = the single level.
- Impostors: baking is a Studio/WebGL2 feature ("use a separate atlas exporter or the target renderer's
  own bake for distant impostors"; the forest view auto-switches distant trees to instanced impostors
  above 240 trees — also Studio-side). **The far LOD in this pipeline stays a cross-billboard** as the
  method already says; no headless impostor bake exists.
- Instanced GLB (`EXT_mesh_gpu_instancing`): TreeGen's forest/stand GLB and its Tree·GLB leaf export use
  the extension (receiver must support it), but both are Studio/browser exports. The headless path is
  per-tree PTT1 → Blender import; scene-level instancing for a tree cluster is done Blender-side
  (linked duplicates in the `Site` collection) and exported by our own factory step.

## g. What TreeGen will not handle

1. **Per-sector crown asymmetry.** The card fits 8 sector radii; the recipe has one `spread` plus global
   irregularity/lean/bend. Asymmetric crowns can only be approximated by a symmetric envelope — the
   sector check must use the calibrated tolerance, and a badly asymmetric crown may go `needs_review`.
2. **Species beyond the 1,362 presets.** No arbitrary-species import; the preset set is fixed (custom
   leaf shapes exist in Studio, not in the headless generator's species set).
3. **Headless impostor baking and forest instanced GLB** — Studio/WebGL2 features; far LOD stays a
   cross-billboard (method unchanged).
4. **Wind/animation in Blender** — the import is a static scene ("Blender receives a static scene");
   wind lives in the engine plugins, irrelevant here.
5. **The ≤ 3k/tree `low` budget** — mobile profile measures 5–12k for typical trees (f).
6. **Exact height** — recipe `height` is the bark height; leaf tips overshoot up to ~14 % (conifer
   probe). Needs the once-calibrated per-profile factor; within the ±10 % card check after correction,
   but not before.
7. **Placement and scene integration** — TreeGen generates geometry only; position on the DTM,
   materials, checks and repair stay in our pipeline.
8. **Bare/winter trees** — `leaf_type: bare` has no verified headless recipe path (the editor can strip
   foliage; the generator's foliage controls are unverified for leafless output). Bare trees stay
   `needs_review` until step 5 proves a recipe.

## h. Tests for the trees step

**Existing (card level, steps 3–4 — independent of the tree source, must stay exactly as they are):**
- `tests/test_site_card.py` good fixture: 27 checks pass (tree base ≤ 0.15 m, height ≤ 10 %, radii
  ≤ +0.31, profile exact; lines 171–200).
- **`wrong-tree-height` must still fail on tree_2 height only** (lines 333–339; fitted 10.68 > 9.5 + 10 %).
  The tree-source change touches step 5 only, so this card-level proof is unaffected — and must not be
  relaxed when step 5 lands.
- `shifted-road` fails road only; `missing-curb` fails curb only (same suite).

**Tool level (verified in this research):**
- unknown species → `Unknown species`, exit 1 (no silent fallback) — a known-bad case for the generator.
- bad PTT input → `Invalid PTT header` (source contract).

**To build at step 5 (known-good / known-bad, CI-proof before the step is done):**
- known-good: build tree_1 and tree_2 from their card numbers via TreeGen + Blender import → height
  within ±10 % (after the per-profile correction factor), crown radius within ±15 % of the sector fit,
  crown base within ±0.6 m, held-out silhouette IoU ≥ 0.70, foliage colour dE ≤ 13 against the measured
  medians, `nm 0` solids, triangle budget per the queue `detail` level.
- known-bad: an injected wrong height fails the height check only; a recipe naming an unknown species
  fails loudly; a tree whose species is not native to the region's list is `needs_review`, not built.
- calibration (logged once, universal per profile class): height-overshoot factor, spread→radius
  constant, `start`→crown-base offset. No per-tree or per-area values anywhere.

## Open items for step 5 (owner calls, recorded here so they are not forgotten)

1. The `low` ≤ 3k/tree bar vs TreeGen's 5–12k mobile load (relax / decimate / CC0 for `low` only).
2. Derived native-range index: commit a small derived file vs vendor part of the MIT source.
3. Tolerance for the symmetric-envelope approximation of 8-sector crowns.