# Shell and roof built from the card in code; fit model generated from the card

Status: method chosen, spec only (Grok implements, Qwen tests on Ubuntu). Implementation spec: [card-shell-spec.md](card-shell-spec.md), part B.
Fix attempts: 0.

Line numbers are at main f064657.

## 1. Root cause

**Seen.**
- Settings log, current-settings table, the `roof_logic` row: "A merged village showed stepped gables, uneven eaves, walls through walls and roofs dragged out of the building that every metric and the judge had passed."
- Settings log 65: "the shell was then typed in by hand from those numbers", after a fit whose model had a free tilt and per-side parameters.

Both are shells and roofs that an LLM wrote. The card and the kit exist, but nothing makes the build use them.

**Cause 1: two sources of numbers, joined by hand.** The shell stage asks the agent to write the fit model itself:

```python
# 360-build-factory/scripts/stage_sessions.py:41-42
{"name": "shell", "goal": "Outline fit from the approved card (model.py with the card's volumes, pf_fit.py, "
 "pf_critic.py), then Stage 1 Shell built with roof_kit.from_card. Save a new version.",
```

`model-format.md:9` says init values come "from bld_sections.py readings", so PARAMS, bounds and `build()` are typed by the LLM. Two builders exist, and they read different numbers:

```python
# 360-staged-modelling/scripts/roof_kit.py:206  the fitted numbers (gable/hip only)
def from_planefit(bid, P, ground_z, kind="gable", **kw):
# roof_kit.py:230  the card's numbers (all five kits), never the fitted ones
def from_card(card, collection=None, wall_mat=None, roof_mat=None):
```

So either the photo fit is thrown away (`from_card`), or a multi-volume shell is typed by hand from `params.json` (`from_planefit` covers one gable or hip only).

**Cause 2: nothing proves where the shell came from.**
- `card_check.py` only compares sizes, within tolerances:

  ```python
  # 360-staged-modelling/scripts/card_check.py:28
  DEFAULTS = {"len_m": 0.6, "yaw_deg": 8.0, "z_m": 0.4, "pitch_deg": 4.0, "pad_m": 0.5}
  # card_check.py:140-142  the MEAN pitch of the faces found
  pitch = sum(f.pitch for f in faces) / len(faces)
  if abs(pitch - pr["pitch_deg"]) > o["pitch_deg"]:
  ```

  A hand-made shell 0.5 m off, or a roof whose two slopes differ by 6° (mean still on the card), passes. Those are the "stepped gables, uneven eaves" above. `roof_logic`'s 1.5° pitch-pair rule catches the pitch pair only when the two slopes are recognised as one ridge.
- The gate runs the check only when a card happens to exist:

  ```python
  # 360-build-factory/scripts/artifact_gate.py:437-442
  if card_check == "require" and not has_card: ...
  elif card_check in ("auto", "require") and has_card:
  # 360-build-factory/templates/factory.config.json:67
  "card_check": "auto",
  ```

  With `auto`, a building with no `structure.json` skips the check, and the gate still exits 0.
- AGENTS.md:35 ("Shell and roof come from it (`roof_kit.from_card`)") is an instruction to the agent, not a check.

What is measured: the log rows quoted above. What is inferred: that each of those failures took the hand path. A tool cannot tell today, which is cause 2 itself.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Debevec, Taylor, Malik, *Modeling and rendering architecture from photographs* ("Façade"), SIGGRAPH 1996 | https://doi.org/10.1145/237170.237191 | paper | A person picks parametric blocks. The computer solves the block parameters from photo edges, and the geometry is a function of those parameters. | The split: the card picks the blocks, `pf_fit` solves their parameters, and the geometry is generated from both. Nobody types vertices. |
| Müller, Wonka, Haegler, Ulmer, Van Gool, *Procedural modeling of buildings* (CGA shape), SIGGRAPH 2006 | https://doi.org/10.1145/1141911.1141931 | paper | Building geometry is the output of rules and parameters. | The shell is a pure function of (card, fitted parameters, kit code). |
| Mathias, Martinović, Weissenberg, Van Gool, *Procedural 3D building reconstruction using shape grammars and detectors*, 3DIMPVT 2011 | https://doi.org/10.1109/3DIMPVT.2011.42 | paper | Inverse procedural modelling: grammar parameters are fitted to the data; the model is regenerated, not edited. | The fit runs on the generated model, with bounds that keep it a valid instance of the card. |
| roofer (3DBAG) | https://github.com/3DBAG/roofer | GPL-3.0 (`LICENSE`) | 10 million LoD2 buildings, each a pure function of point cloud + footprint + parameters, regenerated on every release, never hand-edited. | The rule "regenerate, never edit". Nothing else; no code. |
| Reproducible Builds / diffoscope | https://salsa.debian.org/reproducible-builds/diffoscope | GPL-3.0 (`COPYING`) | Verify an artifact by rebuilding it from the same inputs and comparing. | The provenance check: the gate rebuilds the shell from the stamped inputs and compares meshes. |
| This repo: `roof_kit.from_card`, `card_check`, `pflib.model_lint`, `kit_checkers` | `.claude/skills/360-staged-modelling/scripts/`, `360-outline-fit/scripts/pflib.py` | this repo (MIT) | The kit geometry, the "what" check, the fit-model lint. | Reused unchanged. The new code joins them. |

