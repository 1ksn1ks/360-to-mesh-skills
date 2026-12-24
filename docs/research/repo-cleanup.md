# Repository cleanup: remove code no pipeline step uses

Status: implemented in the commit that adds this note
Fix attempts: 0

## 1. Root cause

The repository holds code that no skill calls, next to the code that does. An agent that reads the folder cannot
tell the two apart, and CI pays for both. Measured on `4649966`:

- `udecomp/`, `scripts/` and 17 test files: 44 files, 12,439 lines. No file under `.claude/skills/` imports them.
  Spec 016 replaced this route, and spec 021 covers the curved and thin parts it was last kept for. Its two jobs took
  21m44s and 16m35s (library) and 12m59s (builder) in run 51165971756 ([ci-path-filters.md](ci-path-filters.md)).
- `360-terrain-materials`: colour zones were rejected on 2026-12-14. Only its own self-test ran it.
- `learn.py`, `learn_text.py`, `lessons.py`, `training_log.py`, `parts_library.py`: called only from the old
  one-prompt loop (`factory_runner.py`, `build_one`). In the template's per-stage mode they never ran.
- `site/street_measure.py`: no skill calls it. It was the only user of Open3D in CI.
- `.github/scripts/ci_changes.py` and the `changes` job: existed only to skip the udecomp jobs.
- Two `HANDOFF.md` files inside skill folders: notes of finished work, not templates.
- Spec Kit's `assess` and `bug` extensions: no report of either was ever committed on any branch. They were named in
  `docs/WORKFLOW.md` and the constitution, so they are removed in a commit of their own.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Vulture | [jendrikseipp/vulture](https://github.com/jendrikseipp/vulture) | MIT (LICENSE.txt) | Finds unused Python code. Its README warns that code called only implicitly can be reported as unused | the rule: a name search is not proof, so every removal is followed by the whole test suite; code copied: no |
| actionlint | [rhysd/actionlint](https://github.com/rhysd/actionlint) | MIT (LICENSE.txt) | Static checks of workflow files, including `needs:` | the idea of checking `needs:`; code copied: no |
| Ruff | [astral-sh/ruff](https://github.com/astral-sh/ruff) | MIT (LICENSE) | Linter; F401 and F821 report unused imports and undefined names | already run in CI (`--select F,E9`); catches a use left behind after a removal |

## 3. Method

- List each candidate, search every kept file for its name, and remove it with its tests, CI steps and doc lines.
- Nothing is lost: the annotated tag `archive/udecomp` holds the tree before this change, including everything
  listed above. Restore a folder with `git checkout archive/udecomp -- udecomp scripts`.
- The build path does not change. The one visible difference is in the old one-prompt loop: its prompt no longer
  ends with the lesson block. A leftover `"learn"` block in a scene's own config is ignored.
- `tests/test_ci_workflow.py` replaces the path-filter tests with three general checks: every script CI names exists,
  every test file is run, every `needs:` names a job.
- Known-bad rows of `street-measure.md` leave `tests/known_bad/README.md` because the code they guard is gone, not
  because a rule was relaxed.
- No threshold is added or changed.

Not removed here: `structure_card`, `card_model`, `card_outline`, `card_check`, `kit_checkers`, `roof_kit`, the old
loop, `repair_loop` and `reaudit`. Each has users today and leaves in the same change as its replacement.
(`reaudit` left in the second cut, section 5; the card, the kits and their checks in [spec 022](022-universal-contact-region.md).)

## 4. Tests

Known-good (must pass):
- The committed workflow: valid YAML, only existing scripts, every test file run, `main` never cancelled.
- The rest of the suite, unchanged, without the removed code.

Known-bad (must fail; `tests/test_ci_workflow.py`):
- A workflow step that runs a script which is not in the repository.
- A test file that no workflow step runs.
- A job that needs a job which does not exist.

Heavy runs: the full suite on Ubuntu before the merge, including the `--blender` tests. Pass rule: every suite ends
with its own pass line, and no step names a removed file.

## 5. Second cut: one wrong rule and fourteen scripts

Status: implemented on branch `021b-honest-checks`, before its merge. The files as they were: `git show a36970d:<path>`
Fix attempts: 0

### Root cause

**A rule that fails correct models.** `contact_failures` in `360-staged-modelling/scripts/support.py` compared the top of
every wall, post and gable with the roof above it, and the underside of every wall and post with the terrain. Measured on
`a36970d`:

| Half | Input | Result |
|---|---|---|
| roof | 3 finished models | largest gaps 5.75, 6.31 and 11.32 m. The traced ones start at the foot of the wall |
| roof | 9 correct simple shapes | 7 fail, by 0.09 to 3.01 m |
| roof | 12 wrong simple shapes | 2 missed, 7 with a wrong size (0.20 m reported as 3.21 m) |
| terrain | 11 correct simple shapes on flat ground | 6 fail, by 2.00 to 4.50 m |
| terrain | 46 standing parts of 6 finished models | 23 have a "base" point more than 1.5 m above their own foot, so on ground that rises less than that they fail as soon as the scene has a terrain file |

- `top_samples` took a corner with no face above it as the top of the wall, and `bottom_samples` a corner with no face below it
  as the base. A lean of 0.26 degrees is enough: the foot becomes a "top" and the top becomes a "base".
- Each part was judged alone. A wall that carries a beam, a wall that stands on a plinth and an upper storey that sticks out are
  all correct, and all fail.
- Part names decided what is a wall and what is a roof. A machine or a statue has neither.

A repair was written and dropped. A vertical section through each wall gave the right answer on all 21 shapes of the roof half,
but it read a real gap of 0.28 m on a finished model as 0.74 m, and it still needs names for walls and roofs.

`floating_parts` in `mesh_check.py` needs no names: a part without a path of contacts (0.10 m) to the ground fails. It fails 9
of the same 12 wrong shapes.

**Fourteen scripts (4,738 lines) that the build path does not need:**

| Scripts | Why they go |
|---|---|
| `line_edges` | On the real scene no correct model got a PASS: two "not tested", four warnings that a person had to explain ([honest-checks.md](honest-checks.md), Results). `displaced.py` refuses the same 18 runs with moved cameras and accepts all 6 correct models |
| `judge_gpu`, `reaudit`, `photo_tag`, `facade_scout` | They keep a second GPU busy between judge calls. Off in the template. The gate and the visual judge do not need them |
| `facade_grid`, `interior_qa`, `join_rooms`, `wall_kit`, `terrain_render` | One kind of object each. No kept script calls them; prompts and skill texts only name them |
| `detail_levels` | Tile rows, hardware and mouldings of one building style. The triangle limit is `gate.max_tris` |
| `check_agreement`, `regress` | A second way to run checks that the gate already runs |
| `pf_push_blender` | A live preview through a Blender add-on on a local port. No check reads it |

**Documents of code that is gone.** Specs 011 to 015 and `universal-decomposition.md` (2,557 lines) describe `udecomp`, which the
first cut removed. The tag `archive/udecomp` holds both.

**Models with a non-commercial licence.** Two skill texts named three depth models as a scale check. The weights of MoGe-2 are
CC BY-NC-SA 4.0 (the code is MIT), and those of Depth Pro are for research only (`apple-amlr`). Metric3D has BSD-2-Clause code and
states no licence for its weights. Read from the model cards and LICENSE files on 2026-12-23.

### Prior art

The three sources of section 2, and:

| Source | Link | Licence | What it does | What we take |
|---|---|---|---|---|
| Software Engineering at Google, chapter 20 | [Static analysis](https://abseil.io/resources/swe-book/html/ch20.html) | book, no code | A new check in their review tool must give less than 10 % effective false positives | the bar: a check that stops the work must be right about correct input. Repair it or remove it |

### Method

- `contact_failures` goes with every helper that only it used. The photo coverage (`cover_failures`) and the two-photo rule
  (`evidence_failures`) do not change. `roof_kit` still seats its own walls on the terrain: that is a builder's helper, not a
  check.
- A leftover `support:` entry in `logic_exempt` has nothing to skip. On a window, door or opening it still fails, because the
  two-photo rule cannot be waived. Anywhere else it is a note.
- Each script goes with its tests, prompt lines, config keys and doc lines. Tests that guard code that stays move to another file.
- The splat check keeps its hold-back: a building it flags is marked by hand, and `--pass2` sends it back with its flags.
- Old keys in a scene's own config (`judge_gpu`, `detail_level`, `detail_levels`, `edge_gate_mode`) are ignored. A scene that used
  the high level sets `gate.max_tris`, `min_blends` and `min_qa_images` itself.
- `pf_critic.py` still draws the model's visible edges in red, now without photo lines. An edge is hidden when every face
  within one pixel of it is nearer. The old limit, 1.5 % of the camera distance, also drew the wall top under a thin roof.
- No depth model is named any more. The tape measure is the scale source.
- No threshold of a check is added or changed.

### Limits until spec 022

[Spec 022](022-universal-contact-region.md) closed the first three points with one contact check for any object, and brought
their known-bad cases back. The last two are still open:

- a part that touches its support at one place only, or sinks into it
- a gap under 0.10 m
- a whole object that stands above the terrain or is buried in it (the fit against the photos can still refuse its height)
- a step inside the outline, such as one roof half too high. The line check found it with 12 or more cameras (synthetic)
- an open front that the model closes. The rule read boxes from `facade_scout`, which was off in the template, and went with
  [spec 023](023-universal-sil-coverage.md)

### Tests

Known-good (must pass):
- A wall that leans, a wall that carries a beam and a wall on a plinth, each under a roof that sits on it: no failure.
- An old `support:` entry on a wall: a note, no failure.
- A `support:` entry in a wall's `logic_exempt` does not remove the wall from the photo coverage.
- A config with the old keys: the factory runs.
- `run_example.py`: the critic sheet is drawn, and the example passes its gate.
- A crate with a thin lid on the critic sheet: the rim of the lid is drawn, the crate's edge under it is not.

Known-bad (must fail):
- A roof 0.20 m above its walls, plumb and leaning: a floating part.
- Structure in the photos that the model does not cover.
- A detail with fewer than two photos, also when it has a `support:` entry.
- A `model.py` that breaks the rules, in `pf_fit.py` and in `pf_critic.py`: exit 1 and a message, no traceback.
- A photo that cannot be read, in `pf_critic.py`: the frame is named and the exit code is 1.
- A lamp 0.20 m above its arm: a floating part (an object that is no building).
- A CI step that names a removed script, and a test file that no CI step runs.

Heavy runs: the full suite on Ubuntu before the merge, including the `--blender` tests. Pass rule: every suite ends with its own
pass line, and no step names a removed file.

## 6. Third cut: thirteen scripts into the forty-one that stay (2026-12-24)

### Root cause

On `27d398b` the skill tree still had 54 scripts (16,917 lines). Thirteen of them were a second entry point for behaviour the live path already reaches:

- `photo_index.py`, `view_budget.py` and `pick_sides.py` sit beside `split_frames.py` (outline-fit and metric-grid).
- `curved_grid.py` sits beside `grid.py`. `fit_diag.py` sits beside `pf_fit.py`.
- `blind_naming.py`, `planted_defects.py`, `visual_judge.py` and `judge_evidence.py` sit beside `review_common.py`. `pf_critic.py` and `contact_sheet.py` sit beside `sbs.py`.
- `stage_sessions.py` sits beside `factory_runner.py`. The template already has `sessions.per_stage` false.
- `terrain_attach.py` sits beside `terrain_mesh.py`.

The live factory path is unchanged: one queue row, one session, Qwen models in bpy, one photo-versus-render sheet, the same geometric checks. `sessions.per_stage` stays false. No threshold moved (edge 4 px, IoU 0.9, 24 views, 30° sectors, 1 mm, GSD 0.10 m/px, 24 px, colour dE 13, fail ratio 0.34, at least 3 judge frames). This cut does not try to fix the overnight modelling misses. The next end-to-end run has to stay comparable with `27d398b`.

### Prior art

Same three tools as section 2, same licences already recorded there: Vulture (MIT), actionlint (MIT), Ruff (MIT). No new scanner. The search was `rg` for imports and command paths, plus Ruff's F rules on the tree after the move.

### What changed

Each of the thirteen was folded into the script that already owns that job, or dropped where nothing on the live path called it. Callers import the kept module (`import split_frames as view_budget`, `import pf_fit as fit_diag`, `import factory_runner as stage_sessions`, `import grid as cg`, `import sbs as pf_critic`). The review scripts register under their old module names when `review_common` loads, so `import visual_judge` still reaches the same functions. Commands: `split_frames.py` (photo count, and `--wall` for the side rank), `grid.py --surface`, `sbs.py` (critic flags, or a leading image path for a contact sheet), `review_common.py judge|blind-naming|planted`, `terrain_mesh.py --village`. The stage machine stays in `factory_runner.py` and runs only when `per_stage` is true. The toolkit copied into a building is `frame.py`, `grid.py`, `sbs.py`, `views.py`.

Known-bad that must still fail: a `model.py` that breaks the rules exits 1 from `pf_fit.py` and from `sbs.py`, with the message and no traceback; a photo `sbs.py` cannot read exits 1; a judge HTTP 503 is infra, not a frame FAIL; the 24-view cap still cuts a cached 90-frame list; a curved surface is still refused without the libraries it needs; a lamp, a vehicle and a statue still fail the same geometric checks.

Stale documents that only described removed code are gone with this cut: the leftover scene-classify skill page, `street-measure.md`, `outline-model-lookup.md`, and the three tree notes. Historical settings rows are left as they were.

### Tests

On this machine: `python -m compileall` and `ruff check --select F,E9 --target-version py38` only. No Python suite, no COLMAP, no Blender. The full suite, including known-good and known-bad and the non-building objects, runs once on Ubuntu before `main`. A step that names a removed file, or a test file that no step runs, fails `tests/test_ci_workflow.py`.

## 7. The mode stubs left `judge_building` replaced (2026-12-24)

### Root cause

The Ubuntu suite on `d62d7d8` was 36/37. The only failure was `tests/test_judge_mode.py`, `test_factory_wiring`. The same test passed when that one function ran alone. The end-to-end retest did not start. `main` stayed at `27d398b`.

`tests/test_judge_mode.py` now also holds the cases that used to live in `tests/test_visual_judge.py`. `main` runs every `test_*` in sorted name order (`test_judge_mode.py:129` on `d62d7d8`). Two earlier tests replace the judge and never put it back:

```python
# tests/test_judge_mode.py:45 and :61 on d62d7d8
vj.judge_building = fake_building
```

`fake_building` (`test_judge_mode.py:31-37`) returns 1 of 2 frames failed, reason "misaligned roof line". `test_factory_wiring` then asserts 3 frames failed. The gate report was the stub's report, so that assertion failed.

`import visual_judge` is not the cause. `review_common.py` registers that name. Assigning `vj.judge_building` writes through the alias into the module global that `apply_to_report` calls:

```python
# review_common.py:1647-1648
globals()[mapping[name]] = value
# review_common.py:504
res = judge_building(...)
```

The lookup happens when the report is built, so a stub left in place is what every later test in the same process calls. No check threshold changed. The live judge still fails a sheet for the same reasons.

### Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| pytest `monkeypatch` | [pytest-dev/pytest](https://github.com/pytest-dev/pytest) | MIT (LICENSE) | Replaces an attribute for one test and undoes it when the test ends, including when the test fails | the rule: the test that installs a stub removes it; code copied: no |
| `unittest.mock.patch` | [python/cpython](https://github.com/python/cpython) `Lib/unittest/mock.py` | PSF License Version 2 (LICENSE) | A context manager saves the original and writes it back on exit | the same save-and-restore, written as `try` / `finally`; code copied: no |
| Go `testing.T.Cleanup` | [golang/go](https://github.com/golang/go) `src/testing/testing.go` | BSD-3-Clause (LICENSE) | Registers a function that runs when the test finishes, pass or fail | the idea that the restore belongs to the test that made the change; code copied: no |

The same file already restores `fr.check_building` in a `finally` (`test_a_config_with_the_keys_of_removed_features_still_works`). No new library.

### Method

- Each of the two mode tests saves `vj.judge_building`, installs `fake_building`, and assigns the saved function back in `finally`.
- The stub still answers those two tests. Later tests in the same process, including `test_factory_wiring`, call the real `judge_building`.
- No new script and no new test file. No live check and no threshold moves.

This does not cover a stub installed in a different module global under another name. The alias and the function `apply_to_report` calls are the same object.

### Tests

Known-good (must pass):
- Advisory still records the stub's note and does not write `FAILURE.md`. Block still fails the gate from the stub and writes `EXPECTED` and `SAW`.
- In one process, after those two tests, `test_factory_wiring` still sees 3 failing frames from its own sheets, and the judge stays off when the config leaves it off.
- The same factory-wiring case still passes when that function is the only one run.

Known-bad (must still fail, for the same reasons as before):
- A judged share at or above the fail ratio fails the gate and names the frames. A share below it does not.
- HTTP 503 while the model is loading is an infra error, not a frame FAIL. An endpoint that cannot be reached is an infra error and prints no traceback.

On this machine: `py_compile` and `ruff check --select F,E9` on the edited test only. The suite runs on Ubuntu. No threshold was tuned to make a test pass.
