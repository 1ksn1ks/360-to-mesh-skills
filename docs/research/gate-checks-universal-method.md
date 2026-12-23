# Gate checks for the universal method (PARTS.md registry, negative words, per-part fit, card scope)

Status: implemented. The card scope left with the card in [spec 022](022-universal-contact-region.md).
Fix attempts: 0

## 1. Root cause

**What fails.** Spec 016 wrote the review checks as text, and spec 017 put that text into every stage prompt. No
code enforces the checks. On main 6eacf5d, the gate passes an object whose builder ignored all of them:

- `artifact_gate.check_building` never opens `PARTS.md`. `grep -n "PARTS.md" .claude/skills/360-build-factory/scripts/*.py`
  finds only the goal strings in `stage_sessions.py:58-100`.
  - An invented part (an object with no row) passes.
  - A missing array member (instance count below the locked count) passes.
  - A row with one proof frame passes.
- Review check 5 (negative words) exists only as text in `360-visual-qa/SKILL.md:46`. Check 6 (inventory registry)
  exists only at `SKILL.md:49`. No script reads HANDOFF or review lines for them.
- **Per-part fits are never read.** Section 4b writes `work/planefit/<id>/<part>/metrics.json`, but the fit reader
  looks only one level down:

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:212-215
    found = list(bdir.rglob("metrics.json"))
    for d in _work_dirs(bdir):
        found += list(d.glob("metrics.json"))
    return found
```

  `d.glob("metrics.json")` does not descend into `<part>/`. So the stage `fit` check and the gate's
  `--require-fit-pass` (`artifact_gate.py:503-509`, which calls `stage_sessions.fit_result`) never see a part's fit.
  Nothing reads `parts[<part>]` (written by `pf_fit.py:735`) at all.
- **An empty card is checked as if it were done.**

```python
# .claude/skills/360-build-factory/scripts/artifact_gate.py:512-523
    has_card = (bdir / CARD_FILE).is_file()
    ...
    elif card_check in ("auto", "require") and has_card:
        ok, card_report, passed = run_card_check(bdir, newest, blender, collection, card_stage)
