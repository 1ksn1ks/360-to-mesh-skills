# Execution modes

The same skills and the same gate work everywhere; only the **worker definition** changes. A worker = *an agent command* + *optional LLM endpoint* + *optional Blender port* + *optional render GPU* + *own temp dir*.

| | Solo Cloud Agent | Local 1-GPU / Multi-GPU | Parallel Agent Swarm |
|---|---|---|---|
| Agent CLI | `claude`, `codex`, Cursor agent, Grok Build | `qwen`, `opencode`, any OpenAI-compatible CLI | any, N copies |
| `llm_endpoint` | `null` (vendor API, no health check) | `http://127.0.0.1:<port>` per builder GPU | per worker |
| Workers | 1 | 1 per 24 GB+ builder GPU | N |
| Render GPU | local GPU or none | optional separate 12 GB+ GPU (`render_gpu`) | per worker / shared |
| Reasoning | high; cap photo reads (~8/part) to save cost | high/xhigh; **no** read cap | local workers: no cap |
| Gate | `artifact_gate.py` | + repair loop | + repair loop + `--pass2` |

## Unattended runs: sandbox first
The factory runs agents for hours with nobody watching. Flags such as `--dangerously-skip-permissions` (Claude Code), `--yolo` (Qwen Code, Gemini CLI), `--full-auto` / `--dangerously-bypass-approvals-and-sandbox` (Codex) switch off every confirmation: the agent can run any shell command as the user that started it. The runner prints a warning whenever a worker command contains one of them. A `chmod a-w` on the repo is **not** a guard: the agent runs as the same user and can undo it.

Run unattended workers only in one of these:
- **Container / VM** that mounts just the scene folder read-write and the skills repo read-only, for example
  ```bash
  docker run --rm -it --gpus all --network host \
    -v "$PWD/my_scene:/work/my_scene" -v "$PWD/360-to-mesh-skills:/skills:ro" \
    -w /work/my_scene my-agent-image \
    python3 /skills/.claude/skills/360-build-factory/scripts/factory_runner.py --config factory.config.json
  ```
  (`--network host` only if the LLM servers or Blender bridges run on the host; otherwise publish just their ports.)
- **Dedicated OS user** (`useradd -m mesh-agent` on Linux, a separate standard account on Windows/macOS) that owns only the scene folder and can read the skills repo.

In either case: no SSH keys, git push credentials, cloud tokens, password managers or browser profiles in that environment or home folder, and API keys scoped to the agent only. Commit and push from your own account after reviewing the result.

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
- Optional **prep & render GPU** (12 GB+): photogrammetry and Blender OptiX/CUDA renders; the runner pins Blender to it via `render_gpu`, keeping builder VRAM free. The blind judge is its own small card and one loaded vision model. With `"judge_gpu": {"enabled": true}` that model also scouts facade openings, tags original frames and re-audits saved buildings whenever the gate is not calling, so the card does not sit idle between buildings.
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
1. **One building per worker**, never two workers on one folder. **Never touch a building folder that holds a live `.claim.json`**: that is another worker's lease (see the SKILL, "Building leases"). The runner takes and releases leases itself; an agent working outside the runner checks with `factory_runner.py --claim-status <dir>` and claims with `--claim <dir> --owner NAME`.
2. **Own temp dir, Blender port and (optionally) git worktree** per worker: set `tmp_dir`, `blender_port`, and `cwd` (e.g. a `git worktree add` path) per worker.
3. Workers never edit the queue (only the runner does, under a file lock), `tools/` or other buildings' folders.
4. Commit only files belonging to your own task; merge worktrees back building by building.
5. Several runner processes on one machine, or on several machines that share the scene folder (SMB/NFS), are safe: each building is taken with an atomic `O_CREAT|O_EXCL` lease (`<building>/.claim.json`), and the queue file is rewritten under a lock (`flock` on POSIX, an `O_EXCL` lock file on Windows). Keep the machines' clocks in sync (NTP): leases from another host expire by heartbeat age.
6. Prefer extra workers with **different** buildings over several agents "reviewing" one building (no multi-bot review swarms).

### Multi-machine swarms without a shared folder: git branch claims
When each machine has its own clone (or the folder is synced by Dropbox/OneDrive/Google Drive, which are not atomic), claim a building by **creating a branch `bld/<id>` on the shared remote**. Creating a branch that already exists fails without `--force`, so the remote decides who wins:
```bash
git fetch origin
git push origin HEAD:refs/heads/bld/b05     # rejected ("already exists") = someone else has b05 -> pick another
git switch -c bld/b05 origin/bld/b05        # work on the branch; push it at least every hour (the heartbeat)
# done: open a PR / merge bld/b05 into main, then release the claim
git push origin --delete bld/b05
```
- Never `push --force` to a `bld/*` branch you did not create, and never work on a building whose `bld/<id>` exists on the remote.
- Stale claim: the branch's last commit is older than the TTL you agreed (for example 4 h). Only then may another machine delete it (`git push origin --delete bld/b05`, and merge or archive its commits first) and claim it again.
- Inside one machine, the runner's `.claim.json` leases still apply; the branch claim is the cross-machine layer.

Hidden objects do **not** stay hidden when `.blend` files are merged — cutters/helpers need `hide_render = True` so the merge step can filter them.

## Typical night
```bash
python3 scripts/factory_runner.py --config factory.config.json --dry-run     # check the plan
python3 scripts/factory_runner.py --config factory.config.json               # build the queue
python3 scripts/factory_runner.py --config factory.config.json --pass2       # then upgrade the ones that missed the gate
python3 ../360-scene-wiki/scripts/wiki_lint.py .                              # lint the wiki
python3 ../360-scene-merge/scripts/merge_scene.py --scene . --blender blender --glb   # merge every DONE building
```
