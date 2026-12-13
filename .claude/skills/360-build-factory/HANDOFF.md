# HANDOFF — factory learning stores

## 1. Current version

No building blend. The runner still gates with `artifact_gate.py`. New modules next to it: `learn.py`, `lessons.py`, `parts_library.py`, `training_log.py`, `learn_text.py`. The judge-card scout (`vlm_slot.py`, `facade_scout.py`, `facade_grid.py`, `photo_tag.py`, `reaudit.py`) is unchanged.

## 2. Script rebuild order

1. `factory_runner.py` builds the prompt, runs the agent, runs the gate, then `learn.after_attempt`.
2. `lessons.py` appends `wiki/lessons.jsonl` and `wiki/lessons.md` when a visual-judge failure is gone on a later attempt.
3. `parts_library.py` copies a passed part into `wiki/parts_lib`. `--export` writes a local folder and does not upload.
4. `training_log.py` appends accepted steps to `wiki/training_examples.jsonl`. It does not train.

## 3. Locked parameters and why

- `"learn"` flags default on. `lessons`, `parts_library` and `training_log` can each be set false.
- A learn step that throws, or that writes `gate["ok"]`, is ignored. The gate result is restored.
- Lessons are the judge's words plus a generic fix. Paths, the building id, the building name and the host are scrubbed. No coordinates.
- A photo texture or a bake is not stored. Identical siblings stay one function. Export strips PNG text chunks and EXIF.
- Retrieval is token overlap. Reflexion and Voyager are MIT; their LLM and embedding code was not copied.
- Scout order, `raw/` read-only, and the gate fail ratio are unchanged.

## 4. Exact next step

Local `tests/test_learn.py`, repair, and detail-level tests passed. Next: PR, CI, squash-merge. Open: a killed attempt counts as shown and not helped, so a lesson can retire after repeated crashes. Retrieval is lexical, not an embedding index. The thumbnail is the close-up render when one exists, otherwise a colour swatch. A judge server that ignores a closed connection can still finish its current lower-tier image before the next judge request is accepted.

## 5. QA images

None for this change. `tests/test_learn.py` uses synthetic gate reports, a tiny PNG with a text chunk, and a fake builder. It checks dedupe, the token budget, retirement, pass counts, export scrubbing, the training log, flag-off, and that a flipped gate result is restored.
