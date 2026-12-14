#!/usr/bin/env python3
"""job_pool.py - one universal job pool: buildings, terrain, materials and checks are registered kinds of job.

Identical, stateless workers claim jobs atomically, heartbeat while they run and release them. Nothing is special-
cased by job kind: a kind is an entry in the registry (built-ins below plus <pool>/kinds.json), so adding a kind
needs no scheduler change. Python 3.8+, stdlib only. Research note: docs/research/job-claim-locking.md.

Job spec <pool>/jobs/<key>.json, written once: id, kind, args, needs [job ids that must be done first], writes
[paths/keys the job writes: two jobs whose writes overlap (equal, or one inside the other) never run at once],
resources {cpu: 1, gpu: 1, blender: 1, llm: 1 ...} (a worker takes a job only when its offers cover them), priority
(lower runs first; background kinds 1000), max_attempts, created.

State is one immutable marker file per event, created atomically (O_EXCL or a hard link) and never rewritten or
replaced, so no reader in any program can make a write fail:
  leases/<key>.<n>   attempt n was claimed (owner, token, ttl); its mtime is the holder's last heartbeat
  ends/<key>.<n>     attempt n is over without success (the job failed, or the lease expired)
  done/<key>         the job is done; exactly one release can create it
  resets/<key>.<n>   a failed job was requeued: attempts up to n no longer count
Status follows from the names alone: done; else the latest attempt n is ready (no attempt, or ended below
max_attempts), failed (ended at max_attempts) or running (open lease). The attempt number is the fencing token
(Kleppmann 2016; Kubernetes Lease leaseTransitions): a worker that lost its lease can neither renew it nor finish.

Locking: only the choice of which job to claim, the expiry sweep, add and requeue take the pool lock, a kernel lock
on <pool>/pool.lock (flock on POSIX, msvcrt.locking on byte 0 on Windows) that the OS drops when its process dies,
so no lock is ever stolen on a timer. Heartbeat (os.utime on the worker's own lease) and release (create done/ or
ends/) take no lock, so a long queue of claimers cannot starve a lease. The sweep marks a lease expired when its
mtime, read on the filesystem's own clock, is older than its ttl. Idle workers look without the lock and wake when a
state folder changes (poll_min .. poll_max). Low-priority background kinds are claimed only when nothing more urgent
is claimable, so idle capacity goes to them.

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
import hashlib
import importlib
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

try:
    import fcntl  # POSIX
except ImportError:  # pragma: no cover - Windows
    fcntl = None

SKILLS = Path(__file__).resolve().parents[2]
BACKGROUND_PRIORITY = 1000
STATE_DIRS = ("jobs", "leases", "ends", "done", "resets")
LOOK_CACHE_S = 0.005          # an unlocked look is reused for at most this long: below any poll_min (test: 0.01 s)
UNREADABLE_LEASE_TTL = 900.0  # a lease whose record cannot be read (crash mid-write, no hard links) expires after this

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


# ----------------------------------------------------------------------------- kernel lock
class _FileLock:
    """Exclusive kernel lock on a lock file: flock on POSIX, msvcrt.locking on byte 0 on Windows (as filelock and
    portalocker do). The OS releases it when the holder's process dies, so there is no stale timer and nothing is
    ever stolen from a slow holder. A per-path thread lock in front keeps threads of one process apart."""
    _threads = {}
    _meta = threading.Lock()

    def __init__(self, path):
        self.path = str(path)
        self.fd = None
        self._t = None

    def __enter__(self):
        with _FileLock._meta:
            t = _FileLock._threads.setdefault(os.path.abspath(self.path), threading.Lock())
        t.acquire()
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                else:
                    import msvcrt
                    delay = 0.0005
                    while True:
                        try:
                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                            break
                        except OSError:
                            time.sleep(delay)
                            delay = min(0.01, delay * 2)
            except BaseException:
                os.close(fd)
                raise
        except BaseException:
            t.release()
            raise
        self.fd, self._t = fd, t
        return self

    def __exit__(self, *exc):
        try:
            if fcntl is not None:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            else:
                import msvcrt
                os.lseek(self.fd, 0, os.SEEK_SET)
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(self.fd)
            self.fd = None
            self._t.release()


class PoolLock(_FileLock):
    """the pool lock: <pool>/pool.lock."""

    def __init__(self, pool):
        super().__init__(Path(pool) / "pool.lock")


# ----------------------------------------------------------------------------- marker files
def _key(job_id):
    """filename-safe and unique: the id's safe characters plus 12 hex of its SHA-1 (ids with ':' or that differ
    only in case stay distinct on Windows)."""
    job_id = str(job_id)
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", job_id)[:40]
    return f"{safe}-{hashlib.sha1(job_id.encode('utf-8')).hexdigest()[:12]}"


def _attempt(token):
    try:
        return int(str(token).split(".", 1)[0])
    except ValueError:
        return None


def _p(pool, sub, name):
    return os.path.join(str(pool), sub, name)


def _init(pool):
    for d in STATE_DIRS + ("tmp",):
        os.makedirs(os.path.join(str(pool), d), exist_ok=True)


def _names(pool, sub):
    try:
        return os.listdir(os.path.join(str(pool), sub))
    except FileNotFoundError:
        return []


def _tmp_path(pool, stem):
    return _p(pool, "tmp", f"{stem}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")


def _retry(fn, *args):
    """retry a call that an antivirus scan or another open can hold off for a moment on Windows."""
    for _ in range(200):
        try:
            return fn(*args)
        except PermissionError:
            time.sleep(0.005)
    return fn(*args)


def _create(pool, sub, name, obj):
    """Create <pool>/<sub>/<name> holding obj, only if it does not exist yet. -> True when this call created it.

    The record is written to tmp/ first and hard-linked into place, so the name appears complete or not at all
    (Maildir). A link fails when the name exists: one creator wins. Without hard links: O_CREAT|O_EXCL, then write."""
    path = _p(pool, sub, name)
    data = json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8")
    tmp = _tmp_path(pool, name)
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
    except FileNotFoundError:
        _init(pool)
        with open(tmp, "wb") as fh:
            fh.write(data)
    try:
        try:
            os.link(tmp, path)
            return True
        except FileExistsError:
            return False
        except (AttributeError, NotImplementedError, OSError):     # no hard links on this filesystem
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o644)
            except FileExistsError:
                return False
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            return True
    finally:
        try:
            os.unlink(tmp)        # once: a reader that opened the new name may hold it; a stray tmp file is harmless
        except OSError:
            pass


def _read_json(path):
    try:
        with open(path, "rb") as fh:
            return json.loads(fh.read().decode("utf-8"))
    except (OSError, ValueError):
        return {}


def _exists(pool, sub, name):
    return os.path.exists(_p(pool, sub, name))


# ----------------------------------------------------------------------------- snapshot of the pool
_SPECS = {}          # (pool, dev, ino of jobs/) -> {key: spec}; specs never change once written
_LEASE_TTL = {}      # (pool, key, n) -> ttl seconds read from the lease record
_SWEPT = {}          # pool -> time.monotonic() of this process's last expiry sweep
_LOOK = {}           # pool -> (monotonic, signal, snapshot) for unlocked looks
_CACHE_LOCK = threading.Lock()


def _specs(pool):
    pool = os.path.abspath(str(pool))
    try:
        st = os.stat(os.path.join(pool, "jobs"))
    except FileNotFoundError:
        return {}
    with _CACHE_LOCK:
        cache = _SPECS.setdefault((pool, st.st_dev, st.st_ino), {})
    out = {}
    for name in _names(pool, "jobs"):
        if not name.endswith(".json"):
            continue
        k = name[:-5]
        spec = cache.get(k)
        if spec is None:
            spec = _read_json(os.path.join(pool, "jobs", name))
            if not spec.get("id"):
                continue
            cache[k] = spec
        out[k] = spec
    return out


def _scan(pool):
    """names only (plus spec files the process has not seen yet). Under the pool lock no claim or expiry can happen
    during the scan; a release that lands mid-scan can only make a job look running a moment longer."""
    specs = _specs(pool)
    latest, ends, resets = {}, set(), {}
    for name in _names(pool, "leases"):
        k, _, n = name.rpartition(".")
        if n.isdigit() and int(n) > latest.get(k, 0):
            latest[k] = int(n)
    for name in _names(pool, "ends"):
        k, _, n = name.rpartition(".")
        if n.isdigit():
            ends.add((k, int(n)))
    for name in _names(pool, "resets"):
        k, _, n = name.rpartition(".")
        if n.isdigit():
            resets[k] = max(resets.get(k, 0), int(n))
    done = set(_names(pool, "done"))
    return {"specs": specs, "latest": latest, "ends": ends, "done": done, "resets": resets}


def _state(snap, key, spec):
    """-> (status, attempts, latest attempt n)."""
    n = snap["latest"].get(key, 0)
    attempts = max(0, n - snap["resets"].get(key, 0))
    if key in snap["done"]:
        return "done", attempts, n
    if attempts == 0:
        return "ready", 0, n
    if (key, n) in snap["ends"]:
        return ("failed" if attempts >= int(spec.get("max_attempts") or 3) else "ready"), attempts, n
    return "running", attempts, n


def _items(snap):
    return [(spec, _state(snap, k, spec)[0]) for k, spec in snap["specs"].items()]


_SIG = {}            # pool -> (monotonic, signal)


def _signal(pool):
    """changes whenever a state folder gets a new entry: a wake-up hint only, never a correctness input. Shared by
    the threads of a process for 2 ms, so a thousand idle threads do not stat the same folders a thousand times."""
    pool = os.path.abspath(str(pool))
    now = time.monotonic()
    hit = _SIG.get(pool)
    if hit and now - hit[0] < 0.002:
        return hit[1]
    out = []
    for d in STATE_DIRS:
        try:
            out.append(os.stat(os.path.join(pool, d)).st_mtime_ns)
        except OSError:
            out.append(None)
    sig = tuple(out)
    _SIG[pool] = (now, sig)
    return sig


def _look(pool):
    """an unlocked snapshot, shared by the threads of this process for at most LOOK_CACHE_S and only while the
    state folders are unchanged. It decides whether to take the lock, never what to claim."""
    pool = os.path.abspath(str(pool))
    now, sig = time.monotonic(), _signal(pool)
    hit = _LOOK.get(pool)
    if hit and hit[1] == sig and now - hit[0] < LOOK_CACHE_S:
        return hit[2]
    snap = _scan(pool)
    _LOOK[pool] = (now, sig, snap)
    return snap


# ----------------------------------------------------------------------------- jobs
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
    """items [(row, status)] -> the ready rows a worker with these offers may take now, best first (or the first
    one found when first=True). Write overlap is checked against sets of running paths and their ancestors:
    O(depth) per path, the same rule as overlaps()."""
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
        blocked = False
        for w in r.get("writes") or []:
            w = w.rstrip("/")
            if w in exact or w in below or any(a in exact for a in _ancestors(w)):
                blocked = True
                break
        if blocked:
            continue
        out.append(r)
        if first:
            return out
    return sorted(out, key=lambda r: (r["priority"], r["created"], r["id"]))


def claimable(st, offers):
    """ready jobs a worker with these offers may take now, best first (st from load())."""
    return _ready_first([(r, r["status"]) for r in st["jobs"].values()], offers)


def add_jobs(pool, rows):
    """add job rows (ids already present are kept as they are). -> ids added."""
    _init(pool)
    reg = kinds(pool)
    for r in rows:
        if reg.get(r["kind"]) is None:
            raise ValueError(f"unknown kind {r['kind']} (register it in {pool}/kinds.json)")
    added = []
    with PoolLock(pool):
        present = set(_names(pool, "jobs"))
        for r in rows:
            key = _key(r["id"])
            if key + ".json" in present:
                continue
            k = reg[r["kind"]]
            spec = {
                "id": r["id"], "kind": r["kind"], "args": r.get("args") or {}, "needs": list(r.get("needs") or []),
                "writes": list(r.get("writes") or []),
                "resources": dict(r.get("resources") or k.get("resources") or {}),
                "priority": r.get("priority", k.get("priority", BACKGROUND_PRIORITY if k.get("background") else 100)),
                "max_attempts": int(r.get("max_attempts") or k.get("max_attempts") or 3), "created": time.time()}
            tmp = _tmp_path(pool, key)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(spec, fh, separators=(",", ":"))
            _retry(os.replace, tmp, _p(pool, "jobs", key + ".json"))   # a new name: nothing is replaced
            present.add(key + ".json")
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


# ----------------------------------------------------------------------------- leases
def _lease_ttl(pool, key, n):
    """ttl of attempt n, from its record (cached: a record never changes). None while it cannot be read."""
    ck = (os.path.abspath(str(pool)), key, n)
    t = _LEASE_TTL.get(ck)
    if t is None:
        rec = _read_json(_p(pool, "leases", f"{key}.{n}"))
        if "ttl" in rec:
            t = _LEASE_TTL[ck] = float(rec["ttl"])
    return t


def _running(snap):
    return {k: n for k, spec in snap["specs"].items() for st, _, n in [_state(snap, k, spec)] if st == "running"}


def _sweep_interval(pool, snap):
    """min(ttl)/4 over the running leases (an expired lease is noticed within 1.25 ttl), or None when none run."""
    run = _running(snap)
    if not run:
        return None
    ttls = [t for t in (_lease_ttl(pool, k, n) for k, n in run.items()) if t is not None]
    return max(0.005, min(ttls or [UNREADABLE_LEASE_TTL]) / 4)


def _sweep_due(pool, snap, interval=False):
    iv = _sweep_interval(pool, snap) if interval is False else interval
    if iv is None:
        return False
    last = _SWEPT.get(os.path.abspath(str(pool)))
    return last is None or time.monotonic() - last >= iv


def _look_says_lock(pool, offers):
    """unlocked: is there a job for these offers, or is an expiry sweep due? Answers are kept with the cached look,
    so the threads of one process compute each once per look."""
    snap = _look(pool)
    memo = snap.setdefault("memo", {})
    k = ("any",) + tuple(sorted(offers.items()))
    if k not in memo:
        memo[k] = bool(_ready_first(_items(snap), offers, first=True))
    if memo[k]:
        return True
    if "interval" not in memo:
        memo["interval"] = _sweep_interval(pool, snap)
    return _sweep_due(pool, snap, memo["interval"])


def _fs_now(pool):
    """the filesystem's clock (lease mtimes are on it): touch <pool>/.clock and read its mtime."""
    p = os.path.join(str(pool), ".clock")
    try:
        _retry(os.utime, p, None)
    except FileNotFoundError:
        with open(p, "ab"):
            pass
        _retry(os.utime, p, None)
    return os.stat(p).st_mtime


