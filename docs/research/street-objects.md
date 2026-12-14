# Street-objects research: code-generated curbs/ramps/walls/fences, Commons sign faces, CC0 kits for bollards and benches

Date: 2026-12-14. Branch: `site-objects`. Research only — no pipeline code changed in this job.

Owner decisions behind this doc (step 5, street objects):

1. **Curbs, kerb ramps, low walls and fences are generated in code** — a real cross-section swept along the
   edges the drone data finds (step 2 already detects curbs, steps 3–4 measure them). No library. Tidebone Road
   is paid: cited as prior art only, not used.
2. **Sign faces come from Wikimedia Commons SVGs.** Accept only files marked public domain or CC0 **on their own
   file page**; skip CC-BY-SA. The face goes on a standard-size pole. The sign type comes from the photos and
   needs **3 or more frames** — the same floor as road markings. Never invent a sign.
3. **Ready-made CC0 model library for the rest**: Grab3D Urban Street Kit, Poly Haven models (scanned), Kenney
   City Kit Roads (low-poly, distant objects only). Each licence verified from its own page (section b).
4. **Colours are always the measured median** from the photos. Nothing is placed without photo evidence. The
   poly budget (LODs) is respected.
5. Universal rules only — never per-object or per-area exceptions. No city/GIS data. No photo-projected textures.

---

## a. How these objects are made today

**In the repo (branch `site-objects`): no street-object build code exists yet.** `site_kit.py` (step 5) is not
started, so there is no sweep, no import and no street mesh anywhere today. What exists is the fixture, the
card-side fitters for curb/fence/pole and their tests:

| file | lines | what it does with street objects |
|---|---|---|
| `site/site_card.py` | 24–29 | header: `site.curb` — cross-sections every 0.5 m along each fitted road edge, step 0.06–0.30 m in a ±1.5 m band, chained; BUILT only when the cloud step agrees with a photo line (curb mask in ≥ 2 frames or LIMAP/LSD `--lines`); one kind alone → `needs_review` |
| `site/site_card.py` | 40–47 | header: `site.fence` (PCA polyline, height from top, post spacing from ≥ 4 density peaks in 0.8–4.5 m) and `site.pole` (base, height, tilt, RANSAC circle radius; head needs ≥ 25 points) |
| `site/site_card.py` | 78–86 | constants: `CURB_STEP_MIN/MAX = 0.06, 0.30`, `CURB_BAND = 1.5`, `FENCE_SPACING_RANGE = (0.8, 4.5)`, `FENCE_MIN_PEAKS = 4`, `POLE_HEAD_MIN_POINTS = 25` |
| `site/site_card.py` | 388–490 | `fit_curb`: band search around the fitted road edge, chain (0.8 m), runs ≥ 2 m → polylines, width from median distance, photo confirmation or `needs_review` |
| `site/site_card.py` | 620–654 | `fit_fence`: polyline, height, post spacing (or honest `needs_review`), `fence_type` closed-choice |
| `site/site_card.py` | 656–708 | `fit_pole`: base/height/tilt/radius, head geometry band, `head` closed-choice |
| `site/site_card.py` | 771–772 | `KIT_ORDER`: 10 kits — road, path, curb, area, tree, hedge, bush, fence, pole, marking. **No `site.wall`, no sign, bollard, bench or ramp kit** (gaps, section e) |
| `site/site_card.py` | 831–861 | dispatch: curb (831–836), fence (854–856), pole (858–860) |
| `site/site_lift.py` | 36 | `GROUND_KITS` includes `site.curb` |
| `examples/synthetic_site/make_site.py` | 270–281 | fixture builds the chamfered curb sweep (gap at the junction); the `missing-curb` variant skips it (23–24) |
| `examples/synthetic_site/make_site.py` | 301–317 | fixture builds the post-and-rail fence and the tapered pole + crossarm |
| `examples/synthetic_site/make_site.py` | 347–348, 356, 360 | truth entries for curb, fence, pole (`site.curb`, `site.fence`, `site.pole`) |
| `tests/test_site_card.py` | 152–169 | curb scoring: polylines on truth ≤ 0.4 m, step ≤ 0.06, width ≤ 0.15, top_z ≤ 0.10 |
| `tests/test_site_card.py` | 219–235 | fence scoring: ends ≤ 0.5 m, height ≤ 0.35, post spacing honestly `needs_review` |
| `tests/test_site_card.py` | 237–250 | pole scoring: base ≤ 0.3 m, height ≤ 5 %/0.4 m, tilt ≤ 2°, radius ≤ 0.25 |
| `tests/test_site_card.py` | 333–339 | variant assertions: `missing-curb` must fail **curb only** |

**In the method file** (owner's copy `site_objects_method.md`, not committed; the repo holds no copy of the
method — a repo-wide grep finds only pointers, e.g. `examples/synthetic_site/README.md`):

