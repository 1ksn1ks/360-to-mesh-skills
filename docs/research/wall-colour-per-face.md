# Wall colour per face, from lit pixels in the best-aligned photos

Status: spec only (another agent implements). Fix attempts: 0.

## 1. Root cause

Seen: a finished building passed the gate with brown walls where the photos show white walls.

Line numbers are at main c0e2a21.

**How colour is measured today.** `360-visual-qa/scripts/sample_materials.py` measures one colour per **material**, not per face:

```python
# sample_materials.py:259  the brightest pixels are thrown away
clipped = None if a.keep_clipped else ((rgb >= 253).any(-1) | (rgb <= 2).all(-1))
# sample_materials.py:341  score and whole-area mean of every remaining pixel, lit or shaded
obs[m].append((px * c, nm, px, c, lut[rgb[mask]].mean(0)))
# sample_materials.py:345,351  the 5 frames with the most square-on pixels, median per channel
o = sorted(obs[m], key=lambda t: -t[0])[: a.n]
med = np.median(lins, 0)
```

Frames are ranked by visible pixels × |cos| (`sample_materials.py:341`). That favours big, square-on views, not well-aligned ones. A misaligned model samples roof, ground or trim pixels as "wall".

**How it is checked today.** `360-visual-qa/scripts/colour_check.py` compares each material's shader Base Color with that same measurement:

```python
# colour_check.py:68-69
ms = sm.lin_to_srgb(np.asarray(model, float))
de = round(sm.delta_e2000(r["srgb"], ms), 1)
# colour_check.py:72-74  a spread frame set is never failed
if (r.get("n") or 0) < min_n or (r.get("mad_srgb") or 0) > max_mad:
    row.update(status="unconfirmed", ...)
```

The gate runs it when `colour_check` is on (`artifact_gate.py:285-302,448-452`; template `factory.config.json:62-63`, limit 13). AGENTS.md:41 tells the builder to "set each material's Base Color to its measured colour".

**Why brown passed.** White against brown is far apart: `delta_e2000(#f2f0eb, #8b6b4a)` = 38.9, three times the limit. A correct measurement would have failed, so the measurement or the routing let it through. Four paths, all in the code above:

1. **The check is circular.** The builder sets Base Color *from* the measurement (AGENTS.md:41), and the check compares Base Color *with* the measurement (`colour_check.py:69`). A wrong measurement makes a wrong model that passes, at dE close to 0.
2. **The measurement darkens white.** On a sunlit white wall the brightest pixels clip at 253 or above and are dropped (`:259`). What is left is weighted towards shadow under the eaves, dirt, the plinth and window reveals, and the mean (`:341`) mixes them. Shaded white measures as grey or blue-grey. For example, `#b4b4b4` is dE 14.5 from white and `#a9b0ba` is dE 17.5. Brown-tinted shadow (ground bounce, wet plinth, wooden trim that shares the wall material) reads brown.
3. **One colour for all faces.** A material covers every wall. The sunlit and the shaded side give different medians, the frame set then spreads, and MAD rises.
4. **A spread set is never failed.** MAD > 12 makes the material `unconfirmed`, which is neither a pass nor a fail (`colour_check.py:72-74`), and the gate still exits 0. Settings log 73 measured 152 of 263 materials as unconfirmed for exactly this reason (sun and shadow across frames). So most walls are never checked.

