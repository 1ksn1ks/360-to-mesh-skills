"""blender_bridge_startup.py - tiny localhost code bridge INSIDE Blender, so agents and the factory can drive Blender.

Start (one Blender per worker, each on its own port):
    blender --python blender_bridge_startup.py -- --port 9876                 # GUI: you watch the agent build live
    blender -b scene.blend --python blender_bridge_startup.py -- --port 9877   # headless worker (blocks, serves forever)
    (the factory's blender_command passes the port as a bare number: "-- 9876" works too)

Protocol: the same JSON as the blender-mcp add-on (https://github.com/ahujasid/blender-mcp), so one client works with both.
    request : {"type": "execute_code", "params": {"code": "<python>"}, "token": "<optional>"}
              {"type": "ping"}
              {"type": "quit"}       (headless bridge only: answer, then Blender exits)
    response: {"status": "success", "result": {"executed": true, "result": "<captured stdout>", "exit_code": 0}}
              {"status": "error", "message": "...", "traceback": "...", "result": {"result": "<stdout so far>"}}
One request per connection; the client sends the JSON and the server answers when the code has run. Code runs on
Blender's MAIN thread (bpy is not thread-safe): in the GUI through a bpy.app.timers poll, headless in the serve loop.
SystemExit inside the code is caught and reported as exit_code (mesh_check.py-style scripts work unchanged).

Security: binds 127.0.0.1 only and executes ANY Python it receives - it is a remote-control socket for agents on this
machine. Never expose the port (no 0.0.0.0, no port forwarding). Set BLENDER_BRIDGE_TOKEN in Blender's environment to
require {"token": ...} on every request (blender_client.py sends $BLENDER_BRIDGE_TOKEN automatically).
Stdlib + bpy only. Blender 4.2 LTS and 5.x (CI runs 4.2).
"""
import contextlib
import io
import json
import os
import queue
import socket
import sys
import threading
import traceback

import bpy

# Blender does not always put this script's directory on sys.path. Ping still
# succeeds if a sibling import fails, because that import is inside try/except.
# execute_code must find scene_modules.py beside this file.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

HOST = "127.0.0.1"
TOKEN = os.environ.get("BLENDER_BRIDGE_TOKEN") or None
_JOBS = queue.Queue()
_STATE = {"server": None}


