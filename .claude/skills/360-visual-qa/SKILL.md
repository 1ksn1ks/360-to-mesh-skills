---
name: 360-visual-qa
description: Visually QA every built part of a drone-to-mesh building with the two-question rule (right place and size vs photo; would a stranger recognise it in a straight-on eye-level close-up), tight-framed photo|model|blend overlays, mandatory eye-level close-ups of every part, a full walk-around, builder-logic checks and measured materials. Use after every change and at the end of every building; a visual defect is a FAIL even when metrics pass.
---

# 360-visual-qa

Metrics lie; eyes catch floating slabs, gaps and fake-looking parts. Run this after **every change** to a part and again for the whole building. Interior and mixed buildings add the checklist in [`360-interior`](../360-interior/SKILL.md) (door swing recorded but the mesh closed, ceiling height versus `scale.json`, rooms connected, shell thickness versus the exterior where both exist). The walk-around inside a room is `views.py --mode room` (24 looks plus ceiling and floor), not an outdoor orbit. Interior materials are judged under practicals and light through openings, the indoor equivalent of sun + sky. Colour is still the median of the 5 best photos. Shadows are never geometry.

## The two-question rule (every part, every time)
1. **Right place and size vs photo?** Make a tight-framed overlay with `sbs.py`: *photo | model | 50 % blend*, cropped tightly to the building/part. A whole-village wide shot where the building is a speck is **not** acceptable evidence. On every critic image, read **red** model edges, **cyan** photo lines and **magenta** unexplained lines. A magenta line is missing geometry (roof step, parapet, second volume, dormer) unless it is a shadow, a stain or an open door. Several volumes are several volumes, not one box.
2. **In a straight-on eye-level close-up, would a stranger recognise it as the real thing?** If **NO → FAIL**, fix, and re-check **before saving**.

## Part table (every part, before any verdict)
Fill this per part. Every row names the frame id or QA image it looked at. "Looks good" is not an answer.

| row | answer | evidence |
|---|---|---|
| Outline: same as the photo? where does it differ (side, roughly %)? | | sbs_<frame> |
| Position relative to its parent and neighbours | | grid_/sbs_<frame> |
| Size: per-part fit median px in proof AND held-out frames | | metrics.json |
| Count: same number as the photo (and as PARTS.md)? | | <frame ids> |
| Held: what holds it up, does it touch it? | | closeup_<part> |
| Water / function: where does rain go; how does it open or work; movable parts closed? | | |
| Siblings: identical to same-type siblings? if not, which frame proves the difference? | | |
| Artefacts: floating, gaps, parts through parts, spikes, placeholder shapes, shadows built as geometry? | | |

Write at least one concrete difference, or "none found in <frame ids>". Any "no", "unclear" or "doesn't" = FAIL.

## Close-up rule for every part
Straight-on, eye-level, <= 3 m, under sun + sky, plus the photo-matched view of each proof frame. Questions:
(1) right place and size versus the photo; (2) would a stranger name the real thing (brick, tile, rail, leaf,
wheel, cushion)? A placeholder never passes.

## Checks that stop the builder approving its own work
1. **Numbers first.** The verdict is read from `metrics.json`, `mesh_check` and `qa/line_edges.json`, never from
   HANDOFF text. A part whose fit, mesh or edge result is missing or older than the newest `.blend` is not PASS.
2. **Held-out frames.** Each part is scored on frames its fit did not use. Passing only the frames you looked at
   is a FAIL. The gate reads the part's `split.json` and `metrics_heldout.json` (360-outline-fit section 4b): every
   held-out frame <= 4 px with >= 10 samples, disjoint from the proof frames, newer than the last fit and save.
3. **Blind naming.** A fresh session with no HANDOFF, no PARTS.md and no file names gets only the part's close-up
   and writes one noun. It must match the PARTS.md noun (same thing, synonyms allowed). A mismatch = FAIL.
   Run `360-build-factory/scripts/blind_naming.py wiki/<id> --url <judge>` (or `--prepare`, then a fresh session
   answers, then `--score answers.json`). It sends only `qa/closeup_<part>.png|jpg` under an opaque name with its
   metadata stripped. It matches the answer's head noun, or one of at most 3 alternatives in the noun cell
   (`post / pole`). With a judge it also asks a text-only synonym question. Generic answers (thing, object,
   structure) never match. The gate reads `qa/blind_naming.json`: a mismatch, or a result for an older close-up,
   fails the PASS row; an `organic` part that fails twice in a row must be set to NEEDS_REVIEW.