Which of the four hit this building needs its `qa/materials_<id>.json` (fields `n`, `mad_srgb`, `frames[].srgb`, `model_linear`). Path 1 with 2, or path 4 alone, each explains it. The spec below closes all four.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| CIEDE2000: Luo, Cui, Rigg, *The development of the CIE 2000 colour-difference formula*, Color Res. Appl. 26(5), 2001; Sharma, Wu, Dalal, *The CIEDE2000 color-difference formula: implementation notes, supplementary test data*, Color Res. Appl. 30(1), 2005 | https://hajim.rochester.edu/ece/sites/gsharma/ciede2000/ | paper, test data published by the authors | The formula and 34 reference pairs. | The metric, unchanged (the repo's `delta_e2000` already passes 7 of the pairs, log 73). kL = kC = kH = 1: log 73 found that lightness weighting did not separate better. |
| colour-science | https://github.com/colour-science/colour | BSD-3-Clause (`LICENSE`, "Copyright 2013 Colour Developers") | `colour.difference.delta_E_CIE2000` (`colour/difference/delta_e.py:666`), cites Sharma 2005. | A second implementation to cross-check our numbers in the test. No dependency added. |
| Mokrzycki, Tatol, *Colour difference ΔE: a survey*, Machine Graphics & Vision 20(4), 2011 | https://www.researchgate.net/publication/236023905 | paper | Observer bands: below 1 not seen; 1–2 seen by experienced observers; 2–3.5 by any observer; 3.5–5 clear difference; above 5, "two different colours". | The lower bound for a per-face limit: below 5 a fail would not be a different colour to a viewer. |
| Guo, Dai, Hoiem, *Single-image shadow detection and removal using paired regions*, CVPR 2011; Finlayson, Hordley, Drew, *Removing shadows from images*, ECCV 2002 | https://doi.org/10.1109/CVPR.2011.5995725 | papers | A shadow on one surface is mostly a drop in brightness with a shift towards sky blue. Lit and shadow pixels of one material separate by brightness within one image. | Separate lit from shadow *within one face in one photo* by brightness (two modes), never across photos or materials. |
| pvlib-python (NREL SPA, Reda & Andreas 2004) | https://github.com/pvlib/pvlib-python | BSD-3-Clause (`LICENSE`, "Copyright (c) 2023 pvlib python Contributors ... 2013 Sandia National Laboratories") | Sun position from time, latitude and longitude. | Optional geometric test: a face whose normal points away from the sun at the frame's GPS time is in self-shadow in that frame. The drone's own telemetry gives time and position (AGENTS.md: drone data only). Not a new dependency: the SPA formulas are published. |
| OpenCV Otsu threshold (Otsu 1979) | https://github.com/opencv/opencv | Apache-2.0 (`LICENSE`) | `cv2.threshold(..., THRESH_OTSU)`: the split that best separates a histogram into two modes. | The lit/shadow split of a face's L* histogram, with no tuned number. OpenCV is already a dependency of `sample_materials.py`. |
| This repo's test set (settings log 73) | `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` row 73 | this repo (MIT) | Whole-area, per-material re-measurement noise: split-half p95 12.9 (confident materials). Different materials of one building: median 16.8. | The current limit 13 is the *noise* of the old measurement, and it sits close to the 16.8 that separates materials. A better measurement is the only way to a tighter, useful limit. |

## 3. Method (spec)

**Unit: a face.** A wall face is a connected set of model triangles with the same material, normals within 10° and plane offsets within 0.05 m (the `roof_logic` plane tolerances, log "Builder-logic rules"). The structure card's wall list (`structure.json`) names them where present (`<id>_wall_N`, `<id>_wall_S`...). Roofs, trims and openings are their own faces and are not averaged into walls.

