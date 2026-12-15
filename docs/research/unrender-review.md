# Review: unrender (photo to Blender Python code, render-compare-fix loop)

Status: review only, no code. Ideas in section 4 each need their own research note before code (AGENTS.md, Research first).
Fix attempts: 0.

Source: https://github.com/chingswy/unrender, commit 0f1eb8f4f62c (2026-12-09).

Licence, read from its `LICENSE` file: MIT, "Copyright (c) 2026 chingswy".

Files read:
- `SKILL.md`, `README.md`;
- `references/rules.md`, `references/stages.md`;
- `references/stages/s0_design.md` … `s5_delivery.md`;
- `references/methods/realism.md`, `topology.md`, `view_prompts.md`;
- `references/library.md`, and the docstrings of `unrender/review/inspect/contacts.py` and `mesh_audit.py`.

Nothing is copied. Sections 1–3 are our own summary. Credit for every idea marked "from unrender" goes to chingswy and the unrender project (MIT). If any future change copies code or text from it, that file must carry the MIT notice above.

## 1. What it does, stage by stage

unrender is an agent skill. A main agent plans and reviews. For each stage it starts one fresh Codex CLI session through the `tmux-agent-team` skill, and that session reads only the stage document and a task file. Each session edits Python scene code, renders in Blender Cycles, compares with the photo and repeats. Every round is a git commit with its diff and a log line.

| Stage | Layer | What is fixed | How it is accepted |
|---|---|---|---|
| S0 Design | — | An entity tree (objects, parts, hidden sides). Crops of each part. AI-generated views of the sides the photo does not show (2×2 sheet, then single views). Camera evidence (EXIF, vanishing lines, a known size) | Every main entity has a reference for every side its turntable will show. Each disagreement between sources has a written decision |
| S1 Camera and layout | L0, L1 | Camera from EXIF and vanishing points (COLMAP for several images). One block per entity, standing on its support | Structural edges and block silhouettes line up, every block is supported, and camera values are explained by evidence, not only fitted |
| S2 Geometry | L2 | Real shapes in code, supports before what rests on them, cloth simulated in code | Silhouettes and landmarks match. Turntables show closed, plausible shapes with readable wireframes. Contacts hold from low views |
| S3 Materials and lighting | L3, L4 | Materials from de-lit photo crops, Poly Haven CC0 scans or procedural patterns. Light powers fitted jointly by least squares on per-light basis renders | Full-frame side by side reads as the same scene. A relight test passes |
| S4 Camera effects | L5 | Lens, noise, tone curve and compression, developed from scene-linear EXR | Crops are indistinguishable from the photo at working resolution |
| S5 Delivery | — | Renders at every photo camera, a turntable or camera move, a build-up video. A clean rebuild from the published files | Nothing broken in the videos, and the clean rebuild matches |

Cross-cutting rules (`rules.md`, `stages.md`):
- **Code is the source of truth.** Every render rebuilds the scene from code. A `.blend` is output only, and patching a saved scene is a bug.
- **Rounds.** Independent changes are batched, scored each on its own crop, and kept or reverted one by one. Stop when a batch no longer improves.
- **Metrics serve judgment.** Whole-frame IoU hides local errors. Landmark residuals are reported next to IoU. A small part is scored on its own crop.
- **Plausibility.** Plausibility wins over a disagreeing view: continuous, closed, supported, symmetric where the real thing is.
- **Topology.** Quads, a light cage plus subdivision, density only where it changes the silhouette, one part as one closed mesh, and a readable wireframe turntable. Faces and quad share are reported per entity.
- **Contacts.** Measured across a part's whole width, not by its lowest point. Every pair of separate items is tested for intersection, not only against its support. Contact patch and clearance under resting items are measured.
- **Lessons.** Each stage report ends with lessons for the skill. The main agent folds them into the shared library before the next project.

## 2. What matches our pipeline

