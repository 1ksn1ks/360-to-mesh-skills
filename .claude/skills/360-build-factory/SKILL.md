---
name: 360-build-factory
description: Run many buildings through the 360-to-mesh pipeline with any agent CLI (Claude Code, Codex, Cursor, Qwen Code, OpenCode...) on any hardware - one cloud agent, local 1-GPU or multi-GPU, or a parallel swarm - using a queue runner, a mechanical artifact gate with one auto-repair round, a --pass2 upgrade mode and a dark-theme HTML QA report. Use when queueing, dispatching, gating, reporting or upgrading buildings in bulk, or when a building is declared "done" and needs verifying.
---

# 360-build-factory

Thin deterministic glue (0 LLM tokens, 0 VRAM) around your agent. It never models anything itself.

## Pieces
| file | job |
|---|---|
| [`scripts/artifact_gate.py`](scripts/artifact_gate.py) | the only thing allowed to say "done": exit 0 = pass, 1 = fail (JSON/text report) |
| [`scripts/factory_runner.py`](scripts/factory_runner.py) | claims buildings from the queue, runs your agent command per worker, gates, repairs once, reports |
| [`templates/factory.config.json`](templates/factory.config.json) | workers: `command`, `llm_endpoint`, `blender_port`, `render_gpu`, `timeout_sec`, `qualities` |
| [`references/execution-modes.md`](references/execution-modes.md) | solo cloud / local multi-GPU / swarm recipes |

## The gate (before DONE)
A building with photos > 0 **cannot** be DONE unless its folder holds: `section*`, `grid*`, `critic*` or `fit*`, `sbs*`, `walk*`, **≥ 3** `.blend`, **≥ 12** QA images, and a complete 5-field `HANDOFF.md` (closeups are a warning; `--strict` requires them).
```bash
python3 scripts/artifact_gate.py my_scene/wiki/b01 [--json] [--strict] [--min-blends 3] [--min-qa 12]
```
If a worker exits with anything missing, the runner starts **one** targeted repair round naming the exact missing artifacts, then re-checks. Still failing → `NEEDS_REVIEW` (never silently DONE).

## Run
1. Copy [templates/factory.config.json](templates/factory.config.json) next to the scene; edit workers. Placeholders in `command`: `{prompt}` `{prompt_file}` `{building_id}` `{building_dir}` `{scene_root}` `{worker_id}` `{llm_endpoint}` `{llm_base_url}` `{model}` `{blender_port}`.
2. Dry run (no agent, no health check): `python3 scripts/factory_runner.py --config factory.config.json --dry-run` — shows which rows are eligible and why others are skipped, writes `qa_report.html`.
3. Real run: `python3 scripts/factory_runner.py --config factory.config.json` (add `--quality sharp,soft`, `--only b05`, `--workers 1` as needed). Open `qa_report.html` (auto-refreshes every 60 s).
4. **Pass 2**: `--pass2` revisits already-started buildings that fail the gate (never new ones, never `locked_ids`) and asks the agent to upgrade them with the grid, tight sbs, critic, real openings and measured materials.

## Rules the runner enforces
- Skips rows with **0 photos**, `SKIP` rows, `locked_ids` and rows already RUNNING.
- 1 building per worker at a time; **own folder, temp dir (`TEMP`/`TMPDIR`), Blender port (`BL_PORT`)** per worker; paths always passed as arguments.
- Copies the Step-0 toolkit (`frame/grid/sbs/views/pick_sides`) into `<building>/scripts/ref/`.
- Per-building timeout (default 90 min) kills the whole process group.
- Server context size must match the agent CLI's configured context window so auto-compaction triggers instead of an HTTP 400.
- High/xhigh reasoning for judgement and QA; no photo-read cap on local agents.

## Lessons baked in
- A building is not done because a `.blend` and a HANDOFF exist; the first overnight batch of this pipeline produced bare clay shells that way. The gate checks artifacts, not claims.
- Workers must be told to *use* the toolkit; otherwise they skip the wall grid and critic. The runner's prompt does, and the gate verifies it.
- In a shared checkout, commit only files belonging to your task; no multi-bot review swarms.
