#!/usr/bin/env python3
"""Swarm-safety tests for the per-building leases in factory_runner.py (stdlib only; Windows + Linux).

    python tests/test_claims.py            # all tests, exit 0 = pass

1. stale-lease rules: dead pid, expired heartbeat, other host, half-written file, live lease, manual claim CLI
2. raw race: 8 processes grab leases on 24 folders at the same instant -> every folder won exactly once
3. factory: two factory_runner.py processes (2 workers each) on ONE queue, normal mode and --pass2,
   with a fake agent -> zero duplicate building ids, no two agents ever in one folder, no leases left behind
4. crash: a runner killed mid-build leaves RUNNING + a dead lease; the next runner recovers that building
5. signals: SIGINT and SIGTERM stop the runner, SIGHUP does not (nohup)
"""
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
RUNNER = SCRIPTS / "factory_runner.py"
sys.path.insert(0, str(SCRIPTS))
import factory_runner as fr  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)
    if not cond:
        FAILS.append(msg)


# ----------------------------------------------------------------------------- helpers run in child processes
def fake_agent(bdir, log_path):
    """Stands in for an agent CLI: marks the folder busy with O_EXCL; a second agent in the same folder = CONFLICT."""
    busy = Path(bdir) / ".busy"
    try:
        fd = os.open(str(busy), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        mine = True
    except FileExistsError:
        mine = False
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(f"{'START' if mine else 'CONFLICT'} {Path(bdir).name} {os.getpid()}\n")
    time.sleep(random.uniform(0.2, 0.6))
    if mine:
        os.remove(busy)
    return 0


def race_child(dirs_file, go_file, out_file):
    dirs = json.loads(Path(dirs_file).read_text())
    random.shuffle(dirs)
    while not Path(go_file).exists():
        time.sleep(0.005)
    won = []
    for d in dirs:
        lease = fr.try_claim(d, f"race{os.getpid()}", 60, heartbeat=False)
        if lease:
            won.append(d)
    Path(out_file).write_text(json.dumps(won))
    time.sleep(3.0)                                         # hold everything until all children are done
    fr.release_all()
    return 0


# ----------------------------------------------------------------------------- 1. stale rules
def write_claim(bdir, **kw):
    bdir.mkdir(parents=True, exist_ok=True)
    info = {"building": bdir.name, "worker": "Wx", "pid": os.getpid(), "host": fr.HOST, "started_at": fr.now_iso(),
            "heartbeat_at": fr.now_iso(), "ttl_sec": 60, "mode": "queue", "agent_pid": None, "token": "t" + bdir.name}
    info.update(kw)
    (bdir / fr.CLAIM_FILE).write_text(json.dumps(info), encoding="utf-8")


def test_stale_rules(tmp):
    print("1. stale-lease rules")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    old = "2000-01-01T00:00:00+00:00"
    write_claim(tmp / "live")
    check(fr.claim_state(tmp / "live")[1] == "live", "own pid + fresh heartbeat = live")
    check(fr.try_claim(tmp / "live", "W9", 60, heartbeat=False) is None, "a live lease cannot be taken")
    write_claim(tmp / "deadpid", pid=dead.pid)
    check(fr.claim_state(tmp / "deadpid")[1] == "stale", "dead runner pid on this host = stale")
    lease = fr.try_claim(tmp / "deadpid", "W9", 60, heartbeat=False)
    check(lease is not None and lease.info["worker"] == "W9", "stale lease (dead pid) is recovered")
    lease.release()
    check(not (tmp / "deadpid" / fr.CLAIM_FILE).exists(), "release removes the lease file")
    write_claim(tmp / "oldbeat", heartbeat_at=old)
    check(fr.claim_state(tmp / "oldbeat")[1] == "stale", "live pid but heartbeat older than ttl = stale")
    write_claim(tmp / "agent", pid=dead.pid, heartbeat_at=old, agent_pid=os.getpid())
    check(fr.claim_state(tmp / "agent")[1] == "live", "runner dead but its agent alive = live (orphan agent still works)")
    write_claim(tmp / "other", host="some-other-host", pid=dead.pid)
    check(fr.claim_state(tmp / "other")[1] == "live", "other host, fresh heartbeat = live (pid not checked)")
    write_claim(tmp / "other_old", host="some-other-host", heartbeat_at=old)
    check(fr.claim_state(tmp / "other_old")[1] == "stale", "other host, expired heartbeat = stale")
    (tmp / "half").mkdir()
    (tmp / "half" / fr.CLAIM_FILE).write_text("", encoding="utf-8")
    check(fr.claim_state(tmp / "half")[1] == "live", "empty lease file younger than 30 s = being written = live")
    t = time.time() - 120
    os.utime(tmp / "half" / fr.CLAIM_FILE, (t, t))
    check(fr.claim_state(tmp / "half")[1] == "stale", "empty lease file older than 30 s = stale")
    # manual CLI
    cli = [sys.executable, str(RUNNER)]
    m = tmp / "manual"
    r1 = subprocess.run(cli + ["--claim", str(m), "--owner", "alice", "--ttl", "600"], capture_output=True, text=True)
    r2 = subprocess.run(cli + ["--claim", str(m), "--owner", "bob"], capture_output=True, text=True)
    r3 = subprocess.run(cli + ["--claim-status", str(m)], capture_output=True, text=True)
    r4 = subprocess.run(cli + ["--claim", str(m), "--owner", "alice"], capture_output=True, text=True)
    r5 = subprocess.run(cli + ["--release", str(m), "--owner", "bob"], capture_output=True, text=True)
    r6 = subprocess.run(cli + ["--release", str(m), "--owner", "alice"], capture_output=True, text=True)
    r7 = subprocess.run(cli + ["--claim-status", str(m)], capture_output=True, text=True)
    check((r1.returncode, r2.returncode, r3.returncode, r4.returncode, r5.returncode, r6.returncode, r7.returncode)
          == (0, 3, 3, 0, 3, 0, 0), "manual --claim / --claim-status / renew / --release exit codes "
          f"{(r1.returncode, r2.returncode, r3.returncode, r4.returncode, r5.returncode, r6.returncode, r7.returncode)}")


# ----------------------------------------------------------------------------- 2. raw race
def test_raw_race(tmp, procs=8, n=24):
    print(f"2. raw race: {procs} processes x {n} folders")
    tmp.mkdir(parents=True, exist_ok=True)
    dirs = [str(tmp / f"r{i:02d}") for i in range(n)]
    (tmp / "dirs.json").write_text(json.dumps(dirs))
    go = tmp / "go"
    kids = [subprocess.Popen([sys.executable, __file__, "--race-child", str(tmp / "dirs.json"), str(go), str(tmp / f"won{k}.json")])
            for k in range(procs)]
    time.sleep(1.5)                                         # let every child start and wait on the go file
    go.write_text("go")
    for k in kids:
        k.wait(timeout=120)
    won = [d for k in range(procs) for d in json.loads((tmp / f"won{k}.json").read_text())]
    check(len(won) == len(set(won)), f"no folder won twice ({len(won)} wins)")
    check(set(won) == set(dirs), f"every folder won once ({len(set(won))}/{n})")
    check(not any((Path(d) / fr.CLAIM_FILE).exists() for d in dirs), "all leases released")


# ----------------------------------------------------------------------------- 3 + 4. factory runners
def make_scene(tmp, n, status, with_dirs):
    scene = tmp
    (scene / "wiki").mkdir(parents=True, exist_ok=True)
    rows = "\n".join(f"| B{i:02d} | house {i} | 5 | {status} |" for i in range(1, n + 1))
    (scene / "wiki" / "index.md").write_text("# queue\n\n| id | name | photos | status |\n|---|---|---|---|\n" + rows + "\n",
                                              encoding="utf-8")
    if with_dirs:
        for i in range(1, n + 1):
            (scene / "wiki" / f"b{i:02d}" / "qa").mkdir(parents=True, exist_ok=True)
    agent_log = scene / "agents.log"
    cfg = {"scene_root": ".", "timeout_sec": 60, "repair_timeout_sec": 60, "claim_ttl_sec": 30,
           "command": [sys.executable, str(Path(__file__).resolve()), "--fake-agent", "{building_dir}", str(agent_log)],
           "workers": [{"id": 0, "tmp_dir": str(scene / "tmp_w0")}, {"id": 1, "tmp_dir": str(scene / "tmp_w1")}]}
    (scene / "factory.config.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    return scene, agent_log


def runner(scene, *extra, out=None):
    return subprocess.Popen([sys.executable, str(RUNNER), "--config", str(scene / "factory.config.json"), *extra],
                            stdout=open(out, "w", encoding="utf-8"), stderr=subprocess.STDOUT, cwd=str(scene))


def started(text, tag):
    return re.findall(rf"starting {tag} (B\d+)", text)


def test_factory(tmp, pass2, n=12):
    mode = "--pass2" if pass2 else "normal"
    print(f"3. two runners on one queue, {mode}: {n} buildings, 2 x 2 workers")
    scene, agent_log = make_scene(tmp, n, "IN PROGRESS" if pass2 else "todo", with_dirs=pass2)
    extra = ["--pass2"] if pass2 else []
    a = runner(scene, *extra, out=scene / "runA.log")
    b = runner(scene, *extra, out=scene / "runB.log")
    a.wait(timeout=600)
    b.wait(timeout=600)
    text = (scene / "runA.log").read_text(encoding="utf-8") + (scene / "runB.log").read_text(encoding="utf-8")
    ids = started(text, "P2" if pass2 else "P1")
    want = {f"B{i:02d}" for i in range(1, n + 1)}
    dup = sorted({i for i in ids if ids.count(i) > 1})
    check(a.returncode == 0 and b.returncode == 0, f"both runners exit 0 ({a.returncode}, {b.returncode})")
    check(not dup, f"zero duplicate building ids ({len(ids)} starts; duplicates: {dup or 'none'})")
    check(set(ids) == want, f"every building processed ({len(set(ids))}/{n})")
    check(len(set(started((scene / "runA.log").read_text(encoding="utf-8"), "P[12]"))) > 0
          and len(set(started((scene / "runB.log").read_text(encoding="utf-8"), "P[12]"))) > 0,
          "both runners took work (the race really happened)")
    alog = agent_log.read_text(encoding="utf-8") if agent_log.exists() else ""
    check("CONFLICT" not in alog, "no two agents ever in one building folder")
    left = list((scene / "wiki").rglob(fr.CLAIM_FILE)) + list((scene / "wiki").rglob(fr.CLAIM_FILE + ".lock"))
    check(not left, f"no lease files left ({[str(p) for p in left]})")
    q = (scene / "wiki" / "index.md").read_text(encoding="utf-8")
    final = re.findall(r"\| (NEEDS_REVIEW[^|]*)\|", q)
    check(len(final) == n and all(("pass2" in s) == pass2 for s in final), f"all {n} rows ended NEEDS_REVIEW"
          + (" pass2" if pass2 else ""))
    if pass2:
        c = runner(scene, "--pass2", out=scene / "runC.log")
        c.wait(timeout=300)
        again = started((scene / "runC.log").read_text(encoding="utf-8"), "P2")
        check(not again, f"a second --pass2 run does not redo buildings that already had their pass 2 ({again})")
    if not FAILS:
        return
    for f in ("runA.log", "runB.log"):
        print(f"---- {f} (tail)\n" + "\n".join((scene / f).read_text(encoding="utf-8").splitlines()[-40:]))


def test_crash(tmp):
    print("4. crash recovery: kill a runner mid-build, the next one recovers the building")
    scene, agent_log = make_scene(tmp, 1, "todo", with_dirs=False)
    cfg = json.loads((scene / "factory.config.json").read_text())
    cfg["workers"] = cfg["workers"][:1]
    (scene / "factory.config.json").write_text(json.dumps(cfg))
    a = runner(scene, out=scene / "crashA.log")
    claim = scene / "wiki" / "b01" / fr.CLAIM_FILE
    t0 = time.time()
    while time.time() - t0 < 60 and not (claim.exists() and (fr.claim_state(claim.parent)[0] or {}).get("agent_pid")):
        time.sleep(0.05)
    check(claim.exists(), "lease created while the agent runs")
    a.kill()                                                # SIGKILL / TerminateProcess: no cleanup at all
    a.wait()
    check(claim.exists(), "a killed runner leaves its lease behind")
    q = (scene / "wiki" / "index.md").read_text(encoding="utf-8")
    check("RUNNING" in q, "... and its RUNNING row")
    t0 = time.time()
    while time.time() - t0 < 30 and fr.claim_state(claim.parent)[1] == "live":
        time.sleep(0.1)                                     # the orphaned agent finishes, then the lease is stale
    check(fr.claim_state(claim.parent)[1] == "stale", "lease turns stale once runner and agent are gone")
    b = runner(scene, out=scene / "crashB.log")
    b.wait(timeout=300)
    text = (scene / "crashB.log").read_text(encoding="utf-8")
    check("recovered stale claim on b01" in text and "recovering" in text and started(text, "P1") == ["B01"],
          "next runner recovers the stale lease and rebuilds B01")
    check(not claim.exists(), "lease released after the recovered run")


def test_sighup_is_ignored():
    """Known-bad: SIGHUP was a stop signal, so `nohup factory_runner.py &` ended with exit 129 when the terminal closed."""
    if not hasattr(signal, "SIGHUP"):
        return
    print("signals")
    before = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}

    def handler(signum, frame):
        return None
    try:
        fr.install_stop_signals(handler)
        check(signal.getsignal(signal.SIGHUP) == signal.SIG_IGN, "SIGHUP is ignored")
        check(signal.getsignal(signal.SIGINT) is handler and signal.getsignal(signal.SIGTERM) is handler,
              "SIGINT and SIGTERM stop the runner")
    finally:
        for sig, old in before.items():
            signal.signal(sig, old)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--fake-agent":
        return fake_agent(sys.argv[2], sys.argv[3])
    if len(sys.argv) > 1 and sys.argv[1] == "--race-child":
        return race_child(*sys.argv[2:5])
    base = Path(tempfile.mkdtemp(prefix="claims_"))
    try:
        test_sighup_is_ignored()
        test_stale_rules(base / "stale")
        test_raw_race(base / "race")
        test_factory(base / "normal", pass2=False)
        test_factory(base / "pass2", pass2=True)
        test_crash(base / "crash")
    finally:
        fr.release_all()
        shutil.rmtree(base, ignore_errors=True)
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