def _sweep(pool, snap):
    """under the pool lock: every running lease whose last heartbeat is older than its ttl gets ends/<key>.<n>.
    -> keys expired."""
    now = _fs_now(pool)
    out = []
    for key, n in _running(snap).items():
        path = _p(pool, "leases", f"{key}.{n}")
        try:
            age = now - os.stat(path).st_mtime
        except FileNotFoundError:
            continue
        ttl = _lease_ttl(pool, key, n)
        if age <= (UNREADABLE_LEASE_TTL if ttl is None else ttl):
            continue
        owner = _read_json(path).get("owner", "?")
        if _create(pool, "ends", f"{key}.{n}", {"error": f"lease of {owner} expired", "expired": True,
                                                  "attempt": n, "t": time.time()}):
            snap["ends"].add((key, n))
            out.append(key)
    _SWEPT[os.path.abspath(str(pool))] = time.monotonic()
    return out


def _row(spec, status, attempts):
    return dict(spec, status=status, attempts=attempts, lease=None, result=None)


def claim(pool, owner, offers, ttl):
    """take the best claimable job: create leases/<key>.<n+1> under the pool lock. -> job row with its lease, or None."""
    if not _look_says_lock(pool, offers):
        return None                                         # nothing for us: do not queue on the lock
    with PoolLock(pool):
        snap = _scan(pool)
        if _sweep_due(pool, snap):
            _sweep(pool, snap)
        for spec in _ready_first(_items(snap), offers):
            key = _key(spec["id"])
            n = snap["latest"].get(key, 0) + 1
            now = time.time()
            token = f"{n}.{uuid.uuid4().hex}"
            if not _create(pool, "leases", f"{key}.{n}", {"id": spec["id"], "owner": owner, "token": token,
                                                         "ttl": float(ttl), "t": now}):
                continue                                    # cannot happen under the lock; O_EXCL is the second guard
            _LEASE_TTL[(os.path.abspath(str(pool)), key, n)] = float(ttl)
            row = _row(spec, "running", n - snap["resets"].get(key, 0))
            row["lease"] = {"owner": owner, "token": token, "expiry": now + ttl, "heartbeat": now}
            return row
        return None