def _port_from_argv(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    for i, a in enumerate(rest):
        if a == "--port" and i + 1 < len(rest):
            return int(rest[i + 1])
        if a.isdigit():
            return int(a)
    return int(os.environ.get("BL_PORT", "9876"))


def _read_json(conn, limit=64 << 20):
    buf = b""
    while len(buf) < limit:
        chunk = conn.recv(1 << 20)
        if not chunk:
            break
        buf += chunk
        try:
            return json.loads(buf.decode("utf-8"))
        except ValueError:
            continue
    return json.loads(buf.decode("utf-8")) if buf else None


def _window_context():
    """Run agent code with a window in the context (bpy.context.active_object, operators that need a screen):
    GUI timers have none, and headless Blender loses it after a file load (e.g. blender_client.py --reset)."""
    wm = bpy.context.window_manager
    if bpy.context.window is None and wm is not None and len(wm.windows):
        win = wm.windows[0]
        return bpy.context.temp_override(window=win, screen=win.screen)
    return contextlib.nullcontext()


def _claim_snapshot():
    """Blends already in the claimed building folder, so a refused save can delete only what it just wrote."""
    try:
        import session_guard
        import time
        claim = session_guard.claimed()
        directory = claim.get("dir")
        if not directory:
            return {}, set(), 0.0
        before = set()
        root = __import__("pathlib").Path(directory)
        if root.is_dir():
            for pattern in ("*.blend", "blends/*.blend"):
                for path in root.glob(pattern):
                    try:
                        before.add(str(path.resolve()))
                    except OSError:
                        pass
        return claim, before, time.time()
    except Exception:
        return {}, set(), 0.0


def _refuse_foreign_save(claim, before, started, out):
    """If this request wrote a blend of a scene that is not the claimed building, delete it and say why."""
    if not claim.get("dir"):
        return None
    try:
        import session_guard
        why = session_guard.refusal_now()
        if not why:
            return None
        removed = session_guard.undo_foreign_writes(claim["dir"], before, started)
    except Exception:
        return None
    if not removed:
        return None
    print(f"SAVE_REFUSED {why} removed {removed}", file=out)
    return why


def _execute(req):
    if TOKEN and req.get("token") != TOKEN:
        return {"status": "error", "message": "bad or missing token (BLENDER_BRIDGE_TOKEN is set)"}
    kind = req.get("type")
    if kind == "quit":
        return {"status": "success", "result": {"quit": bool(bpy.app.background)}}
    if kind == "ping":
        claim = {}
        try:
            import session_guard
            claim = session_guard.claimed()
        except Exception:
            pass
        return {"status": "success", "result": {"pong": True, "blender": bpy.app.version_string,
                                                "file": bpy.data.filepath, "claim": claim.get("id", "")}}
    if kind != "execute_code":
        return {"status": "error", "message": f"unknown request type {kind!r} (use execute_code or ping)"}
    code = (req.get("params") or {}).get("code", "")
    out = io.StringIO()
    exit_code = 0
    claim, before, started = _claim_snapshot()
    try:
        if _HERE not in sys.path:
            sys.path.insert(0, _HERE)
        import scene_modules
        scene_modules.purge_scene_modules()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), _window_context():
            try:
                exec(compile(code, "<bridge>", "exec"), {"__name__": "__main__", "bpy": bpy})
            except SystemExit as se:
                exit_code = se.code if isinstance(se.code, int) else (0 if se.code is None else 1)
                if not isinstance(se.code, (int, type(None))):
                    print(se.code)
    except Exception as exc:
        why = _refuse_foreign_save(claim, before, started, out)
        message = f"{exc.__class__.__name__}: {exc}"
        if why:
            message = f"refusing to save: {why}"
        return {"status": "error", "message": message, "traceback": traceback.format_exc(),
                "result": {"result": out.getvalue()}}
    why = _refuse_foreign_save(claim, before, started, out)
    if why:
        return {"status": "error", "message": f"refusing to save: {why}",
                "result": {"result": out.getvalue(), "exit_code": 1}}
    return {"status": "success", "result": {"executed": True, "result": out.getvalue(), "exit_code": exit_code}}


def _answer(conn, req):
    try:
        resp = _execute(req) if isinstance(req, dict) else {"status": "error", "message": "request is not a JSON object"}
        conn.sendall(json.dumps(resp).encode("utf-8"))
    except Exception as exc:  # client went away etc.
        print("[bridge] answer failed:", exc, file=sys.__stderr__)
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def _accept_loop(srv):
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            return                                   # server closed
        try:
            conn.settimeout(600)
            req = _read_json(conn)
        except Exception as exc:
            with contextlib.suppress(Exception):
                conn.sendall(json.dumps({"status": "error", "message": f"bad request: {exc}"}).encode("utf-8")); conn.close()
            continue
        _JOBS.put((conn, req))


def _timer():
    try:
        while True:
            conn, req = _JOBS.get_nowait()
            _answer(conn, req)
    except queue.Empty:
        pass
    return 0.05


def start(port):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((HOST, port))
    except OSError as exc:
        print(f"[bridge] cannot bind {HOST}:{port}: {exc} (another Blender or the blender-mcp add-on already uses it?)")
        raise
    srv.listen(8)
    _STATE["server"] = srv
    print(f"[bridge] listening on {HOST}:{port}  Blender {bpy.app.version_string}  token={'on' if TOKEN else 'off'}", flush=True)
    if bpy.app.background:                           # headless: no event loop -> serve on the main thread forever
        while True:
            conn, _ = srv.accept()
            try:
                conn.settimeout(600)
                req = _read_json(conn)
            except Exception as exc:
                with contextlib.suppress(Exception):
                    conn.sendall(json.dumps({"status": "error", "message": f"bad request: {exc}"}).encode("utf-8")); conn.close()
                continue
            _answer(conn, req)
            if isinstance(req, dict) and req.get("type") == "quit" and (not TOKEN or req.get("token") == TOKEN):
                srv.close()
                print("[bridge] quit", flush=True)
                return
    threading.Thread(target=_accept_loop, args=(srv,), daemon=True).start()
    bpy.app.timers.register(_timer, persistent=True)


if __name__ == "__main__":
    start(_port_from_argv(sys.argv))