No code was copied. Two of the sources are GPL and give ideas only.

## 3. Method

The shell and the roof slab are generated in code from the approved card and the fitted parameters, stamped, and checked by rebuilding. The LLM only adds openings, colours and details.

1. **Fit model from the card.** New `360-outline-fit/scripts/card_model.py` (numpy, no bpy) holds the faces and edges of every kit: gable, hip, shed, outshot, flat. It uses the same formulas as `roof_kit` and the same edge groups as the example model (`eave`, `verge`, `ridge`, `hip`, `wall_corner`, `roof_wall`, `ground`).
   - New `card_to_model.py --card structure.json --ground ground.json --out .../planefit/model.py` writes a small generated `model.py`: a header with the card's sha256, `from card_model import *`, and `PARAMS` from the card.
   - Per volume k the parameters are `v{k}_yaw ox oy hu hv ze pt ov og rt`. `pt` is the pitch in degrees, because the card and `card_check` speak pitch.
   - Volumes listed together in the card's `symmetry` share one `pt_g{n}`.
   - The pose is the identity; faces are built in world coordinates (`pf_fit.geom` accepts this, `pf_fit.py:129-134`).
   - Optional per-building masks (`exclude_points`, `pixel_mask`, `OCCLUDERS`, `OWN_BOXES`, `GROUP_W`, `EVIDENCE_ONLY`, `SIL_Z0`) may be written by the agent in a sidecar `model_extra.py`. The generated model imports it if present. The lint refuses a sidecar that defines `PARAMS`, `build`, `pose`, `PRIORS` or `ASYMMETRIC`, so geometry never comes from the agent.
2. **Bounds equal the card's tolerances**, so a fitted result is a valid instance of the card:

   | Parameter | Bound | Comes from |
   |---|---|---|
   | `hu`, `hv` | card value ± 0.3 m | `card_check` `len_m` 0.6 m on the full length or width |
   | `ox`, `oy` | ± 0.3 m | same |
   | `yaw` | ± 8° | `yaw_deg` |
   | `ze` | ± 0.4 m | `z_m` |
   | `pt` | ± 4° | `pitch_deg` |
   | `ov`, `og` | card value ± 0.3 m, floor 0 | half the footprint tolerance per side |
   | `rt` | pinned at the card's slab (0.15) | `structure_card` DEFAULTS `slab` |

   The values are imported from `card_check.DEFAULTS`, not copied. The ridge height combines `ze`, `hv` and `pt`, so after the fit `card_to_model.py --check params.json` applies the same `card_check` tolerances in plain Python. A failure, or any `BOUND` hit from `pf_fit`, means the photos and the card disagree. The card goes back to review (queue `NEEDS_REVIEW card-fit`) and is never edited to fit.