def _holds(pool, job_id, token):
    """-> (key, n, lease path) when this token still holds the job, else None."""
    key, n = _key(job_id), _attempt(token)
    if n is None or _exists(pool, "done", key) or _exists(pool, "ends", f"{key}.{n}"):
        return None
    path = _p(pool, "leases", f"{key}.{n}")
    if _read_json(path).get("token") != token:
        return None
    return key, n, path


def heartbeat(pool, job_id, token, ttl=None):
    """renew the lease (no lock: touch our own lease file). False once it was lost (expired, or the job ended).
    The ttl is the one set at claim time; the argument is kept for callers of the old API."""
    held = _holds(pool, job_id, token)
    if held is None:
        return False
    try:
        _retry(os.utime, held[2], None)
    except FileNotFoundError:
        return False
    return True


def release(pool, job_id, token, ok, result=None):
    """finish a job with its lease token (no lock). ok creates done/<key>: exactly one release can. A failure creates
    ends/<key>.<n>; the job goes back to ready until max_attempts. False = the lease was lost; the result is dropped."""
    held = _holds(pool, job_id, token)
    if held is None:
        return False
    key, n, path = held
    rec = {"id": job_id, "attempt": n, "owner": _read_json(path).get("owner"), "result": result, "t": time.time()}
    if ok:
        return _create(pool, "done", key, rec)
    rec["error"] = (result or {}).get("error") if isinstance(result, dict) else None
    return _create(pool, "ends", f"{key}.{n}", rec)


