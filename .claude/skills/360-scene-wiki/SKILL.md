---
name: 360-scene-wiki
description: Create, maintain and lint the persistent scene wiki (raw/ + wiki/ with index.md queue, log.md, materials.md, neighbors.md and per-building HANDOFF.md) for a drone-to-mesh project. Use at the start of a scene, when ingesting new footage, before and after every building, when resuming work, or when the user asks to "lint", "hand off" or "update the queue".
---

# 360-scene-wiki

The compounding memory of the whole pipeline. Layout and rules: [SCHEMA.md](../../../SCHEMA.md).

## Start a scene
1. Create `raw/` (footage, frames, reconstruction) and `wiki/`. Never edit `raw/` afterwards.
2. Copy templates from [templates/](templates/) into `wiki/`: `index.md`, `log.md`, `materials.md` (and write `neighbors.md` as a list of every structure on site).
3. Reconstruct from the drone's own data only when the row is exterior (see `360-outline-fit`). When frames may be indoors, run `360-scene-classify` first and follow `scene_type`: interior uses `360-interior` (a recorded tape or known size in `scale.json`, no GPS). Then add **one row per building** to `index.md` with its photo count from `360-outline-fit/scripts/photo_index.py` (original frames that see it at <= 0.10 m/px; the old rule, frames < 25 m away, left buildings the drone only passed far away at 0) and its `scene_type` (empty = exterior).
4. Append an `ingest` entry to `log.md`.

## Per building
1. Claim the row (`todo` or `IN PROGRESS` first). Never ask which building is next.
2. Create `wiki/<id>/` with `scripts/` and `qa/`; copy [templates/HANDOFF.md](templates/HANDOFF.md).
3. After **every part** update `HANDOFF.md` and the queue row. The factory also writes `FAILURE.md` and `repair_state.json` beside `HANDOFF.md` when a gate fails; read them on a repair and do not delete them by hand. Use the exact 5 fields:
   1. current version `.blend` path
   2. script rebuild order
   3. locked parameter values **and why**
   4. exact next step
   5. QA image list
4. When finished run `360-build-factory/scripts/artifact_gate.py`. Only exit code 0 allows `DONE`.
5. Append a `build` entry to `log.md` with anything the next building should know (new material colour, recurring defect, tool tip). Put colours in `materials.md`. The factory also keeps `wiki/lessons.md` when a judge miss is later cleared, and `wiki/parts_lib/` when a part passes. Those are generic notes, not a second copy of this building.

## Rows that must never be DONE
- `photos` = 0 → mark `SKIP no photos`. There is no evidence to build from.
- Locked/hand-finished buildings: leave them alone unless the owner says otherwise.

## Lint
```bash
python3 .claude/skills/360-scene-wiki/scripts/wiki_lint.py <scene_dir>            # human report
python3 .claude/skills/360-scene-wiki/scripts/wiki_lint.py <scene_dir> --json     # machine report
python3 .claude/skills/360-scene-wiki/scripts/wiki_lint.py <scene_dir> --strict   # warnings fail too
```
Checks: missing/empty `HANDOFF.md` fields; stale `RUNNING`/`PASS2` rows (default > 3 h); 0-photo rows not marked SKIP; unknown `scene_type`; an interior or mixed row past `todo` with no `scale.json`; orphan folders (in `wiki/` but not in the queue); queue rows marked DONE with no folder; broken QA image links in `HANDOFF.md` and other wiki pages. Exit 0 = clean, 1 = errors (or warnings with `--strict`), 2 = usage error.

Beyond the script, read across buildings for **drift**: sibling parts built differently, a colour that contradicts `materials.md`, touching buildings with inconsistent heights. Fix at the source (the shared `parts_lib` function), then log it.

## Rules
- The agent owns `wiki/`; humans own `raw/`'s contents and any owner-confirmed value (owner-confirmed colours override measurements).
- Keep pages short and factual; link to `qa/` images instead of describing them at length.
- In a shared checkout commit only files belonging to your task.
