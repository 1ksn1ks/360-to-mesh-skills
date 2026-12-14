#!/usr/bin/env python3
"""LLM server circuit breaker: a dead endpoint pauses the worker and never marks buildings failed. Stdlib only.

    python tests/test_llm_breaker.py

A tiny /health server stands in for llama-server. The fake agent turns it off (as the kernel OOM killer did), then
either hangs (the watchdog must stop it) or exits at once (the post-run check must catch it). Either way the row goes
back to todo, and the worker stops instead of failing the rest of the queue.
"""
import json
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
RUNNER = SCRIPTS / "factory_runner.py"
sys.path.insert(0, str(SCRIPTS))
import factory_runner as fr  # noqa: E402

FAILS = []


def check(cond, msg):
    print(f"  {'ok  ' if cond else 'FAIL'}  {msg}", flush=True)
    if not cond:
        FAILS.append(msg)


class Health:
    """/health answers 200 unless the server is 'down'; /down?sec=N takes it down (for N seconds, or for good)."""

    def __init__(self):
        state = self.state = {"down_until": 0.0}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/down"):
                    sec = float(self.path.split("sec=")[1]) if "sec=" in self.path else 1e9
                    state["down_until"] = time.time() + sec
                    code = 200
                else:
                    code = 503 if time.time() < state["down_until"] else 200
                self.send_response(code)
                self.end_headers()
                self.wfile.write(b"{}")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def fake_agent(endpoint, mode, log_path):
    """mode hang: kill the server for good, then hang. mode quit:N: kill it for N seconds, then exit 1."""
    kind, _, sec = mode.partition(":")
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write("START\n")
    urllib.request.urlopen(endpoint + ("/down" if kind == "hang" else f"/down?sec={sec}"), timeout=5).read()
    if kind == "hang":
        time.sleep(60)
        return 0
    return 1


def make_scene(tmp, endpoint, mode, n=4, **extra):
    (tmp / "wiki").mkdir(parents=True)
    rows = "\n".join(f"| B{i:02d} | house {i} | 5 | todo |" for i in range(1, n + 1))
    (tmp / "wiki" / "index.md").write_text("| id | name | photos | status |\n|---|---|---|---|\n" + rows + "\n",
                                           encoding="utf-8")
    cfg = {"scene_root": ".", "timeout_sec": 120, "repair_timeout_sec": 60, "claim_ttl_sec": 30,
           "llm_watch_sec": 1, "llm_down_grace_sec": 1, "llm_wait_max_sec": 3, "llm_breaker_trips": 2,
           "command": [sys.executable, str(Path(__file__).resolve()), "--fake-agent", "{llm_endpoint}", mode,
                       str(tmp / "agents.log")],
           "workers": [{"id": 0, "tmp_dir": str(tmp / "tmp_w0"), "llm_endpoint": endpoint}]}
    cfg.update(extra)
    (tmp / "factory.config.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")


def run(tmp):
    t0 = time.time()
    proc = subprocess.run([sys.executable, str(RUNNER), "--config", str(tmp / "factory.config.json")],
                          capture_output=True, text=True, timeout=300, cwd=str(tmp))
    return proc, time.time() - t0


def statuses(tmp):
    return {r["id"]: r["status"] for r in fr.Queue(tmp / "wiki" / "index.md").rows()}


def test_hung_agent_is_stopped(base):
    print("1. server dies, agent hangs: watchdog stops it, row back to todo, worker stops")
    health = Health()
    try:
        tmp = base / "hang"
        make_scene(tmp, health.url, "hang")
        proc, sec = run(tmp)
        out = proc.stdout + proc.stderr
        st = statuses(tmp)
        check(proc.returncode == 0, f"runner exits 0 ({proc.returncode})")
        check(sec < 60, f"the hung agent was stopped by the watchdog, not the 120 s timeout ({sec:.0f} s)")
        check(all(s == "todo" for s in st.values()), f"no row marked failed: {st}")
        check((tmp / "agents.log").read_text().count("START") == 1, "only one building was started")
        check("stopping the agent" in out and "still down" in out, "watchdog and pause were logged")
        check(not (tmp / "wiki" / "b01" / "FAILURE.md").exists(), "no FAILURE.md for an infra stop")
        if FAILS:
            print(out[-3000:])
    finally:
        health.close()


def test_breaker_trips_after_repeats(base):
    print("2. agent exits as the server dies, twice: rows back to todo, breaker stops the worker")
    health = Health()
    try:
        tmp = base / "quit"
        make_scene(tmp, health.url, "quit:1.5", llm_wait_max_sec=30)
        proc, _sec = run(tmp)
        out = proc.stdout + proc.stderr
        st = statuses(tmp)
        check(proc.returncode == 0, f"runner exits 0 ({proc.returncode})")
        check(all(s == "todo" for s in st.values()), f"no row marked failed: {st}")
        check((tmp / "agents.log").read_text().count("START") == 2, "the worker paused, resumed once, then stopped")
        check("is back after" in out, "the worker waited for the server to come back")
        check("circuit breaker" in out, "breaker logged")
        if FAILS:
            print(out[-3000:])
    finally:
        health.close()


def test_wait_for_llm_unit():
    print("3. wait_for_llm: healthy passes at once, down gives up after llm_wait_max_sec, no endpoint is not checked")
    health = Health()
    try:
        worker = {"id": 0, "llm_endpoint": health.url}
        cfg = {"llm_health_path": "/health", "llm_wait_max_sec": 10}
        check(fr.wait_for_llm(cfg, worker), "healthy endpoint")
        urllib.request.urlopen(health.url + "/down", timeout=5).read()
        clock = {"t": 0.0}
        ok = fr.wait_for_llm(cfg, worker, sleep=lambda s: clock.__setitem__("t", clock["t"] + s), clock=lambda: clock["t"])
        check(not ok and clock["t"] >= 10, f"down endpoint gives up after the limit ({clock['t']:.0f} s)")
        check(fr.wait_for_llm(dict(cfg, _health_check=False), worker), "--no-health-check skips the wait")
        check(fr.wait_for_llm(cfg, {"id": 1, "llm_endpoint": None}), "cloud worker (no endpoint) is not checked")
    finally:
        health.close()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--fake-agent":
        return fake_agent(*sys.argv[2:5])
    with tempfile.TemporaryDirectory(prefix="breaker_") as tmp:
        base = Path(tmp)
        test_wait_for_llm_unit()
        test_hung_agent_is_stopped(base)
        test_breaker_trips_after_repeats(base)
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