4. **Planted defects.** Before the first PASS on an object, and again every 5 parts, the reviewer gets copies of
   the current version with ONE planted defect each, in random order with the real one: a part removed, a part
   scaled by 1.2, a sibling moved, one array member missing. Every planted copy must be failed for the right reason.
   If one is passed, all PASS verdicts of that reviewer on this object are void until it catches them.
   Run `360-build-factory/scripts/planted_defects.py wiki/<id> --url <judge>` (or `--prepare` / `--score
   verdicts.json` for a fresh review session). It plants every kind that applies (a kind that does not, e.g. no
   repeated part, is listed as skipped) and renders all copies with `render_cams.py` from the targeted parts'
   proof frames. The real copy must pass too. The gate reads `qa/planted_audit.json`:
   - a FAILED newest audit voids every PASS row;
   - an audit of an older `.blend` is stale;
   - after every 5 PASS parts a new audit is due.

   The gate runs both tools itself when it has a judge URL and `--review-audit` is not `off`.
5. **Negative words.** If a review or HANDOFF line about a part contains a negative word (lumpy, blocky, fake, gap,
   floating, sloppy, odd, crude, wrong, off) and that part is still marked PASS, the gate fails it. Fix now; never
   log it as an open issue. The gate reads `HANDOFF.md`, `JUDGE_NOTE.md` and every `*review*.md|.txt` (write the
   part tables to `qa/review_<id>.md`); "no gap" in the same clause is not a defect report.
6. **Inventory registry.** Every object maps to one PARTS.md row; instance count = row count; a row with
   status PASS has its object. An object without a row is an invented part = FAIL. The gate maps `<id>_<row id>`
   (plus `.001`, `_02`, `_L`, `_R`) to the row and counts fixed-count Array copies and mirrored axes as instances.
7. **Fresh re-review.** Every 5 parts, and at the end, a fresh session re-does the part table for the whole object
   from new renders, trusting no earlier report. The object is DONE only after 3 clean reviews in a row with fresh
   renders; the 3rd is in a fresh session. Any change resets the count to 0.
8. **Never edit the judge.** Never edit thresholds, `factory.config.json` gate keys, `judge_exclude.json` (except
   with a reason and a sentence, never below 3 frames) or another part's locked objects to pass.
9. **Unexplained lines.** Run the edge gate in its configured mode for the stage that owns the part; a magenta line on
   this part is missing geometry unless the part table names it as shadow, stain or paint with a frame id.
   `not tested`, `not run` and `position not shown` are not a pass: the numbers could not decide, so compare that part with
   the photos yourself and write the frame ids.

## Mandatory views
- **Straight-on, eye-level close-ups of EVERY built part**: doors, windows, frames, lintels, sills, thresholds, plinths, curbs, gates, vents, gutters, downpipes, attachments. High drone angles hide top gaps, frame-to-wall gaps and floating slabs in shadow. Save as `qa/closeup_<part>.jpg`.
- **Walk-around** at the end (`views.py`): **8+ views around, 2 from above, 1 low/interior pass**, saved as `qa/walk_*.jpg`. For hero buildings run the full **24 views, every 15°**, at ground eye level, every 6–8 m up the facade, eave, roof, 45° from above, straight top-down and a 0.3 m low pass, at two distances (whole building; 2–3 m close along walls and roof edges), with photo-vs-model comparisons where a photo exists.
- **A defect visible from even ONE angle fails the building.**
- After each change, render the changed part from **4+ angles plus a close-up plus a photo-matched view**, describe what you see, and check for floating, intersecting, gapped or placeholder parts *before* touching code.

## Rendering the QA set (scripts in this skill)
- **Photo-matched renders** use [scripts/render_cams.py](scripts/render_cams.py) `--frames frames.json --frame f0042`. The render comes from the EXACT solved camera (focal length, principal point as lens shift, pose, resolution) with a transparent background, so `sbs.py` can overlay it pixel for pixel on the original photo. The example in `examples/synthetic_scene` checks this against `frame.py`'s projection (≤ 1.5 px; currently 0.5 px). Undistort the photos first: the render has no lens distortion.
- **Walk-arounds and close-ups:** `views.py` writes a rig, `render_cams.py --rig rig.json` renders it, and [scripts/contact_sheet.py](scripts/contact_sheet.py) tiles the walk into `qa/walk_sheet_vN.jpg`.
- `--collection B01` renders one building of a merged scene. `--engine workbench` is the fast default. Use `--engine cycles` on machines without a GPU (CI).
- Run them headless (`blender -b file.blend --python render_cams.py -- ...`) or live through the bridge (`blender_client.py render_cams.py -- ...`).

## Strict FAIL triggers
- "Placeholder" **never** overrides a visual defect: defect = FAIL.
- Any negative self-description — *lumpy, blocky, fake, gap, floating, sloppy, odd* — is an immediate **fix-now trigger**, never an "open issue" note.
- Metrics pass but it looks wrong → FAIL.
- Foliage over the poly budget (use leaf cards/clusters).
- A sibling part differing from its siblings (see `parts_lib`).

