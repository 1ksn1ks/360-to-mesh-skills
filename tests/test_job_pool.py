#!/usr/bin/env python3
"""Universal job pool: simulated swarms of 1, 8, 64 and 1000 identical workers, plus 8 real processes.

    python tests/test_job_pool.py [--sizes 1,8,64,1000]

Each run: a job graph with dependencies (needs), shared write sets (writes), background jobs and short fake work.
Some workers are killed mid-job (no release, no more heartbeats), as a crashed process would be. Printed and
checked per run: every job done; each job completed exactly once and never ran twice at the same time; no two
jobs with overlapping writes ran at the same time; killed workers' jobs came back after their lease ran out and
finished; idle while claimable work existed (share of worker samples) stays near 0 (under 0.10: an idle worker
wakes within poll_min of a pool change). A registered kind needs no
scheduler change; fencing tokens stop a worker that lost its lease from finishing the job; expired leases count
attempts and fail the job at max_attempts. The process run uses the real CLI worker with --exit-when-done and kills
2 of 8 processes.
"""
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import job_pool as jp  # noqa: E402


class Killed(BaseException):
    """a worker dying mid-job: not an Exception, so the worker neither catches it nor releases the job."""


def sim_job(job, ctx):
    sim = jp._SIM
    t0 = time.time()
    rec = {"job": job["id"], "worker": ctx["worker"], "t0": t0, "writes": job["writes"], "done": False}
    with sim["lock"]:
        sim["log"].append(rec)
    if ctx["worker"] in sim["kill"] and t0 > sim["kill_after"]:
        time.sleep(float(job["args"]["seconds"]) / 2)
        rec["t1"] = time.time()
        with sim["lock"]:
            sim["killed"].append(job["id"])
            sim["kill"].discard(ctx["worker"])
        raise Killed()
    time.sleep(float(job["args"]["seconds"]))
    rec["t1"], rec["done"] = time.time(), True
    return {"ok": True}


