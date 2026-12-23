#!/usr/bin/env python3
"""blender_client.py - run a Python script inside an open Blender (blender_bridge_startup.py or the blender-mcp add-on).

    blender_client.py SCRIPT.py [--port 9876] [--timeout 1800] [-- script args ...]
    blender_client.py --code "import bpy; print(len(bpy.data.objects))"
    blender_client.py --ping
    blender_client.py --reset           (empty scene, no file name: start every building from this)
    blender_client.py --quit            (stops a headless bridge)

The script sees `sys.argv == ["blender", "--", *script_args]` while it runs, exactly like
`blender -b --python SCRIPT.py -- args`, so the same script works headless and live (render_cams.py, mesh_check.py ...).
Port: --port, else $BL_PORT, else 9876. Token: $BLENDER_BRIDGE_TOKEN (sent if set).
Prints the captured output. Exit code: the script's sys.exit code (bridge), 1 on any error, 0 otherwise.
Stdlib only.
"""
import argparse
import json
import os
import socket
import sys

WRAP = """import sys as _bc_sys
_bc_old = _bc_sys.argv
_bc_sys.argv = ["blender", "--"] + {args!r}
try:
    _bc_g = {{"__name__": "__main__", "__file__": {path!r}}}
    exec(compile({src!r}, {path!r}, "exec"), _bc_g)
finally:
    _bc_sys.argv = _bc_old
"""


def purge_scene_modules(modules=None, path=None):
    """Drop parts_lib and any module loaded from wiki/<id>/scripts.

    Also drop those directories from `path` (default sys.path) and invalidate
    the import caches so the next import reads the file on disk.
    Imports live inside this function so RESET_CODE can paste it and run it.
    Does not drop bpy, the standard library, or a module whose name only starts
    like parts_lib and that is not under wiki/<id>/scripts.
    """
    import os
    import sys
    from importlib import invalidate_caches

    modules = sys.modules if modules is None else modules
    path = sys.path if path is None else path

    def under_building_scripts(raw):
        try:
            parts = [p for p in os.path.abspath(raw).split(os.sep) if p]
        except (TypeError, ValueError):
            return False
        try:
            i = parts.index("wiki")
        except ValueError:
            return False
        return len(parts) > i + 2 and parts[i + 2] == "scripts"

    drop = []
    for name, mod in list(modules.items()):
        try:
            if name == "parts_lib" or (isinstance(name, str) and name.startswith("parts_lib.")):
                drop.append(name)
                continue
            try:
                file = getattr(mod, "__file__", None)
            except Exception:
                continue
            if not isinstance(file, str) or not file:
                continue
            if os.path.basename(file) == "parts_lib.py" or under_building_scripts(file):
                drop.append(name)
        except Exception:
            continue
    for name in drop:
        modules.pop(name, None)
    kept = []
    for entry in list(path):
        try:
            drop_entry = bool(entry) and under_building_scripts(entry)
        except Exception:
            drop_entry = False
        if not drop_entry:
            kept.append(entry)
    path[:] = kept
    invalidate_caches()


def reset_prefix():
    """Source of purge_scene_modules plus a call, for RESET_CODE.

    The blender-mcp add-on runs that string itself and does not import this file.
    """
    import inspect
    return inspect.getsource(purge_scene_modules) + "\npurge_scene_modules()\n"


# A clean, empty, unsaved scene (bpy.data.filepath == ""): nothing of the previous row can leak into the next
# .blend, and a bare save cannot overwrite the previous row's file. read_homefile keeps the user's preferences
# and add-ons (read_factory_settings would reset them in a live GUI) and runs from the bridge's timer as well as
# headless; whatever an app template or startup file brings along is removed afterwards. The prefix drops parts_lib
# and any module loaded from wiki/<id>/scripts: a fresh globals dict does not clear sys.modules.
# Prints RESET_OK or fails.
RESET_CODE = reset_prefix() + """import bpy
_wm = bpy.context.window_manager
_win = _wm.windows[0] if (_wm is not None and len(_wm.windows)) else None
if _win is not None:
    with bpy.context.temp_override(window=_win):
        bpy.ops.wm.read_homefile(use_empty=True)
else:
    bpy.ops.wm.read_homefile(use_empty=True)
for _attr in ("objects", "meshes", "curves", "materials", "images", "collections", "cameras", "lights",
              "node_groups", "textures", "actions", "worlds", "grease_pencils", "metaballs", "fonts", "lattices"):
    _data = getattr(bpy.data, _attr, None)
    for _idb in list(_data or []):
        try:
            _data.remove(_idb)
        except Exception:
            pass
bpy.data.orphans_purge(do_recursive=True)
_left = [o.name for o in bpy.data.objects]
if _left or bpy.data.filepath:
    print("RESET_FAILED objects=%d file=%r" % (len(_left), bpy.data.filepath))
    raise SystemExit(1)
print("RESET_OK objects=0 file=''")
"""


