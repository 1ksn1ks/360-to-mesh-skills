---
name: 360-build-factory
description: Run many objects through the 360-to-mesh pipeline with any agent CLI (Claude Code, Codex, Cursor, Qwen Code, OpenCode...) on any hardware - one cloud agent, local 1-GPU or multi-GPU, or a parallel swarm - using a queue runner, a mechanical artifact gate, one row-per-session loop (model, render, check, fix, stop on a repeated mismatch), a --pass2 upgrade mode and a dark-theme HTML QA report. Use when queueing, dispatching, gating, reporting or upgrading objects in bulk, or when a row is declared "done" and needs verifying.
---

# 360-build-factory

Thin deterministic glue (0 LLM tokens, 0 VRAM) around your agent. It never models anything itself.

## Pieces
| file | job |
|---|---|
| [`scripts/artifact_gate.py`](scripts/artifact_gate.py) | the only thing allowed to say "done": exit 0 = pass, 1 = fail (JSON/text report) |
| [`scripts/factory_runner.py`](scripts/factory_runner.py) | claims rows from the queue, runs your agent command per worker, gates, writes the mismatch note, reports |
| [`templates/factory.config.json`](templates/factory.config.json) | workers: `command`, `llm_endpoint`, `blender_port`, `render_gpu`, `timeout_sec`, `qualities` |
| [`references/execution-modes.md`](references/execution-modes.md) | solo cloud / local multi-GPU / swarm recipes |

## The gate (before DONE)
A building with photos > 0 **cannot** be DONE unless its folder holds: `section*`, `grid*`, `critic*` or `fit*`, `sbs*`, `walk*`, **≥ 3** `.blend`, **≥ 12** QA images, and a complete 5-field `HANDOFF.md` (closeups are a warning; `--strict` requires them). Every file must be **real**, so names alone never pass:
- no 0-byte files; `.blend` files start with the Blender header (or gzip/zstd for compressed saves) and the 3 versions differ;
- images fully decode (Pillow; header check without it) and are ≥ `--min-dim` px (200) on the shorter side; byte-identical copies don't count;
- at least one `sbs*` and one `walk*` image are **newer than the newest `.blend`** (final QA shows the version handed in);
- the `.blend` named in HANDOFF field 1 exists;
- `--mesh-check` (on in the template): runs `360-staged-modelling/scripts/mesh_check.py` headless on the newest `.blend` (file time; files within 5 s, as after a clone or a copy, are a tie and the highest `_v<N>` wins; `newest_blend.py`) (`--blender PATH`, `--max-tris`, `--collection`): nm/closed/triangles, plus **scene bleed** (a mesh named after another building; ids from the queue, `--queue`, and the sibling building folders), **outliers** (a mesh entirely more than `--outlier-m` 15 m from the median mesh centre) what holds every part (`held by` in PARTS.md, measured on the mesh), what the photos show that the model lacks, the `.blend` against the fit, and missing textures. It runs before any judge, and its FAIL lines name the parts and the numbers, which go into `FAILURE.md`.
```bash
python3 scripts/artifact_gate.py my_scene/wiki/b01 [--json] [--strict] [--min-blends 3] [--min-qa 12] [--min-dim 200] \
        [--mesh-check --blender /path/to/blender --collection B01 --queue my_scene/wiki/index.md --outlier-m 15]
```
In `factory.config.json` the same options live under `"gate": {...}`; the runner gates with them and gives the agent the exact command.

**A check that did not run never passes** ([docs/research/honest-checks.md](../../../docs/research/honest-checks.md)): solved photos without a readable cloud (`raw/reconstruction/points.ply` or `points.npz`) are an `infra_error`, so the gate cannot pass and no repair session starts. An optional input that is missing (a scored fit) is a named warning: `NOTE ... not run`. A mesh check that crashes in Blender (`... did not finish`) and a judge whose model is not loaded (no server, or HTTP 404/502/503/504) are an `infra_error` too: fix the tool or its input, not the model. A report with `infra_errors` is never a repair reason or a pass-2 rebuild: the row keeps its status, the reason goes to `factory_logs/infra_errors.jsonl`, and the worker leaves the row until the next run ([model-load-infra-error](../../../docs/research/model-load-infra-error.md)).

