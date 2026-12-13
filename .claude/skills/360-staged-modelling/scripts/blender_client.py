#!/usr/bin/env python3
"""blender_client.py - run a Python script inside an open Blender (blender_bridge_startup.py or the blender-mcp add-on).

    blender_client.py SCRIPT.py [--port 9876] [--timeout 1800] [-- script args ...]
    blender_client.py --code "import bpy; print(len(bpy.data.objects))"
    blender_client.py --ping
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


def send(req, port, timeout):
    tok = os.environ.get("BLENDER_BRIDGE_TOKEN")
    if tok:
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
    ap.add_argument("--port", type=int, default=int(os.environ.get("BL_PORT", "9876")))
    ap.add_argument("--timeout", type=float, default=1800)
    a = ap.parse_args(argv)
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
