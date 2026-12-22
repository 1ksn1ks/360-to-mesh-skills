# Planted defects and blind naming

Status: method chosen
Fix attempts: 0

## 1. Root cause

**What fails (read on main 0608c0b).** Two of the review checks that stop a builder approving its own work exist
only as text:
- check 3, blind naming (`360-visual-qa/SKILL.md:41-42`);
- check 4, planted defects (`360-visual-qa/SKILL.md:43-46`);
- the figure rule "if blind naming fails twice, set NEEDS_REVIEW" (`360-staged-modelling/SKILL.md:68`).

**Cause 1: the gate never reads a naming or audit result.** `parts_gate.check` (`parts_gate.py:526-551`) runs
the registry, negative words, proof spread and per-part fits. Nothing reads a blind-naming answer or a
planted-defect audit, so a PASS row passes without either.

**Cause 2: no tool produces them.**
- The only judge prompt is the building sheet judge (`visual_judge.py:53-67`: colours and alignment of photo |
  model | blend). It is never asked what a close-up shows, and never shown a copy with a planted defect.
- `visual_judge.complete` (`visual_judge.py:266`) already sends one image with any prompt to the same endpoint,
  but no caller sends a close-up or a defect copy.
- `artifact_gate.main` calls only `visual_judge.apply_to_report` (`artifact_gate.py:694`).

**Cause 3: a reviewer that rubber-stamps cannot be told apart from one that looks.** A reviewer's PASS is only
evidence if the same reviewer, on the same object, fails copies that are known to be wrong. Nothing plants such
copies, so a reviewer that says PASS to everything is indistinguishable from a careful one.

Measured: the lines above on 0608c0b, and `grep -rn "planted\|blind_nam"` over the scripts: no hit outside tests of
other tools. Inferred: an agent that reviews its own part tends to name it by the PARTS.md noun it wrote. Blinding
removes that cue.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file, or a paper) | What it does | What we take |
|---|---|---|---|---|
| Error seeding: H. D. Mills, *On the statistical validation of computer programs*, IBM FSD report FSC-72-6015, 1972 | paper | paper | Seeds known faults into a program before review or test; the share of seeded faults found measures how well the review finds real ones | Plant known defects into copies of the current model. A reviewer that misses one is not trusted: its PASS verdicts on the object are void |
| mutmut (mutation testing) | github.com/boxed/mutmut, `LICENSE` | `LICENSE`: "Copyright (c) 2016, Anders Hovmöller", "All rights reserved.", three BSD clauses (the file does not print a licence name) | Makes one small change (a mutant) per copy and runs the tests; a mutant the tests do not fail "survives" and shows a blind spot | ONE defect per copy, so a pass or fail is attributable to that defect. Every applicable defect kind is tried every time. Code copied: no |
| Signal detection theory: D. M. Green, J. A. Swets, *Signal Detection Theory and Psychophysics*, Wiley 1966 | book | book | A judge is scored on hits (signal present, said present) and correct rejections (signal absent, said absent); a judge that always says "present" has hits and no correct rejections | The real copy goes in with the planted ones. A reviewer must pass the real copy and fail each planted one, so "fail everything" is not a pass |
| WordNet: G. A. Miller, *WordNet: a lexical database for English*, Communications of the ACM 38(11), 1995 | paper | paper | Nouns grouped into synonym sets, linked by is-a (hypernym) relations | The matching rule: the same word, a listed synonym, or a judge-confirmed synonym or is-a pair. Generic top-level nouns ("thing", "object", "structure") never count as a name. No WordNet data shipped |
| W3C PNG Specification, Third Edition, 2025 | w3.org/TR/png-3/ | "Copyright © 1996-2025 World Wide Web Consortium", "permissive document license" | "A critical chunk is a chunk that is absolutely required in order to successfully decode a PNG image"; "Ancillary chunks may be ignored by a decoder"; "PNG provides the tEXt, iTXt, and zTXt chunks for storing text strings associated with the image"; "The tIME chunk gives the time of the last image modification" | Strip every text and time chunk (and JPEG APPn/COM segments) before an image leaves the gate. A render can carry the .blend file name or scene name as text; inferred for Blender's metadata stamp, not verified here (the manual page refused the fetch), so it is stripped whatever the source |
| visual_judge.py, judge_evidence.py, render_cams.py (this repo) | `.claude/skills/360-build-factory/scripts/`, `.claude/skills/360-visual-qa/scripts/` | this repo | One image per request, temperature 0, fixed seed, infra errors kept apart from verdicts; photo-camera renders through Blender; photo, model and blend sheets | Reused as they are: `visual_judge.complete`, `judge_evidence.render_with_blender`, `judge_evidence._compose`, `find_frames_json`, `photo_index`. Tests inject the judge and the renderer |