def claim_building(port, building_id, directory, timeout=60, token=None):
    """Round-trip to the Blender on `port`. A Blender that is down fails the claim.

    The factory lease is .claim.json. Saves are refused by save_new.check_save, not by a second claim inside Blender.
    """
    code = "print('CLAIM_OK')\n"
    req = {"type": "execute_code", "params": {"code": code}}
    if token:
        req["token"] = token
    try:
        r = send(req, port, timeout)
    except OSError as exc:
        return False, f"cannot reach 127.0.0.1:{port} ({exc})"
    res = r.get("result") if isinstance(r.get("result"), dict) else {}
    out = str(res.get("result", "") or r.get("message", ""))
    ok = r.get("status") == "success" and "CLAIM_OK" in out and not res.get("exit_code")
    return ok, out.strip().splitlines()[-1] if out.strip() else str(r)


def reset(port, timeout=120, token=None):
    """-> (ok, message): wipe the Blender on `port` to an empty, unsaved scene (see RESET_CODE)."""
    req = {"type": "execute_code", "params": {"code": RESET_CODE}}
    if token:
        req["token"] = token
    try:
        r = send(req, port, timeout)
    except OSError as exc:
        return False, f"cannot reach 127.0.0.1:{port} ({exc})"
    res = r.get("result") if isinstance(r.get("result"), dict) else {}
    out = str(res.get("result", "") or r.get("message", ""))
    ok = r.get("status") == "success" and "RESET_OK" in out and not res.get("exit_code")
    return ok, out.strip().splitlines()[-1] if out.strip() else str(r)


def send(req, port, timeout):
    tok = os.environ.get("BLENDER_BRIDGE_TOKEN")
    if tok and "token" not in req:
        req["token"] = tok
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
        s.sendall(json.dumps(req).encode("utf-8"))
        buf = b""
        while True:
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            buf += chunk
            try:
                return json.loads(buf.decode("utf-8"))
            except ValueError:
                continue
    return json.loads(buf.decode("utf-8")) if buf else {"status": "error", "message": "empty answer"}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    script_args = []
    if "--" in argv:
        i = argv.index("--"); script_args = argv[i + 1:]; argv = argv[:i]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("script", nargs="?")
    ap.add_argument("--code")
    ap.add_argument("--ping", action="store_true")
    ap.add_argument("--quit", action="store_true", help="stop a headless bridge")
    ap.add_argument("--reset", action="store_true", help="wipe Blender to an empty, unsaved scene")
    ap.add_argument("--port", type=int, default=int(os.environ.get("BL_PORT", "9876")))
    ap.add_argument("--timeout", type=float, default=1800)
    a = ap.parse_args(argv)
    if a.reset:
        ok, msg = reset(a.port, a.timeout)
        print(msg, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    try:
        if a.ping or a.quit:
            r = send({"type": "quit" if a.quit else "ping"}, a.port, 10)
        else:
            if a.script:
                path = os.path.abspath(a.script)
                with open(path, "r", encoding="utf-8") as fh:
                    src = fh.read()
            elif a.code is not None:
                path, src = "<code>", a.code
            else:
                ap.error("give SCRIPT.py, --code or --ping")
            r = send({"type": "execute_code", "params": {"code": WRAP.format(args=script_args, path=path, src=src)}}, a.port, a.timeout)
    except OSError as exc:
        print(f"blender_client: cannot reach 127.0.0.1:{a.port} ({exc}). Start Blender with blender_bridge_startup.py "
              f"or the blender-mcp add-on on that port.", file=sys.stderr)
        return 1
    res = r.get("result")
    if isinstance(res, dict):
        out = res.get("result", "")
        if a.ping or a.quit:
            out = json.dumps(res)
    else:
        out = "" if res is None else str(res)
    if out:
        print(out, end="" if str(out).endswith("\n") else "\n")
    if r.get("status") != "success":
        print("ERROR:", r.get("message"), file=sys.stderr)
        if r.get("traceback"):
            print(r["traceback"], file=sys.stderr)
        return 1
    if a.quit and isinstance(res, dict) and not res.get("quit"):
        print("blender_client: a GUI Blender does not quit over the bridge; close the window (or send "
              "--code \"import bpy; bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender(), first_interval=0.5)\")",
              file=sys.stderr)
        return 1
    return int(res.get("exit_code", 0) or 0) if isinstance(res, dict) else 0


if __name__ == "__main__":
    sys.exit(main())