def requeue(pool, job_id):
    """a failed job goes back to ready with its attempts forgiven. A done or running job is refused."""
    with PoolLock(pool):
        snap = _scan(pool)
        key = _key(job_id)
        spec = snap["specs"][key]
        status, _, n = _state(snap, key, spec)
        if status == "ready":
            return
        if status != "failed":
            raise ValueError(f"{job_id} is {status}; only a failed job can be requeued")
        _create(pool, "resets", f"{key}.{n}", {"id": job_id, "t": time.time()})


def load(pool, detail=False):
    """-> {"jobs": {id: row}}: spec fields plus status, attempts, lease, result. Without the lock and without opening
    lease records; detail=True adds owner, token, heartbeat and expiry of running leases and the stored results."""
    snap = _scan(pool)
    jobs = {}
    for key, spec in snap["specs"].items():
        status, attempts, n = _state(snap, key, spec)
        row = _row(spec, status, attempts)
        if status == "running":
            row["lease"] = {"attempt": n}
            if detail:
                path = _p(pool, "leases", f"{key}.{n}")
                rec = _read_json(path)
                try:
                    hb = os.stat(path).st_mtime
                except OSError:
                    hb = None
                row["lease"].update(owner=rec.get("owner"), token=rec.get("token"), heartbeat=hb,
                                    expiry=None if hb is None or "ttl" not in rec else hb + float(rec["ttl"]))
        elif detail and status == "done":
            row["result"] = _read_json(_p(pool, "done", key)).get("result")
        elif detail and attempts and (key, n) in snap["ends"]:
            rec = _read_json(_p(pool, "ends", f"{key}.{n}"))
            row["result"] = rec.get("result") if rec.get("result") is not None else {"error": rec.get("error")}
        jobs[spec["id"]] = row
    return {"jobs": jobs}


