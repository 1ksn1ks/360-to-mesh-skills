# Driving Blender from an agent

Agents build live in Blender through a small localhost socket. There are two compatible ways to open one. Both speak the same JSON (`{"type": "execute_code", "params": {"code": ...}}`), so the same client and scripts work with either.

| | blender-mcp add-on | shipped bridge (`scripts/blender_bridge_startup.py`) |
|---|---|---|
| Best for | Claude Desktop / Claude Code / Cursor with MCP tools (screenshots, scene info) | any agent CLI, headless workers, the factory, CI |
| Install | add-on + MCP server (below) | nothing: run Blender with the script |
| Headless (`blender -b`) | no | yes (serves in the foreground; `--quit` stops it) |
| Port | 9876 by default (N panel) | `-- --port N`, or `BL_PORT`, else 9876 |
| Auth | none | optional `BLENDER_BRIDGE_TOKEN` |

## A. blender-mcp add-on (MCP tools)
1. Get `addon.py` from https://github.com/ahujasid/blender-mcp. In Blender go to *Edit → Preferences → Add-ons → Install from Disk*, then enable "Interface: Blender MCP".
2. In the 3D viewport, press N and open the **BlenderMCP** tab. Click **Connect to Claude**. The add-on now listens on `localhost:9876`.
3. Register the MCP server with your agent (it needs `uv`):
   - Claude Code: `claude mcp add blender -- uvx blender-mcp`
   - Claude Desktop / Cursor: `{"mcpServers": {"blender": {"command": "uvx", "args": ["blender-mcp"]}}}`
4. Run only **one** MCP server instance per Blender. For a second Blender, use another port. Recent blender-mcp versions read `BLENDER_HOST`/`BLENDER_PORT`; check its README.

If the MCP server is not registered in your agent, you can still use the add-on's socket directly with `blender_client.py --port 9876`.

## B. Shipped bridge (no add-on, works headless)
```bash
S=.claude/skills/360-staged-modelling/scripts
blender --python $S/blender_bridge_startup.py -- --port 9876               # GUI: watch the agent build live
blender -b wiki/b01/b01_v3.blend --python $S/blender_bridge_startup.py -- --port 9877   # headless worker
```
- In the GUI, code runs on Blender's main thread through a `bpy.app.timers` poll, and the UI stays usable. Headless, the bridge serves in the foreground until it gets `--quit`.
- The factory starts it for you. Its `blender_command` in `factory.config.json` uses `{skills_dir}/360-staged-modelling/scripts/blender_bridge_startup.py` and launches it only when nothing listens on the worker's `blender_port`.
- Use one Blender per worker, each with its own port and temp dir (see `360-build-factory/references/execution-modes.md`).
- After each reset the factory claims the session for that building (`session_guard.install`). A save — `save_new.py` or `bpy.ops.wm.save_as_mainfile` — is refused when the open file sits outside the building folder or an object name belongs to another building, including when the file is still unsaved. The new file is deleted if a refused save managed to write one.

## Client (works with A and B)
```bash
C=.claude/skills/360-staged-modelling/scripts/blender_client.py
python3 $C --ping --port 9876                                  # {"pong": true, "blender": "4.2.0", "file": "..."}
python3 $C --code "import bpy; print(len(bpy.data.objects))"   # stdout comes back
python3 $C build_roof.py --port 9876 -- --pitch 32             # run a script with its own argv after --
python3 $C .claude/skills/360-staged-modelling/scripts/mesh_check.py -- --collection B01
python3 $C --quit --port 9877                                  # stop a HEADLESS bridge
```
- The script sees `sys.argv == ["blender", "--", *args]`, the same as `blender -b --python script.py -- args`, so one script works both ways.
- The client's exit code is the script's `sys.exit()` code, or 1 on an exception (the traceback goes to stderr). This makes `mesh_check.py` usable live, in `&&` chains and in CI.
- Long renders: `--timeout` (default 1800 s).

## Security
Both sockets **execute any Python they receive**: they are remote control for agents on this machine.
- Bind to `127.0.0.1` only (both do). Never forward the port, never bind `0.0.0.0`, never run one on a shared host.
- On a multi-user machine, set `BLENDER_BRIDGE_TOKEN` in Blender's environment. The client sends `$BLENDER_BRIDGE_TOKEN` automatically.
- Unattended agents with a bridge are exactly the case in *Unattended runs: sandbox first* (`execution-modes.md`). Put the Blender and the agent in the same container or dedicated user.
