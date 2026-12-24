---
name: 360-scene-wiki
description: Create and maintain the persistent scene wiki (raw/ + wiki/ with index.md queue, log.md, materials.md, neighbors.md and per-building HANDOFF.md) for a drone-to-mesh project. Use at the start of a scene, when ingesting new footage, before and after every object, when resuming work, or when the user asks to hand off or update the queue.
---

# 360-scene-wiki

The compounding memory of the whole pipeline. Layout and rules: [SCHEMA.md](../../../SCHEMA.md).

## Start a scene
1. Create `raw/` (footage, frames, reconstruction) and `wiki/`. Never edit `raw/` afterwards.
2. Copy templates from [templates/](templates/) into `wiki/`: `index.md`, `log.md`, `materials.md` (and write `neighbors.md` as a list of every structure on site).
3. Reconstruct from the drone's own data. When the photos are indoors, scale from a recorded tape or known size in `scale.json` (`360-interior`), not from GPS. The factory does not branch on `scene_type`. Add **one row per object** to `index.md` with its photo count from `360-outline-fit/scripts/split_frames.py` (original frames that see it at <= 0.10 m/px; the old rule, frames < 25 m away, left objects the drone only passed far away at 0).
4. Append an `ingest` entry to `log.md`.

## Per building
1. Claim the row (`todo` or `IN PROGRESS` first). Never ask which building is next.
2. Create `wiki/<id>/` with `scripts/` and `qa/`; copy [templates/HANDOFF.md](templates/HANDOFF.md).
3. After **every part** update `HANDOFF.md` and the queue row. A failed gate writes `FAILURE.md` beside `HANDOFF.md`; read it on a retry and do not delete it by hand. Use the exact 5 fields:
   1. current version `.blend` path
   2. script rebuild order
   3. locked parameter values **and why**
   4. exact next step
   5. QA image list
4. When finished run `360-build-factory/scripts/artifact_gate.py`. Only exit code 0 allows `DONE`.
5. Append a `build` entry to `log.md` with anything the next building should know (new material colour, recurring defect, tool tip). Put colours in `materials.md`.

## Rows that must never be DONE
- `photos` = 0 → mark `SKIP no photos`. There is no evidence to build from.
- Locked/hand-finished buildings: leave them alone unless the owner says otherwise.

## Across rows
Whether a row is done is `artifact_gate.py`. Read across rows for **drift**: sibling parts built differently, a colour that contradicts `materials.md`, touching objects with inconsistent heights. Fix at the source (the shared `parts_lib` function), then log it.

## Rules
- The agent owns `wiki/`; humans own `raw/`'s contents and any owner-confirmed value (owner-confirmed colours override measurements).
- Keep pages short and factual; link to `qa/` images instead of describing them at length.
- In a shared checkout commit only files belonging to your task.
