# Execution modes

The same skills and the same gate work everywhere; only the **worker definition** changes. A worker = *an agent command* + *optional LLM endpoint* + *optional Blender port* + *optional render GPU* + *own temp dir*.

| | Solo Cloud Agent | Local 1-GPU / Multi-GPU | Parallel Agent Swarm |
|---|---|---|---|
| Agent CLI | `claude`, `codex`, Cursor agent, Grok Build | `qwen`, `opencode`, any OpenAI-compatible CLI | any, N copies |
| `llm_endpoint` | `null` (vendor API, no health check) | `http://127.0.0.1:<port>` per builder GPU | per worker |
| Workers | 1 | 1 per 24 GB+ builder GPU | N |
| Render GPU | local GPU or none | optional separate 12 GB+ GPU (`render_gpu`) | per worker / shared |
| Reasoning | high; cap photo reads (~8/part) to save cost | high/xhigh; **no** read cap | local workers: no cap |
| Gate | `artifact_gate.py` | + auto-repair | + auto-repair + `--pass2` |

## 1. Solo cloud agent
Simplest: open the repo in your agent, say "read AGENTS.md and build the next building in wiki/index.md", then run `artifact_gate.py` yourself. To automate several buildings sequentially:

```json
{ "scene_root": ".", "command": ["claude", "-p", "{prompt}", "--dangerously-skip-permissions"],
  "workers": [ { "id": 0, "llm_endpoint": null, "blender_port": 9876, "tmp_dir": "/tmp/factory_w0" } ] }
```
Swap `command` for your agent: `["codex","exec","{prompt}"]`, `["opencode","run","{prompt}"]`, or any CLI taking a prompt argument (`prompt_via_stdin: true` for CLIs that read stdin; `{prompt_file}` for CLIs that take a file). Check the flags of your CLI version; they change.

## 2. Local 1-GPU / multi-GPU
- Run **one LLM server per builder GPU** (24 GB+ each). A fast, spatially strong quantised VLM works well; run it at full context (e.g. 256K, q8_0 KV cache) and make the **server context equal to the agent CLI's context window** so compaction triggers instead of failing with HTTP 400.
- Pin servers with `CUDA_DEVICE_ORDER=PCI_BUS_ID` + `CUDA_VISIBLE_DEVICES=<n>` and give each its own port (`--alias`, `--jinja` for tool calling on llama.cpp).
- Optional **prep & render GPU** (12 GB+): photogrammetry, photo-part indexing and Blender OptiX/CUDA renders; the runner pins Blender to it via `render_gpu`, keeping builder VRAM free.
- Your agent CLI must be told which endpoint to use. Many CLIs read a settings file with a base URL; if it overrides the flag, define **one model entry per port** there and select it with `{model}` (a CLI flag for the base URL may be silently ignored).

```json
{ "scene_root": ".", "command": ["qwen", "-m", "{model}", "--yolo", "-p", "{prompt}"],
  "workers": [
    { "id": 0, "model": "local-8080", "llm_endpoint": "http://127.0.0.1:8080", "blender_port": 9876, "render_gpu": "1", "tmp_dir": "/tmp/factory_w0" },
    { "id": 1, "model": "local-8082", "llm_endpoint": "http://127.0.0.1:8082", "blender_port": 9877, "render_gpu": "1", "tmp_dir": "/tmp/factory_w1" } ] }
```
Smoke-test each endpoint with a one-word prompt before the long run.

## 3. Parallel agent swarm
Rules that prevent corruption:
1. **One building per worker**, never two workers on one folder.
2. **Own temp dir, Blender port and (optionally) git worktree** per worker: set `tmp_dir`, `blender_port`, and `cwd` (e.g. a `git worktree add` path) per worker.
3. Workers never edit the queue (only the runner does, under a file lock), `tools/` or other buildings' folders.
4. Commit only files belonging to your own task; merge worktrees back building by building.
5. Several runner processes (even on several machines sharing a folder) are safe on POSIX because the queue is protected by a file lock (`<queue>.lock`); on network filesystems without flock support run a single runner.
6. Prefer extra workers with **different** buildings over several agents "reviewing" one building (no multi-bot review swarms).

Hidden objects do **not** stay hidden when `.blend` files are merged — cutters/helpers need `hide_render = True` so the merge step can filter them.

## Typical night
```bash
python3 scripts/factory_runner.py --config factory.config.json --dry-run     # check the plan
python3 scripts/factory_runner.py --config factory.config.json               # build the queue
python3 scripts/factory_runner.py --config factory.config.json --pass2       # then upgrade the ones that missed the gate
python3 ../360-scene-wiki/scripts/wiki_lint.py .                              # lint the wiki
```