3. **Shell build.** New `360-staged-modelling/scripts/card_build.py` (Blender):
   - `build_shell(card, params=None, terrain=None, collection=None)` maps fitted values back to kit numbers and calls `roof_kit.from_card` on a merged copy of the card. `roof_kit.py` is not changed.
   - Every object it makes is stamped with custom properties:
     - `card_part`: the part id;
     - `card_role`: `shell`;
     - `card_sha`: sha256 of the card's `parts` as canonical JSON;
     - `fit_sha`: sha256 of `params.json`, or empty;
     - `fit_path`: the params path relative to the building folder;
     - `mesh_sha`: sha256 of the base mesh (vertex coordinates rounded to 0.1 mm + face index lists) and of `matrix_world`.
   - With `terrain`, walls are seated by `support.py` once the `support-contact` branch is merged (that branch's `roof_kit._seat`). Until then the card's `ground_z` is used.
4. **The shell stage is code.** In `stage_sessions.py` the `shell` stage runs no agent. The runner runs `card_to_model` → `pf_fit` → `card_to_model --check` → `card_build` → `save_new`.
   - The `roof` stage goal becomes: caps, trim, tiles or sheets **on** the card's slab.
   - The `infill` stage cuts openings with Boolean DIFFERENCE modifiers on the stamped walls, or adds separate frame objects.
   - A fit that does not pass every frame sends the card back to review. The agent cannot change the shell to make it pass.
5. **Provenance check.** A new stage in `card_check.py`, run by `--stage shell`, `roof` and `all`, so the gate needs no change. For every card part:
   - **P1.** A part with a kit has stamped `shell` objects. A part with `kit: null` has `external` objects (see [kit-null-fallback.md](kit-null-fallback.md)), or `manual` objects when a person approved hand modelling for that part (`structure_card.py --approve-manual PID --by NAME`, recorded in the card).
   - **P2.** `card_sha` equals the current approved card and `fit_sha` the current `params.json`; otherwise "built from an older card or fit: rebuild".
   - **P3.** Rebuild in a temporary collection from the same inputs, then compare every stamped object's **base** mesh (`ob.data`, before modifiers) and `matrix_world`. Topology must be equal, and the largest vertex distance ≤ 1 mm. Then delete the temporary collection.
   - **P4.** Modifiers on a stamped object: only `BOOLEAN` with operation `DIFFERENCE` whose operand is not itself stamped (an opening cutter). Any other modifier fails ("shell geometry changed by <type>").
   - **P5.** An unstamped object whose `roof_logic` role is `wall` or `roof`, with its centre inside a card part's footprint + `pad_m`, fails ("hand-made wall/roof inside <part>"). The roles `detail`, `cover` and `other` are allowed: caps, tiles, trim, chimneys.
   - The existing size checks stay. P1–P5 are added on top, and objects named as passing still need both.
6. **Gate default.** `factory.config.json` `gate.card_check` becomes `require` for exterior and mixed rows. `factory_runner.py` passes `--card-check off` for interior rows. `artifact_gate.py` is not changed.

**Why this beats the alternatives:**
- Tighter `card_check` tolerances would still pass a careful hand copy and would fail honest fits.
- A prompt rule is what we have now.
- Rebuild-and-compare cannot be satisfied without actually using the kit, and it costs one extra kit build (well under a second) per gate run.

**Thresholds:**
- **1 mm mesh match.** Blender stores coordinates as float32. At 1 km from the origin one float32 step is 2⁻²³·1000 m ≈ 0.12 mm, so 1 mm is about 8 steps. It is far below every building tolerance (`card_check` 0.4 m).
- **0.1 mm rounding in `mesh_sha`.** Below that step, so a hash is stable across save and load.
- **Bounds:** the `card_check` tolerances (settings log 74) imported from code, so the two can never drift apart.

**What it will not handle:**
- Parts the card does not have: a porch the card missed, a dormer listed only as a minor patch. They make the fit fail and go back to card review. They are not hand-built into the shell.
- Kit-null parts: [kit-null-fallback.md](kit-null-fallback.md).
- Interiors: not covered; `room_planes` and `360-interior` are unchanged.
- A kit code change (`roof_kit.py`, `card_model.py`) changes every rebuild. The gate then reports P3 failures for buildings built with the old kit, and the fix is a rebuild, never an exemption. Every report states the kit version (git blob hash of both files).
- Effect on the `support-contact` branch: `card_build` calls whatever `roof_kit.from_card` is on main. If that branch changes `from_card`'s signature, `card_build` follows it in the same pull request that merges it.

## 4. Tests

Written as general rules.

**Known-good (must pass):**
- G1. For every kit fixture card (gable, hip, shed, flat, gable + outshot, two stepped flats), the generated `model.py` passes `pflib.model_lint` with no messages. CI, no Blender.
- G2. The faces of `card_model.build(init)` and the mesh of `roof_kit.from_card(card)` are the same solid: the largest distance from each built vertex to the model faces is ≤ 1 mm. Blender.
- G3. Round trip: any parameter set inside the generated bounds → `card_build` → `card_check --stage all` PASS. Each fixture is sampled at its bounds' corners. Blender.
- G4. A Boolean-difference window on a stamped wall, a changed material, and a ridge cap object named `*_ridge_cap` all PASS provenance. Blender.
- G5. The repo's synthetic scene: card → generated model → `pf_fit` passes every frame, as the hand-written example model does (`examples/synthetic_scene`). Ubuntu.

**Known-bad (real failures, must fail):**
- B1. "A shell typed by hand from the fit numbers fails" (log 65). The stamped walls are replaced by a hand-made box 0.3 m larger. The old `card_check` passes it (within 0.6 m); the new one fails at P1/P5.
- B2. "Uneven slopes with an on-card mean pitch fail" (current-settings `roof_logic` row). A hand-made gable roof with slopes at card pitch ± 3°: the old check passes (mean on the card), the new one fails at P5.
- B3. "A roof dragged out of the building fails" (same row). A stamped roof object moved 1.5 m: fails at P3.
- B4. "A hand-edited fit model is refused" (log 65: a free tilt and per-side parameters). The generated `model.py` with one bound widened fails at `card_to_model --verify` (the header sha256 no longer matches).
Unit case, not known-bad (no real failure yet): change the approved card after the build; it must fail at P2.

B1–B4 go in [tests/known_bad/README.md](../../tests/known_bad/README.md).

**Heavy runs** (`HANDOFF.md` "Run on Ubuntu", also in [card-shell-spec.md](card-shell-spec.md)): U3 runs the Blender tests above. U4 runs the shell path on the reference village's labelled buildings (scored in the comparison of the next note).