```

  `card_check.py:111` loops over `card["parts"]`. For an object with no roofed volumes, `structure_card.py` writes
  `"parts": []` (`structure_card.py:1225-1227`). The loop does nothing, the check passes, and nothing else checks
  that object.

Measured: the grep above, and the reader code quoted. Inferred: a local builder that is never checked on a rule
does not keep to it. Settings-log row 77 (regression F, 13/54 passed) is the earlier case of this.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Vale (prose linter) | github.com/errata-ai/vale; docs.vale.sh/checks/existence | "MIT License", Copyright (c) 2016 Joseph Kato | An `existence` rule: a list of tokens joined into one word-bounded, case-insensitive pattern; the message names the hit | The negative-word scan: the fixed list from check 5 as one word-bounded, case-insensitive pattern, reported with file, line and word. Code copied: no |
| negspacy (NegEx) | github.com/jenojp/negspacy; Chapman et al. 2001, doi 10.1006/jbin.2001.1029 | "MIT License", Copyright (c) 2019 Jeno Pizarro | Finds negated findings. "Preceding negations" (no, not, without, ...) negate a later term; "termination" terms such as "but" end their reach | "no gap" and "nothing wrong" are not defect reports: a preceding negation in the same clause cancels a hit. A clause ends at punctuation or a termination word. No window size is used: we could not verify NegEx's original number from a readable source. Code copied: no |
| IfcOpenShell (ifctester, buildingSMART IDS) | github.com/IfcOpenShell/IfcOpenShell (tag v0.8.0) | `COPYING.LESSER`: "GNU LESSER GENERAL PUBLIC LICENSE Version 3, 29 June 2007" (the tag also ships `COPYING`, GPL-3.0) | A requirements file checked against the model (IDS). The ifctester README itself is one line, so the idea is taken from the IDS standard, not the code | The registry idea: a written inventory (PARTS.md) is the requirement, and the model is checked against it both ways: no object without a row, no PASS row without its object, counts equal. Code copied: no; nothing linked |
| realworld-parts | local `realworld-parts/` (`fitting/RECIPE.md`) | "Creative Commons Legal Code ... CC0 1.0 Universal" | Per-part fitting with proof frames; the source of the PARTS.md method | The row fields the gate reads (count, proof frames, size source, status). Code copied: no |
| pf_fit.py (this repo) | `.claude/skills/360-outline-fit/scripts/pf_fit.py` | this repo | Writes `parts[<part>] = [median px, samples, share <= 4]` per frame, only when the part has >= `PART_MIN_SAMPLES` (10) samples | The per-part pass reads those numbers unchanged |

## 3. Method

A new stdlib module, `360-build-factory/scripts/parts_gate.py`, is called by `check_building`. It is controlled by
`--parts-check off|auto|require`: the CLI default is `auto` (run when PARTS.md exists), `check_building` defaults
to `off` (callers without the option are unchanged), and the factory template uses `require`.

**PARTS.md.** The first Markdown table whose header has an `id` and a `status` column. Columns are found by header
word (id, noun, parent, family, count, symmetry, held, proof, size, status). Backticks and text in parentheses are
dropped.

**1. Registry and counts (check 6).**
- The object list comes from `mesh_check.py --json`. The gate passes a temporary file whenever it runs
  `--mesh-check`. Only renderable, non-helper meshes count, as `mesh_check` already decides.
- `mesh_check` now records `instances` per object: the product of its render-enabled Array modifiers' fixed counts,
  times 2 per mirrored axis. The method builds one base part for an array and one function for a mirror pair, so the
  object count alone cannot equal the locked count. An Array modifier that is not `FIXED_COUNT` gives no count, and
  the row fails with "array count not fixed". The method locks counts.
- Object to row: drop a leading `<id>_`, case ignored. The rest must equal a row id, or a row id followed only by
  instance suffixes (`[._-]` then digits, `L` or `R`: Blender's `.001`, `_02`, handed `_L`/`_R`). The longest
  matching row id wins.

Fail when:
- an object matches no row (an invented part);
- a row id appears twice;
- the instance sum of a row that has objects, or is PASS, differs from its locked count;
- a PASS row has no object;
- a row has fewer than 2 distinct proof frames;
- the count is not a number;
- the size source is not exactly one of `fit`, `cloud`, `ratio`.

With `require` and no object list (the gate ran without `--mesh-check`), the registry fails and says so. With
`auto`, that one part is a warning, so a quick CLI gate without Blender still checks the rows, the words and the fits.
The factory template uses `require` with `mesh_check` on.

**2. Negative words (check 5).**
- Files: `HANDOFF.md`, `JUDGE_NOTE.md`, and every `*review*.md|.txt` in the object folder and `qa/`.
- A line is about a part when it names the row id or `<id>_<row id>` as a whole word (letters and digits bound it,
  so `_` and `.` do not), or the row's noun.
- Words: exactly check 5's list, word-bounded and case-insensitive. Plural and past forms of "gap" are included,
  because "gaps" and "gapped" report the same defect.
- A hit is cancelled by a preceding negation (no, not, never, without, none, nothing, zero, n't) in the same
  clause. Clauses end at `. , ; : ! ?` and at "but", "however", "yet", "still".
- A hit on a part whose PARTS.md status is PASS fails, naming the file, line and word.

**3. Per-part fit (section 4b).**
- Every row with size source `fit` that is PASS or has objects is checked. A new reader,
  `stage_sessions.part_metrics_files`, adds `work/planefit/<id>/*/metrics.json` to the whole-model files.
  `fit_metrics_files` itself is unchanged: a part's own model scores a partial silhouette, so its frame `pass` (IoU)
  must never become the whole model's verdict.
- The stage `fit` check (`stage_sessions.fit_check`) with a PARTS.md also needs the per-part fit of every PASS `fit`
  row. With PARTS.md and no whole-model `metrics.json` (an object fitted only part by part), the per-part fits decide,
  and at least one PASS `fit` row must exist. The gate's `--require-fit-pass` defers to the parts check in the same
  case.
- For each part, the newest file (by its `_written_at` stamp, else mtime) that scores `parts[<part>]` in any frame
  is the verdict.
- Pass:
  - at least 2 frames score the part;
  - every scoring frame has median <= 4 px and >= 10 samples;
  - in the part's own folder (`<part>/`, fitted with `--only-frames <proof frames>`), every frame of the file must
    score the part.
- Missing, or older than the newest `.blend` minus `--fresh-slack`, is not PASS. Re-score with `--eval-only` after
  the last save, as the sbs and walk renders already must be.

**4. Card scope.**
- Roofed volumes = the card has at least one part. `structure_card.py` makes parts only from roof surfaces, so an
  empty `parts` list means none were found.
- With card checks on (`auto` or `require`) and the card empty, or with `auto` and no card: `card_check` is not run
  (it would check nothing), and the PARTS.md inventory check is forced on whatever `--parts-check` says. A missing
  PARTS.md then fails.

**Kept:** `edge_gate_mode` "warn"; no held-out split, planted defects or blind naming; every existing gate check.

**Thresholds** (none new):

| Number | Source |
|---|---|
| 4 px | `pf_fit.py --edge-ok` default and section 4b |
| 10 samples | `pf_fit.PART_MIN_SAMPLES` and section 4b |
| >= 2 proof frames, >= 2 scored frames | the universal method, row rule A: a part needs two views for a 3D size |
| `--fresh-slack` 5 s | the gate's existing sbs/walk freshness default |

**Why this beats the alternatives:**
- Reading object names from the `.blend` without Blender would need a .blend parser. The gate already runs Blender
  for `mesh_check`, so one more JSON output costs nothing.
- A model judging the review text is excluded: AI may name parts but never decide a pass.

**Limits:**
- The "two proof frames >= 30 deg apart" clause is not checked. It needs the frames' camera poses, which belongs
  with the held-out split (later step 3).
- Noun matching is generous: a line about "window frame" also counts for a row whose noun is "window". It over-fails
  rather than missing a hit.
- A curve or empty object is not in mesh_check's list. The method builds parts as meshes.
- The "parts" numbers come from the parametric model, not the `.blend`. Freshness against the `.blend` is a process
  rule (re-score after the last save), as section 4b and review check 1 say.

## 4. Tests

`tests/test_parts_gate.py` (CI `checks` job), pure Python. The objects are given as mesh_check JSON, and the
metrics are written with `metrics_file.write_metrics`.

Known-good (must pass):
- An object whose every mesh maps to a row, with matching counts (one array object with a fixed count of 4 for a
  row of count 4; an `_L`/`_R` pair and a mirror-modifier object for count-2 rows), 2+ proof frames, fresh per-part
  fits <= 4 px in the part folder, and a HANDOFF line "door: PASS, no gap in f012".
- An object with no roofed volumes (empty card) and a complete PARTS.md: the card check is skipped and the
  inventory passes.
- `mesh_check.instance_count` on fake modifiers: array 4 = 4, mirror on 2 axes = 4, array x mirror = product,
  render-disabled modifier ignored, fit-length array = None.

Known-bad (must fail, one per rule):
- An object with no PARTS.md row (an invented part).
- A count mismatch (row count 4, 3 instances).
- A row with one proof frame.
- A PASS part named on a review line with a negative word ("door: small gap at the head").
- A per-part fit above 4 px in one frame.
- A per-part fit that exists only in `work/planefit/<id>/<part>/`: the old reader does not see it. The new reader
  sees it, and fails it when it is above 4 px. The same fit at <= 4 px passes, so the folder is read and judged.
- A stale fit result (stamped before the newest `.blend`).
- An object with no roofed volumes and no PARTS.md.
- A PASS row with no object.

The old code fails these cases: the registry, negative-word and card-scope cases pass on 6eacf5d, and the per-part
folder is not found by `fit_metrics_files` there. Each case asserts the exact failure line.
