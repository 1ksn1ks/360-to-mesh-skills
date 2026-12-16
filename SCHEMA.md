# SCHEMA.md — the scene wiki

Adapted from Andrej Karpathy's *LLM Wiki* pattern: instead of re-deriving everything from raw sources on every session, the agent **incrementally builds and maintains a persistent wiki** that sits between you and the raw data. For 3D drone-to-mesh scenes the sources are footage, photos and point clouds; the wiki is what the agent has learned and built. It compounds: every building makes the next one faster and more consistent.

## Three layers

```
<scene>/
├── raw/                  # LAYER 1 — immutable. Never edit, never overwrite.
│   ├── footage/          #   original drone 360 video + telemetry (GPS/SRT/EXIF)
│   ├── frames/           #   original uncropped cut frames (the ONLY source evidence)
│   ├── reconstruction/   #   COLMAP/GLOMAP poses, the GPS-scaled sparse point cloud from the GLOMAP alignment (no dense step), LIMAP lines
│   ├── photo_index.json  #   which frames show which part + % bounding box
│   ├── input_profile.json #  the inspect step's record: sizes, view type, focal + source, sharing, rig, ordering, derived COLMAP flags
│   └── frames.json       #   per-frame cameras (name, file, intrinsics, c2w). Not the scene labels.
├── wiki/                 # LAYER 2 — maintained by the agent(s).
│   ├── index.md          #   the queue: one row per building (id, name, kind, quality, photos, scene_type, status)
│   ├── frame_scene.json  #   classify output: frames.json records plus interior/exterior/mixed (never written into raw/)
│   ├── log.md            #   append-only chronological log
│   ├── materials.md      #   shared palette: measured colour + metallic/roughness per material
│   ├── neighbors.md      #   site inventory: which structures exist next to which
│   ├── lessons.jsonl     #   factory lessons (part, judge defect, generic fix); lessons.md is the same store
│   ├── parts_lib/        #   local parts that passed the judge (not a building folder)
│   ├── training_examples.jsonl  # accepted build steps for a later LoRA; nothing here trains a model
│   └── <id>/             #   one folder per building
│       ├── HANDOFF.md    #     5-field state file (see below)
│       ├── FAILURE.md    #     latest repair note (EXPECTED / SAW / FENCE / DEAD ENDS); absent when the gate is green
│       ├── repair_state.json  # attempts, dead ends, locked-part fingerprints
│       ├── structure.json     # structure card (volumes, roof kits, kit numbers), approved before modelling
│       ├── stage_state.json   # factory-owned: per-stage check results and attempts (per-stage sessions)
│       ├── <id>_v1.blend … _vN.blend
│       ├── scripts/      #     rebuild scripts, parts_lib.py, toolkit copies
│       └── qa/           #     section*, grid*, critic*/fit*, sbs*, closeup*, walk* images
├── export/               # Stage 7 output: village_vN.blend / .glb / .json from merge_scene.py (never overwritten)
└── SCHEMA.md             # LAYER 3 — this file: the rules the agent follows
```

`photo_index.json`: one entry per original frame, tagging the parts it shows with a % box (e.g. `{"frame_0042.jpg": {"door_a": [30, 40, 45, 95]}}` = left%, top%, right%, bottom%). One photo serves many parts; drop blurry or occluded frames. Scene class does not go in that map. `wiki/frame_scene.json` holds it: the same frame records as `frames.json`, plus `scene_type` (`interior`, `exterior`, `mixed`), `confidence` and `label`. Below the confidence threshold the label is `mixed/needs-review` and the frame is not guessed.

## Page formats