def make_jobs(n, rng):
    rows = []
    groups = max(2, n // 4)
    for i in range(n):
        r = {"id": f"j{i:05d}", "kind": "sim", "args": {"seconds": rng.uniform(0.005, 0.03)},
             "writes": [f"wiki/b{rng.randrange(groups):04d}"] if rng.random() < 0.7 else []}
        if i and rng.random() < 0.2:
            r["needs"] = [f"j{rng.randrange(i):05d}"]
        if rng.random() < 0.1:
            r["priority"] = jp.BACKGROUND_PRIORITY
        rows.append(r)
    return rows


def simulate(n_workers, seed=0, ttl=None):
    rng = random.Random(seed)
    ttl = ttl or max(0.5, 0.01 * n_workers)       # the lease must outlast one lock round over the whole swarm
    n_jobs = min(1500, max(60, 2 * n_workers))
    with tempfile.TemporaryDirectory() as pool:
        Path(pool, "kinds.json").write_text(json.dumps({"sim": {"call": "test_job_pool:sim_job",
                                                                "resources": {"cpu": 1}}}))
        jp.add_jobs(pool, make_jobs(n_jobs, rng))
        ids = [f"w{i:04d}" for i in range(n_workers)]
        kill = set(rng.sample(ids, max(1, n_workers // 20))) if n_workers >= 8 else set()
        jp._SIM = {"lock": threading.Lock(), "log": [], "kill": set(kill), "killed": [], "kill_after": time.time() + 0.05}
        state = {w: "start" for w in ids}
        stop = threading.Event()

        def run(w):
            def idle():
                state[w] = "idle"
            try:
                jp.worker(pool, w, {"cpu": 1}, ttl=ttl, exit_when_done=True, poll_min=0.01, poll_max=0.2,
                          stop=stop, on_idle=idle, log=lambda *a: None)
            except Killed:
                pass
            state[w] = "gone"

        samples = []

        def sampler():
            while not stop.is_set():
                st = jp.load(pool)
                c = len(jp.claimable(st, {"cpu": 1}))
                alive = [w for w, s in state.items() if s != "gone"]
                idle = sum(1 for w in alive if state[w] == "idle")
                samples.append((min(idle, c), len(alive)))
                time.sleep(0.05)
        t0 = time.time()
        threads = [threading.Thread(target=run, args=(w,), daemon=True) for w in ids]
        orig_claim = jp.claim

        def claim(pool_, owner, offers, ttl_):
            j = orig_claim(pool_, owner, offers, ttl_)
            if j is not None:
                state[owner] = "busy"
            return j
        jp.claim = claim
        sm = threading.Thread(target=sampler, daemon=True)
        sm.start()
        for t in threads:
            t.start()
        deadline = time.time() + 600
        while any(t.is_alive() for t in threads) and time.time() < deadline:
            st = jp.load(pool)
            if all(j["status"] in ("done", "failed") for j in st["jobs"].values()):
                break
            time.sleep(0.05)
        stop.set()
        for t in threads:
            t.join(5)
        jp.claim = orig_claim
        makespan = time.time() - t0
        st = jp.load(pool)
        log = jp._SIM["log"]
    done = [r for r in log if r["done"]]
    per_job = {}
    for r in done:
        per_job[r["job"]] = per_job.get(r["job"], 0) + 1
    by_job = {}
    for r in log:
        by_job.setdefault(r["job"], []).append(r)
    overlap_same = sum(1 for rs in by_job.values() for a in rs for b in rs
                       if a is not b and a["t0"] < b.get("t1", 1e18) and b["t0"] < a.get("t1", 1e18)) // 2
    ivals = sorted((r for r in log if r["writes"]), key=lambda r: r["t0"])
    writers = 0
    for i, a in enumerate(ivals):
        for b in ivals[i + 1:]:
            if b["t0"] >= a.get("t1", 1e18):
                break
            if any(jp.overlaps(x, y) for x in a["writes"] for y in b["writes"]):
                writers += 1
    idle_work = sum(s[0] for s in samples) / max(1, sum(s[1] for s in samples))
    n = jp.summary(st)
    killed = jp._SIM["killed"]
    res = {"workers": n_workers, "jobs": n_jobs, "done": n["done"], "failed": n["failed"],
           "double_completions": sum(1 for v in per_job.values() if v > 1),
           "missing_completions": n_jobs - len(per_job), "same_job_overlaps": overlap_same,
           "concurrent_writers": writers, "killed_workers": len(killed),
           "killed_jobs_finished": sum(1 for k in killed if st["jobs"][k]["status"] == "done"),
           "idle_while_work": round(idle_work, 4), "makespan_s": round(makespan, 2)}
    print("   ", json.dumps(res), flush=True)
    _annotate("notice", f"swarm {n_workers}", json.dumps(res))
    return res


def test_swarms():
    sizes = [1, 8, 64, 1000]
    if "--sizes" in sys.argv:
        sizes = [int(x) for x in sys.argv[sys.argv.index("--sizes") + 1].split(",")]
    seeds = [0]
    if "--seeds" in sys.argv:
        seeds = [int(x) for x in sys.argv[sys.argv.index("--seeds") + 1].split(",")]
    for n, seed in [(n, s) for n in sizes for s in seeds]:
        r = simulate(n, seed=seed)
        assert r["done"] == r["jobs"] and r["failed"] == 0, r
        assert r["double_completions"] == 0 and r["missing_completions"] == 0 and r["same_job_overlaps"] == 0, r
        assert r["concurrent_writers"] == 0, r
        assert r["killed_jobs_finished"] == r["killed_workers"], r
        if n >= 8:
            assert r["killed_workers"] >= 1, r
        assert r["idle_while_work"] < 0.10, r


def test_fencing_expiry_and_registry():
    with tempfile.TemporaryDirectory() as pool:
        jp.add_jobs(pool, [{"id": "a", "kind": "sleep", "max_attempts": 2, "writes": ["wiki/b01"]},
                           {"id": "b", "kind": "sleep", "writes": ["wiki/b01/qa"]},
                           {"id": "c", "kind": "sleep", "needs": ["a"]}])
        j1 = jp.claim(pool, "w1", {"cpu": 1}, ttl=0.1)
        assert j1["id"] == "a"
        assert jp.claim(pool, "w2", {"cpu": 1}, ttl=0.1) is None        # b writes inside a's folder; c needs a
        time.sleep(0.15)
        j2 = jp.claim(pool, "w2", {"cpu": 1}, ttl=5)                    # a expired: back to ready, attempt 2
        assert j2["id"] == "a" and j2["attempts"] == 2, j2
        assert not jp.heartbeat(pool, "a", j1["lease"]["token"], 5)      # the old holder is fenced off
        assert not jp.release(pool, "a", j1["lease"]["token"], True)
        assert jp.release(pool, "a", j2["lease"]["token"], False)        # 2nd failure = max_attempts
        assert jp.load(pool)["jobs"]["a"]["status"] == "failed"
        jp.requeue(pool, "a")
        assert jp.load(pool)["jobs"]["a"]["status"] == "ready"
        try:
            jp.add_jobs(pool, [{"id": "x", "kind": "no.such.kind"}])
            raise AssertionError("unknown kind accepted")
        except ValueError:
            pass
        Path(pool, "kinds.json").write_text(json.dumps({"demo.kind": {"call": "job_pool:_sleep_job",
                                                                      "resources": {"gpu": 1}}}))
        jp.add_jobs(pool, [{"id": "g", "kind": "demo.kind", "args": {"seconds": 0}}])   # new kind: no code change
        assert jp.claim(pool, "cpu-only", {"cpu": 1}, ttl=5)["id"] != "g"
        assert any(j["id"] == "g" for j in jp.claimable(jp.load(pool), {"gpu": 1}))
        rows = jp.plan({"once": [{"id": "terrain", "kind": "sleep"}],
                        "per_item": [{"id": "card:{item}", "kind": "sleep", "writes": ["wiki/{item}"]},
                                     {"id": "build:{item}", "kind": "sleep", "needs": ["card:{item}", "terrain"]}]},
                       ["b01", "b02"])
        assert [r["id"] for r in rows] == ["terrain", "card:b01", "build:b01", "card:b02", "build:b02"]
        assert rows[2]["needs"] == ["card:b01", "terrain"] and rows[3]["writes"] == ["wiki/b02"]


# ----------------------------------------------------------------------------- known-bad cases
# Real failures of the first pool (docs/research/job-claim-locking.md, section 4). Each must stay caught.

def test_known_bad_renewal_and_release_never_wait_for_the_pool_lock():
    """1000-worker failure: heartbeats queued behind the pool lock for longer than the lease, the job ran twice.
    Rule: renewing and releasing a lease never wait for the pool lock."""
    with tempfile.TemporaryDirectory() as pool:
        jp.add_jobs(pool, [{"id": "long", "kind": "sleep"}, {"id": "other", "kind": "sleep"}])
        j = jp.claim(pool, "w1", {"cpu": 1}, ttl=0.3)
        assert j["id"] == "long", j
        held, out = threading.Event(), {}

        def hold():
            with jp.PoolLock(pool):
                held.set()
                time.sleep(1.2)                                         # four leases long
        t = threading.Thread(target=hold)
        t.start()
        held.wait(5)
        while t.is_alive():                                             # renew every 0.1 s through the whole hold
            t0 = time.time()
            out.setdefault("beat", []).append((jp.heartbeat(pool, "long", j["lease"]["token"], 0.3), time.time() - t0))
            time.sleep(0.1)
        t.join()
        assert jp.heartbeat(pool, "long", j["lease"]["token"], 0.3)
        assert all(ok for ok, _ in out["beat"]), out
        assert max(dt for _, dt in out["beat"]) < 0.25, f"heartbeat waited for the pool lock: {out}"
        j2 = jp.claim(pool, "w2", {"cpu": 1}, ttl=5)                    # sweeps: the renewed lease is alive
        assert j2 is not None and j2["id"] == "other", j2
        assert jp.load(pool)["jobs"]["long"]["status"] == "running"
        with jp.PoolLock(pool):                                         # release while another holds the lock
            t0 = time.time()
            ok = jp.release(pool, "long", j["lease"]["token"], True, {"n": 1})
            assert ok and time.time() - t0 < 0.25, (ok, time.time() - t0)
        assert jp.load(pool)["jobs"]["long"]["status"] == "done"


def test_known_bad_open_readers_never_block_a_write():
    """WinError 5: a reader held the pool file open and os.replace failed. Rule: any program may hold any pool file
    open (a plain open(), no share-delete) while workers claim, renew and release."""
    with tempfile.TemporaryDirectory() as pool:
        jp.add_jobs(pool, [{"id": f"r{i}", "kind": "sleep"} for i in range(6)])
        handles, seen = [], set()

        def hold_all():
            for root, _, files in os.walk(pool):
                if os.path.basename(root) == "tmp":
                    continue
                for f in files:
                    p = os.path.join(root, f)
                    if p not in seen:
                        try:
                            handles.append(open(p, "rb"))
                            seen.add(p)
                        except OSError:
                            pass
        try:
            hold_all()
            for i in range(6):
                j = jp.claim(pool, f"w{i}", {"cpu": 1}, ttl=5)
                assert j is not None, i
                hold_all()
                assert jp.heartbeat(pool, j["id"], j["lease"]["token"], 5)
                hold_all()
                assert jp.release(pool, j["id"], j["lease"]["token"], i % 2 == 0, {"i": i})
                hold_all()
            n = jp.summary(jp.load(pool))
            assert n["done"] == 3 and n["ready"] == 3, n
            assert len(handles) > 10, len(handles)
        finally:
            for fh in handles:
                fh.close()


HOLDER = ("import sys, time\nsys.path.insert(0, sys.argv[1])\nimport job_pool as jp\n"
          "with jp.PoolLock(sys.argv[2]):\n    print('held', flush=True)\n    time.sleep(float(sys.argv[3]))\n")


def test_known_bad_lock_is_never_stolen_and_dies_with_its_holder():
    """Lost log lines on Windows: an O_EXCL lock file older than a stale limit was deleted while its holder lived.
    Rule: a slow holder keeps the lock; a killed holder frees it at once, with no timer."""
    with tempfile.TemporaryDirectory() as pool:
        p = subprocess.Popen([sys.executable, "-c", HOLDER, str(SCRIPTS), pool, "3"], stdout=subprocess.PIPE,
                             text=True, env=dict(os.environ, JOB_POOL_LOCK_STALE="0.5"))
        try:
            assert p.stdout.readline().strip() == "held"
            t0 = time.time()
            with jp.PoolLock(pool):
                waited = time.time() - t0
            assert waited > 2.0, f"took a lock another process held, after {waited:.2f} s"
        finally:
            p.wait(30)
        p = subprocess.Popen([sys.executable, "-c", HOLDER, str(SCRIPTS), pool, "120"], stdout=subprocess.PIPE,
                             text=True)
        try:
            assert p.stdout.readline().strip() == "held"
            p.kill()
            p.wait(30)
            t0 = time.time()
            with jp.PoolLock(pool):
                waited = time.time() - t0
            assert waited < 2.0, f"a killed holder kept the lock for {waited:.2f} s"
        finally:
            if p.poll() is None:
                p.kill()


def test_known_bad_one_completion_per_job():
    """1072 double completions. Rule: however many releases race, a job is recorded done exactly once, and a holder
    whose lease moved on cannot finish it."""
    with tempfile.TemporaryDirectory() as pool:
        jp.add_jobs(pool, [{"id": "once", "kind": "sleep"}, {"id": "race", "kind": "sleep"}])
        j1 = jp.claim(pool, "w1", {"cpu": 1}, ttl=0.05)
        assert j1["id"] == "once", j1
        time.sleep(0.2)
        j2 = jp.claim(pool, "w2", {"cpu": 1}, ttl=5)                    # w1's lease expired: attempt 2
        assert j2 and j2["id"] == "once" and j2["attempts"] == 2, j2
        assert jp.release(pool, "once", j2["lease"]["token"], True, {"by": "w2"})
        assert not jp.release(pool, "once", j1["lease"]["token"], True, {"by": "w1"})
        assert not jp.release(pool, "once", j2["lease"]["token"], True, {"by": "w2 again"})
        assert not jp.heartbeat(pool, "once", j2["lease"]["token"], 5)
        st = jp.load(pool, detail=True)
        assert st["jobs"]["once"]["status"] == "done" and st["jobs"]["once"]["result"] == {"by": "w2"}, st["jobs"]
        j3 = jp.claim(pool, "w3", {"cpu": 1}, ttl=5)
        assert j3["id"] == "race", j3
        wins, go = [], threading.Event()

        def finish(i):
            go.wait()
            wins.append(jp.release(pool, "race", j3["lease"]["token"], True, {"by": i}))
        ts = [threading.Thread(target=finish, args=(i,)) for i in range(16)]
        for t in ts:
            t.start()
        go.set()
        for t in ts:
            t.join()
        assert sum(wins) == 1, wins
        assert len(os.listdir(os.path.join(pool, "done"))) == 2


def test_real_processes():
    """8 CLI workers in separate processes; 2 are killed mid-run; every job still finishes exactly once."""
    with tempfile.TemporaryDirectory() as pool:
        logf = Path(pool, "runs.log")
        rows = [{"id": f"p{i:03d}", "kind": "sleep", "args": {"seconds": 0.15, "log": str(logf)},
                 "writes": [f"wiki/b{i % 12:02d}"]} for i in range(80)]
        jp.add_jobs(pool, rows)
        env = dict(os.environ, JOB_POOL_LOCK_STALE="2")
        procs = [subprocess.Popen([sys.executable, str(SCRIPTS / "job_pool.py"), "worker", "--pool", pool, "--id",
                                   f"proc{i}", "--ttl", "1.5", "--exit-when-done"], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(8)]
        time.sleep(1.0)
        for p in procs[:2]:
            p.kill()
        t0 = time.time()
        for p in procs[2:]:
            p.wait(timeout=180)
        st = jp.load(pool)
        n = jp.summary(st)
        runs = [ln.split() for ln in logf.read_text().splitlines()]
        runs = [r for r in runs if len(r) == 4]                        # a process killed mid-write leaves a torn line
        dead = {"proc0", "proc1"}
        per = {}
        for r in runs:
            if r[1] not in dead:                                       # completed by a live worker
                per[r[0]] = per.get(r[0], 0) + 1
        for r in runs:                                                 # done by a killed one before it could release:
            if r[1] in dead and r[0] not in per:                       # at-least-once, the job ran again (or not)
                per[r[0]] = 1
        retried = sum(1 for j in st["jobs"].values() if j["attempts"] > 1)
        print(f"    processes 8 (2 killed): done {n['done']}/80, completed twice {sum(v > 1 for v in per.values())}, "
              f"jobs retried after a kill {retried}, drained {time.time() - t0:.1f} s after the kills", flush=True)
        assert n["done"] == 80 and all(v == 1 for v in per.values()) and len(per) == 80, \
            (n, {k: v for k, v in per.items() if v != 1}, sorted(set(f"p{i:03d}" for i in range(80)) - set(per)))


def _annotate(level, title, msg):
    """GitHub Actions annotation: readable through the public checks API, unlike the run log."""
    if os.environ.get("GITHUB_ACTIONS"):
        msg = str(msg)[:1500].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{level} title={sys.platform} {title}::{msg}", flush=True)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        t0 = time.time()
        try:
            t()
            print("  ok   ", t.__name__, f"{time.time() - t0:.1f} s", flush=True)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            import traceback
            tb = traceback.format_exc()
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:800], flush=True)
            print(tb, flush=True)
            _annotate("error", t.__name__, f"{type(exc).__name__}: {str(exc)[:800]} after {time.time() - t0:.1f} s\n"
                                           + tb[-600:])
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.modules.setdefault("test_job_pool", sys.modules["__main__"])     # the "sim" kind imports this module
    sys.exit(main())
