# Universal modelling method and review checks (text in the skills)

Copy of [TEMPLATE.md](TEMPLATE.md). Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: method chosen; text added to three skills in this change. No `.py` file changes.
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

## 1. Root cause

The modelling and review instructions a worker reads are written for houses. They do not tell a model how to break
any object into parts, where each number must come from, or how a review avoids approving its own mistakes.

**Measured.**
- Regression F on a reference village of 54 buildings (settings log row 77): 13 passed and 41 failed. Those buildings
  had a dense splat as input, so missing points were not the cause.
- The per-stage loop (row 75) already runs one fresh session per stage and blocks the next stage on checks. Each
  session gets only the stage's skill sections.

**The lines, on `main` at ebd367f.**

```markdown
# .claude/skills/360-staged-modelling/SKILL.md:18-24
## The 6 stages (strict order)
1. **Shell** — walls on the local ground plane from the locked outline parameters. ...
3. **Roof** — proper overhangs, ridge/hip caps, sheet ribs or tiles, gable trim. ...
```

```markdown
# .claude/skills/360-visual-qa/SKILL.md:10-12
## The two-question rule (every part, every time)
1. **Right place and size vs photo?** ...
2. **In a straight-on eye-level close-up, would a stranger recognise it as the real thing?** ...
```

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:43-69 (DEFAULT_STAGES)
{"name": "card", "goal": "Inventory and structure card: cross-sections of the cloud, the local ground, ...
```

**Inferred from these lines:**
- **Building parts only.** The six stages and the structure card name walls, roofs, gables and eaves. A statue, a
  vehicle, a bridge or a piece of furniture has no stage that fits it.
- **No inventory of parts with proof frames.** Nothing stops a part that no photo shows. Nothing checks counts.
- **No rule for where a size comes from.** Only the shell is fitted (`360-outline-fit` §4). Parts after the shell
  are placed by grid or by eye, and nothing forbids a size typed from looking at a photo.
- **The review ends in the builder's own verdict.**
  - The two-question rule has no table that cites frames.
  - There are no held-out frames, no blind naming of close-ups, no planted defects, and no fresh-session re-review.
  - The blind judge is off by default (`gate.visual_judge_mode: "off"`).

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| realworld-parts `fitting/RECIPE.md`, `MODELLING_RULES.txt`, `SCORING.md` | https://github.com/1ksn1ks/realworld-parts | CC0 1.0 Universal (`LICENSE`: "Creative Commons Legal Code … CC0 1.0 Universal") | The procedure behind the earlier detailed models: write the structure in words first; fit planes and parameters jointly over all frames; thin parts from profiles; repeated parts by a locked count and an anchored end; "check that a part exists before you fit it"; a per-part review table that cites photo ids; 3 fails then stop; a self-test with injected defects | The inventory, the size-source order, the shape-kind rules, the part table and the planted-defect idea. Rewritten for any object. Its city LoD2 lines and its "no measuring scripts" proportion rule are **not** taken. Code copied: no |
| BlenderWorld (agent 3D creation from real-world references) | https://github.com/QwenLM/BlenderWorld | MIT (`LICENSE`: "MIT License", 2026 BlenderWorld contributors) | A benchmark that scores agent-built `.blend` files with multi-view renders, binary rubrics and a visual plus programmatic judge. It reports that agents lean on 2D visual shortcuts and struggle with fine 3D spatial coherence, and that more visual inspections do not by themselves raise scores | Binary checks per item, each citing a view, instead of one overall verdict. Numbers before eyes. Code copied: no |
| Reflexion (verbal feedback for language agents) | https://github.com/noahshinn/reflexion | MIT (`LICENSE`: "MIT License", Copyright (c) 2023 Noah Shinn) | A short lesson from a failed trial goes into the next attempt's prompt | Short state carried between fresh sessions (HANDOFF fields), not long history. Code copied: no |
| Debevec, Taylor, Malik 1996, *Modeling and Rendering Architecture from Photographs* (Façade) | https://www.cis.upenn.edu/~cjtaylor/PUBLICATIONS/pdfs/DebevecSIGGRAPH96.pdf | paper (no code used) | Parametric blocks whose parameters are solved so that the model's edges match the photographs; symmetry encoded once | Sizes are solved by a fitter from photo edges through calibrated cameras, never typed (what `pf_fit.py` already does) |
| Huang et al. 2023, *Large Language Models Cannot Self-Correct Reasoning Yet* | https://arxiv.org/abs/2310.01798 | paper (no code used) | Self-correction without outside feedback rarely helps and can make results worse | The review reads numbers and fresh, blind sessions, not the builder's own verdict |
| Wataoka et al., *Self-Preference Bias in LLM-as-a-Judge* | https://arxiv.org/abs/2410.21819 | paper (no code used) | Judges score outputs they find familiar higher | Blind naming with no file names or notes; planted defects to test the reviewer |
| DeMillo, Lipton, Sayward 1978, *Hints on Test Data Selection* (mutation testing) | https://doi.org/10.1109/C-M.1978.218136 | paper (no code used) | A test suite is trusted only if it catches deliberately injected faults | Planted defects: a reviewer's PASS counts only if it fails each planted copy |

BlenderGym (https://blendergym.github.io) was considered. Its code licence could not be read (the raw LICENSE URL
returned 404), so it is not used.

## 3. Method

Text only, in three skills. No code and no settings change:

- **`360-staged-modelling`: "Universal method (every kind of object)", right after the title block.**
  - The six stages keep their order and names, read generally: main volumes, openings and recesses, covers and caps,
    secondary volumes, small attached and thin parts, walk-around.
  - A `PARTS.md` inventory with at least 2 proof frames per row, two of them ≥ 30° apart.
  - One family per part from a fixed list, chosen by a test written next to it.
  - A size source per part: `fit`, `cloud` or `ratio`. Never typed from a photo.
  - One part per session, the shape-kind rules, and a short HANDOFF.
- **`360-outline-fit`: "4b. Per-part fit".**
  - Each part whose size source is `fit` gets its own model file and a `pf_fit.py` run with the options that already
    exist (`--parts`, `--active`, `--only-frames`, `--radii`, `--push-blender`).
  - Parent values are pinned.
  - The per-part pass is read from `metrics.json` `parts[<part>]` (median and sample count, both already written)
    in proof frames and held-out frames.
  - The `BOUND` meaning is spelled out.
- **`360-visual-qa`: three sections after "The two-question rule".**
  - A part table that cites frames and the close-up rule.
  - Nine checks that stop the builder approving its own work: numbers first, held-out frames, blind naming, planted
    defects, the negative-word rule, the inventory registry, fresh re-review with 3 clean reviews, never editing the
    judge, and the edge gate in its configured mode.

**Why this beats the alternatives.**
- A per-object dense cloud was rejected by the owner on 2026-12-16 (row 106).
- A comparison between models was declined: the method is known to work, so the task is to write it down.
- Text first costs no code, and every instruction maps to a tool that exists (`pf_fit.py`, `grid.py`, `openings.json`,
  `parts_lib`, `save_new.py`, `render_cams.py`, `sbs.py`). The later steps then automate what the text asks for.

**Thresholds.** No new threshold. Every number is an existing one:
- 4 px edge and ≥ 10 samples per volume: `pf_fit.py` `volumes_bad`;
- ≤ 3 m close-ups, 8+ walk-around views: `360-visual-qa`;
- 3 fix rounds: the critic pass and the repair loop;
- ~2.5 px minimum thin-part radius: `SCORING.md`;
- proof frames ≥ 30° apart: the view budget's 30° sectors;
- re-review every 5 parts: `MODELLING_RULES.txt` §4.

**`edge_gate_mode` stays `warn`.**
- The current-settings table says: "Warn until calibrated on finished buildings."
- The review text says "Run the edge gate in its configured mode".
- Calibration is an open item: block mode needs measured counts of unexplained lines on known-good and known-bad
  finished objects.

**What it will not handle yet.** These parts of the text are rules for the reviewer now, with gate enforcement later:
- No code enforces the negative-word scan, the inventory registry, the per-part pass in the gate, the held-out split,
  planted defects or blind naming.
- `stage_sessions.py` prompts do not include the new sections yet.
  - A bare `360-visual-qa` reference still stops at the second `##` heading, which stays "The two-question rule".
  - The stage goals still use building words.
- Curved outlines are cut into short segments by hand; `pf_fit` matches straight photo lines.
- There is no thin-part profile tool and no unrolled grid for curved parents.
- Faces and figures may fail blind naming. They go to `NEEDS_REVIEW` instead of being approved.

## 4. Tests

General rules, checked in this change by reading files and by CI.

Known-good (must pass):
- Every `skill#Heading` that `stage_sessions.DEFAULT_STAGES` names resolves to text. `skill_section` never returns
  `(… no section …)`.
- The bare-skill summaries that stages use (`360-metric-grid`, `360-visual-qa`) are byte-identical before and after
  the change.
- `factory.config.json` keeps `"edge_gate_mode": "warn"`.
- No `.py` file changes. The `research-first` job passes, and so does every other CI job.
- The added text names no place, person, building or object instance, and asks for no city, GIS or OSM data, no
  SAM, and no photo-projected texture.

Known-bad (must fail; the first two are what a later text edit must not do):
- Renaming a heading that a stage references, such as "The 6 stages (strict order)" or "4. Parametric outline fit".
  `skill_section` then returns `(… no section …)` and `tests/test_stage_sessions.py` or this check catches it.
- Text that tells the worker to read or type a size from a photo, or to set the edge gate to `block`, without a
  settings-log row and calibration.
- For the later code steps, written now so their tests exist:
  - a part with one proof frame is built;
  - an object with no `PARTS.md` row exists;
  - a part marked PASS while its review line says "blocky";
  - a reviewer that passes a planted copy with one part removed;
  - a part that passes only its own fit frames and fails a held-out frame.
  Each must fail its check once that check is code.

Where the heavy runs go: none in this change. Edge-gate calibration needs Ubuntu counts of unexplained lines on
finished known-good and known-bad objects (open item, `HANDOFF.md`).