## 3. Method

### 3a. Planted defects (`360-build-factory/scripts/planted_defects.py` + `360-visual-qa/scripts/plant_defects.py`)

**Inventory.** In Blender, `plant_defects.py --inventory` lists every mesh object that renders, with:
- its world box;
- its fixed-count Array modifiers;
- its PARTS.md row (the gate's `part_of` rule, as in spec 018).

**Plan** (pure Python, seeded, one defect per copy; every kind that applies is always planted):

| Kind | Applies when | What changes | Accepted reason |
|---|---|---|---|
| `removed` | a PASS row has objects | every object of one row is deleted | `missing_part` |
| `scaled` | a PASS row has objects | every object of one row x 1.2 about its box centre (the method's own factor) | `wrong_size` |
| `moved` | a row with >= 2 objects, or two rows with objects under one parent (siblings) | one sibling moved by its own largest box side, along its widest horizontal axis | `moved_part` |
| `array_missing` | an object with a fixed-count Array (count >= 2), or a row with >= 2 separate objects | the count lowered by 1, or one member deleted | `missing_repeat` or `missing_part` |

- **Move distance.** One part width: the moved part no longer covers any of its old place, so the change is as
  large, in image terms, as a removed part. The move is relative to the part, so it works at any object size.
- **Missing repeat.** A missing repeat is also a missing part, so both reasons are right for `array_missing`.
- **Targets.** `removed` and `scaled` pick different rows when two PASS rows exist. Targets are drawn with a
  seeded `random.Random`.
- A kind that does not apply is listed in `skipped` with the reason ("no repeated part"). It is never silently
  dropped.

**Copies.**
- `plant_defects.py --apply` opens the newest `.blend`, applies one defect, and saves a copy
  (`save_as_mainfile(copy=True)`) to a temp folder under an opaque name.
- It reopens the original before the next defect.

**Renders and sheets.**
- Every candidate (the real file and each copy) is rendered by `render_cams.py`, through
  `judge_evidence.render_with_blender`.
- All candidates use the same photo cameras: the first two proof frames of every targeted row. The frame set does
  not reveal the target.
- Each frame becomes a photo | model sheet (`judge_evidence._compose`).
- Image metadata is stripped. Sheets get opaque names `<token>_<k>.jpg`.
- The candidate order is shuffled with the run's seed.

**Reviewer.**
- With a judge URL, one sheet per request goes to `visual_judge.complete` (temperature 0, fixed seed). The prompt
  asks for `{"verdict": "PASS"|"FAIL", "defect": "none|missing_part|missing_repeat|wrong_size|moved_part|other",
  "note": "..."}`. It names no part, file or defect kind of the run.
- Without a URL, `prepare` writes `qa/planted_review/` (sheets plus `REVIEW.md`) for a fresh review session. The
  key goes to `<scene>/work/planted/<id>/key.json`, outside the object folder. `score --verdicts` reads the
  session's `verdicts.json`.
- A candidate FAILs when any of its sheets FAILs. Its reason is the most frequent `defect` over its failing sheets
  (ties: the earlier sheet).

**Scoring.** The audit is `PASSED` only when:
- the real copy passes (a correct rejection, Green & Swets);
- every planted copy fails with an accepted reason.

A planted copy passed, or failed for another reason, makes the audit `FAILED`. An unreachable judge is an infra
error, and nothing is recorded.

**Record: `qa/planted_audit.json`** (`schema planted-audit/1`; keys sorted, indent 1). It appends one run with:
- `when`, the `.blend` name, `blend_sha1` and `blend_mtime`;
- `pass_rows` (PASS rows at the time), `reviewer` and `seed`;
- frames, candidates (token, kind, target row, accepted reasons, verdict, reason said, ok);
- `skipped`, `result` and `reasons`.

**Gate** (`parts_gate.planted_check`), with n = PASS rows. Nothing is required while n = 0.
1. No run: `require` fails, `auto` warns.
2. The newest run `FAILED`: every PASS row fails ("PASS verdicts void until the reviewer catches every planted
   defect").
3. The newest run's `blend_sha1` differs from the newest `.blend`, or its `when` is older than it minus slack:
   stale, fails. As with check 1, a result older than the newest `.blend` is not evidence.
4. Cadence: `pass_rows` of the newest PASSED run must be >= 5 * floor((n - 1) / 5).
   - An audit at 0 PASS rows covers PASS 1-5.
   - After 5 PASS rows, a new audit (run with >= 5 PASS rows) covers 6-10, and so on.
   - "Before the first PASS, and again every 5 parts" (check 4).
5. A run with no planted copy, or no real copy, is not an audit: fail.

### 3b. Blind naming (`360-build-factory/scripts/blind_naming.py`)

**Input.** Only the part's close-up `qa/closeup_<part>.<png|jpg>`:
- copied to an opaque temp name;
- text and time chunks stripped (PNG), APPn and COM segments stripped (JPEG).

No HANDOFF, PARTS.md, part id, noun or file name goes in the request. A test scans the request body (system,
prompt, image data) for the part id, the noun, the object id and the close-up file name.

**Prompt.** It asks for one common noun naming the main thing shown: `{"noun": "..."}`. It is a fixed text,
identical for every part.

**Match rule** (`noun_match`; no word list of objects, places or buildings):
1. Normalise both: lower case, letters only, leading article dropped, and simple English plural to singular
   (`-ies` to `-y`; `-sses`, `-xes`, `-ches`, `-shes` lose `-es`; a final `-s` not after `s`, `u` or `i` is
   dropped). The head noun is the last word.
2. The expected names are the PARTS.md noun cell split on `/`, `;` or `,`, up to 3 alternatives (more is a list
   of guesses, not a noun). The text in parentheses is a note.
3. A generic answer never matches: thing, object, item, part, piece, structure, shape, model, element, component,
   stuff, render, image, picture, scene, 3d. These are top-level is-a nouns that name nothing a stranger would
   recognise (WordNet's root region).
4. Match: the answer's head equals an expected head, or its phrase equals an expected phrase (`exact`).
5. Else, with a judge, a text-only second call asks whether the two words name the same kind of thing (a synonym,
   or one is a kind of the other). It never shows the image. `yes` = `synonym`. Without a judge there is no
   synonym step.

**Record: `qa/blind_naming.json`** (`schema blind-naming/1`). Per part it keeps a list of attempts:
`when`, close-up path and sha1, answer, expected, `match`, `rule`, reviewer.

**Gate** (`parts_gate.naming_check`), for every PASS row:
- No attempt: `require` fails, `auto` warns.
- Newest attempt is a mismatch: fail.
- Stale: the close-up file is gone, or its sha1 differs from the one named.
- `organic` parts (family column) with 2 or more mismatches in a row since the last match: fail with "set the
  row to NEEDS_REVIEW". This is the figure rule (`360-staged-modelling/SKILL.md:68`), stated by family, not by
  object type.

### 3c. Modes

`gate.review_audit` / `--review-audit off|auto|require`:
- `auto` (template): the records are enforced when they exist; missing ones are warnings.
- `require`: missing records fail.
- `off`: nothing is read.

The gate runs the reviewer itself only when a judge URL is given, `visual_judge_mode` is not `off`, and
review_audit is not `off`. It then names every PASS part whose record is missing or stale, and audits when rule
2, 3 or 4 calls for it. Tests and offline runs with no endpoint never call anything.

**Thresholds.** None is new and none was tuned:

| Number | Source |
|---|---|
| 1.2 scale | the method |
| 5 parts | the method |
| 2 fails for figures | the method |
| one part width move | the smallest move that leaves the old place empty |
| 3 alternatives | a noun plus two synonyms |

`edge_gate_mode` stays `warn`.

**Limits:**
- Verdicts are not stored per reviewer, so a failed audit voids every PASS row on the object, not only the
  failing reviewer's.
- The synonym step trusts the judge on whether two words mean the same thing. It never sees the image or the part.
- Blender is not installed on this PC: `plant_defects.py` is checked by a Blender test in CI, and the pure-Python
  side by injected renderers.

## 4. Tests

`tests/test_review_audit.py`: pure Python; judge, renderer and planter injected.

Known-good (must pass):
- A reviewer that catches every planted defect for the right reason and passes the real copy: `PASSED`, and the
  gate passes.
- Blind naming answers the PARTS.md noun, a plural of it, or a listed synonym: `match`, and the gate passes.
- Plan: every applicable kind is planted; a kind that does not apply is in `skipped`; the same seed gives the same
  plan.
- Metadata stripping keeps the image and drops text chunks.

Known-bad (must fail):
- A rubber-stamp reviewer (PASS to all): audit `FAILED`, every PASS row void in the gate.
- A wrong-reason fail (scaled said `moved_part`): `FAILED`, PASS void.
- Missing audit after 5 more PASS parts: the cadence fails.
- Blind-naming mismatch fails; a generic answer ("object") fails; 2 mismatches on an `organic` part ask for
  NEEDS_REVIEW.
- Stale audit (older than the newest `.blend`, or another `.blend` hash) fails.
- Leak check: the naming request contains no part id, noun, object id or file name, and its image has no text
  chunk.

`tests/test_plant_defects_blender.py` (Blender job): a generated object with a body, two sibling posts and a
fixed-count array. The inventory lists them; each copy has exactly its one change.
