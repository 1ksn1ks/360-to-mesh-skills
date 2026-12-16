# Route: mcp (official Blender Lab MCP server) — agent notes

Route rules followed: everything inside Blender only through the MCP tools of the server named
`blender` (official blender-mcp, add-on on 127.0.0.1:9878, background Blender). No
blender_client.py, no ports 9876/9877, no other Blender/MCP process touched.

**Headline result: the official MCP route and our `session_guard` are mutually incompatible.**
`session_guard.install()` replaces `bpy.ops` with `_OpsProxy` (a `__slots__` class with no
`__setattr__`). The official add-on enters `WeakSandboxForLLM` on **every** execute request and
unconditionally does `import bpy.ops as _bpy_ops; _bpy_ops._op_create_function = ...`
(weak_sandbox.py `ops_blocked_store`). That assignment raises before any user code runs, so
after one successful `install()` call **no MCP request can ever succeed again** — not
`execute_blender_code`, not even the add-on's own `get_objects_summary`. There is no
MCP-side repair: every repair attempt would fail at the same entry point. Steps 3–5 (build,
render, save) were therefore impossible for X03, and X06/X08 could not even start (step 1's
reset is itself an MCP call).

Verified state of the Blender instance at the end: empty scene (0 objects, no file path — the
X03 reset succeeded), X03's claim still stored in `bpy.app.driver_namespace` (stale; cannot be
removed through MCP), nothing built, nothing rendered, nothing saved. No file was written except
this note.

---

## X03

- Reset (step 1): **OK** via `execute_blender_code` (factory RESET_CODE adapted, returns a dict
  instead of `SystemExit` because the sandbox blocks `sys.exit`). Confirmed:
  `objects=0, filepath='', engine=BLENDER_EEVEE, background=True`.
- Claim (step 2): **OK** — `session_guard.install("X03", "/home/iksniks/bmt-runs/mcp/x03")`
  returned True; `session_guard.claim_line()` → `CLAIM_OK X03 /home/iksniks/bmt-runs/mcp/x03`.
- Build (step 3): **FAILED — code never executed.** The `roof_kit.from_card(...)` call died in
  the add-on's sandbox entry, not in our code. Error text (verbatim):
  `AttributeError: '_OpsProxy' object has no attribute '_op_create_function' and no __dict__ for setting new attributes`
  raised at `weak_sandbox.py:136 in ops_blocked_store`, called from
  `mcp_to_blender_server.py:250 in _execute_code` (`with CaptureOutput() as captured, WeakSandboxForLLM():`).
  No retries: the failure is deterministic (every request hits it before exec).
- Built part ids: **none**. Skipped part ids: **none recorded** (from_card never ran).
- Eye-level render (step 4): **not possible** — no MCP call can execute (see above).
  `agent_view.png` **not written**. Nothing to report visually.
- Save (step 5): **not possible** — `save_new.save` was never reached. No refusal text exists
  (the save itself never ran; no guard refusal occurred).
- Failed/repeated calls (step 6), all with the identical sandbox `AttributeError` above:
  1. build call (`roof_kit.from_card("/home/iksniks/bmt-runs/mcp/x03/structure.json")`) — failed.
  2. probe `result = {"alive": True}` — failed (proved the route is stuck, not the code).
  3. `get_objects_summary` (add-on's own tool, no user code) — failed (proved even built-in
     tools are dead).

## X06

- **Not started.** Step 1 (empty scene) is an MCP `execute_blender_code` call and hits the same
  deterministic sandbox `AttributeError` before any code runs — verified by probe 2 above, so no
  per-building retry was made (identical failure, retrying would add no information).
- Built part ids: none. Skipped: none. Saved: none. `agent_view.png`: not written.

## X08

- **Not started.** Same as X06.
- Built part ids: none. Skipped: none. Saved: none. `agent_view.png`: not written.

---

## Missing operations

1. **All Blender code execution after `session_guard.install()`** (steps 3–5 for X03; steps 1–5
   for X06/X08). Cause: add-on sandbox writes `bpy.ops._op_create_function` on every request;
   our `_OpsProxy` has `__slots__` and no `__setattr__`, so the write raises
   `AttributeError: '_OpsProxy' object has no attribute '_op_create_function' and no __dict__
   for setting new attributes`. What I did instead: nothing — no workaround exists inside the
   route's rules (a direct socket request to the add-on is not an MCP tool; blender_client.py and
   ports 9876/9877 are forbidden). Was our own code still needed: **yes — the block is caused by
   our code** (`session_guard`'s bpy.ops replacement); the bridge route has no sandbox layer and
   is unaffected. Possible fixes for the report session to weigh: give `_OpsProxy` a `__setattr__`
   that delegates to the real ops module (and a `__dict__`-style fallback), or make the add-on
   sandbox tolerant of a wrapped `bpy.ops`.
2. **Rendering to an arbitrary output path.** `render_viewport_to_path` /
   `render_thumbnail_to_path` resolve the output to `os.path.join(bpy.app.tempdir,
   "blender_mcp", os.path.basename(output_path))` (source: `render_viewport_to_path_toolcode.py`)
   — they cannot write `<dir>/agent_view.png` directly; a post-render copy out of the temp dir
   would be needed. The one-call alternative (`execute_blender_code` with an explicit
   `scene.render.filepath`) was blocked by item 1.
3. **`sys.exit` / `SystemExit` in executed code.** The sandbox replaces `sys.exit` with a
   RuntimeError ("sys.exit() is not allowed in LLM-generated code"). The repo's RESET_CODE ends
   with `raise SystemExit(1)` on failure, which via MCP would surface as an error traceback
   rather than an exit code. My adapted reset returned a dict instead and worked.
4. **`bpy.ops.wm.read_factory_settings` / `read_factory_userpref` / `read_userpref`.** Blocked ops
   in the sandbox (with a message pointing to `read_homefile`). Repo scripts that use
   `read_factory_settings(use_empty=True)` (e.g. `360-scene-merge/scripts/merge_scene.py`,
   `360-terrain/scripts/terrain_mesh.py`, `regress.py`, `splat_check.py`) would fail through this
   route; `read_homefile(use_empty=True)` — what RESET_CODE uses — is allowed and worked.
5. **Deferred results.** Background Blender rejects deferred tool responses (readme +
   `use_deferred = not bpy.app.background` in the tool code); all requests here ran synchronously,
   which is fine, but any long render blocks Blender until completion.