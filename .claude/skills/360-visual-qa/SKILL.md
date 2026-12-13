---
name: 360-visual-qa
description: Visually QA every built part of a drone-to-mesh building with the two-question rule (right place and size vs photo; would a stranger recognise it in a straight-on eye-level close-up), tight-framed photo|model|blend overlays, mandatory eye-level close-ups of every part, a full walk-around, builder-logic checks and measured materials. Use after every change and at the end of every building; a visual defect is a FAIL even when metrics pass.
---

# 360-visual-qa

Metrics lie; eyes catch floating slabs, gaps and fake-looking parts. Run this after **every change** to a part and again for the whole building.

## The two-question rule (every part, every time)
1. **Right place and size vs photo?** Make a tight-framed overlay with `sbs.py`: *photo | model | 50 % blend*, cropped tightly to the building/part. A whole-village wide shot where the building is a speck is **not** acceptable evidence.
2. **In a straight-on eye-level close-up, would a stranger recognise it as the real thing?** If **NO → FAIL**, fix, and re-check **before saving**.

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
`360-staged-modelling/scripts/mesh_check.py` catches the mechanical cases for you (floating parts, a gutter on the top edge of a roof, another building's meshes, parts dropped far away, missing textures); it never replaces looking.

## Materials
- Never guess colour from the material name. Per part: **median of whole-area averages over the 5 best-aligned close original photos** (not spot samples; not the single brightest photo, which biases toward washed-out frames). Thin parts: hand-drawn crop average on sunlit close-ups. Owner-confirmed colours override measurements. Record in `wiki/materials.md`.
  [scripts/sample_materials.py](scripts/sample_materials.py) does exactly this per material of the model (`--blend`) or of named world polygons (`--regions`): it masks self-occlusion, cloud occluders and clipped pixels, ranks close square-on frames, returns the sRGB hex and the linear Base Color, and writes `qa/matsample_<material>.jpg` showing the pixels it averaged. See `360-scene-merge` for the full command.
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
[--visual-judge-model qa-judge] [--visual-judge-max-fail-ratio 0.5]` (any OpenAI-compatible endpoint; see
[../360-build-factory/scripts/visual_judge.py](../360-build-factory/scripts/visual_judge.py)).
- **Zero builder context**: it sees only the `qa/sbs_*.jpg` overlays, never `HANDOFF.md`, verdicts or notes.
- **One `sbs_*.jpg` per request**: several images in one call make vision models mix them up.
- **Describe first**: it must name the photo's and the model's roof and wall colours and the alignment before its
  verdict; a grey/blue/beige model roof against red/orange/brown photo tiles is always a colour mismatch.
- The gate fails when failing frames / all frames >= the ratio (0.5). Every failing frame is printed with its
  reason (`sbs_00205.jpg: photo roof red != model roof blue`) and a deterministic model-vs-photo colour delta.
  Fix the model (material colour, position), re-render the sbs, run the gate again.
- The factory turns that miss into `FAILURE.md` (EXPECTED / SAW / FENCE / DEAD ENDS) for the next repair. Fix the
  FENCE only. The same SAW on the next attempt stops the building for a human; do not keep repainting a locked part.

## Output
Save images in `qa/` with the names the gate looks for: `sbs*`, `closeup*` (or `parts*`), `walk*`. Write a short verdict per part into HANDOFF field 4/5 (PASS or the defect and the fix). Then run `artifact_gate.py` (see [`360-build-factory`](../360-build-factory/SKILL.md)).
