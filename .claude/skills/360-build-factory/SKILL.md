---
name: 360-build-factory
description: Run many buildings through the 360-to-mesh pipeline with any agent CLI (Claude Code, Codex, Cursor, Qwen Code, OpenCode...) on any hardware - one cloud agent, local 1-GPU or multi-GPU, or a parallel swarm - using a queue runner, a mechanical artifact gate, a convergent repair loop (structured failure notes, stop on a repeated failure, locked parts), a --pass2 upgrade mode and a dark-theme HTML QA report. Use when queueing, dispatching, gating, reporting or upgrading buildings in bulk, or when a building is declared "done" and needs verifying.
---

# 360-build-factory

Thin deterministic glue (0 LLM tokens, 0 VRAM) around your agent. It never models anything itself.

## Pieces
| file | job |
|---|---|
| [`scripts/artifact_gate.py`](scripts/artifact_gate.py) | the only thing allowed to say "done": exit 0 = pass, 1 = fail (JSON/text report) |
| [`scripts/factory_runner.py`](scripts/factory_runner.py) | claims buildings from the queue, runs your agent command per worker, gates, repairs, reports |
| [`scripts/job_pool.py`](scripts/job_pool.py) | one pool for every kind of job: claim, heartbeat, release, with a fencing token |
| [`scripts/repair_loop.py`](scripts/repair_loop.py) | failure note, attempt budget, part locks (the repair loop's memory) |
| [`scripts/lessons.py`](scripts/lessons.py) | plain-text lessons from a judge miss that a later attempt clears |
| [`scripts/parts_library.py`](scripts/parts_library.py) | local parts library; `--export` writes a scrubbed copy and does not upload |
| [`scripts/training_log.py`](scripts/training_log.py) | JSONL of accepted steps for a later LoRA; it does not train |
| [`templates/factory.config.json`](templates/factory.config.json) | workers: `command`, `llm_endpoint`, `blender_port`, `render_gpu`, `timeout_sec`, `qualities` |
| [`references/execution-modes.md`](references/execution-modes.md) | solo cloud / local multi-GPU / swarm recipes |

## The gate (before DONE)
A building with photos > 0 **cannot** be DONE unless its folder holds: `section*`, `grid*`, `critic*` or `fit*`, `sbs*`, `walk*`, **≥ 3** `.blend`, **≥ 12** QA images, and a complete 5-field `HANDOFF.md` (closeups are a warning; `--strict` requires them). Every file must be **real**, so names alone never pass:
- no 0-byte files; `.blend` files start with the Blender header (or gzip/zstd for compressed saves) and the 3 versions differ;
- images fully decode (Pillow; header check without it) and are ≥ `--min-dim` px (200) on the shorter side; byte-identical copies don't count;
- at least one `sbs*` and one `walk*` image are **newer than the newest `.blend`** (final QA shows the version handed in);
- the `.blend` named in HANDOFF field 1 exists;
- `--mesh-check` (on in the template): runs `360-staged-modelling/scripts/mesh_check.py` headless on the newest `.blend` (`--blender PATH`, `--max-tris`, `--collection`): nm/closed/triangles, plus **scene bleed** (a mesh named after another building; ids from the queue, `--queue`, and the sibling building folders), **outliers** (a mesh entirely more than `--outlier-m` 15 m from the median mesh centre) and builder logic (floating parts, gutters at the top edge of a roof, missing textures, and the roof/volume rules of `roof_logic.py`: ridge, pitch, level, eave, gable, stretch, overlap, mirror, downpipe). It runs before any judge, and its FAIL lines name the parts and the numbers, which go into `FAILURE.md`.
```bash
python3 scripts/artifact_gate.py my_scene/wiki/b01 [--json] [--strict] [--min-blends 3] [--min-qa 12] [--min-dim 200] \
        [--mesh-check --blender /path/to/blender --collection B01 --queue my_scene/wiki/index.md --outlier-m 15]
```
In `factory.config.json` the same options live under `"gate": {...}`; the runner gates with them and gives the agent the exact command.
**Edge lines** (`--edge-gate-mode warn|block`, `gate.edge_gate_mode` in the config, default `warn`): every photo-matched view must get an overlay (`qa/edge_overlay/critic_<frame>.jpg`). Red = model edges, cyan = photo lines, magenta = unexplained. Photo lines are LIMAP 3D tracks (at least two views) when `raw/reconstruction/limap_lines.json` or `.txt` is present, otherwise OpenCV LineSegmentDetector segments triangulated across the cameras. A line is unexplained only when it is at least `max(1 m, 10% of the longest side)`, at least `max(0.3 m, 2·GSD)` from the model, and not parallel to an edge within 0.3 m. Lines on the ground, on a face, or outside the building are ignored. `warn` records them; `block` fails the gate. No camera, photo or image is always `no edge overlay`. If `survey/dem.npz` exists, a roof step over 0.5 m and several m² that the model lacks is flagged the same way; a missing or unreadable cloud is skipped. The numbers are `qa/line_edges.json`. The repair note lists frame ids and 3D endpoints (or photo pixels).

**Per-stage sessions** (`sessions.per_stage`, on in the template; [scripts/stage_sessions.py](scripts/stage_sessions.py)): one fresh one-shot agent call for inventory + structure card, then one per stage (shell, infill, roof, ends, attachments, final). Nothing carries over but `HANDOFF.md`, `structure.json` and the latest critic log; each prompt holds only the skill sections that stage lists (`skill#Heading`) and opens on the tight sbs crop and the critic log. After each stage the factory itself runs the stage's checks (`fit`: the newest pf_fit `metrics.json`, written during this stage, every frame PASS; `mesh`: mesh_check + roof_logic; `card:shell`/`card:roof`; `edges`: the line overlay; `gate`) and starts the next stage only when they pass. A failed stage gets a fresh repair session with the failure lines; `max_attempts` counts per stage. Results go to `stage_state.json` (factory-owned); a rerun resumes at the first stage without a pass. The stage list is data (`sessions.stages`); `--dry-run` prints it. `gate.require_fit_pass` makes the gate read the fit result itself: a critic image that exists and is newer is not a pass.

**Structure card** (`gate.card_check`: `auto` in the template, `require`, `off`; `card_stage` shell, roof or all): the gate runs `360-staged-modelling/scripts/card_check.py` on the newest `.blend` against `<building>/structure.json` and adds the objects of parts that match everything to `passed_objects` as `card_check`, which `repair.lock_checks` may lock. With `structure.review_pause` on (default) a building whose card is not approved is not modelled: its row becomes `NEEDS_REVIEW card` until someone runs `structure_card.py --approve`.

**Colour is checked in code** ([../360-visual-qa/scripts/colour_check.py](../360-visual-qa/scripts/colour_check.py), `gate.colour_check`, on in the template): every material's shader Base Color is compared with the colour `sample_materials.py` measured into `qa/materials_<id>.json` (median of the 5 best close photos), CIEDE2000, FAIL above `colour_max_de` 13 (from the test set, settings log 73). A measurement with fewer than 5 frames or MAD > 12 is listed as unconfirmed, never failed. The shader colours are re-read from the newest `.blend`, so an old JSON cannot hide a change.

**The visual judge is optional and off by default.** `gate.visual_judge_mode`: `off` (default, no call), `advisory` (the result goes to `JUDGE_NOTE.md` next to `HANDOFF.md` and one gate warning; it never touches `FAILURE.md`, the queue or the locks) or `block` (fails the gate, the behaviour below). `visual_judge_url` is any OpenAI-compatible `/v1/chat/completions` endpoint, nothing provider-specific; `visual_judge_prompt` is an optional prompt file (JSON `{system, prompt}` or plain text). A small local GPU is better used for the desktop and Blender than for a judge: geometry, roof logic, splat distance and colour are all checked in code.

Optional **blind visual judge** ([scripts/visual_judge.py](scripts/visual_judge.py), [scripts/judge_evidence.py](scripts/judge_evidence.py)): `--visual-judge-url` (an OpenAI-compatible `/v1/chat/completions` vision endpoint of a different model family; empty = skipped), `--visual-judge-model qa-judge`, `--visual-judge-max-fail-ratio 0.34`, `--visual-judge-timeout 120`, `--judge-frames 4`, `--min-judge-frames 3`, `--visual-judge-seed 0`. The same keys live under `"gate"` in the config. The gate picks the best-aligned outline-fit frames, renders `gate_judge/` itself and judges those sheets (temperature 0, fixed seed), never `HANDOFF.md` and never the agent's `qa/sbs_*`. Moving those files does not change the judged set. A frame is dropped only by `judge_exclude.json` (reason + a sentence), and never below 3. A flat, black, speck or inside-the-mesh sheet counts as FAIL. The sheet is cropped to the building, so the speck test is in pixels: the building's box in the full render must be at least `--judge-min-px` (64) px. A share of the frame is the wrong test for a wide 360 cut, where a correctly framed hut covers under 2 %; `--judge-min-cover` (a share) is off by default. A selected frame whose render shows no building at all (0 % cover) stops the judge with an `evidence error`: the camera or the frame does not match the fit. The re-audit treats that as `infra`, never as a judge FAIL. The gate fails when `fails / total >= ratio` or fewer than 3 frames can be judged, and names every failing frame and why.

## Judge card kept busy
The same loaded model (no second model, no extra VRAM) also feeds the factory while the gate is not calling. `"judge_gpu"` in `factory.config.json` (`enabled`, and `scout` / `photo_tag` / `reaudit` per tier; `reaudit` is off by default) starts one thread. `url` empty uses `gate.visual_judge_url`. The shared queue is [scripts/vlm_slot.py](scripts/vlm_slot.py): a gate call is priority 0 and a lower tier drops its socket as soon as that ticket exists, so the gate is not queued behind a scout. The gate command gains `--vlm-slot-dir` only when the loop is on. Fail ratio, seed, frame count and the sheet checks are unchanged.

| priority | tier | what it does | order |
|---|---|---|---|
| 0 | judge | the gate, as above | a waiting gate call runs next |
| 1 | scout | [facade_scout.py](scripts/facade_scout.py) asks for opening boxes (percent, type, confidence) on original frames and [facade_grid.py](scripts/facade_grid.py) writes `scripts/openings.json` + `facade.json` in wall metres, snapped to a row/column grid, if those files are not already there | the whole remaining queue, in the order workers claim buildings (in progress, then todo) |
| 2 | photo | [photo_tag.py](scripts/photo_tag.py) writes `wiki/<id>/photo_index.json` and `scripts/best_frames.json` (top 5 per part for the later median colour). An outline model is measured with `photo_index.py`; otherwise the same vision model tags parts | the same worker order, and only after scout has nothing left |
| 3 | reaudit | [reaudit.py](scripts/reaudit.py) re-judges saved buildings with the gate's own numbers. It re-renders `gate_judge/` when Blender is available, and renders a 24-view walk-around (exterior: one view every 15°; interior: the 24 room looks) into `factory_logs/reaudit/<id>/`, not into `qa/` | oldest `.blend` first, then whichever was audited longest ago |

Every re-audit result gets a verdict: `pass`, `judge_fail`, `infra` or `skip`. Only `judge_fail`, meaning the judge itself answered FAIL on enough frames to reach the gate's fail ratio, is listed as FAIL in `wiki/reaudit_queue.md` and turns the cell into `NEEDS_REVIEW reaudit`, which `--pass2` will resend. `infra` covers an unreachable judge, a broken reply, a render or gate error, and frames that failed only the sheet sanity check. It is listed as INFRA, retried, and never changes the cell. Before every run, and on its own with `factory_runner.py --restore-reaudit`, the runner sets `NEEDS_REVIEW reaudit` rows with no `judge_fail` in `factory_logs/reaudit_report.json` back to `DONE`. The re-audit draws the edge overlay first. A building with an outline-fit model and cameras but a missing overlay is a `judge_fail` (the hard error). No outline-fit model (`scripts/**/model.py`), no solved cameras, or a `line_edges` crash is `infra`: there is nothing to draw on, so the cell is not changed and `--pass2` does not rebuild it. In `warn` mode unexplained lines and a missing roof step go into the report entry as `edge_warn` and are not a verdict. An overlay with no metrics to judge is a `skip`: it neither promotes nor demotes. A building with no outline-fit metrics is a `SKIP` in that file, logged once, and not retried in the same run (it is not sent back to the workers). The same rule applies to scout and photo-tag: a missing frames file or a pose-less index is logged once with the paths that were tried, then skipped. An unreachable endpoint is the retryable case. `raw/` is never written. Agents place openings from `openings.json` (one `parts_lib` function per type) and do not measure them again.

Frames are resolved from `judge_gpu.frames_path` if that file exists, then `raw/frames.json`, `frames.json`, `raw/reconstruction/transforms.json`, then `wiki/<id>/frames.json` and `wiki/<id>/scripts/**/frames.json`. The loop logs how many eligible buildings, frames and poses it found. A live claim is not touched, and that is logged too.

## Detached launch
The runner stops on SIGINT and SIGTERM and **ignores SIGHUP**. A plain `nohup ... &` used to die with exit 129 when the terminal closed, because the process installed its own SIGHUP handler and undid `nohup`. Close the terminal only after the process is in its own session:

```bash
mkdir -p factory_logs
setsid nohup python3 .claude/skills/360-build-factory/scripts/factory_runner.py \
  --config factory.config.json > factory_logs/runner.log 2>&1 < /dev/null &
disown
```

`tmux new -d -s factory -- python3 .claude/skills/360-build-factory/scripts/factory_runner.py --config factory.config.json` also works. So does `systemd-run --user --scope --unit=mesh-factory python3 ... --config factory.config.json`. Stop a detached run with `kill <pid>` (SIGTERM), not by closing the tab.

The grid step follows Müller, Zeng, Wonka and Van Gool, *Image-based Procedural Modeling of Facades* (ACM TOG 2007) for the row/column regularity, and Xia et al., *Enriching LoD2 Building Models with Façade Openings Using Oblique Imagery* (ISPRS Annals X-4/W6-2025) for projecting boxes through the known cameras onto the wall. Neither paper's code is copied: the first has no reusable implementation here, and [YitongXia/LOD3-Model](https://github.com/YitongXia/LOD3-Model) publishes no licence. [eesd-epfl/LOD3_buildings](https://github.com/eesd-epfl/LOD3_buildings) is GPL-3.0 and is not used. The ray is the inverse of `frame.py`. The lattice (Korah and Rasmussen 2008, as surveyed in Musialski et al., Nottingham eprints 34763) is a median row and column, not an MCMC search.

## Repair loop
A red gate is not feedback. The loop follows [@m4lkxx, *Harness, Loops, Graphs*](https://x.com/i/status/2114338456750997922): say what was expected and what came back, fence the next edit, remember dead ends, stop when the same result returns, and freeze work that already passed. `max_attempts` in `factory.config.json` (default **3**, the first build counts; `--max-attempts` overrides) is the budget. Each repair round still uses `repair_timeout_sec`.

1. **Structured note.** A visual-judge or hygiene miss writes `wiki/<id>/FAILURE.md` and `wiki/<id>/repair_state.json` next to `HANDOFF.md` (they survive a context reset). The repair prompt leads with the note, not a bare FAIL:
   ```
   EXPECTED    photo roof red
   SAW         model roof blue (qa/sbs_01.jpg)
   FENCE       roof
   DEAD ENDS   attempt 1: roof -> model roof blue
   ```
   EXPECTED is the photo or the spec. SAW is what the judge or the check saw, and in which view. FENCE is the only parts this attempt may touch. DEAD ENDS are approaches already tried for this failure. The same part + SAW ignores case, counts and the particular file name (`sbs_01` and `sbs_09` are one failure).
2. **Stop on repeat.** The same normalised part + SAW on two attempts in a row stops that building. A spent `max_attempts` stops it too. The queue cell is `NEEDS_REVIEW needs-human repeat …` or `NEEDS_REVIEW needs-human budget …`, and the QA report badge is `NEEDS_HUMAN`. The runner moves on. A human resets the row to retry.
3. **Lock only what a check named as passing.** An object is locked only when a check in `repair.lock_checks` names it in the gate report's `passed_objects` (default: `card_check`, the structure-card check, and `splat_check`, the surface vs the dense cloud; `mesh_check` also names passing objects but is hygiene, so add it to the list only on purpose) and no blocking failure implicates it. An object nobody named stays editable, a miss about the whole building (alignment, colour, a gate miss) locks nothing, and advisory results (an advisory judge, a warn-mode edge gate) never add or drop a lock. Its fingerprint — world transform, vertex/edge/face counts, bbox, vertex-hash — is stored in `repair_state.json`. The next attempt is snapshotted from the newest `.blend` (`gate.blender` or `$BLENDER`). A locked part that moved, changed mesh or disappeared is a rejected attempt: the `.blend` files are restored to the pre-attempt copies and the note records the revert. Unlock explicitly:
   ```bash
   python3 scripts/factory_runner.py --unlock wiki/b01                 # every part
   python3 scripts/factory_runner.py --unlock wiki/b01 --part b01_wall # one object
   ```
   `locked_ids` in the config is unrelated: that list skips whole buildings. Part locks are per object inside one building.

## Run
0. **Unattended = sandboxed.** Worker commands with `--yolo` / `--dangerously-skip-permissions` / `--full-auto` let the agent run anything without asking; the runner warns about them. Run the factory only in a container/VM or as a dedicated OS user (see [execution-modes.md](references/execution-modes.md#unattended-runs-sandbox-first)).
1. Copy [templates/factory.config.json](templates/factory.config.json) next to the scene; edit workers. Placeholders in `command`: `{prompt}` `{prompt_file}` `{building_id}` `{building_dir}` `{scene_root}` `{worker_id}` `{llm_endpoint}` `{llm_base_url}` `{model}` `{blender_port}` `{skills_dir}`. `blender_command` starts the shipped Blender bridge on a worker's port when nothing listens there (see `360-staged-modelling/references/blender-bridge.md`). **Before every building the runner wipes the worker's Blender to an empty, unsaved scene** (`blender_client.py --reset`; `"reset_blender": true` by default), so no mesh of the previous building can leak into the next `.blend`; if that Blender cannot be reached or reset, the building is not started and its row becomes `NEEDS_REVIEW blender-reset-failed`.
2. Dry run (no agent, no health check): `python3 scripts/factory_runner.py --config factory.config.json --dry-run` — shows which rows are eligible and why others are skipped, writes `qa_report.html`.
3. Real run: `python3 scripts/factory_runner.py --config factory.config.json` (add `--quality sharp,soft`, `--only b05`, `--workers 1` as needed). Open `qa_report.html` (auto-refreshes every 60 s).
   **LLM circuit breaker** (workers with an `llm_endpoint`): before every claim a worker checks `llm_health_path` and pauses while the server is down, for up to `llm_wait_max_sec` (default 1800), then stops. While an agent runs, the endpoint is polled every `llm_watch_sec` (30). If it stays down for `llm_down_grace_sec` (90), the agent is stopped. If the agent exits while the server is down and the gate does not pass, the row goes back to the status it had before the claim, with no failure note. After `llm_breaker_trips` (2) such stops in a row, the worker stops, so a dead server never burns through the queue. `--no-health-check` turns all of this off.
4. **Pass 2**: `--pass2` revisits already-started buildings that fail the gate (never new ones, never `locked_ids`) and asks the agent to upgrade them with the grid, tight sbs, critic, real openings and measured materials. Each building gets one pass-2 attempt: a row that ends `NEEDS_REVIEW pass2 ...` is left for a human (reset the row to retry).

## Detail levels
Each queue row may carry a `detail` cell: `low` (default) or `high` (hero / close-up building). Empty cells take
`--detail-level` from the command line, else `"detail_level"` in the config; an unknown value is warned about (also
in `--dry-run`, which prints every row's level) and falls back to that default. [scripts/detail_levels.py](scripts/detail_levels.py)
holds the presets: `high` = <= 60k triangles, >= 6 versions, >= 24 QA images, `--strict`, `mesh_check` on, 4x the
build time and a 90 min repair round; a `high` building under 15k triangles only earns a warning. Change them under
`"detail_levels": {"high": {...}}` in `factory.config.json`. The level reaches the builder prompt, the worker's gate
command and every gate check of the runner (including pass-2 selection and the report).

## Scene type
The queue `scene_type` cell (empty = exterior) is printed on `--dry-run` and written into the builder prompt, which then lists the skills for that branch (`360-outline-fit`, `360-interior`, or both). Exterior prompts still require GPS-scaled reconstruction. Interior prompts require `scale.json` and do not. A `mixed/needs-review` label routes as mixed so both checklists run, and the uncertain frames stay marked. The runner does not call the vision endpoint itself; `360-scene-classify` does, before the row is claimed.

## Building leases (swarm-safe)
**Never touch a building folder that holds a live `.claim.json`.** It is the lease of whoever is working there.
- The runner takes `<building>/.claim.json` with an atomic `O_CREAT|O_EXCL` create before marking a row RUNNING, and removes it after the final status is written. Only one process can create the file, on Windows and Linux alike, so two workers, runners or machines that share the folder can never get the same building, in normal or `--pass2` mode.
- Fields: `building, worker, pid, host, started_at, heartbeat_at, ttl_sec, mode, agent_pid, token`. The runner refreshes `heartbeat_at` every `min(60, ttl/3)` s (`claim_ttl_sec`, default 900).
- **Live** = on the same host the agent process is alive, or the runner pid is alive with a fresh heartbeat; on another host, the heartbeat is younger than `ttl_sec`. Anything else is **stale**: the next claimer removes it (under a short `.claim.json.lock` mutex, and only if it is still the same lease) and takes the building over. A RUNNING row with no live lease was left by a crashed run and is recovered the same way.
- Released on normal exit, on exceptions, and on SIGINT/SIGTERM/SIGHUP (the runner stops its agents first). A `kill -9` or a power cut leaves the lease behind until it goes stale.
- Agents outside the runner use the same protocol: `factory_runner.py --claim-status wiki/b05` (exit 3 = live; don't touch), `--claim wiki/b05 --owner NAME [--ttl 14400]` (repeat to renew), `--release wiki/b05 --owner NAME`.
- `.claim.json` only works on a folder all workers really share (local disk, SMB, NFS). Sync folders (Dropbox, OneDrive, Google Drive) are not atomic: use git branch claims there (see [execution-modes.md](references/execution-modes.md#3-parallel-agent-swarm)).

## Job pool
Buildings, terrain, materials and checks are kinds of one pool ([scripts/job_pool.py](scripts/job_pool.py)). A kind is a registry entry (the built-ins, plus `<pool>/kinds.json`). Workers are identical. A claim takes the lowest-priority ready job whose needs are done, whose writes overlap no running job, and whose resources the worker offers. Heartbeat and release must present the lease token. A stale lease returns the job to ready, or fails it at `max_attempts`.

State is one small marker file per event (`jobs/`, `leases/`, `ends/`, `done/`, `resets/`), created atomically and never rewritten, so no reader can make a write fail (WinError 5 is gone). Only choosing a job, the expiry sweep, add and requeue take the pool lock, a kernel lock (`flock`, or `msvcrt.locking` on Windows) that dies with its process. Heartbeat and release take no lock: a long claim queue cannot starve a lease, and `done/` can be created once only. A job runs twice only when its holder stops heartbeating for a whole ttl; it is still recorded done once. Research note: [docs/research/job-claim-locking.md](../../../docs/research/job-claim-locking.md).

```bash
python3 scripts/job_pool.py add --pool factory_logs/pool --kind building.card --id card-b01 --args '{"id":"b01"}'
python3 scripts/job_pool.py worker --pool factory_logs/pool --id W1 --offers cpu=1,blender=1 --exit-when-done
python3 scripts/job_pool.py status --pool factory_logs/pool
```

## Rules the runner enforces
- Skips rows with **0 photos**, `SKIP` rows, `locked_ids` and buildings with a live `.claim.json`.
- 1 building per worker at a time; **own folder, temp dir (`TEMP`/`TMPDIR`), Blender port (`BL_PORT`)** per worker; paths always passed as arguments.
- Copies the Step-0 toolkit (`frame/grid/sbs/views/pick_sides`) into `<building>/scripts/ref/`. `toolkit_dir` empty = the toolkit shipped with the runner; a path that can't be found (or a missing file) stops the run, also in `--dry-run`.
- Per-building timeout (default 90 min) kills the whole process group.
- Server context size must match the agent CLI's configured context window so auto-compaction triggers instead of an HTTP 400.
- High/xhigh reasoning for judgement and QA; no photo-read cap on local agents.

## Learning (any model, no training)

Three flags live under `"learn"` in [templates/factory.config.json](templates/factory.config.json). Each defaults to on. Set one to `false` to stop that store. None of them is an input to the gate: a judge FAIL still fails, and a learn-step error does not change the gate result.

What was reused, and what was not copied:

- **Lessons** follow Reflexion (Shinn et al. 2023, [arXiv 2303.11366](https://arxiv.org/abs/2303.11366), MIT code at [noahshinn/reflexion](https://github.com/noahshinn/reflexion)): a verbal lesson from a failed trial is stored and put back into the next prompt. Their memory is a per-task list plus an LLM that writes the reflection. This factory does not call a model to write the lesson. The defect is the judge's own words, the fix is a short generic sentence plus a mesh diff (moved, remeshed, rescaled — no coordinates), and retrieval is token overlap. The same part and defect are merged. `helped` counts attempts that passed after the lesson was shown. A lesson shown `retire_after_shown` times (default 4) with helped 0 is retired and is not injected again. The prompt gets only the top matches for the part, inside `lesson_budget_tokens` (default 400). Files: `wiki/lessons.jsonl` and `wiki/lessons.md`.
- **Parts library** follows Voyager's skill library (Wang et al. 2023, [arXiv 2305.16291](https://arxiv.org/abs/2305.16291), MIT code at [MineDojo/Voyager](https://github.com/MineDojo/Voyager)): a part that passes is stored as executable code plus a description and retrieved for the next build. Their SkillManager embeds the description with OpenAI and Chroma. This library does not. An entry is the builder function when `scripts/parts_lib.py` has one, measured proportions, roughness, metallic and median colour, a small thumbnail, and a pass count. Search is token overlap. A function that references an image texture or a bake is skipped. Two functions of one type are a warning; only the first is stored, because identical siblings must call one function. Files: `wiki/parts_lib/`.
- Considered and not vendored, because each needs an LLM pass or a framework this runner does not have: [Experia](https://github.com/irzix/experia) (MIT, LangChain distillation), [self-learning-skills](https://github.com/scottfalconer/self-learning-skills) (MIT, the agent writes its own cards), [Acontext](https://github.com/memodb-io/Acontext) (skill files via a distillation pass), [MemSkill](https://github.com/ViktorAxelsen/MemSkill) (Apache-2.0, trains the memory policy). MemSkill is the opposite of this level: it trains. We do not.

Publishing a part is manual. This command writes a local folder, strips paths, site names, host names and image metadata (EXIF and PNG text chunks), and does not upload:

```bash
python3 .claude/skills/360-build-factory/scripts/parts_library.py --export /path/to/export --lib wiki/parts_lib
python3 .claude/skills/360-build-factory/scripts/parts_library.py --search roof --lib wiki/parts_lib
python3 .claude/skills/360-build-factory/scripts/parts_library.py --lint wiki/b01/scripts/parts_lib.py
```

Promotion to `github.com/1ksn1ks/realworld-parts` is a separate step a person does with that folder. The factory never pushes it.

**Training log.** Each accepted step (the whole gate passed, or a part the judge passed while another part is still open) appends one JSON object to `wiki/training_examples.jsonl`: `prompt`, `photos` (frame paths, not pixels), `action` (function source and measured params), `verdict`. There is no trainer in this repo.

Workers see the lesson block and the closest library entries in the attempt prompt. On a repair the block is limited to the FENCE. Before adding a repeated part, search the library and adapt the closest entry; write new builders in `scripts/parts_lib.py` and measured numbers in `scripts/part_params.json`.

## Lessons baked in
- A building is not done because a `.blend` and a HANDOFF exist; the first overnight batch of this pipeline produced bare clay shells that way. The gate checks artifacts, not claims.
- Workers must be told to *use* the toolkit; otherwise they skip the wall grid and critic. The runner's prompt does, and the gate verifies it.
- In a shared checkout, commit only files belonging to your task; no multi-bot review swarms.