- **index.md** — one markdown table. Columns: `| # | id | name | kind | quality | photos | status |`, plus an optional `detail` column (`low` = default game-ready building, `high` = hero / close-up building; empty = the factory's default, see `360-staged-modelling`) and an optional `scene_type` column (`exterior`, `interior`, `mixed`, `mixed/needs-review`; empty = exterior). Status values: `todo`, `IN PROGRESS`, `RUNNING (W0 <ISO time>)`, `PASS2 (...)`, `DONE`, `NEEDS_REVIEW <reason>`, `SKIP <reason>`. A repair that repeats the same failure, or spends `max_attempts`, uses the reason `needs-human` (`NEEDS_REVIEW needs-human repeat …` or `NEEDS_REVIEW needs-human budget …`). Rows with `photos` = 0 can never be DONE and are skipped by the factory. An interior or mixed row that has left `todo` needs `wiki/<id>/scale.json` (a recorded tape or known size, not GPS).
- **log.md** — append-only. Each entry starts `## [YYYY-MM-DD] <op> | <id> | <title>` so `grep "^## \[" log.md | tail -5` gives the recent history.
- **materials.md** — one table: material, measured RGB/hex, how measured (median of whole-area averages over the 5 best-aligned close photos), metallic, roughness, owner-confirmed? (owner-confirmed colours override measurements).
- **neighbors.md** — every structure on site with id, rough position, height, and which others it touches. Check it before treating a lower adjacent roof as an extension.
- **<id>/HANDOFF.md** — exactly these five fields, every time:
  1. Current version `.blend` file path
  2. Script rebuild order
  3. Locked parameter values and why each was locked
  4. Exact next step
  5. QA image list

## Operations

**Ingest** — new footage or frames arrive. Put them in `raw/` (never edit). Reconstruct from the drone's own data when the frames are exterior (see `360-outline-fit`), or from a recorded reference distance when they are interior (see `360-interior`). Run `360-scene-classify` so each frame is tagged interior, exterior or mixed, write `wiki/frame_scene.json`, add one row per building to `index.md` with its photo count (photos taken < 25 m away) and its `scene_type`, update `neighbors.md`, append to `log.md`.

**Build** — claim the next `todo`/`IN PROGRESS` row, mark it `RUNNING`, then branch on `scene_type`: exterior runs `outline-fit → metric-grid → staged-modelling → visual-qa`; interior runs `360-interior` instead of outline-fit; mixed runs both and joins rooms through doorways. Update `HANDOFF.md` and the row after every part. Run `artifact_gate.py`; only a pass allows `DONE`. Add new shared facts (a material colour, a recurring defect) to `materials.md` / the lessons in `log.md` so the next building starts smarter. The factory also writes `lessons.jsonl` when a judge miss is later cleared, and `parts_lib/` when a part passes. Those notes are generic. They do not override a failed gate.

**Query** — answer questions from the wiki first (index → HANDOFF → qa images). Good answers (a comparison, a decision, a discovered failure mode) are filed back into the wiki rather than lost in chat.

**Lint** — run `wiki_lint.py` regularly and after each batch. It reports: missing `HANDOFF.md` fields, stale `RUNNING` rows, 0-photo rows, orphan folders, broken QA image links. Also look for cross-building drift: sibling parts built differently (all downpipes, hoods, roofs of one type must come from one shared `parts_lib` function), contradictions with `materials.md`, and buildings that touch but disagree on heights.

## Rules that keep the wiki honest

- `raw/` is read-only. Derived data goes under `wiki/<id>/` or a work folder, never over the originals. The one file the inspect step writes into `raw/` is `input_profile.json` (the camera-setup record for the alignment, `360-scene-classify/scripts/inspect_input.py`): written once before alignment, never edited afterwards.
- Never use cropped or re-rendered images as source evidence.
- Commit only files that belong to your own task; one worker, one building folder.
- Paths are CLI arguments, never hard-coded in scripts.

## Factory config: optional blind visual judge

`factory.config.json` (template in `360-build-factory/templates/`) may carry, under `"gate"` (or at top level):

| Field | Default | Meaning |
|---|---|---|
| `visual_judge_url` | `""` (off) | OpenAI-compatible `/v1/chat/completions` URL of a vision model, ideally of a different family than the builders |
| `visual_judge_model` | `"qa-judge"` | model name sent with each request |
| `visual_judge_max_fail_ratio` | `0.34` | the gate fails when failing judged frames / all judged frames >= this (3/7 does not pass) |
| `visual_judge_timeout` | `120` | seconds per request |
| `visual_judge_frames` | `4` | how many best-aligned fit frames the gate renders and judges |
| `visual_judge_min_frames` | `3` | fewer aligned frames than this fails before any request |
| `visual_judge_seed` | `0` | sent with temperature 0; a server that rejects `seed` is retried once without it |
| `max_attempts` | `3` | build + repair attempts per building (top-level config, not under `gate`). The same part + SAW twice in a row stops earlier. Both stops are `needs-human` |

The same endpoint can stay busy between gate calls. Top-level `"judge_gpu"` (off unless `"enabled": true`):

| Field | Default | Meaning |
|---|---|---|
| `enabled` | `false` | run the judge-card loop (scout, photo tag, re-audit) while the factory runs |
| `scout` / `photo_tag` / `reaudit` | `true` | turn one tier off without stopping the others |
| `url` | `""` | vision endpoint; empty uses `gate.visual_judge_url` |
| `model` / `timeout` | gate's model / `120` | sent with the scout, photo and re-audit prompts |
| `slot_dir` | `factory_logs/vlm_slot` | cross-process queue; the gate is priority 0 |
| `frames_path` | `raw/frames.json` | original cameras and frames (read only) |
| `photo_index_path` | `raw/photo_index.json` | read only, to know which original frame shows which building |

Scout and photo-tag walk the queue in the order workers claim buildings (nearest next first). Re-audit walks saved buildings oldest `.blend` first. Derived files go under `wiki/<id>/` (`opening_dets.json`, `opening_index.json`, `openings.json`, `facade.json`, `photo_index.json`, `best_frames.json`). `raw/` is not modified. Re-audit failures are `wiki/reaudit_queue.md` and a `NEEDS_REVIEW reaudit` cell.

The repair note and the part locks are the loop from [@m4lkxx, *Harness, Loops, Graphs*](https://x.com/i/status/2114338456750997922). `FAILURE.md` is rewritten on every miss and removed when the gate passes. `repair_state.json` keeps the history and the locked fingerprints. The gate report's `passed_objects` (`{object: [check, ...]}`) is the only source of locks: an object is frozen when a check in `repair.lock_checks` names it and no blocking failure implicates it; `advisory_checks` lists checks whose results never touch locks. Unlock a passed part with `factory_runner.py --unlock <building dir> [--part OBJECT]`.

The runner passes the judge fields to the worker's `artifact_gate.py` command and to its own post-worker gate check.
The gate selects the frames from the outline-fit metrics, renders `wiki/<id>/gate_judge/` itself and sends one sheet
per request, never `HANDOFF.md` and never the agent's `qa/sbs_*`. A frame is skipped only by `judge_exclude.json`
(a reason and a sentence), and never below `visual_judge_min_frames`.
