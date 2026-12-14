#!/usr/bin/env python3
"""job_pool.py - one universal job pool: buildings, terrain, materials and checks are registered kinds of job.

Identical, stateless workers claim jobs atomically, heartbeat while they run and release them. Nothing is special-
cased by job kind: a kind is an entry in the registry (built-ins below plus <pool>/kinds.json), so adding a kind
needs no scheduler change. Python 3.8+, stdlib only. Research note: docs/research/job-claim-locking.md.

State is one SQLite table, <pool>/pool.db (Python's built-in sqlite3; SQLite is public domain), in WAL mode on a
LOCAL disk. Row: id, kind, args, needs [job ids that must be done first], writes [paths/keys the job writes: two jobs
whose writes overlap (equal, or one inside the other) never run at once], resources {cpu: 1, gpu: 1, blender: 1,
llm: 1 ...} (a worker takes a job only when its offers cover them), priority (lower runs first; background kinds
1000), max_attempts, attempts, status (queued | claimed | done | failed; the API reports queued as "ready" and
claimed as "running"), worker, token, expiry, heartbeat, result, created.

Every change is one short write transaction (BEGIN IMMEDIATE), so SQLite serialises them across threads and
processes, and a killed process's transaction rolls back and its lock goes with it:
  claim     expire claimed rows whose expiry passed (back to queued, or failed at max_attempts), pick the best queued
            job whose needs are done, whose writes overlap no claimed job and whose resources the worker offers, then
            UPDATE ... SET status='claimed' ... WHERE id=? AND status='queued' (exactly one claim per attempt)
  heartbeat UPDATE ... SET expiry=? WHERE id=? AND status='claimed' AND token=?
  release   UPDATE ... SET status='done' (or back to queued / failed) WHERE id=? AND status='claimed' AND token=?
            (exactly one completion; a worker that lost its lease matches no row: fencing, Kleppmann 2016)
Readers (looks, status, load) never block a writer in WAL mode. Threads of one process share one writer connection
and take turns first-come first-served, so a heartbeat never waits behind claims that arrived after it. Idle workers
look without writing and wake when PRAGMA data_version changes (poll_min .. poll_max). Low-priority background kinds
are claimed only when nothing more urgent is claimable, so idle capacity goes to them.

Not for network shares: SQLite's locking and WAL's shared memory need every process on the machine that holds the
disk (https://www.sqlite.org/wal.html, https://www.sqlite.org/useovernet.html). Workers on other machines use git
branch claims (execution-modes.md).

LLM workers take a list of OpenAI-compatible endpoints (--llm URL[,URL...] --model NAME): the first that answers
GET <url>/models is handed to the job as llm_base_url; no provider-specific code.

    python3 job_pool.py add    --pool P --kind K --id ID [--needs a,b] [--writes w1,w2] [--priority N] [--args JSON]
    python3 job_pool.py plan   --pool P --recipe recipe.json --items b01,b02         # job graph from a recipe
    python3 job_pool.py worker --pool P --id W1 [--offers cpu=1,gpu=1,blender=1] [--llm URL,URL --model M]
                               [--exit-when-done] [--ttl 900]
    python3 job_pool.py status --pool P [--watch 5]
    python3 job_pool.py requeue --pool P --id ID                                     # failed -> ready
"""
import argparse
import collections
import contextlib
import importlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
DB = "pool.db"
BACKGROUND_PRIORITY = 1000
BUSY_TIMEOUT_S = 60.0          # SQLite waits this long for the write lock before one retry round
API_STATUS = {"queued": "ready", "claimed": "running", "done": "done", "failed": "failed"}