**Per-stage sessions** (`sessions.per_stage`, off in the template; [scripts/stage_sessions.py](scripts/stage_sessions.py)): one fresh one-shot agent call for the inventory, then one per stage (shell, infill, roof, ends, attachments, final). Nothing carries over but `HANDOFF.md`, `PARTS.md`, `region.json` and the latest critic log; each prompt holds only the skill sections that stage lists (`skill#Heading`) and opens on the tight sbs crop and the critic log. After each stage the factory itself runs the stage's checks (`inventory`: the table and the photo boxes can be used; `fit`: the newest pf_fit `metrics.json`, written during this stage, every frame PASS and the whole model better than its moved copies; `mesh`: mesh_check, with size, photo coverage, the distance to the fit and holders that are not built yet as notes until the last mesh stage; `gate`) and starts the next stage only when they pass. A failed stage gets a fresh repair session with the failure lines; `max_attempts` counts per stage. Results go to `stage_state.json` (factory-owned); a rerun resumes at the first stage without a pass. The stage list is data (`sessions.stages`); `--dry-run` prints it. `gate.require_fit_pass` makes the gate read the fit result itself: a critic image that exists and is newer is not a pass.

**Inventory** (`gate.parts_check`: `require` in the template, `auto`, `off`; [scripts/parts_gate.py](scripts/parts_gate.py)): the gate reads `PARTS.md` (every mesh has a row, every row a locked count and what holds it, up to the ground) and `region.json` (where the object is in its photos). Both are measured on the newest `.blend` by `mesh_check.py`: every part touches what holds it, the model ends where the object's boxes end, and every group of the object's photo points is covered. `require` fails a building without them when solved photos and a cloud exist; `auto` leaves a named warning.

**Colour is checked in code** ([../360-visual-qa/scripts/colour_check.py](../360-visual-qa/scripts/colour_check.py), `gate.colour_check`, on in the template): every material's shader Base Color is compared with the colour `sample_materials.py` measured into `qa/materials_<id>.json` (median of the 5 best close photos), CIEDE2000, FAIL above `colour_max_de` 13 (from the test set, settings log 73). A measurement with fewer than 5 frames or MAD > 12 is listed as unconfirmed, never failed. The shader colours are re-read from the newest `.blend`, so an old JSON cannot hide a change.

**The visual judge is optional and off by default.** `gate.visual_judge_mode`: `off` (default, no call), `advisory` (the result goes to `JUDGE_NOTE.md` next to `HANDOFF.md` and one gate warning; it never touches `FAILURE.md`, the queue or the locks) or `block` (fails the gate, the behaviour below). `visual_judge_url` is any OpenAI-compatible `/v1/chat/completions` endpoint, nothing provider-specific; `visual_judge_prompt` is an optional prompt file (JSON `{system, prompt}` or plain text). A small local GPU is better used for the desktop and Blender than for a judge: geometry, contact, size, photo coverage, the distance to the fit and colour are all checked in code.

Optional **blind visual judge** ([scripts/visual_judge.py](scripts/visual_judge.py), [scripts/judge_evidence.py](scripts/judge_evidence.py)): `--visual-judge-url` (an OpenAI-compatible `/v1/chat/completions` vision endpoint of a different model family; empty = skipped), `--visual-judge-model qa-judge`, `--visual-judge-max-fail-ratio 0.34`, `--visual-judge-timeout 120`, `--judge-frames 4`, `--min-judge-frames 3`, `--visual-judge-seed 0`. The same keys live under `"gate"` in the config. The gate picks the best-aligned outline-fit frames, renders `gate_judge/` itself and judges those sheets (temperature 0, fixed seed), never `HANDOFF.md` and never the agent's `qa/sbs_*`. Moving those files does not change the judged set. A frame is dropped only by `judge_exclude.json` (reason + a sentence), and never below 3. A flat, black, speck or inside-the-mesh sheet counts as FAIL. The sheet is cropped to the building, so the speck test is in pixels: the building's box in the full render must be at least `--judge-min-px` (64) px. A share of the frame is the wrong test for a wide 360 cut, where a correctly framed hut covers under 2 %; `--judge-min-cover` (a share) is off by default. A selected frame whose render shows no building at all (0 % cover) stops the judge with an `evidence error`: the camera or the frame does not match the fit. The gate fails when `fails / total >= ratio` or fewer than 3 frames can be judged, and names every failing frame and why.