## Builder-logic check
For each part ask: How does it attach? Where does water go? How does it open and swing? Would anyone build it like this? Examples: curb returns that retain loose gravel; gates hinged to something and closed over their door; no slab floating off a wall; small roofs tiled like their siblings; post tops cut at the roof underside.
`360-staged-modelling/scripts/mesh_check.py` catches the mechanical cases for you (floating parts, a gutter on the top edge of a roof, another building's meshes, parts dropped far away, missing textures, stepped or split ridges, uneven eaves, gables off the ridge or gapped under the roof, leaning walls, tilted caps, stretched roofs, volumes through volumes, short downpipes); it never replaces looking.

## Materials
- Never guess colour from the material name. Per part: **median of whole-area averages over the 5 best-aligned close original photos** (not spot samples; not the single brightest photo, which biases toward washed-out frames). Thin parts: hand-drawn crop average on sunlit close-ups. Owner-confirmed colours override measurements. Record in `wiki/materials.md`.
  [scripts/sample_materials.py](scripts/sample_materials.py) does exactly this per material of the model (`--blend`) or of named world polygons (`--regions`): it masks self-occlusion, cloud occluders and clipped pixels, ranks close square-on frames, returns the sRGB hex and the linear Base Color, and writes `qa/matsample_<material>.jpg` showing the pixels it averaged. See `360-scene-merge` for the full command.
- The photo median is **sRGB**. Principled Base Color is **linear**. Pass the sRGB triple through `color_mgmt.apply_measured_color`, or pass the sampler's `linear` field through `color_mgmt.assign_linear` (`360-staged-modelling/scripts/color_mgmt.py`). Do not write the sRGB number into Base Color. QA renders (`render_cams.py`) use view transform **Standard** so Blender 4.x's default AgX look does not wash the colour out. No per-building view-transform hack, and no photo-projected or baked texture.
- Give every material type its own shine (metallic + roughness; metals like copper/gold vs matte plaster/tile) and judge it under **sun + sky light**, never flat studio light.
- Ignore shadows, stains and lighting when sampling and modelling.

## Detail level `high` (hero buildings)
- Close-ups of EVERY part are required by the gate (`--strict`), straight-on at eye level from <= 3 m, and at least
  24 QA images; judge the added detail (reveals, profiles, hardware, tile courses, brackets) with the same two
  questions: right place and size vs the photo, recognisable in the close-up.
- A detail the photos do not show is not added. Materials stay clean PBR (measured colour, metallic, roughness).
- Paid cloud agents may read up to 16 photos per part (instead of ~8) for a `high` building.

## Reasoning effort & autonomy
- Use high/xhigh reasoning for judgement and visual QA; lower effort only for purely mechanical scripts.
- Photo-read caps (e.g. ≤ 8 reads per part) apply **only to paid cloud agents** to control cost. Local agents have no cap and must never skip views.
- Never stop to ask which building is next; update HANDOFF and the queue after every part.

## Blind cross-model judge (optional, in the gate)
Your own eyes share your blind spots. The gate can add a second opinion from a vision model of a **different
family** than the builder, run blind: `artifact_gate.py ... --visual-judge-url http://127.0.0.1:8084/v1/chat/completions
[--visual-judge-model qa-judge] [--visual-judge-max-fail-ratio 0.34] [--judge-frames 4] [--min-judge-frames 3]`
(any OpenAI-compatible endpoint; see
[../360-build-factory/scripts/visual_judge.py](../360-build-factory/scripts/visual_judge.py)).
- **The gate owns the sheets.** It ranks outline-fit `metrics.json` with the same badness score as `pf_critic.py`,
  renders the best frames itself into `gate_judge/` and writes a manifest. `qa/sbs_*` is your evidence for you;
  moving, renaming or deleting it does not change the judged set. A frame is skipped only by `judge_exclude.json`
  (`reason`: `occluded`, `blur`, `motion`, `clipped` or `no_building`, plus a one-sentence `detail`), and never
  below 3 frames.
- **Sheet sanity** before the request: a model panel that is mostly black or one flat colour, or a silhouette that
  covers too little of the frame (a speck) or too much (the camera is inside the mesh), is a FAIL.
- **Zero builder context**: one gate-owned sheet per request, never `HANDOFF.md`, verdicts or notes. Temperature 0
  and a fixed seed, so the same sheet is not a coin flip.
- **Describe first**: it must name the photo's and the model's roof and wall colours and the alignment before its
  verdict; a grey/blue/beige model roof against red/orange/brown photo tiles is always a colour mismatch.
- The gate fails when failing frames / all frames >= the ratio (0.34, so 3/7 does not pass) or when fewer than 3
  frames can be judged. Every failing frame is printed with its reason and a deterministic model-vs-photo colour
  delta. Fix the model (material colour, position), re-render, run the gate again.
- The factory turns that miss into `FAILURE.md` (EXPECTED / SAW / FENCE / DEAD ENDS) for the next repair. Fix the
  FENCE only. The same SAW on the next attempt stops the building for a human; do not keep repainting a locked part.

## Output
Save images in `qa/` with the names the gate looks for: `sbs*`, `closeup*` (or `parts*`), `walk*`. Write a short verdict per part into HANDOFF field 4/5 (PASS or the defect and the fix). Then run `artifact_gate.py` (see [`360-build-factory`](../360-build-factory/SKILL.md)).