# kind -> how it runs. "cmd": argv template ({arg} from the job's args, plus {skills} {pool} {worker} {job}
# {llm_base_url} {model}); "call": "module:function" called with (job, ctx) -> result dict.
KINDS = {
    "cmd": {"cmd": None, "resources": {"cpu": 1}},
    "sleep": {"call": "job_pool:_sleep_job", "resources": {"cpu": 1}},
    "building.card": {"cmd": ["python3", "{skills}/360-outline-fit/scripts/structure_card.py", "--cloud", "{cloud}",
                              "--box={box}", "--id", "{id}", "--out", "{out}"], "resources": {"cpu": 1}},
    "building.build": {"cmd": ["python3", "{skills}/360-build-factory/scripts/factory_runner.py", "--config",
                               "{config}", "--only", "{id}", "--workers", "1"],
                       "resources": {"blender": 1, "llm": 1}},
    "terrain": {"cmd": ["python3", "{skills}/360-terrain/scripts/{script}"], "resources": {"cpu": 1}},
    "terrain.materials": {"cmd": ["python3", "{skills}/360-terrain-materials/scripts/{script}"],
                          "resources": {"cpu": 1}},
    "check.regress": {"cmd": ["python3", "{skills}/360-scene-merge/scripts/regress.py", "--model", "{model_file}",
                              "--cloud", "{cloud}", "--out", "{out}"], "resources": {"cpu": 1, "blender": 1},
                      "background": True},
    "check.splat": {"cmd": ["python3", "{skills}/360-scene-merge/scripts/splat_check.py", "check", "--samples",
                            "{samples}", "--cloud", "{cloud}", "--out", "{out}"], "resources": {"cpu": 1},
                    "background": True},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    args TEXT NOT NULL,
    needs TEXT NOT NULL,
    writes TEXT NOT NULL,
    resources TEXT NOT NULL,
    priority REAL NOT NULL,
    max_attempts INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued',
    worker TEXT,
    token TEXT,
    expiry REAL,
    heartbeat REAL,
    result TEXT,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
"""


# ----------------------------------------------------------------------------- connections
class _FifoLock:
    """first come, first served among the threads of one process (threading.Lock is not FIFO). Ownership is handed
    to the oldest waiter on release, so a heartbeat queued before a burst of claims runs before them."""

    def __init__(self):
        self._m = threading.Lock()
        self._q = collections.deque()
        self._held = False

    def acquire(self):
        with self._m:
            if not self._held:
                self._held = True
                return
            ev = threading.Event()
            self._q.append(ev)
        ev.wait()

    def release(self):
        with self._m:
            if self._q:
                self._q.popleft().set()
            else:
                self._held = False


_CONNS = {}                    # (pid, pool, role) -> sqlite3.Connection
_LOCKS = {}                    # (pid, pool, role) -> lock serialising the threads that share that connection
_META = threading.Lock()


def _abs(pool):
    return os.path.abspath(str(pool))


def _open(pool):
    Path(pool).mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(os.path.join(pool, DB), timeout=BUSY_TIMEOUT_S, isolation_level=None,
                        check_same_thread=False)
    for _ in range(100):
        try:
            c.execute("PRAGMA busy_timeout=%d" % int(BUSY_TIMEOUT_S * 1000))
            if c.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise sqlite3.OperationalError("journal_mode WAL refused")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA cache_size=-2048")
            c.executescript(SCHEMA)
            return c
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) and "busy" not in str(exc) and "WAL" not in str(exc):
                raise
            time.sleep(0.05)
    raise sqlite3.OperationalError(f"cannot open {pool}/{DB} in WAL mode")


def _conn(pool, role):
    """one connection per process, pool and role ("w" writer, "r" and "l" readers), with its lock."""
    k = (os.getpid(), _abs(pool), role)
    with _META:
        c = _CONNS.get(k)
        if c is None:
            c = _CONNS[k] = _open(k[1])
            _LOCKS[k] = _FifoLock() if role == "w" else threading.Lock()
        return c, _LOCKS[k]


def close(pool):
    """close this process's connections to the pool (tests: before the folder is removed)."""
    p = _abs(pool)
    with _META:
        for k in [k for k in _CONNS if k[1] == p]:
            lk = _LOCKS.pop(k)
            lk.acquire()
            try:
                _CONNS.pop(k).close()
            finally:
                lk.release()
    _LOOK.pop(p, None)


@contextlib.contextmanager
def write_lock(pool):
    """one write transaction: BEGIN IMMEDIATE takes SQLite's write lock (waits; the OS frees it if its holder dies),
    COMMIT on success, ROLLBACK on any exception. -> the connection."""
    c, lk = _conn(pool, "w")
    lk.acquire()
    try:
        while True:
            try:
                c.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) and "busy" not in str(exc):
                    raise
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")
    finally:
        lk.release()


@contextlib.contextmanager
def _read(pool, role="r"):
    """a read connection: "r" for workers' looks, "l" for load() and status, so a status poll never holds up a look."""
    c, lk = _conn(pool, role)
    with lk:
        yield c


# ----------------------------------------------------------------------------- rows
_SPEC = {}                     # (pool, id) -> parsed immutable fields (needs, writes, resources, priority, created, max)


