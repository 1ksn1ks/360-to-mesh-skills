# 360-to-mesh-skills

[![ci](https://github.com/1ksn1ks/360-to-mesh-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/1ksn1ks/360-to-mesh-skills/actions/workflows/ci.yml)

Agent skills that turn a casual drone 360 video into a faithful, game-ready building mesh. Any coding agent can run them: Claude Code, Cursor, Codex, Qwen Code, OpenCode, or a local model behind llama.cpp, vLLM, or Ollama.

## What this does

You start with drone 360 video and the drone's own GPS telemetry. You cut perspective frames and align them (COLMAP or GLOMAP, which you run yourself). These skills then fit a game-ready building mesh to those frames: a closed shell, openings on a 1 m wall grid, roof, and attachments, within about 10–20 cm. Materials on the mesh are clean procedural PBR. Colour is the median of whole-area averages over the five best close original photos, plus a metallic value and a roughness. Look-dev and final texturing happen later, in Unreal Engine or a similar engine. Projecting the drone photos onto the mesh is out of scope. Scale and position come only from the drone. There is no city or GIS data, and no model fine-tuning.

![Before: drone frame / After: mesh](docs/img/before_after.png)

Left: one original drone frame. Right: the finished mesh rendered from the same solved camera, with clean procedural PBR only. Both panels are cropped identically around the building. [docs/img/README.md](docs/img/README.md) says how it was made.

## Prerequisites

| | What this repo pins |
|---|---|
| Python | 3.8 or newer. CI runs 3.12. The linter, the gate, and the factory runner are stdlib. The sample, the outline fit, and the wall grid are not. |
| Python packages | [`requirements.txt`](requirements.txt): numpy>=1.21, Pillow>=9.0, scipy>=1.8, opencv-python-headless>=4.6 |
| Blender | **4.2.0**, the build CI downloads. [examples/synthetic_scene/README.md](examples/synthetic_scene/README.md) also lists 5.x for the sample generator. |
| OS | CI runs the full check on Ubuntu and the lease tests on Windows. |
| GPU | The sample needs none (CI renders with Cycles on the CPU). A local factory worker is one model server per GPU of 24 GB or more, with an optional separate 12 GB render GPU. See [execution-modes.md](.claude/skills/360-build-factory/references/execution-modes.md). |
| COLMAP or GLOMAP | Not shipped, and no version is pinned. They turn the flight into poses and a sparse point cloud, scaled from the drone's GPS. There is no dense step: `raw/reconstruction/` holds the GPS-scaled sparse cloud and poses from the GLOMAP alignment (COLMAP 4 `global_mapper`). |
| LIMAP | Named in [360-outline-fit](.claude/skills/360-outline-fit/SKILL.md) for 3D lines. Not shipped, and no version is pinned. |
| Agent | Not required to run the sample. For a real building: Claude Code, Cursor, Codex, Qwen Code, OpenCode, or any OpenAI-compatible server (llama.cpp, vLLM, Ollama). No server version is pinned. |

## Quick start

From a clean checkout, with Python 3.8+ and no Blender, no GPU, and no agent.

```bash
git clone https://github.com/1ksn1ks/360-to-mesh-skills.git
cd 360-to-mesh-skills
python3 -m pip install -r requirements.txt
python3 examples/synthetic_scene/run_example.py
```

That runs ground, cross-sections, the 1 m wall grid, the outline fit, the critic sheet, the photo index, wiki lint, and the artifact gate on the committed 3-photo house. It does not launch Blender.

You should see `frames 3 PASS 3` and finish with:

```text
[8] artifact gate PASS
```

The gate may also warn that `HANDOFF.md` names `b01_v3.blend` while the newest file by timestamp is `b01_v1.blend`. On a fresh clone the three blends share one timestamp. `result: PASS` is the line that matters.

Outputs:

- `examples/synthetic_scene/scene/wiki/b01/b01_v1.blend`, `b01_v2.blend`, `b01_v3.blend`
- `examples/synthetic_scene/scene/wiki/b01/qa/` — section, grid, fit, side-by-side, close-up, and walk images

Open the mesh named in the handoff (v3):

```bash
blender examples/synthetic_scene/scene/wiki/b01/b01_v3.blend
```

`blender` has to be on `PATH` (install 4.2.0 first). To regenerate the photos and the QA renders as well, pass the executable: `python3 examples/synthetic_scene/run_example.py --blender blender`. Details and the Cycles-on-CPU form CI uses are in [examples/synthetic_scene/README.md](examples/synthetic_scene/README.md).

### One stage on the sample

The metric grid, alone. This writes a gitignored scratch image under `scene/work/`:

```bash
python3 .claude/skills/360-metric-grid/scripts/grid.py \
  --frames examples/synthetic_scene/scene/raw/frames.json \
  --frame f0001 \
  --wall examples/synthetic_scene/scene/wiki/b01/scripts/walls/wall_south.json \
  --out examples/synthetic_scene/scene/work/grid_south_f0001.jpg
```

Expected: `wrote examples/synthetic_scene/scene/work/grid_south_f0001.jpg` (960×640).

### Your own clip

**Default path: 360 panorama rig.**
1. Cut the equirectangular video at a known rate and keep the rate: `ffmpeg -i <video> -vf fps=1 -frame_pts 1 raw/frames/%06d.jpg`.
2. Align with COLMAP's own `python/examples/panorama_sfm.py`, which renders 12 virtual views per panorama as a rig.
3. Georeference from the drone's telemetry with [`georef_sparse.py`](.claude/skills/360-outline-fit/scripts/georef_sparse.py) (one reference per panorama; the rate from `--fps` or from the frame count and the video length; see [georef-pano.md](docs/research/georef-pano.md)).
4. Write the scene's inputs with [`sparse_to_frames.py`](.claude/skills/360-outline-fit/scripts/sparse_to_frames.py) `--georef <dir> --images <run>/images --scene my_scene`. It writes `raw/frames.json`, with one record and one unique file name per view, plus `raw/frames/` and `raw/reconstruction/points.ply`. See [pano-downstream.md](docs/research/pano-downstream.md).

The alternative is single cut frames (one perspective image per position), aligned with COLMAP or GLOMAP. The same script georeferences them (`--mode single`, chosen by itself; [georef-sparse.md](docs/research/georef-sparse.md)).

This repo does not cut a 360 mp4 into frames, and it does not run the alignment. Scaffold the scene, then copy your video into `my_scene/raw/footage/`. After you have aligned frames (`raw/frames.json`) and a cloud (`raw/reconstruction/`) scaled from the drone's GPS, the skills take over. Camera JSON shape: [360-metric-grid](.claude/skills/360-metric-grid/SKILL.md). Scene layout: [SCHEMA.md](SCHEMA.md).

Scaffold a wiki and lint it:

```bash
mkdir -p my_scene/raw/footage my_scene/raw/frames my_scene/raw/reconstruction my_scene/wiki
cp .claude/skills/360-scene-wiki/templates/index.md my_scene/wiki/index.md
cp .claude/skills/360-scene-wiki/templates/log.md my_scene/wiki/log.md
cp .claude/skills/360-scene-wiki/templates/materials.md my_scene/wiki/materials.md
printf '# Neighbors\n\n' > my_scene/wiki/neighbors.md
python3 .claude/skills/360-scene-wiki/scripts/wiki_lint.py my_scene
```

Expected:

```text
result: 0 error(s), 0 warning(s) -> PASS
```

That PASS only means the markdown pages exist. The template queue is three placeholder rows (a house with 42 photos, a shed with 17, a shed with 0). Those photos are not on disk. Replace the rows in `my_scene/wiki/index.md` with your buildings before a factory run. `photos` is the count of original frames taken within 25 m. A row with 0 photos stays `SKIP no photos`.

Then point any agent at [AGENTS.md](AGENTS.md) and [SCHEMA.md](SCHEMA.md) and tell it the scene directory is `my_scene`. Per-building state lives in `my_scene/wiki/<id>/HANDOFF.md`.

## Pipeline

```mermaid
flowchart LR
  video["Drone 360 video and GPS"] --> inspect["inspect input"]
  inspect --> align["Frames and cloud"]
  align --> georef["GPS georeference"]
  georef --> wiki["scene wiki"]
  wiki --> fit["outline fit"]
  fit --> grid["metric grid"]
  grid --> model["staged modelling"]
  model --> qa["visual QA"]
  qa --> factory["factory gate"]
  factory --> merge["scene merge"]
```

**Step 0: inspect the input (before any alignment).** Look at what was given and set the camera setup from it; never run COLMAP or GLOMAP on their defaults. Record in `raw/input_profile.json`: image size; cut FOV or focal and where it came from (cutter metadata > EXIF > known-tool export such as an existing `cameras.txt` > asked/declared, never a silent guess); 360 equirectangular or already-cut perspective views; rig (several views per position) or a single view per position; file-name order (sequential video frames or unordered); EXIF present or not. Then derive the flags: camera model (PINHOLE for rectilinear cuts), one shared camera when one camera made all frames, the known `camera_params`, sequential matching with loop detection for ordered frames, rig flags only for a rig, and `GlobalMapper.ba_refine_focal_length 0` when the focal is known. After alignment, check that one physical camera did not get many focal lengths and that a fixed focal did not drift; registration count and reprojection error alone do not prove a correct model. Why, prior art and tests: [docs/research/input-camera-setup.md](docs/research/input-camera-setup.md).

**Step 1: frames, alignment, GPS georeference.** By default, cut the 360 video into equirectangular panoramas at a recorded rate, align them with COLMAP `panorama_sfm.py` (a 12-view rig per panorama), and georeference with `360-outline-fit/scripts/georef_sparse.py`, which exits 1 unless the GPS fit passes. Single cut frames aligned with COLMAP or GLOMAP are the alternative, and the same script handles them.

Frames and the cloud come from COLMAP or GLOMAP, after the inspect-input step. Everything after that is a skill in [`.claude/skills/`](.claude/skills).

| Stage | Skill | Output |
|---|---|---|
| Scene wiki | [360-scene-wiki](.claude/skills/360-scene-wiki/SKILL.md) | `wiki/index.md`, `log.md`, `materials.md`, `neighbors.md`, `wiki/<id>/HANDOFF.md` |
| Classify | [360-scene-classify](.claude/skills/360-scene-classify/SKILL.md) | `wiki/frame_scene.json`: each frame is `interior`, `exterior` or `mixed`. Low confidence is `mixed/needs-review` |
| Outline fit | [360-outline-fit](.claude/skills/360-outline-fit/SKILL.md) | exterior shell: `ground.json`, `qa/section_*.jpg`, fit overlays, `raw/photo_index.json` |
| Interior | [360-interior](.claude/skills/360-interior/SKILL.md) | rooms, when `scene_type` is `interior` or `mixed`: recorded scale, inward shell, doorways |
| Metric grid | [360-metric-grid](.claude/skills/360-metric-grid/SKILL.md) | `qa/grid_*.jpg` on the original photos, before any opening |
| Modelling | [360-staged-modelling](.claude/skills/360-staged-modelling/SKILL.md) | `wiki/<id>/<id>_vN.blend` |
| Visual QA | [360-visual-qa](.claude/skills/360-visual-qa/SKILL.md) | `qa/sbs_*.jpg`, `qa/closeup_*.jpg`, `qa/walk_*.jpg` |
| Factory | [360-build-factory](.claude/skills/360-build-factory/SKILL.md) | gate exit 0, `qa_report.html`, status `DONE`. A miss writes `FAILURE.md` and `repair_state.json` |
| Merge | [360-scene-merge](.claude/skills/360-scene-merge/SKILL.md) | `export/village_vN.blend` and `.glb` |

Modelling itself is six stages, in order: Shell, Infill, Roof, Ends, Attachments, Walk-around. A building is `DONE` only when [`artifact_gate.py`](.claude/skills/360-build-factory/scripts/artifact_gate.py) exits 0.

An empty `scene_type` cell is an exterior and follows the diagram above (GPS scale, outer walls, roof). `interior` uses [360-interior](.claude/skills/360-interior/SKILL.md) instead of the outline fit: scale from a tape or a known-size object in `wiki/<id>/scale.json`, an inward room shell, rooms joined through doorways. `mixed` (a doorway, or both kinds of frame) does both and checks that shell-wall thickness agrees. Classify writes `wiki/frame_scene.json`. A frame under the confidence threshold is `mixed/needs-review` and is not given a guessed label. The cue fallback needs no model download; `--vlm-url` uses the same OpenAI-compatible vision endpoint as the blind judge. The synthetic interior is [examples/synthetic_interior](examples/synthetic_interior).

Triangle budget follows the queue `detail` level: `low` (default) ≤ 15k, `high` ≤ 60k. `low` needs at least 3 `.blend` versions and 12 QA images. `high` (a hero building) needs 6 versions and 24 QA images. Both use the same measured PBR materials. Presets: [detail_levels.py](.claude/skills/360-build-factory/scripts/detail_levels.py).

## Use it with an agent

Skills are the folders under [`.claude/skills/`](.claude/skills). An agent with no skill loader just reads [AGENTS.md](AGENTS.md) and each `SKILL.md`.

In Claude Code, the plugin manifests in [`.claude-plugin/`](.claude-plugin) install as:

```text
/plugin marketplace add 1ksn1ks/360-to-mesh-skills
/plugin install 360-to-mesh-skills@360-to-mesh
```

The [skills CLI](https://www.npmjs.com/package/skills) (`add <owner/repo>`) installs the same folders into other agents. It asks which agent to link:

```bash
npx --yes skills add 1ksn1ks/360-to-mesh-skills
```

Blender is driven either by the [blender-mcp](https://github.com/ahujasid/blender-mcp) add-on or by the bridge in this repo. Setup, ports, and the localhost-only socket: [blender-bridge.md](.claude/skills/360-staged-modelling/references/blender-bridge.md).

## Unattended factory

The factory runs your agent once per building, then the gate. A miss writes `FAILURE.md` next to `HANDOFF.md` with **EXPECTED**, **SAW**, **FENCE** and **DEAD ENDS**, plus `repair_state.json`. The next attempt reads that note. The same failure twice in a row, or `max_attempts` (default 3, and the first build counts), stops the row as `NEEDS_REVIEW needs-human`. Parts that already passed stay locked; an attempt that changes one is reverted. Unlock with `factory_runner.py --unlock <dir> [--part NAME]`. The loop is documented in [360-build-factory](.claude/skills/360-build-factory/SKILL.md). Read [Unattended runs: sandbox first](.claude/skills/360-build-factory/references/execution-modes.md#unattended-runs-sandbox-first) before a real run. The shipped [factory.config.json](.claude/skills/360-build-factory/templates/factory.config.json) is an example local swarm: workers use `qwen --yolo`, and the default command uses `claude --dangerously-skip-permissions`. Those flags turn off confirmation prompts. Dry-run does not launch the agent, and it still prints the sandbox warning.

On the `my_scene` scaffold from the quick start:

```bash
cp .claude/skills/360-build-factory/templates/factory.config.json my_scene/factory.config.json
python3 .claude/skills/360-build-factory/scripts/factory_runner.py --config my_scene/factory.config.json --dry-run
```

Expected: a warning naming `--yolo`, then the placeholder rows (`b01` and `b02` `-> eligible`, `b03` `-> 0 photos -> skipped`), then `dry-run OK` and `my_scene/qa_report.html`. Nothing is built. `qa_report.html` is gitignored. Edit `command` to your own agent, and replace the queue, before you drop `--dry-run`.

On the synthetic scene the only row is already `DONE`, so the same dry-run reports `b01 -> done`.

Cloud, one GPU, and multi-machine recipes: [execution-modes.md](.claude/skills/360-build-factory/references/execution-modes.md).

An optional blind judge (`artifact_gate.py --visual-judge-url`, any OpenAI-compatible vision endpoint) is off by default: `gate.visual_judge_mode` is `off`, `advisory` (a note next to `HANDOFF.md`, never a failure) or `block`. Colour is checked in code instead (`gate.colour_check`: shader colour vs the measured photo median, CIEDE2000 <= 13). A small local GPU is for the desktop and Blender, not for a judge. The gate itself picks the best-aligned fit frames, renders them into `gate_judge/`, and scores those sheets. Files in `qa/` are not the judged set. Fewer than 3 frames fails, and the default fail ratio is 0.34. Details are in [360-build-factory](.claude/skills/360-build-factory/SKILL.md).

The same config's `"learn"` block is on by default and is plain text, so a local Qwen worker and a Claude worker see the same notes. A judge miss that a later attempt clears becomes a lesson in `wiki/lessons.jsonl` (readable copy: `wiki/lessons.md`). A part that passes is stored in the local `wiki/parts_lib` (builder, proportions, roughness, metallic, median colour, thumbnail). An accepted step is appended to `wiki/training_examples.jsonl` for a later LoRA; this repo does not train one. Set `lessons`, `parts_library` or `training_log` to `false` to turn a level off. Lessons and library hits never override a judge FAIL. `parts_library.py --export` writes a scrubbed local folder and does not upload to `github.com/1ksn1ks/realworld-parts`.

Set `"judge_gpu": {"enabled": true}` in that same config to keep the judge card busy on the same model: facade openings for the whole remaining queue (worker order, nearest building first), then photo-part tags and the best-aligned frames for the later colour median, then, only if `judge_gpu.reaudit` is set (off by default), a rolling re-audit of saved buildings (oldest first), including a 24-view walk-around the factory renders itself. Gate calls still go first. Each tier has its own on/off flag. If `raw/frames.json` is missing, the loop looks in the building folder and logs the paths it tried once; it does not sit silent.

The runner ignores SIGHUP, so closing a terminal must not be how you stop it. Launch it detached and stop it with SIGTERM:

```bash
mkdir -p factory_logs
setsid nohup python3 .claude/skills/360-build-factory/scripts/factory_runner.py \
  --config my_scene/factory.config.json > factory_logs/runner.log 2>&1 < /dev/null &
disown
```

`tmux new -d -s factory -- python3 ... --config factory.config.json` and `systemd-run --user --scope` are the other two options. `nohup ... &` alone is not enough if the process is still in the terminal's session.

## How long

The 3-photo sample, without Blender, finished in about 3 seconds on one run (fit, grids, lint, gate). Regenerating it inside Blender is the CI job: Blender 4.2.0, Cycles, 8 samples. That time is not published as a number.

The factory kills a single-session building at `timeout_sec` 5400 (90 minutes). A low-detail per-stage run uses a building budget of 10074 seconds (the measured stage maxima, with the unfinished final stage bounded by the longest measured stage) and does not start a stage when less than 522 seconds remain. Each repair or stage call is capped at 2400 seconds (40 minutes), and `max_attempts` is 3 (the first build counts). Detail level `high` multiplies the single-session build cap by 4 (6 hours) and sets the repair cap to 5400 seconds; that multiplied cap is also the per-stage building budget at high. Those are ceilings. This repo does not record how long COLMAP takes on a real flight.

## Troubleshooting

1. **`ModuleNotFoundError: No module named 'PIL'`** (or `cv2`, or `scipy`) on the sample. `wiki_lint.py`, `artifact_gate.py`, and `factory_runner.py` are stdlib. The sample, the outline fit, and the wall grid are not. Run `python3 -m pip install -r requirements.txt`.

2. **`blender: command not found`**, or the client reports it cannot reach `127.0.0.1:9876`. Install Blender 4.2.0 and start the bridge in [blender-bridge.md](.claude/skills/360-staged-modelling/references/blender-bridge.md). If the factory cannot reset Blender, the row becomes `NEEDS_REVIEW blender-reset-failed` and that building is not started.

3. **An mp4 goes in and no mesh comes out.** Nothing in this repo extracts 360 frames or calls COLMAP/GLOMAP. The skills expect `raw/frames/` and `raw/frames.json` plus a cloud under `raw/reconstruction/`, scaled from the drone's GPS. After a passing `georef_sparse.py`, `sparse_to_frames.py` writes all three. Until those exist, an agent is guessing.

4. **The gate fails, or the sample warns about `b01_v1.blend`.** A FAIL lists the missing piece: `section`, `grid`, `critic` or `fit`, `sbs`, `walk`, fewer than 3 `.blend` files, fewer than 12 QA images, an empty handoff field, or side-by-side/walk images older than the newest `.blend`. Re-render after the last save. The sample's "newest is v1" line, followed by `result: PASS`, is the shared timestamp described in the quick start.

5. **Factory dry-run prints a banner about `--yolo` and then skips or "eligibles" the wrong buildings.** The banner is the template, not a crash. Read the sandbox section above. `eligible` on `b01`/`b02` after a fresh scaffold means the placeholder queue, not your footage. Rows with 0 photos, status `SKIP`, a locked id, or a live `.claim.json` are not taken. `factory_runner.py --claim-status <building dir>` prints a live lease (exit 3).

## Contributing

Runtime settings and experiments are recorded in [docs/SETTINGS_AND_EXPERIMENTS_LOG.md](docs/SETTINGS_AND_EXPERIMENTS_LOG.md); append an entry for every settings change or experiment.

Issues and pull requests are welcome. Before adding a tool, search for an existing one and cite it. Prefer a thin wrapper over a new monolith. Scale stays on the drone's GPS. Materials stay measured PBR. Keep site names, hostnames, and personal paths out of the tree.

Scripts stay compatible with Python 3.8. CI lints with `ruff check --select F,E9 --target-version py38`. Do not commit `.claim.json` or a root `HANDOFF.md` (both are gitignored). A building's `wiki/<id>/HANDOFF.md` is part of the scene and does get committed.

## Credits

- [Cole Medin](https://github.com/coleam00/skills) — modular Agent Skills layout, Claude Code plugin packaging, and the dark-factory workflow this repo follows.
- [Andrej Karpathy](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) — the LLM Wiki pattern behind `raw/`, `wiki/`, and [SCHEMA.md](SCHEMA.md).

## License

[MIT](LICENSE)
