# 360-to-mesh-skills

[![ci](https://github.com/1ksn1ks/360-to-mesh-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/1ksn1ks/360-to-mesh-skills/actions/workflows/ci.yml)

Agent skills that turn **casual drone 360 video into faithful, game-ready 3D buildings** (target ~10–20 cm / 1–2 % tolerance) — anywhere on Earth, from the drone's own data only (GPS telemetry + COLMAP/GLOMAP + dense depth + RANSAC wall planes + LIMAP 3D lines). No city/GIS data, no SAM, no fine-tuning.

It works with any coding agent: **Claude Code, Cursor, Codex, Grok Build, Qwen Code, OpenCode** — cloud or local (llama.cpp, vLLM, Ollama) — solo or as a parallel swarm.

## Why modular skills + a compounding scene wiki?

One giant prompt gets forgotten halfway through a long run, especially by local models. Seven small skills each carry one job, one checklist and the exact thresholds, and the agent loads only the one it needs. A **scene wiki** (see [SCHEMA.md](SCHEMA.md), adapted from Karpathy's *LLM Wiki* pattern) gives every building a persistent `HANDOFF.md`, plus shared `materials.md`, `neighbors.md` and an append-only `log.md`. Knowledge compounds across buildings and sessions instead of dying with the context window, and a mechanical **artifact gate** stops "done" being declared on a bare clay shell.

## The loop

```
wiki  →  outline-fit  →  metric-grid  →  staged-modelling  →  visual-qa  →  factory  →  scene-merge
 ▲                                                                          │
 └──────────── lint, HANDOFF, log, lessons learned ◄────────────────────────┘
```

| # | Skill | What it does |
|---|-------|--------------|
| 1 | [`360-scene-wiki`](.claude/skills/360-scene-wiki) | Scene layout, queue (`index.md`), `log.md`, `materials.md`, `neighbors.md`, 5-field `HANDOFF.md`, `wiki_lint.py` |
| 2 | [`360-outline-fit`](.claude/skills/360-outline-fit) | Drone-only reconstruction, point-cloud cross-sections, local ground, compass check, parametric fit (≤ 4 px **and** IoU ≥ 0.9), critic rounds |
| 3 | [`360-metric-grid`](.claude/skills/360-metric-grid) | Numbered 1 m × 1 m wall grid on original photos **before** any opening; starter toolkit `frame/grid/sbs/views/pick_sides` |
| 4 | [`360-staged-modelling`](.claude/skills/360-staged-modelling) | 6-stage live Blender build, ≤ 15k tris at `low` / ≤ 60k at `high`, `nm 0`, shared `parts_lib`, safe versioned saves |
| 5 | [`360-visual-qa`](.claude/skills/360-visual-qa) | Two-question rule, eye-level close-ups of every part, walk-around, builder logic, material sampling |
| 6 | [`360-build-factory`](.claude/skills/360-build-factory) | Queue runner for any agent CLI, `artifact_gate.py`, repair loop (failure note, stop on repeat, locked parts), `--pass2`, dark-theme `qa_report.html` |
| 7 | [`360-scene-merge`](.claude/skills/360-scene-merge) | One command merges every DONE, gate-passing building into a village `.blend` / `.glb`; 5-photo median material sampler (`sample_materials.py`) |

## Install

**Claude Code (plugin marketplace)**
```
/plugin marketplace add 1ksn1ks/360-to-mesh-skills
/plugin install 360-to-mesh-skills@360-to-mesh
```

**Any agent via the skills CLI**
```bash
npx skills add 1ksn1ks/360-to-mesh-skills
```

**git clone** (works for every tool; point it at `AGENTS.md`)
```bash
git clone https://github.com/1ksn1ks/360-to-mesh-skills.git
cd 360-to-mesh-skills
# Claude Code / Cursor: skills are discovered from .claude/skills/
# Others: copy or symlink .claude/skills/ into your tool's skills folder, or just tell it to read AGENTS.md
```

**Ask your agent**
> "Clone https://github.com/1ksn1ks/360-to-mesh-skills, read its AGENTS.md and SCHEMA.md, create a scene wiki for my drone footage, and start on the first building in the queue."

## Execution modes

| | **Solo Cloud Agent** | **Local 1-GPU / Multi-GPU** | **Parallel Agent Swarm** |
|---|---|---|---|
| Agent | Claude Code, Cursor, Codex, Grok Build | Qwen Code / OpenCode + llama.cpp, vLLM, Ollama | Any agent, N copies |
| Workers | 1 (you or the agent drives) | 1 per 24 GB+ builder GPU | N, each fully isolated |
| LLM endpoint | Vendor API (no health check) | `http://127.0.0.1:<port>` per GPU | Per worker (local or cloud) |
| Render GPU | Your machine | Optional dedicated 12 GB+ GPU pinned via `CUDA_VISIBLE_DEVICES` | Per worker or shared queue |
| Isolation | Not needed | Own Blender port + temp dir per worker | Own folder/worktree, temp dir, Blender port |
| Reasoning effort | High (cost-cap photo reads ≈ 8/part) | High/xhigh, **no** read cap | High/xhigh, no cap on local workers |
| Start | Follow the skills by hand, or `factory_runner.py` with 1 worker | `factory_runner.py --config factory.config.json` | Same, with N workers in the config |
| Gate | `artifact_gate.py` | `artifact_gate.py` + repair loop | `artifact_gate.py` + repair loop + `--pass2` |

Details and ready-to-copy configs: [execution-modes.md](.claude/skills/360-build-factory/references/execution-modes.md).

## Quick start (CLI helpers, Python 3.8+, stdlib only except the optional grid/sbs tools)

```bash
S=.claude/skills
python3 $S/360-scene-wiki/scripts/wiki_lint.py my_scene            # lint the wiki
python3 $S/360-build-factory/scripts/artifact_gate.py my_scene/wiki/b01   # gate one building
cp $S/360-build-factory/templates/factory.config.json my_scene/factory.config.json
python3 $S/360-build-factory/scripts/factory_runner.py --config my_scene/factory.config.json --dry-run
```

The optional starter toolkit in `360-metric-grid/scripts/` needs `numpy` and `Pillow`; the outline-fit scripts also need `scipy` and `opencv-python-headless` (`pip install -r requirements.txt`).

## Detail levels

Every building is `low` (default: game-ready village building, about CityGML LoD3.1, <= 15k triangles) or `high`
(hero / close-up building, about LoD3.2-3.3: reveals, profiled sills, glazing bars, hardware, tile courses, gutter
brackets; <= 60k triangles, 6 versions, 24 QA images, close-ups required). Mark a hero building with `high` in the
queue's `detail` column; the rest of the village stays `low`. Both use clean PBR materials (measured colour,
metallic, roughness), never photo-projected or baked textures. Details: `360-staged-modelling` and
`360-build-factory/scripts/detail_levels.py`.

## Try it on the example scene

[`examples/synthetic_scene`](examples/synthetic_scene) is a tiny scene with three solved photos, a point cloud and a gable house built in three staged `.blend` versions. It has a complete QA set that passes the gate.

```bash
python3 examples/synthetic_scene/run_example.py                        # toolkit + wiki lint + gate, no Blender needed
python3 examples/synthetic_scene/run_example.py --blender /path/to/blender   # regenerate everything, exact-camera
                                                                       # renders, sbs, walk-around, mesh check
```

CI runs both on every push: compile, lint, gate, gate-must-fail copies, a factory dry-run, the visual judge against a mock endpoint, and Blender 4.2 LTS for the full example and a bridge round trip.

## Blind visual judge (optional)

`artifact_gate.py --visual-judge-url <OpenAI-compatible /v1/chat/completions>` adds a cross-model check: a vision
model of a different family than the builder judges every `qa/sbs_*.jpg` (photo | model | blend) **blind**, with
no `HANDOFF.md` or other builder text, **one image per request**, describing roof/wall colours and alignment before
its verdict. The gate fails when `fails / total >= --visual-judge-max-fail-ratio` (0.5) and prints each failing
frame's reason plus a deterministic colour delta. Without the flag nothing changes. In the factory, set
`visual_judge_url` (+ `visual_judge_model`, `visual_judge_max_fail_ratio`) under `"gate"` in `factory.config.json`.

## Blender access

Agents drive Blender through the [blender-mcp](https://github.com/ahujasid/blender-mcp) add-on or through the bridge that ships here: `360-staged-modelling/scripts/blender_bridge_startup.py`, which also runs headless. `blender_client.py` talks to either. For setup, ports per worker and security, see [blender-bridge.md](.claude/skills/360-staged-modelling/references/blender-bridge.md).

## What to keep (the valuable stuff)

Original footage, aligned photos/poses, dense clouds, finished and QA-checked building models, and notes on what worked. Code can be rewritten; those cannot.

## Credits & Inspiration

- [Cole Medin](https://github.com/coleam00/skills) — whose modular Agent Skills layout, Claude Code plugin packaging, dark-factory workflow, and agent safety patterns (like `hooks/honeytokens`) directly inspired how this repo is structured and packaged.
- [Andrej Karpathy](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) — whose LLM Wiki architecture inspired the compounding 3-layer scene wiki (`raw/`, `wiki/`, `SCHEMA.md`, `index.md`, `log.md`, `lint`).

## Contributing

Issues and PRs welcome. Before adding a tool, search for an existing one and cite it. Prefer thin glue over monoliths. License: [MIT](LICENSE).