def _fixed(pool, r):
    """parsed immutable fields of a row (kind, args, needs, writes, resources, priority, created, max_attempts),
    cached per process: they never change after add_jobs."""
    k = (_abs(pool), r["id"])
    s = _SPEC.get(k)
    if s is None:
        s = _SPEC[k] = {"id": r["id"], "kind": r["kind"], "args": json.loads(r["args"]),
                        "needs": json.loads(r["needs"]), "writes": json.loads(r["writes"]),
                        "resources": json.loads(r["resources"]), "priority": r["priority"], "created": r["created"],
                        "max_attempts": r["max_attempts"]}
    return s


def _spec(pool, c, job_id):
    s = _SPEC.get((_abs(pool), job_id))
    if s is None:
        c.row_factory = sqlite3.Row
        try:
            s = _fixed(pool, c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())
        finally:
            c.row_factory = None
    return s


def _row(pool, r, detail=True):
    """a full row (sqlite3.Row) -> the API dict."""
    st = r["status"]
    row = dict(_fixed(pool, r))
    row.update(attempts=r["attempts"], status=API_STATUS.get(st, st), lease=None,
               result=json.loads(r["result"]) if (detail and r["result"]) else None)
    row["args"] = dict(row["args"])
    if st == "claimed":
        row["lease"] = {"owner": r["worker"], "token": r["token"], "expiry": r["expiry"], "heartbeat": r["heartbeat"]}
    return row


def _all_rows(c):
    c.row_factory = sqlite3.Row
    try:
        return c.execute("SELECT * FROM jobs ORDER BY rowid").fetchall()
    finally:
        c.row_factory = None


def kinds(pool):
    reg = {k: dict(v) for k, v in KINDS.items()}
    f = Path(pool) / "kinds.json"
    if f.is_file():
        reg.update(json.loads(f.read_text(encoding="utf-8")))
    return reg


def overlaps(a, b):
    a, b = a.rstrip("/"), b.rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _ancestors(w):
    return [w[:i] for i, ch in enumerate(w) if ch == "/" and i > 0]


def _ready_first(items, offers, first=False):
    """items [(row, api status)] -> ready rows a worker with these offers may take now, best first (or the first found
    when first=True). Write overlap uses sets of running paths and their ancestors (the same rule as overlaps())."""
    done = {r["id"] for r, s in items if s == "done"}
    exact, below = set(), set()
    for r, s in items:
        if s == "running":
            for w in r.get("writes") or []:
                w = w.rstrip("/")
                exact.add(w)
                below.update(_ancestors(w))
    out = []
    for r, s in items:
        if s != "ready" or any(n not in done for n in r.get("needs") or []):
            continue
        if any(offers.get(k, 0) < v for k, v in (r.get("resources") or {}).items()):
            continue
        if any((w.rstrip("/") in exact or w.rstrip("/") in below
                or any(a in exact for a in _ancestors(w.rstrip("/")))) for w in r.get("writes") or []):
            continue
        out.append(r)
        if first:
            return out
    return sorted(out, key=lambda r: (r["priority"], r["created"], r["id"]))


def claimable(st, offers):
    """ready jobs a worker with these offers may take now, best first (st from load())."""
    return _ready_first([(r, r["status"]) for r in st["jobs"].values()], offers)


# ----------------------------------------------------------------------------- jobs
def add_jobs(pool, rows):
    """add job rows (ids already present are kept as they are). -> ids added."""
    reg = kinds(pool)
    for r in rows:
        if reg.get(r["kind"]) is None:
            raise ValueError(f"unknown kind {r['kind']} (register it in {pool}/kinds.json)")
    added = []
    with write_lock(pool) as c:
        for r in rows:
            k = reg[r["kind"]]
            prio = r.get("priority", k.get("priority", BACKGROUND_PRIORITY if k.get("background") else 100))
            cur = c.execute(
                "INSERT OR IGNORE INTO jobs (id, kind, args, needs, writes, resources, priority, max_attempts, created)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["id"], r["kind"], json.dumps(r.get("args") or {}), json.dumps(list(r.get("needs") or [])),
                 json.dumps(list(r.get("writes") or [])),
                 json.dumps(dict(r.get("resources") or k.get("resources") or {})), prio,
                 int(r.get("max_attempts") or k.get("max_attempts") or 3), time.time()))
            if cur.rowcount == 1:
                added.append(r["id"])
    return added


