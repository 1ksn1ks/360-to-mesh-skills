# AGENTS.md — read this first

This repo is a set of modular skills for turning **drone 360 video into faithful, game-ready 3D buildings** (target ~10–20 cm / 1–2 % tolerance), anywhere on Earth, with **drone data only** (no city/GIS data, no fine-tuning).

## Session start (every agent, every tool)
1. Read [SCHEMA.md](SCHEMA.md) — the scene-wiki layout (`raw/` immutable, `wiki/` maintained by you).
2. Open the scene's `wiki/index.md` (the queue) and the `HANDOFF.md` of the building you were assigned. Continue from its **exact next step**. Never pause to ask which building is next.
3. Load the skills in `.claude/skills/` and follow each one's checklist. Classify first, then branch on the row's `scene_type` (empty = exterior):
   `360-scene-wiki` → `360-scene-classify` →
   exterior: `360-outline-fit` → `360-metric-grid` → `360-staged-modelling` → `360-visual-qa` → `360-build-factory` → `360-scene-merge` (once buildings are DONE)
   interior: `360-interior` instead of `360-outline-fit`, then the same grid → modelling → QA → factory → merge
   mixed: `360-outline-fit` and `360-interior`, then the same tail
   (If your tool has no skill loader, just open each `SKILL.md` as a plain file.)
4. Before building or proposing anything new, search for whether someone already solved it (tools, papers, repos) and cite it. Prefer thin glue around existing tools over home-made monoliths.

## Research first
Every code change starts with a research note, pushed before the code: `docs/research/<topic>.md`, copied from [docs/research/TEMPLATE.md](docs/research/TEMPLATE.md). It has four parts:
1. **Root cause**, with files and line numbers, quoting the code that is wrong.
2. **Prior art**: at least 3 sources (tools, libraries, papers, standards), each with a link and its licence as read from that project's own LICENSE file. Say what was taken from each (an idea, a rule, a number) and that no code was copied unless the licence allows it.
3. **Method**: the method chosen, why it beats the alternatives, and what it will not handle.
4. **Tests**: known-good cases that must pass and known-bad real failures that must fail, written as general rules, never as one building, file or machine.

Rules:
- A threshold is justified by a cited source or by the test set. Never tune a number until a test passes.
- After two failed fix attempts, stop. Rewrite the root cause in the note before a third attempt.
- Every real failure becomes a known-bad test ([tests/known_bad/README.md](tests/known_bad/README.md)).
- Fixes are universal rules, never per-building exceptions.
- CI enforces the note: a change to any `.py` under `.claude/skills/`, `tests/` or `udecomp/` fails unless the same change adds or edits a file in `docs/research/` (`TEMPLATE.md` does not count). The check is `.github/scripts/research_first.py`.