## Detached launch
The runner stops on SIGINT and SIGTERM and **ignores SIGHUP**. A plain `nohup ... &` used to die with exit 129 when the terminal closed, because the process installed its own SIGHUP handler and undid `nohup`. Close the terminal only after the process is in its own session:

```bash
mkdir -p factory_logs
setsid nohup python3 .claude/skills/360-build-factory/scripts/factory_runner.py \
  --config factory.config.json > factory_logs/runner.log 2>&1 < /dev/null &
disown
```

`tmux new -d -s factory -- python3 .claude/skills/360-build-factory/scripts/factory_runner.py --config factory.config.json` also works. So does `systemd-run --user --scope --unit=mesh-factory python3 ... --config factory.config.json`. Stop a detached run with `kill <pid>` (SIGTERM), not by closing the tab.

## Session loop
One row is one session ([024-clean-session-loop](../../../docs/research/024-clean-session-loop.md)). The agent models freely in `bpy` for any object, renders one photo-versus-render sheet, and the factory runs the geometric checks. A miss writes `wiki/<id>/FAILURE.md` next to `HANDOFF.md`:

```
EXPECTED    the gate passes: the photo and the render agree, and every geometric check that ran passed
SAW         contact: faces float
DEAD ENDS   attempt 1 of 3: the same mismatch again stops this row
```

The next attempt reads that note. The same normalised SAW (case, counts and file names ignored) stops the row as `NEEDS_REVIEW needs-human repeat`. Attempt `max_attempts` (default **3**, the first build counts) stops it as `needs-human budget`. A pass deletes the note. `sessions.per_stage` is false in the template, so a run uses this loop. An old `repair` config key is ignored. `locked_ids` still skips whole rows. There are no part locks.