def plan(recipe, items):
    """recipe {"once": [job], "per_item": [job]}; "{item}" in id/needs/writes/args is the item. -> job rows."""
    def fill(v, item):
        if isinstance(v, str):
            return v.replace("{item}", item)
        if isinstance(v, list):
            return [fill(x, item) for x in v]
        if isinstance(v, dict):
            return {k: fill(x, item) for k, x in v.items()}
        return v
    rows = [dict(j) for j in recipe.get("once") or []]
    for it in items:
        rows += [fill(dict(j), it) for j in recipe.get("per_item") or []]
    return rows


def _expire(c, now):
    """inside a write transaction: claimed rows whose lease ran out go back to queued, or fail at max_attempts.
    -> ids expired."""
    out = []
    for job_id, worker_id, attempts, max_attempts in c.execute(
            "SELECT id, worker, attempts, max_attempts FROM jobs WHERE status = 'claimed' AND expiry < ?",
            (now,)).fetchall():
        failed = attempts >= max_attempts
        c.execute("UPDATE jobs SET status = ?, result = CASE WHEN ? THEN ? ELSE result END, token = NULL,"
                  " expiry = NULL WHERE id = ? AND status = 'claimed'",
                  ("failed" if failed else "queued", 1 if failed else 0,
                   json.dumps({"error": f"lease of {worker_id} expired"}), job_id))
        out.append(job_id)
    return out


def _items(pool, c, states):
    """[(spec, api status)] from [(id, db status)]."""
    return [(_spec(pool, c, i), API_STATUS[s]) for i, s in states]


# unlocked looks, shared by the threads of a process while PRAGMA data_version is unchanged
_LOOK = {}                     # pool -> {"v": data_version, "states": [(id, status)], "next_expiry": t, "memo": {}}


def _version(pool):
    with _read(pool) as c:
        return c.execute("PRAGMA data_version").fetchone()[0]


def _look(pool):
    p = _abs(pool)
    with _read(pool) as c:
        v = c.execute("PRAGMA data_version").fetchone()[0]
        hit = _LOOK.get(p)
        if hit is not None and hit["v"] == v:
            return hit
        states = c.execute("SELECT id, status FROM jobs ORDER BY rowid").fetchall()
        nxt = c.execute("SELECT min(expiry) FROM jobs WHERE status = 'claimed'").fetchone()[0]
        look = {"v": v, "states": states, "next_expiry": nxt, "memo": {},
                "items": _items(pool, c, states)}
        _LOOK[p] = look
        return look


def _look_says_write(pool, offers):
    look = _look(pool)
    k = tuple(sorted(offers.items()))
    if k not in look["memo"]:
        look["memo"][k] = bool(_ready_first(look["items"], offers, first=True))
    if look["memo"][k]:
        return True
    return look["next_expiry"] is not None and look["next_expiry"] < time.time()


def claim(pool, owner, offers, ttl):
    """take the best claimable job in one write transaction. -> job row with its lease, or None."""
    if not _look_says_write(pool, offers):
        return None                                        # nothing for us: no write transaction
    with write_lock(pool) as c:
        now = time.time()
        _expire(c, now)
        states = c.execute("SELECT id, status FROM jobs ORDER BY rowid").fetchall()
        for spec in _ready_first(_items(pool, c, states), offers):
            token = uuid.uuid4().hex
            cur = c.execute(
                "UPDATE jobs SET status = 'claimed', worker = ?, token = ?, attempts = attempts + 1, expiry = ?,"
                " heartbeat = ? WHERE id = ? AND status = 'queued'", (owner, token, now + ttl, now, spec["id"]))
            if cur.rowcount != 1:                           # cannot happen inside the transaction; checked anyway
                continue
            c.row_factory = sqlite3.Row
            try:
                return _row(pool, c.execute("SELECT * FROM jobs WHERE id = ?", (spec["id"],)).fetchone(), detail=False)
            finally:
                c.row_factory = None
        return None


def heartbeat(pool, job_id, token, ttl):
    """extend the lease; False when it was lost (expired and taken back, or the job ended)."""
    with write_lock(pool) as c:
        now = time.time()
        return c.execute("UPDATE jobs SET expiry = ?, heartbeat = ? WHERE id = ? AND status = 'claimed' AND token = ?",
                         (now + ttl, now, job_id, token)).rowcount == 1


def release(pool, job_id, token, ok, result=None):
    """finish a job with its lease token: done, or back to queued until max_attempts (then failed). False = the
    lease was lost and the result is dropped. Only one release per claim can match the row."""
    with write_lock(pool) as c:
        return c.execute(
            "UPDATE jobs SET status = CASE WHEN ? THEN 'done' WHEN attempts >= max_attempts THEN 'failed'"
            " ELSE 'queued' END, result = ?, token = NULL, expiry = NULL"
            " WHERE id = ? AND status = 'claimed' AND token = ?",
            (1 if ok else 0, json.dumps(result, default=str), job_id, token)).rowcount == 1