| location | content |
|---|---|
| §1 Step 5 (lines 106–128) | build rules: card numbers only, CDT ground, measured colours, CC0 normal/roughness maps allowed |
| §2.2 Curbs (185–199) | detect/confirm/build/check: step 0.06–0.30 m in ±1 m band (repo calibrated to 1.5), photo-line confirmation, chamfered rectangular sweep, ends capped |
| §2.6 Fences (272–284) | posts instanced at spacing, rails swept, procedural alpha infill; **Kenney Nature Kit fence pieces offered as an option — removed by owner decision 1 below** |
| §2.7 Walls (285–295) | box-profile sweep with coping; building-queue ownership for big walls |
| §2.8 Poles (296–307) | tapered cylinder 8–12 sides + small kit head; head type closed-choice; wires not built |
| §2.9 Markings (308–329) | the ≥ 3-frame / ≥ 2-position / 60 % evidence floor that sign types inherit |
| §6 (393–…) | licence table (Poly Haven CC0 row already there; new rows added by this research) |

## b. The sources, licences read from their own pages (2026-12-14)

| source | licence as written, from the source's own page | role in step 5 |
|---|---|---|
| **Code generation** (curbs, kerb ramps, low walls, fences) | no asset licence — Blender built-ins (Curve to Mesh / bmesh sweep) + the repo's own code | the only source for these four object classes; no library |
| **Tidebone Road** — "Procedural Road Generator – Lanes, Markings, Curbs, Sidewalks, Street Lamps (Geometry Nodes)", Tidebone Studio (superhivemarket.com/products/tidebone-road) | **paid**: $9 personal / $18 studio, "Royalty Free"; free trial "Road Lite" ($1) — all paid | **prior art only, not used.** Its own stated limits match our method: "one curve is one road – no junctions, roundabouts, bridges or tunnels, no crosswalks, arrows or signs" |
| **Grab3D Urban Street Kit** (grab3d.com/kits/urban-street) | **CC0** — kit page header "60 models … CC0", footer "CC0 1.0 · Public Domain", "© 2026 Grab3D license: CC0-1.0"; "Every model on Grab3D is free and will always stay free" | bollards and benches (kit has Bollard, Park Bench; also Curb and Sidewalk, Curb Ramp, Utility Pole, signs — not used for those classes, code generation owns them). The optional paid "City Builder Pack" bundle (from $4.99) is **not** used; free kit only |
| **Poly Haven models** (polyhaven.com/models) | **CC0** — licence page: "All assets (HDRIs, textures and 3D models) … are all licensed as CC0" (models named explicitly) | scanned alternative for bollards/benches when a scanned look is wanted |
| **Kenney City Kit Roads** (kenney.nl/assets/city-kit-roads) | **CC0** — page label "CC0 License" (90 assets, released 2021-10-15, update 2.2 on 2026-10-10) | **distant objects only** (low-poly positioning is the task's; the page states no triangle counts) |
| **Wikimedia Commons sign faces** (commons.wikimedia.org) | **per file**: public domain or CC0 only, and the file's **own page** must say so. Commons policy (Commons:License): "The license that applies to an image or media file must be indicated clearly on the file description page using a copyright tag." CC-BY-SA and everything NC are skipped | sign face artwork (section 2.10 of the method). Verified example of an accepted file: `File:Traffic Sign GR - KOK 2009 - K-21.svg` — PD-self ("I, the copyright holder … release this work into the public domain"). Note: the wiki footer licences (CC0 structured data / CC BY-SA wikitext) apply to the page text, **not** to the file — the check is the file's own tag |
| Kenney Nature Kit fence pieces (method §2.6 old option) | CC0 (already checked, method §6) | **dropped** for fences: owner decision 1 — fences are code-generated, no library |

Licence rule carried over (method §5, owner decision 6): read from the source's own file/page, per file where
licences vary (Commons), recorded with URL in the scene's `materials.md`. No asset packs were downloaded for
this job — only licence pages were read.

## c. Generated vs library, per object type

| object | made | measured from the card | evidence floor |
|---|---|---|---|
| curb | **code**: chamfered rectangular cross-section swept along the fitted curb spline, ends capped (method §2.2; `fit_curb` already measures step/width/top/polylines) | step 0.06–0.30 m, width, top_z, polylines | cloud step **and** photo line/mask (≥ 2 frames), else `needs_review` (unchanged) |
| kerb ramp | **code**: the same sweep with a ramp cross-section where the measured step shows the ramp drop | ramp drop along the curb line | same confirmation as the curb (cloud + photo); never placed without evidence |
| low wall | **code**: box-profile sweep with coping (method §2.7) | polyline, thickness, height, coping | wall masks + vertical planes (method §2.7); building-queue ownership for big walls |
| fence | **code**: posts instanced at the measured spacing + rails swept as profiles; procedural alpha infill (no library pieces) | polyline, height, post spacing, `fence_type` closed-choice | fence masks + post/rail line tracks; spacing below 4 peaks → `needs_review` (unchanged) |
| pole | **code**: tapered cylinder 8–12 sides + kit head (method §2.8) | base, height, tilt, radius, `head` closed-choice | pole masks + vertical line tracks (unchanged) |
| sign | **face from Commons** (PD/CC0 SVG on its own file page) **on a standard-size code pole** | face match, pole numbers from §2.8 | **≥ 3 frames, ≥ 2 positions > 5 m apart, ≥ 60 % share — the marking floor (method §2.9), one setting, never per sign type.** No matching PD/CC0 face → `needs_review`, never a drawn substitute |
| bollard | **CC0 library** (Grab3D first; Poly Haven scanned alternative; Kenney City Kit Roads distant only) | position, measured size | photo evidence; frame floor = the same universal floor as sign type (one setting, calibrated once like `min_marking_frames`) |
| bench | **CC0 library** (same order) | position, measured size | same as bollard |

## d. Size and evidence rules (universal — one rule for every object of a class)

- **Colour**: every surface that is ours takes the measured median (`sample_materials.py --regions` →
  `color_mgmt.apply_measured_color`), dE ≤ 13 in `colour_check`. Base colour is never a texture. The sign
  **face** keeps its file's own colours — the artwork is the evidence, and it is not recoloured and not
  photo-projected (a licensed vector face, like a CC0 map, is not a drone photo).
- **Evidence**: nothing is placed without photo evidence. Sign type and bollard/bench placement share the one
  universal evidence floor (≥ 3 frames / ≥ 2 positions / ≥ 60 % share — the marking setting, `min_marking_frames`);
  curbs keep their existing two-kind confirmation; ramps add nothing new beyond it.
- **Size**: measured from the cloud/photos. Library assets are scaled to the measured size, never the asset
  default (Grab3D is real-world scale; the scale factor is calibrated once on the synthetic fixture,
  universally). Poles, posts and ramps take their dimensions from the card numbers only.
- **Budget**: the queue `detail` budget applies (low ≤ 15k, high ≤ 60k per row); library assets are used as-is
  when they fit, Kenney City Kit Roads for distant low-poly placement only; LODs per detail level.

## e. What will not be handled

1. **Overhead wires** — owner decision 3 (method §2.8); the edge check already ignores long thin lines between
   pole tops.
2. **Paid, NC, CC-BY-SA or GPL assets** — Tidebone Road (paid) is prior art only; CC-BY-SA sign faces are
   skipped at the per-file gate.
3. **Per-object or per-area exceptions** — every rule above is one universal setting; a per-sign or per-area
   override is a method violation.
4. **Invented signs** — no photo evidence or no matching PD/CC0 face → `needs_review`, never built.
5. **Building-queue ownership** — a wall big enough to be a building row stays there (method §2.7/step 3).
6. **City/GIS data and photo-projected textures** — unchanged repo rules.
7. **Card-side gaps at step 5** — `site_card.py` has 10 kits and **no `site.wall`, sign, bollard, bench or
   ramp kit** (`KIT_ORDER` lines 771–772): step 5 needs those card-side entries (fitters + vocabulary) before
   `site_kit.py` can build them. Recorded as an open item, not decided here.

## f. Tests (known-good and known-bad)

**Existing (card level, steps 3–4 — independent of the build source, must stay exactly as they are):**
- good fixture: 27 checks pass; curb step/width/top (lines 152–169), fence ends/height + honest
  `needs_review` post spacing (219–235), pole base/height/tilt/radius (237–250).
- **`missing-curb` must fail curb only** (lines 333–339) — the known-bad case this research keeps.
- `shifted-road` fails road only; `wrong-tree-height` fails tree_2 height only (same suite).

**To build at step 5 (CI-proof before the step is done):**
- known-good: curb sweep from card numbers matches the truth curb (step/width/top within the card tolerances);
  kerb ramp built only at the evidence point; fence posts on the DTM at the measured spacing and rails at the
  measured height; pole base/height/tilt/radius; sign face from a verified PD/CC0 file on the measured pole,
  support colour dE ≤ 13; bollard/bench placed only at evidence positions, scaled to the measured size;
  held-out boundary distance ≤ 4 px for sign faces and thin objects (line overlay, not IoU).
- known-bad (each must fail): `missing-curb` (existing); an **invented sign** — a card entry with no photo
  evidence goes `needs_review` and a builder that places it anyway fails the evidence check; a **CC-BY-SA face
  file rejected at import** by the licence gate (per-file check, not the wiki footer); a bollard/bench placed
  without photo evidence fails; a kerb ramp where the measured step shows no ramp drop fails.
- calibration (logged once, universal): the library scale factor; the bollard/bench placement floor shares the
  marking setting. No per-object or per-area values anywhere.

## Open items for step 5

1. Card-side kits for sign, bollard, bench, kerb ramp (+ the missing `site.wall` fitter) in `site_card.py`.
2. Calibrate the bollard/bench placement floor (it shares `min_marking_frames`; one setting).
3. Per-file licence re-check at import for every Commons face and every library asset (kit-level CC0 verified
   here; URL + tag per file into `materials.md`).
4. Grab3D real-world-scale vs measured-size calibration factor (once, on the synthetic fixture, universal).
5. Triangle-budget share for street furniture inside the tile budget (low/high).