## Run
0. **Unattended = sandboxed.** Worker commands with `--yolo` / `--dangerously-skip-permissions` / `--full-auto` let the agent run anything without asking; the runner warns about them. Run the factory only in a container/VM or as a dedicated OS user (see [execution-modes.md](references/execution-modes.md#unattended-runs-sandbox-first)).
1. Copy [templates/factory.config.json](templates/factory.config.json) next to the scene; edit workers. Placeholders in `command`: `{prompt}` `{prompt_file}` `{building_id}` `{building_dir}` `{scene_root}` `{worker_id}` `{llm_endpoint}` `{llm_base_url}` `{model}` `{blender_port}` `{skills_dir}`. `blender_command` starts the shipped Blender bridge on a worker's port when nothing listens there (see `360-staged-modelling/references/blender-bridge.md`). **Before every building the runner wipes the worker's Blender to an empty, unsaved scene** (`blender_client.py --reset`; `"reset_blender": true` by default), so no mesh of the previous building can leak into the next `.blend`; if that Blender cannot be reached or reset, the building is not started and its row becomes `NEEDS_REVIEW blender-reset-failed`.
2. Dry run (no agent, no health check): `python3 scripts/factory_runner.py --config factory.config.json --dry-run` — shows which rows are eligible and why others are skipped, writes `qa_report.html`.
3. Real run: `python3 scripts/factory_runner.py --config factory.config.json` (add `--quality sharp,soft`, `--only b05`, `--workers 1` as needed). Open `qa_report.html` (auto-refreshes every 60 s).
   **LLM circuit breaker** (workers with an `llm_endpoint`): before every claim a worker checks `llm_health_path` and pauses while the server is down, for up to `llm_wait_max_sec` (default 1800), then stops. While an agent runs, the endpoint is polled every `llm_watch_sec` (30). If it stays down for `llm_down_grace_sec` (90), the agent is stopped. If the agent exits while the server is down and the gate does not pass, the row goes back to the status it had before the claim, with no failure note. After `llm_breaker_trips` (2) such stops in a row, the worker stops, so a dead server never burns through the queue. `--no-health-check` turns all of this off.
4. **Pass 2**: `--pass2` revisits already-started buildings that fail the gate (never new ones, never `locked_ids`) and asks the agent to upgrade them with the grid, tight sbs, critic, real openings and measured materials. Each building gets one pass-2 attempt: a row that ends `NEEDS_REVIEW pass2 ...` is left for a human (reset the row to retry).
5. **A close-up building** needs more than the default budget. Run it with `--only <id>` and its own copy of the config: `gate.max_tris` 60000, `min_blends` 6, `min_qa_images` 24, `gate.strict` true and a longer `timeout_sec`.

## One prompt
The runner does not read `scene_type`. Every row gets the same prompt: model freely in `bpy` for any object, scale from `scale.json` when it exists and from the drone GPS otherwise, sparse `points.ply` only, procedural PBR, one photo-versus-render sheet, then the gate. A check that was not run is not a pass.

## Building leases (swarm-safe)
**Never touch a building folder that holds a live `.claim.json`.** It is the lease of whoever is working there.
- The runner takes `<building>/.claim.json` with an atomic `O_CREAT|O_EXCL` create before marking a row RUNNING, and removes it after the final status is written. Only one process can create the file, on Windows and Linux alike, so two workers, runners or machines that share the folder can never get the same building, in normal or `--pass2` mode.
- Fields: `building, worker, pid, host, started_at, heartbeat_at, ttl_sec, mode, agent_pid, token`. The runner refreshes `heartbeat_at` every `min(60, ttl/3)` s (`claim_ttl_sec`, default 900).
- **Live** = on the same host the agent process is alive, or the runner pid is alive with a fresh heartbeat; on another host, the heartbeat is younger than `ttl_sec`. Anything else is **stale**: the next claimer removes it (under a short `.claim.json.lock` mutex, and only if it is still the same lease) and takes the building over. A RUNNING row with no live lease was left by a crashed run and is recovered the same way.
- Released on normal exit, on exceptions, and on SIGINT/SIGTERM/SIGHUP (the runner stops its agents first). A `kill -9` or a power cut leaves the lease behind until it goes stale.
- Agents outside the runner use the same protocol: `factory_runner.py --claim-status wiki/b05` (exit 3 = live; don't touch), `--claim wiki/b05 --owner NAME [--ttl 14400]` (repeat to renew), `--release wiki/b05 --owner NAME`.
- `.claim.json` only works on a folder all workers really share (local disk, SMB, NFS). Sync folders (Dropbox, OneDrive, Google Drive) are not atomic: use git branch claims there (see [execution-modes.md](references/execution-modes.md#3-parallel-agent-swarm)).

## Rules the runner enforces
- Skips rows with **0 photos**, `SKIP` rows, `locked_ids` and buildings with a live `.claim.json`.
- 1 building per worker at a time; **own folder, temp dir (`TEMP`/`TMPDIR`), Blender port (`BL_PORT`)** per worker; paths always passed as arguments.
- Copies the Step-0 toolkit (`frame/grid/sbs/views/pick_sides`) into `<building>/scripts/ref/`. `toolkit_dir` empty = the toolkit shipped with the runner; a path that can't be found (or a missing file) stops the run, also in `--dry-run`.
- Per-building timeout (default 90 min) kills the whole process group.
- Server context size must match the agent CLI's configured context window so auto-compaction triggers instead of an HTTP 400.
- High/xhigh reasoning for judgement and QA; no photo-read cap on local agents.

## Lessons baked in
- A building is not done because a `.blend` and a HANDOFF exist; the first overnight batch of this pipeline produced bare clay shells that way. The gate checks artifacts, not claims.
- Workers must be told to *use* the toolkit; otherwise they skip the wall grid and critic. The runner's prompt does, and the gate verifies it.
- In a shared checkout, commit only files belonging to your task; no multi-bot review swarms.
