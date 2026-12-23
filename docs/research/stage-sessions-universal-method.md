# Stage sessions carry the universal method and the review checks

Status: implemented on branch 017-stage-sessions-universal-method. Stage 0 is `inventory` since [spec 022](022-universal-contact-region.md).
Fix attempts: 0

## 1. Root cause

**What fails (measured on main c9cb388).** Spec 016 added the universal method, the per-part fit and the review
checks as SKILL.md sections. The factory's per-stage sessions give the worker only the sections listed for its stage
("do not load whole skill files"). A script built every `DEFAULT_STAGES` prompt with `stage_prompt` and looked for
each new heading. **None of the 7 stage prompts holds any of them**:

| stage | prompt chars | Universal method | 4b. Per-part fit | Part table | Close-up rule | Checks that stop the builder | Mandatory views |
|---|---|---|---|---|---|---|---|
| card | 3202 | - | - | - | - | - | - |
| shell | 8515 | - | - | - | - | - | - |
| infill | 3557 | - | - | - | - | - | - |
| roof | 4639 | - | - | - | - | - | - |
| ends | 2466 | - | - | - | - | - | - |
| attachments | 3378 | - | - | - | - | - | - |
| final | 2055 | - | - | - | - | - | - |

**Cause 1: the stage list names only the older sections.**

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:43-48
DEFAULT_STAGES = [
    {"name": "card", "goal": "Inventory and structure card: cross-sections of the cloud, the local ground, the "
     "compass and neighbour check, then structure.json with structure_card.py. Do not build anything in Blender.",
     "skills": ["360-outline-fit#1. Point-cloud cross-sections FIRST", "360-outline-fit#2. Per-building local ground plane",
                "360-outline-fit#3. Compass & neighbor check (before building)", "360-outline-fit#1b. Structure card BEFORE model.py"],
```

No stage lists `360-staged-modelling#Universal method (every kind of object)`,
`360-outline-fit#4b. Per-part fit (...)` or any of the three new `360-visual-qa` sections. So no stage asks for
PARTS.md, and no build stage gets the part table or the self-approval checks.

**Cause 2: a bare skill name stops at its second `##` heading.**

```python
# stage_sessions.py:84-86
    if not heading:
        heads = [i for i, ln in enumerate(lines) if ln.startswith("## ")]
        return "\n".join(lines[: heads[1] if len(heads) > 1 else len(lines)]).strip()
```

The final stage lists only `"360-visual-qa"` (line 69). Its summary ends before `## Part table`. Spec 016 put the
review sections after the two-question rule on purpose, so the summary bytes did not change. That also means the
final reviewer never gets them. It does not get `## Mandatory views` either, although its goal asks for a
walk-around.

**Cause 3: the goals use building wording.** Lines 49-69 say "facade", "gutters, downpipes, railings" and
"lean-tos, porches, steps". The card goal makes `structure.json` the whole inventory. For a statue, a fence or a
vehicle, a worker reading only its goal has no stage that fits its parts.

What was measured: the table above (from `stage_prompt` on c9cb388). What is inferred: a local worker follows only
the text it is given. Settings-log row 62 is the reason stage sessions exist: a long session forgets the rules.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| SWE-agent | github.com/SWE-agent/SWE-agent (`config/default.yaml`) | "MIT License", Copyright (c) 2024 John Yang, Carlos E. Jimenez, Alexander Wettig, Shunyu Yao, Karthik Narasimhan, Ofir Press | Splits the prompt into `system_template`, `instance_template` (the task and the procedure the agent must follow, sent once at the start) and `next_step_template` (observations) | The procedure goes into the task prompt itself, not into a file the agent may or may not open. Code copied: no |
| MetaGPT | github.com/FoundationAgents/MetaGPT; Hong et al. 2023, arXiv 2308.00352 | "The MIT License", Copyright (c) 2024 Chenglin Wu | Standard operating procedures split into roles; each role gets the instructions of its own step and passes structured documents on | One instruction set per role (inventory, build, review), with a structured document (PARTS.md) passed between them. Code copied: no |
| Reflexion | github.com/noahshinn/reflexion; Shinn et al. 2023, arXiv 2303.11366 | "MIT License", Copyright (c) 2023 Noah Shinn | Puts the critique of the last attempt into the next attempt's prompt | The review checks belong in the build prompt, so the builder runs them before it reports done (the repair path already carries failures). Code copied: no |
| realworld-parts | local `realworld-parts/` (fitting `RECIPE.md`) | "Creative Commons Legal Code ... CC0 1.0 Universal" | Per-part fitting recipe; the source of the spec 016 method text | Nothing new; the sections it led to are now delivered. Code copied: no |
| Liu et al. 2023, "Lost in the Middle" | arXiv 2307.03172 (TACL 2024) | paper | Models use facts at the start and end of a long context better than in the middle | Cut sections by role and keep the prompt short; do not paste whole skill files. |

## 3. Method

- **Roles.** Every stage has a role: `inventory` (stage 0), `build` (stages 1-5) or `review` (walk-around). The
  role is the stage's `role` field. A stage without one (an older config) is read from its checks: `card` ->
  inventory, `gate` -> review, anything else -> build.
- **Required sections per role** (`REQUIRED_SECTIONS` in `stage_sessions.py`):
  - inventory: Universal method;
  - build: Universal method, 4b. Per-part fit, Part table, Close-up rule, Checks that stop the builder;
  - review: Universal method, Part table, Close-up rule, Checks that stop the builder.
- **Default stages list them explicitly**, so the stage list stays readable data. `stage_prompt` adds any required
  section a stage leaves out (a custom `sessions.stages` in an older config), after the stage's own sections and
  without duplicates. Every worker gets them, whatever the config says.
- **`missing_sections(stage, prompt=None)`** names every required section that the stage does not list, that does
  not resolve in its SKILL.md, or whose text is not in the given prompt. The tests use it, and so can a later gate.
- **General goals.** Stage names stay `card, shell, infill, roof, ends, attachments, final` (resume state,
  `STAGE_MAX_TENTHS` and the tests key on them). The goals say: stage 0 inventory writes PARTS.md under the
  universal method, and the structure card is used only where the object has roofed volumes. Stages 1-5 are main
  volumes, openings and recesses, covers and caps, secondary volumes, and attachments and thin parts; the last stage
  is the walk-around. Each build stage builds only the PARTS.md rows of its kind.
- **Final stage** also lists `360-visual-qa#Mandatory views`, because its goal asks for a walk-around.
- **Kept:** `edge_gate_mode` "warn"; the checks each stage runs; `CHECKS`; the runner loop.
- **Thresholds:** none added or changed. Prompt size after the change was measured (section 4); the largest stage
  stays far below the 64k-token share the builder's context already uses (settings-log row 63).
- **Why this beats the alternatives:**
  - Telling the worker to open the full SKILL.md files brings back the long, mixed context the stage sessions were
    built to avoid (row 62).
  - Changing the bare-name summary cut-off would change the summary of every skill.
  - Listing the sections and checking them by role makes a missing one a test failure, not a silent gap.
- **Limits:**
  - The card checks are still the building domain. For an object without roofed volumes, `structure_card.py` writes
    a card with no parts (exit 1, "no roof surface found"). `check_card_file` accepts it, and `card_check.py` has no
    part to compare. That works, but it checks nothing for such an object until the PARTS.md gate exists (later
    step 2).
  - Section 4b writes per-part fits to `work/planefit/<id>/<part>/`. The stage's `fit` check reads only
    `work/planefit/<id>/metrics.json` or a `metrics.json` inside the object's folder (`fit_metrics_files`). A
    per-part pass in the factory is part of later step 2; this step leaves the check and its hint unchanged.
  - This step only delivers the text. Whether the worker follows it is checked by later steps: gate checks in
    `artifact_gate.py`, held-out frames, planted defects and blind naming.

## 4. Tests

Known-good (must pass), in `tests/test_stage_sessions.py`:
- Every default stage prompt holds the full text of every section its role requires, plus its own sections. No
  "(... no section ...)" and no "(... no SKILL.md)".
- Every build-stage goal names PARTS.md and its general kind. No goal uses building-only words.
- A custom config stage with no new sections still gets every required section in its prompt, once each.
- The existing stage-session tests still pass.

Known-bad (must fail):
- **Real (c9cb388):** the final stage as it was (`skills: ["360-visual-qa"]`). `missing_sections` names the
  universal method and the three review sections. The same holds for every other c9cb388 stage.
- A build stage with one required section removed from its list: `missing_sections` names exactly that one.
- A prompt with one required section's text cut out: `missing_sections(stage, prompt)` names it.
- A required heading renamed in a SKILL.md (a temporary skills folder): the section is reported missing.

Measured after the change (`stage_prompt`, empty object folder, characters):

| stage | role | before | after | Universal | 4b | Part table | Close-up | Checks | Mandatory views |
|---|---|---|---|---|---|---|---|---|---|
| card | inventory | 3202 | 8541 | Y | - | - | - | - | - |
| shell | build | 8515 | 18441 | Y | Y | Y | Y | Y | - |
| infill | build | 3557 | 13500 | Y | Y | Y | Y | Y | - |
| roof | build | 4639 | 14579 | Y | Y | Y | Y | Y | - |
| ends | build | 2466 | 12381 | Y | Y | Y | Y | Y | - |
| attachments | build | 3378 | 13385 | Y | Y | Y | Y | Y | - |
| final | review | 2055 | 11595 | Y | - | Y | Y | Y | Y |

The largest prompt is about 4.6k tokens (4 characters per token), against builder requests that already run at
64k-234k tokens (row 63). A mutation check put the c9cb388 lists back into `DEFAULT_STAGES`, and the known-good test
failed on the first stage.

Heavy runs: none. These are text checks; GitHub CI runs them in the `checks` job.