## Non-negotiables (one-liners; details live in the skills)
- Exterior scale and position come only from the drone's own GPS telemetry. Interior scale comes from a tape or a known-size object recorded in `wiki/<id>/scale.json`. Never use city/GIS data. A low-confidence frame stays `mixed/needs-review`; do not guess it.
- **Inspect the input before alignment.** Before any alignment or modelling step, inspect the input the user gave and set the camera setup from it: image size; cut FOV or focal; 360 equirectangular or already-cut perspective views; rig (several views per position) or a single view per position; file-name order (sequential video frames or unordered); EXIF present or not. Write the result to `raw/input_profile.json`, with the source of the focal (cutter metadata > EXIF > known-tool export such as an existing `cameras.txt` > asked/declared; never a silent guess), and derive the COLMAP/GLOMAP flags from it (camera model, shared or per-image camera, known `camera_params`, matcher, rig or not, focal refinement). Never run alignment on COLMAP defaults. After alignment, check the cameras: one physical camera must not end up with many focal lengths, and a fixed focal must not drift. A low reprojection error alone does not show a correct model. See [docs/research/input-camera-setup.md](docs/research/input-camera-setup.md).
- Original uncropped frames are the only source evidence. On the panorama rig path, the 12 views per panorama that COLMAP's `panorama_sfm` rendered, saved and solved count as original frames (owner decision 2026-12-20, [docs/research/pano-downstream.md](docs/research/pano-downstream.md)). Any later crop or re-render is for viewing only.
- Numbered 1 m wall grid on the original photos **before** any opening is placed.
- Outline fit passes only at edge error ≤ 4 px **and** silhouette IoU ≥ 0.9 per frame. Every critic view draws red model edges, cyan photo lines and magenta unexplained lines; several volumes are several volumes. No overlay image is a hard fail (`no edge overlay`). `edge_gate_mode` defaults to `warn`.
- Structure card first: `structure.json` from `360-outline-fit/scripts/structure_card.py`, reviewed and approved, before any `model.py`. Shell and roof come from it (`roof_kit.from_card`); `card_check.py` fails a model that disagrees. A wrong card goes back to review, never gets edited to fit the model.
- 6 stages in order: Shell → Infill → Roof → Ends → Attachments → Walk-around.
- Triangle budget follows the queue `detail` level: `low` (default) ≤ 15k, `high` ≤ 60k. Solid meshes `nm 0` and closed (open cards/planes excepted).
- Every building starts from an empty Blender scene (`blender_client.py --reset`); never append another building's objects; name objects `<id>_<part>`.
- Two-question QA on every part; a defect visible from even one angle fails the building.
- A building is only DONE when `360-build-factory/scripts/artifact_gate.py` exits 0.
- Colour is checked in code: keep `qa/materials_<id>.json` from `360-visual-qa/scripts/sample_materials.py` and set each material's Base Color to its measured colour; the gate fails a material more than dE 13 away.
- If the gate runs a **blind visual judge** in block mode (`--visual-judge-url`, off by default), it picks the best-aligned fit frames itself, renders `gate_judge/` and sends those sheets alone (temperature 0, fixed seed), with no builder text. Files in `qa/` are not the judged set; moving or renaming them does not change it. A frame is dropped only by `judge_exclude.json` with a reason and a sentence, and never below 3. Fix what the judge names (colour, alignment) in the model; never argue with it in `HANDOFF.md`, which it never reads.
- Measured colours are sRGB. Assign them with `color_mgmt.apply_measured_color` (or `assign_linear` on the sampler's linear field). QA renders use view transform Standard. Clean PBR only: no photo-projected or baked textures.
- Save only through `save_new.py`. The bridge refuses the save when the open file or an object name belongs to another building.
- Repair loop ([@m4lkxx, *Harness, Loops, Graphs*](https://x.com/i/status/2114338456750997922)): a failed judge or hygiene check writes `FAILURE.md` next to `HANDOFF.md` with **EXPECTED**, **SAW**, **FENCE** and **DEAD ENDS**, and that note is what the next repair attempt reads. The same failure twice in a row, or `max_attempts`, stops the row as `NEEDS_REVIEW needs-human`. Parts that passed stay locked in `repair_state.json`; an attempt that changes one is reverted. Unlock with `factory_runner.py --unlock <dir> [--part NAME]`.
- When `"learn"` is on, read the short lesson block in the prompt (`wiki/lessons.md`) and reuse the closest local part (`wiki/parts_lib`) instead of starting that part from scratch. A lesson does not override a judge FAIL. Do not publish the parts library; `parts_library.py --export` only writes a local folder.
- **Every settings change or experiment must append an entry** to [docs/SETTINGS_AND_EXPERIMENTS_LOG.md](docs/SETTINGS_AND_EXPERIMENTS_LOG.md) (date, what was tried, result, decision, reason), and update its current-settings table when a setting changes.
- After every part: update `HANDOFF.md` (all 5 fields) and the queue row. Commit only files that belong to your task.
- **Never touch a building folder that holds a live `.claim.json`** (another worker's lease). Check with `factory_runner.py --claim-status <dir>`, take one with `--claim <dir> --owner NAME`, release with `--release`. Never edit or delete a `.claim.json` yourself. Across machines without a shared folder, claim with a `bld/<id>` git branch instead.
- Detail level per building (queue column `detail`): `low` (default) is the game-ready budget above; `high` (hero / close-up) allows <= 60k triangles and requires LoD3.2-3.3 detail, 6 versions, 24 QA images and close-ups of every part. Both use clean PBR materials only (measured colour, metallic, roughness), never photo-projected or baked textures.
- Queue column `scene_type`: `exterior` (default when the cell is empty), `interior`, or `mixed` (a doorway, or both). `mixed/needs-review` is a frame or a building the classifier would not commit to.

## Running in parallel
Every worker needs its own folder (guarded by its `.claim.json` lease), temp dir, and Blender port. Pass paths as CLI arguments; never find-and-replace hard-coded OS paths into scripts. See `.claude/skills/360-build-factory/references/execution-modes.md`.
