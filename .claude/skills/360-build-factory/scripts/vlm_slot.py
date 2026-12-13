#!/usr/bin/env python3
"""vlm_slot.py - one in-flight request to the shared vision endpoint, highest priority first.

The factory's small judge card serves several jobs and only one generation at a time.
Priorities (lower number runs first):

    0  judge     the artifact gate (always)
    1  scout     facade openings on original frames
    2  photo     which parts each original frame shows
    3  reaudit   rolling re-judge of saved buildings

A lower tier writes its ticket, then takes the holder only when no better ticket exists.
When a better ticket appears during a request, the client shuts the socket down so a server
that cancels on disconnect (llama.cpp's server drops the slot when the HTTP connection
closes) can free the card. The judge then sends. This does not change what the judge asks
or how a verdict is scored.

Cross-process: tickets and the holder are files, so a worker's artifact_gate.py and the
runner's scout thread share one queue. Python 3.8+, stdlib only.
"""
import contextlib
import json
import os
import socket
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

JUDGE, SCOUT, PHOTO, REAUDIT = 0, 1, 2, 3
STALE_SEC = 300.0


class Preempted(Exception):
    """a higher-priority caller needs the endpoint; this request was dropped."""


class HttpStatus(Exception):
    def __init__(self, code, body):
        super().__init__(f"HTTP {code}")
        self.code = int(code)
        self.body = body if isinstance(body, (bytes, bytearray)) else str(body).encode("utf-8", errors="replace")


class Gone(Exception):
    """TCP failed before an HTTP status. The caller maps this to 'unreachable'."""


def _hostname():
    try:
        return socket.gethostname()
    except OSError:
        return ""


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            return ctypes.get_last_error() == 5
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(h))
        return bool(ok) and code.value == 259
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _age(path):
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return 0.0


class Slot:
    def __init__(self, directory):
        self.dir = Path(directory)
        self.tickets = self.dir / "tickets"
        self.holder = self.dir / "holder.json"

    def _live(self, info, path):
        if not isinstance(info, dict):
            return False
        if _age(path) > STALE_SEC:
            return False
        if info.get("host") == _hostname() and not _pid_alive(info.get("pid")):
            return False
        return True

    def _read(self, path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def reap(self):
        self.tickets.mkdir(parents=True, exist_ok=True)
        for path in list(self.tickets.glob("*.json")):
            if not self._live(self._read(path), path):
                try:
                    path.unlink()
                except OSError:
                    pass
        info = self._read(self.holder)
        if self.holder.is_file() and not self._live(info, self.holder):
            try:
                self.holder.unlink()
            except OSError:
                pass

    def better(self, priority, token=None):
        """True when a live ticket has a strictly better (lower) priority than `priority`."""
        self.tickets.mkdir(parents=True, exist_ok=True)
        for path in self.tickets.glob("*.json"):
            info = self._read(path)
            if not self._live(info, path):
                continue
            if token and info.get("token") == token:
                continue
            try:
                if int(info.get("priority")) < int(priority):
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def enter(self, priority):
        """Block until this process holds the endpoint. Returns the ticket token."""
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tickets.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        path = self.tickets / f"{int(priority):02d}_{time.time_ns()}_{os.getpid()}_{token}.json"
        path.write_text(json.dumps({"priority": int(priority), "pid": os.getpid(), "host": _hostname(),
                                    "token": token}), encoding="utf-8")
        while True:
            self.reap()
            if self._owns(token):
                return token
            if not self.better(priority, token):
                if self._try_hold(token, priority) and not self.better(priority, token) and self._owns(token):
                    return token
                self._drop_if_ours(token)
            time.sleep(0.02)

    def _try_hold(self, token, priority):
        try:
            fd = os.open(str(self.holder), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return False
        except OSError:
            return False
        try:
            os.write(fd, json.dumps({"priority": int(priority), "pid": os.getpid(), "host": _hostname(),
                                     "token": token}).encode("utf-8"))
        finally:
            os.close(fd)
        return True

    def _owns(self, token):
        info = self._read(self.holder)
        return isinstance(info, dict) and info.get("token") == token

    def _drop_if_ours(self, token):
        if self._owns(token):
            try:
                self.holder.unlink()
            except OSError:
                pass

    def leave(self, token):
        self._drop_if_ours(token)
        for path in self.tickets.glob(f"*_{token}.json"):
            try:
                path.unlink()
            except OSError:
                pass

    def preempted(self, token, priority):
        return self.better(priority, token)


class Hold:
    def __init__(self, slot, token, priority):
        self.slot, self.token, self.priority = slot, token, priority

    def preempted(self):
        return self.slot.preempted(self.token, self.priority)


@contextlib.contextmanager
def hold(directory, priority):
    slot = Slot(directory)
    token = slot.enter(priority)
    try:
        yield Hold(slot, token, priority)
    finally:
        slot.leave(token)


def higher_waiting(directory, priority):
    """True when a better-priority ticket is already waiting. Does not take the holder."""
    slot = Slot(directory)
    slot.reap()
    return slot.better(priority)


def call(directory, priority, fn):
    """Run fn(hold) while we own the endpoint. fn should stop when hold.preempted() is true."""
    with hold(directory, priority) as owned:
        if owned.preempted():
            raise Preempted()
        return fn(owned)


def post(directory, priority, url, data, headers, timeout):
    """POST `data` and return the response body. Raises Preempted, HttpStatus, Gone, TimeoutError."""
    def run(owned):
        return _http(url, data, headers, timeout, owned.preempted)
    return call(directory, priority, run)


def _http(url, data, headers, timeout, abort):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise Gone(f"unsupported URL scheme {parts.scheme!r}")
    host, port = parts.hostname, parts.port
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    path = parts.path or "/"
    if parts.query:
        path = path + "?" + parts.query
    if parts.scheme == "https":
        import http.client
        conn = http.client.HTTPSConnection(host, port, timeout=timeout)
    else:
        import http.client
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    stop = threading.Event()

    def watch():
        while not stop.wait(0.03):
            if abort():
                try:
                    sock = conn.sock
                    if sock is not None:
                        sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return

    try:
        conn.connect()
    except (TimeoutError, socket.timeout):
        raise TimeoutError(f"no answer within {timeout} s")
    except OSError as exc:
        raise Gone(str(exc))
    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        if abort():
            raise Preempted()
        conn.request("POST", path, body=data, headers=dict(headers))
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
    except Preempted:
        raise
    except (TimeoutError, socket.timeout):
        if abort():
            raise Preempted()
        raise TimeoutError(f"no answer within {timeout} s")
    except OSError as exc:
        if abort():
            raise Preempted()
        raise Gone(str(exc))
    finally:
        stop.set()
        try:
            conn.close()
        except OSError:
            pass
    if status >= 400:
        raise HttpStatus(status, raw)
    return raw