| unrender | Ours | Comment |
|---|---|---|
| One fresh session per stage, task file + stage document | `360-build-factory/scripts/stage_sessions.py` (per-stage sessions), the 6-stage order in `360-staged-modelling` | Same idea. Ours is agent-neutral (any CLI) |
| Main agent reviews, "metrics passing is not acceptance" | `360-visual-qa` two-question rule; "a visual defect is a FAIL even when metrics pass" | Same rule |
| Stop when a batch stops improving | Repair loop: the same failure twice stops the row (`repair_loop.py`, `FAILURE.md`) | Ours stops on repetition, theirs on no improvement. Both are convergence rules |
| Lessons folded back into the skill | `learn.py`, `lessons.py`, `wiki/lessons.md`, the parts library | Same loop |
| Plausibility over a disagreeing view | Builder-logic rules (`roof_logic.py`), the symmetry and "photos win over the brief" rules | Same intent |
| Supports before what rests on them | Shell → Infill → Roof → Ends → Attachments order; `mesh_check` floating-part rule | Same order of dependence |
| Turntable for unseen sides | Stage 6 walk-around (`360-metric-grid/scripts/views.py`) | Ours has RGB only (see 4.6) |
| Poly Haven CC0 scans | Owner rule: CC0 normal and roughness maps are allowed (site objects) | Compatible for roughness and normal only. Colour stays measured |
| Code as source of truth | `model.py` + `pf_fit`; the card-built shell plan (`card-built-shell.md`: rebuild-and-compare) | Partly. Ours still saves hand-edited `.blend` versions for non-shell parts (see 4.1) |

## 3. What conflicts with our rules

| unrender does | Our rule | Verdict |
|---|---|---|
| Generates unseen sides with an image model (`view_prompts.md`, S0 step 3) | Drone data only; no AI-generated views. Unseen parts are not built from guesses (photos win over the brief) | Not adopted. A 360 drone orbit already sees most sides. What it does not see stays needs-review |
| Textures from projecting or cropping the reference photo (`rules.md`, S3 step 1) | Clean PBR only; no photo-projected or baked textures (photo texturing was tested on a village and dropped) | Not adopted. Their own rule against per-texel photo/render ratios (baked light) agrees with our reason |
| "Proportions matter, absolute scale does not" (`rules.md`) | Exterior scale from the drone's GPS only, target 10–20 cm | Not adopted. Our metric scale is a hard requirement |
| Depends on the Codex CLI, tmux and `tmux-agent-team`; renders on the Metal GPU (macOS) | Any agent CLI, any OS (Linux, Windows); the factory is CLI-neutral | Not adopted. The orchestration idea survives without the dependency |
| No reconstruction, depth, normal or segmentation networks | We rely on COLMAP / GLOMAP, dense clouds and splats for metric truth, and on SAM as an opt-in for site objects | Different premise (one photo vs a drone survey). Not adopted |
| Photoreal camera development (L5: noise, tone, lens dirt, flicker) | Game-ready assets, view transform Standard, colour checked as dE | Out of scope |
| Cloth simulation, feathers, creature cages, Remotion films | Buildings and site objects | Out of scope |

## 4. Ideas worth adopting

Each item names where it would go. "From unrender" means the idea, not code. Items are ordered by expected value.

1. **Clean rebuild from code as a gate.** (From unrender S5 step 7 and "never patch a `.blend`".)
   - Rule: the delivered `.blend` must equal what the building's code rebuilds in an empty scene (`blender_client.py --reset`).
   - The card-built shell plan already does this for the shell (P1, 1 mm). Extend it to every part that `model.py` or a kit generates.
   - Where: a check script beside `360-staged-modelling/scripts/card_check.py`. The gate calls it from `360-build-factory/scripts/artifact_gate.py`, which is another agent's file, so that wiring goes through its owner.
   - Note to write: `rebuild-from-code.md`.