def summary(st):
    n = {"ready": 0, "running": 0, "done": 0, "failed": 0}
    for j in st["jobs"].values():
        n[j["status"]] = n.get(j["status"], 0) + 1
    return n


def _all_finished(pool):
    snap = _look(pool)
    memo = snap.setdefault("memo", {})
    if "finished" not in memo:
        memo["finished"] = all(_state(snap, k, s)[0] in ("done", "failed") for k, s in snap["specs"].items())
    return memo["finished"]


# ----------------------------------------------------------------------------- running a job
def _append_line(path, line):
    """Append one complete line under a kernel lock beside the file (a bare append from several processes on
    Windows seeks to the end and writes, and two writers can land on the same offset). A killed holder frees it."""
    with _FileLock(str(path) + ".lock"):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)


def _sleep_job(job, ctx):
    """smoke-test kind: sleep, and append "job worker start end" to args.log when given."""
    t0 = time.time()
    time.sleep(float(job["args"].get("seconds", 0.01)))
    if job["args"].get("log"):
        _append_line(job["args"]["log"], f"{job['id']} {ctx['worker']} {t0:.6f} {time.time():.6f}\n")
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
            while not stop.is_set() and time.time() - t0 < wait:  # wake early when a state folder changes
                m = _signal(pool)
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
            st = load(a.pool, detail=True)
            n = summary(st)
            run = [f"{j['id']}@{j['lease'].get('owner')}" for j in st["jobs"].values() if j["status"] == "running"]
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