**Frames: best-aligned first.** Rank the frames in which the face is visible by `judge_evidence.alignment_badness` (`judge_evidence.py:68-79`: `edge_med/4 + (1 - iou)*10`, the same ranking the gate's judge uses). Keep frames that meet the outline-fit pass rule (edge ≤ 4 px and IoU ≥ 0.9, AGENTS.md), then take the 5 best by alignment that show the face with ≥ 300 usable pixels after a 2 px erosion (the current `--min-px` and `--erode`). Pixels hidden by the building itself or by the dense cloud are masked as today (`sample_materials.py` id buffer and occluders).

**Lit pixels only, per face per frame:**
1. Geometric, when the frame has GPS time: if the face normal · sun direction ≤ 0, the face is self-shadowed in that frame and the frame is skipped for that face. Cast shadows are found by the photometric step.
2. Photometric: convert the face's pixels to CIELAB and split L* with Otsu. If the two modes are separated by more than 10 L* (the step between bands in Mokrzycki & Tatol is under 5; 10 is twice the "different colour" bound, so a real shadow edge and not texture), the upper mode is lit and only it is kept. If the face is unimodal it is entirely lit or entirely shaded. Step 1 decides which, or else the frame's other faces do: a unimodal face more than 10 L* below the frame's brightest lit wall face counts as shaded.
3. Clipped pixels (any channel ≥ 253) on a lit face are not dropped silently. Their share is recorded. Above 25 % clipped, the face is `bright-clipped`: its measured L* is a lower bound, hue and chroma come from the unclipped lit pixels, and the check (below) tests lightness one-sided.
4. Colour per frame = median of the lit pixels in linear light. Colour per face = median over its frames. Spread = MAD in sRGB, as today.

**Check per face, not circular:**
- The model colour of a face is its material's Base Color (sRGB, via `color_mgmt`).
- dE00(face measurement, model) > **L** fails the face. `bright-clipped` faces fail when the model is darker than the measured lower bound by more than L in L*, or when hue and chroma disagree by more than L.
- Fewer than 3 lit frames: the face is `unconfirmed (never lit)`. That is listed, and it counts against the building. More than 1/3 of the wall area unconfirmed fails the gate with "wall colour not measurable". Unconfirmed is no longer a silent pass.
- One material whose faces measure more than L apart (white plaster and brown trim sharing a material) fails with "material spans different colours: split it".
- The builder still sets Base Color from the measurement. Because the measurement is now per face and lit-only, the circular path only passes a model whose colour matches the lit photo pixels.

**The limit L, and where it comes from (never tuned until a test passes):**
- Lower bound 5: above 5 a viewer sees two different colours (Mokrzycki & Tatol 2011).
- Upper bound 13: the old measurement's own noise (log 73). The new one must do better, or it is not worth gating on.
- L = the p95 of split-half re-measurement of the new per-face lit-only colour over the known-good faces of the test set (the log 73 protocol, rerun), clamped to [5, 13], and fixed **before** the known-bad set is scored. Expected around 6 to 8 if shadow was the main noise. If the p95 comes out above 13, the measurement is not good enough to gate. Stop and rewrite section 1 instead of raising L.
- Sanity: white against the failure's brown is 38.9 and against beige `#cdb99a` is 16.5, both far above any L in [5, 13]. Off-white `#e6e1d7` is 4.0 and should pass.

What it will not handle:
- Absolute albedo. Auto exposure and white balance change from frame to frame, so the measured colour is the apparent colour under daylight at the camera's exposure, as today. The median over 5 aligned frames and the per-face spread are the guard.
- Faces never seen lit in any frame (a north wall under a low sun) are not measured. They are listed and counted against the building, never guessed.
- Strong coloured bounce light (red roof onto a white gable) is not removed.
- Painted patterns or two-tone walls on one face are one face here. Split the face in the model.

## 4. Tests

Known-good (must pass):
- A white wall, half in sun and half in a cast shadow, modelled white: passes, and the shadowed half is not in the median.
- A uniform face fully lit in every frame: the same result as the old whole-area mean within 1 dE (no regression on easy faces).
- Off-white model (`#e6e1d7`) against a white photo face: passes.
- The repo's `delta_e2000` agrees with colour-science `delta_E_CIE2000` on the 34 Sharma 2005 pairs to 1e-4.

Known-bad (real failures, must fail):
- **Brown model, white wall** (the failure): photos show a white wall, partly shaded, and the model is brown. Must fail on that face. The old check passed it.
- **Circular pass**: the materials JSON was measured from shadowed pixels (brownish) and the model was set to it. The new lit-only measurement must disagree with the model and fail.
- **Clipped white**: a sunlit white wall where most pixels are ≥ 253 and the model is grey (`#b4b4b4`). Must fail as `bright-clipped`. The old sampler dropped the white pixels.
- **Unconfirmed is not a pass**: a building whose walls are all MAD > 12 under the old rule must not exit 0 silently. Its unmeasurable wall area fails the gate.
- **Shared material**: white plaster faces and brown trim faces on one material must fail with "split it".
- **Misaligned frame**: the best-area frame is badly aligned and its "wall" mask hits the roof. The frame must not be used, because alignment ranks first.

Fixtures are synthetic: rendered planes with known albedo under a sun and sky in Blender, with a cast-shadow box and an overexposed variant. They run in the CI Blender job, and the full test-set rerun that sets L goes in `HANDOFF.md`, "Run on Ubuntu", with its pass rule: L in [5, 13], every known-bad fixture fails, every known-good fixture passes.