2. **A per-change round ledger with keep or revert.** (From unrender `stages.md`, "Rounds".)
   - Each repair attempt records every change, the metric it moved (on that part's own crop) and the verdict, kept or reverted.
   - Today `FAILURE.md` records EXPECTED, SAW, FENCE and DEAD ENDS for the whole attempt, and `repair_state.json` locks passed parts.
   - Where: `360-build-factory/scripts/repair_loop.py`, which writes a `rounds.md` ledger next to `FAILURE.md`. `stage_sessions.py` passes it to the next session.
   - It also makes a "stop when no change improved" rule possible beside "same failure twice".
3. **Landmark residuals next to IoU, and small parts scored on their own crop.** (From unrender `stages.md`, Checks L2, and the report format.)
   - A large wall can hide a misplaced chimney or dormer at IoU ≥ 0.9.
   - Report signed residuals for named landmarks: eave line, ridge ends, building corners, opening corners.
   - Score each part under a size limit inside its own crop.
   - Where: `360-outline-fit/scripts/pf_critic.py` (critic sheets) and the per-frame table of `pf_fit.py`.
   - The threshold must come from the existing 4 px edge rule, not a new number.
4. **Edge position by profiles along the edge normal.** (From unrender `edge_profiles.py`, Checks L0/L1.)
   - Measure the signed offset of the model edge across the photo edge at stations along it, instead of only line overlap. This splits "edge in the wrong place" from "edge missing".
   - Where: `360-outline-fit/scripts/line_edges.py` and the edge-line gate (`edge_gate_mode`). It also gives the calibration the warn-mode gate is waiting for.
5. **Contact measured across the whole width, and every pair tested.** (From unrender `realism.md` and `contacts.py`: signed gaps at sampled XY under the subject; every pair of separate items tested for intersection.)
   - Our floating-part rule uses the lowest point (`360-staged-modelling/SKILL.md`, "floating parts").
   - A sampled gap map under each attachment (sill, step, porch slab) would catch a slab that touches at one corner and floats elsewhere.
   - Where: the support-contact work in progress (`kit_checkers.py`, `mesh_check.py`, `roof_logic.py`). Hand this to that agent as input. Do not edit those files from here.
6. **Normal and wireframe passes in the walk-around, and topology numbers per part.** (From unrender `topology.md` and `mesh_audit.py`: faces, quad share, components, open and non-manifold edges, zero-area faces, signed volume.)
   - Our walk-around renders RGB. A wire pass shows fans, n-gon caps and over-dense parts. A normal pass shows pinches and faceting.
   - Where: `360-metric-grid/scripts/views.py` (add `--passes rgb,normal,wire`) and `360-visual-qa/scripts/contact_sheet.py`.
   - The quad share is reported only, not gated: game-ready triangle meshes are valid for us.
7. **The relight test for materials.** (From unrender `realism.md`, Checks L3/L4: move the light once; highlights and shadows must move.)
   - A material whose measured colour still holds shading from the photo (one face darker because it was in shade) fails when the sun moves.
   - Where: `360-visual-qa/scripts/colour_check.py`. Render each face under two sun azimuths and compare per-face colour against the measured lit colour from `wall-colour-per-face.md`.
   - This complements, not replaces, the lit-pixel rule.
8. **Locked render conditions per comparison.** (From unrender `realism.md`, Checks: lock camera, exposure, view transform, seed, samples, denoiser per round.)
   - Our blind judge already fixes temperature and seed. Make the same rule explicit for QA and critic renders: a before/after pair that changed the render settings is not a comparison.
   - Where: `360-visual-qa/scripts/render_cams.py`, which writes the settings into each image's sidecar JSON.
9. **Measured values in data files beside the code.** (From unrender `scene/data/*.json` and `checks/` with their expected values.)
   - Fitted numbers live in JSON that the code reads. Scripted checks carry their expected values.
   - Where: per building, `wiki/<id>/fit.json` (already the fit result) plus a `checks.json` that `stage_sessions.py` replays.
   - Smaller value: much of this exists already.
10. **Working resolution for iteration.** (From unrender `rules.md`: compare at about 1000 px on the short edge; full resolution only when asked.)
    - Our critic sheets and judge frames use their own sizes. Write one number, with its reason, in `360-visual-qa/SKILL.md`, after measuring what our 4 px edge rule needs at the drone's frame size.
    - Not adopted as-is: our edge rule is in source pixels.

Not adopted:
- Least-squares light fitting on basis renders: we do not match photo exposure.
- Text and glyph tracing: our sign faces come from a public-domain or CC0 catalogue.
- The build-up video: nice for showing, not a check.

## 5. Tests

This note changes no code. Each adopted idea, when it gets its own note, needs known-good and known-bad cases written as general rules. Starting points:
- **Clean rebuild (4.1).** Known-good: a model built only by code rebuilds identically. Known-bad: a `.blend` with one vertex moved by hand fails.
- **Round ledger (4.2).** Known-bad: an attempt that changes a locked part is reverted and logged as such.
- **Landmarks (4.3).** Known-bad: a chimney moved 1 m on a roof with whole-building IoU ≥ 0.9 fails its own-crop score.
- **Contact (4.5).** Known-bad: a slab touching at one corner and 0.10 m above its support elsewhere fails, even though its lowest point touches.
- **Relight (4.7).** Known-bad: a wall material darkened by the photo's shade fails the two-azimuth check.

No heavy runs are needed for this note.