def requeue(pool, job_id):
    """failed (or any) job -> queued with its attempts reset. KeyError for an unknown id."""
    with write_lock(pool) as c:
        if c.execute("UPDATE jobs SET status = 'queued', attempts = 0, worker = NULL, token = NULL, expiry = NULL"
                     " WHERE id = ?", (job_id,)).rowcount != 1:
            raise KeyError(job_id)


def load(pool, detail=True):
    """-> {"jobs": {id: row}} (a read; never blocks a writer). status is ready | running | done | failed."""
    with _read(pool, "l") as c:
        return {"jobs": {r["id"]: _row(pool, r, detail) for r in _all_rows(c)}}


def summary(st):
    n = {"ready": 0, "running": 0, "done": 0, "failed": 0}
    for j in st["jobs"].values():
        n[j["status"]] = n.get(j["status"], 0) + 1
    return n


def _all_finished(pool):
    look = _look(pool)
    if "finished" not in look["memo"]:
        look["memo"]["finished"] = all(s in ("done", "failed") for _, s in look["states"])
    return look["memo"]["finished"]


# ----------------------------------------------------------------------------- running a job
def _append_line(path, line, pool=None):
    """append one line while holding the pool's write lock (SQLite's lock, freed if the process dies): appends from
    several processes on Windows would otherwise land on the same offset and drop lines."""
    if pool is None:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
        return
    with write_lock(pool):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)


def _sleep_job(job, ctx):
    """smoke-test kind: sleep, and append "job worker start end" to args.log when given."""
    t0 = time.time()
    time.sleep(float(job["args"].get("seconds", 0.01)))
    if job["args"].get("log"):
        _append_line(job["args"]["log"], f"{job['id']} {ctx['worker']} {t0:.6f} {time.time():.6f}\n", ctx.get("pool"))
    return {"slept": job["args"].get("seconds", 0.01)}


def pick_endpoint(urls, timeout=3.0):
    """first OpenAI-compatible base URL (".../v1") that answers GET /models."""
    for u in urls:
        try:
            with urllib.request.urlopen(u.rstrip("/") + "/models", timeout=timeout):
                return u.rstrip("/")
        except Exception:  # noqa: BLE001 - any failure means "try the next one"
            continue
    return None


def run_job(pool, job, ctx, lost):
    """-> (ok, result). lost() turns True when the lease was lost: the job is stopped."""
    k = kinds(pool).get(job["kind"])
    if k is None:
        return False, {"error": f"unknown kind {job['kind']}"}
    if k.get("call"):
        mod, fn = k["call"].split(":")
        if mod == "job_pool":
            f = globals()[fn]
        else:
            f = getattr(importlib.import_module(mod), fn)
        return True, f(job, ctx)
    tpl = job["args"].get("cmd") if job["kind"] == "cmd" else k.get("cmd")
    if isinstance(tpl, str):
        tpl = shlex.split(tpl)
    m = dict(ctx, **{k2: str(v) for k2, v in job["args"].items()}, id=job["args"].get("id", job["id"]), job=job["id"])
    argv = [str(t).format(**m) for t in tpl or []]
    if not argv:
        return False, {"error": "no command"}
    if argv[0] == "python3":
        argv[0] = sys.executable
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    while proc.poll() is None:
        if lost():
            proc.kill()
            return False, {"error": "lease lost; stopped"}
        time.sleep(0.2)
    out = proc.stdout.read() if proc.stdout else ""
    return proc.returncode == 0, {"rc": proc.returncode, "tail": out[-2000:]}


def worker(pool, owner, offers, ttl=900.0, llm=(), model="", exit_when_done=False, poll_min=0.05, poll_max=5.0,
           stop=None, on_idle=None, log=print):
    """claim, run with heartbeats, release; wait without spinning when nothing is claimable."""
    ctx = {"skills": str(SKILLS), "pool": str(pool), "worker": owner, "model": model, "llm_base_url": ""}
    stop = stop or threading.Event()
    wait = poll_min
    last = None
    while not stop.is_set():
        if llm:
            ctx["llm_base_url"] = pick_endpoint(llm) or ""
        offer = dict(offers)
        if llm and not ctx["llm_base_url"]:
            offer.pop("llm", None)                          # no endpoint answers: take only non-LLM work
        job = claim(pool, owner, offer, ttl)
        if job is None:
            if exit_when_done and _all_finished(pool):
                return
            if on_idle:
                on_idle()
            t0 = time.time()
            while not stop.is_set() and time.time() - t0 < wait:  # wake early when another connection commits
                m = _version(pool)
                if last is not None and m != last:
                    last = m
                    break
                last = m
                time.sleep(min(poll_min, wait))
            wait = min(poll_max, wait * 2)
            continue
        wait = poll_min
        token, lost_flag, done = job["lease"]["token"], threading.Event(), threading.Event()

        def beat():
            while not lost_flag.is_set() and not done.wait(max(0.05, ttl / 3)):
                if not heartbeat(pool, job["id"], token, ttl):
                    lost_flag.set()
        hb = threading.Thread(target=beat, daemon=True)
        hb.start()
        try:                      # heartbeats go on until the release has landed
            try:
                ok, res = run_job(pool, job, ctx, lost_flag.is_set)
            except Exception as exc:  # noqa: BLE001 - a crashing job fails, the worker goes on
                ok, res = False, {"error": f"{type(exc).__name__}: {exc}"}
            released = release(pool, job["id"], token, ok, res)
        finally:                  # a worker that dies here stops beating: its lease runs out and the job comes back
            done.set()
            hb.join()
        if not released:
            log(f"[{owner}] {job['id']}: lease was lost; result dropped")
        else:
            log(f"[{owner}] {job['id']} ({job['kind']}) {'done' if ok else 'FAILED'}")


# ----------------------------------------------------------------------------- CLI
def _kv(text):
    out = {}
    for t in str(text or "").split(","):
        if "=" in t:
            k, v = t.split("=", 1)
            out[k.strip()] = float(v)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a_add = sub.add_parser("add")
    a_plan = sub.add_parser("plan")
    a_w = sub.add_parser("worker")
    a_s = sub.add_parser("status")
    a_r = sub.add_parser("requeue")
    for p in (a_add, a_plan, a_w, a_s, a_r):
        p.add_argument("--pool", required=True)
    a_add.add_argument("--kind", required=True)
    a_add.add_argument("--id", required=True)
    a_add.add_argument("--needs", default="")
    a_add.add_argument("--writes", default="")
    a_add.add_argument("--priority", type=int)
    a_add.add_argument("--args", default="{}")
    a_plan.add_argument("--recipe", required=True)
    a_plan.add_argument("--items", required=True)
    a_w.add_argument("--id", default=f"w-{os.getpid()}")
    a_w.add_argument("--offers", default="cpu=1")
    a_w.add_argument("--llm", default="", help="OpenAI-compatible base URLs (.../v1), comma-separated")
    a_w.add_argument("--model", default="")
    a_w.add_argument("--ttl", type=float, default=900.0)
    a_w.add_argument("--exit-when-done", action="store_true")
    a_s.add_argument("--watch", type=float, default=0)
    a_r.add_argument("--id", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "add":
        row = {"id": a.id, "kind": a.kind, "needs": [t for t in a.needs.split(",") if t],
               "writes": [t for t in a.writes.split(",") if t], "args": json.loads(a.args)}
        if a.priority is not None:
            row["priority"] = a.priority
        print("added:", add_jobs(a.pool, [row]))
    elif a.cmd == "plan":
        recipe = json.loads(Path(a.recipe).read_text(encoding="utf-8"))
        print("added:", len(add_jobs(a.pool, plan(recipe, [t for t in a.items.split(",") if t]))), "job(s)")
    elif a.cmd == "worker":
        offers = _kv(a.offers)
        llm = [u for u in a.llm.split(",") if u]
        if llm:
            offers.setdefault("llm", 1)
        worker(a.pool, a.id, offers, a.ttl, llm, a.model, a.exit_when_done)
    elif a.cmd == "status":
        while True:
            st = load(a.pool)
            n = summary(st)
            run = [f"{j['id']}@{j['lease']['owner']}" for j in st["jobs"].values() if j["status"] == "running"]
            print(time.strftime("%H:%M:%S"), " ".join(f"{k}={v}" for k, v in n.items()), "| running:", ", ".join(run[:12]),
                  flush=True)
            for j in st["jobs"].values():
                if j["status"] == "failed":
                    print("  FAILED", j["id"], str(j.get("result"))[:160])
            if not a.watch:
                break
            time.sleep(a.watch)
    elif a.cmd == "requeue":
        requeue(a.pool, a.id)
        print("requeued", a.id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
