#!/usr/bin/env python3
"""job_pool.py - one universal job pool: buildings, terrain, materials and checks are registered kinds of job.

Identical, stateless workers claim jobs atomically, heartbeat while they run and release them. Nothing is special-
cased by job kind: a kind is an entry in the registry (built-ins below plus <pool>/kinds.json), so adding a kind
needs no scheduler change. Python 3.8+, stdlib only.

Job row (one JSON file <pool>/pool.json holds them all, rewritten atomically under the pool lock):
  id, kind, args, needs [job ids that must be done first], writes [paths/keys the job writes: two jobs whose writes
  overlap (equal, or one inside the other) never run at once], resources {cpu: 1, gpu: 1, blender: 1, llm: 1 ...}
  (a worker takes a job only when its offers cover them), priority (lower runs first; background kinds 1000),
  lease {owner, token, expiry, heartbeat} (Kubernetes Lease fields: holderIdentity, leaseDurationSeconds,
  renewTime), attempts, max_attempts, status (ready | running | done | failed), result.

Lease rules: a claim takes the lowest-priority-number ready job whose needs are done, whose writes overlap no
running job and whose resources the worker offers; it sets a fresh token, expiry = now + ttl and counts an attempt.
heartbeat and release must present the token (a fencing token, Kleppmann 2016): a worker that lost its lease can
neither extend it nor overwrite the result. Any locked operation first expires stale leases: the job goes back to
ready (or failed once attempts reach max_attempts). Idle workers never spin: they stat pool.json and back off
(poll_min .. poll_max seconds) and wake as soon as it changes. Low-priority background kinds are claimed only when
nothing more urgent is claimable, so idle capacity goes to them.

Why this and not a library (settings log 80): persist-queue (SQLiteAckQueue: ack/nack, no lease expiry) and
litequeue (SQLite, READY/LOCKED/DONE, locked rows are released by hand) have no heartbeat-expiry leases; huey's
SqliteHuey runs decorated Python functions in its own consumer and has no dependency graph or write-set guard;
Celery and Ray need a broker or a cluster runtime (Redis/RabbitMQ, raylet/GCS) for jobs that run minutes to hours
on a few machines. The pool keeps the factory's flock / O_EXCL lock files (already race-tested with 8 processes),
which also work on Windows and on network folders where SQLite locking is unreliable. An idle worker may look at
pool.json before it takes that lock (settings log 81). On Windows the look shares delete, and the save renames with
SetFileInformationByHandle FileRenameInfoEx so an open reader does not make the replace fail.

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
import importlib
import json
import os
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
STATE = "pool.json"
BACKGROUND_PRIORITY = 1000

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


# ----------------------------------------------------------------------------- lock + state
class PoolLock:
    """exclusive lock on <pool>/pool.lock: flock where the OS has it, else an O_CREAT|O_EXCL lock file whose holder
    is presumed dead after stale_sec. A process-local mutex in front keeps threads of one process from contending
    on the file."""
    _local = threading.Lock()

    def __init__(self, pool, stale_sec=float(os.environ.get("JOB_POOL_LOCK_STALE", 30))):
        self.path, self.stale_sec, self.fh = Path(pool) / "pool.lock", stale_sec, None

    def __enter__(self):
        PoolLock._local.acquire()
        try:
            if fcntl is not None:
                self.fh = open(self.path, "a+")
                fcntl.flock(self.fh, fcntl.LOCK_EX)
                return self
            ex = Path(str(self.path) + ".excl")
            while True:
                try:
                    os.close(os.open(str(ex), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
                    return self
                except (FileExistsError, PermissionError):
                    try:
                        if time.time() - ex.stat().st_mtime > self.stale_sec:
                            ex.unlink()
                    except OSError:
                        pass
                    time.sleep(0.001)
        except BaseException:
            PoolLock._local.release()
            raise

    def __exit__(self, *exc):
        try:
            if self.fh is not None:
                fcntl.flock(self.fh, fcntl.LOCK_UN)
                self.fh.close()
            else:
                for _ in range(50):
                    try:
                        os.unlink(str(self.path) + ".excl")
                        break
                    except PermissionError:
                        time.sleep(0.001)
                    except FileNotFoundError:
                        break
        finally:
            PoolLock._local.release()


def _read_text(path):
    """UTF-8. On Windows the handle shares delete, so a POSIX rename can replace the file while it is open."""
    if os.name != "nt":
        return Path(path).read_text(encoding="utf-8")
    return _win_read(str(path))


def _replace(src, dst):
    """Atomic replace. POSIX rename(2) elsewhere. On Windows, FileRenameInfoEx, not MoveFileExW."""
    if os.name != "nt":
        os.replace(src, dst)
        return
    err = _win_posix_replace(str(src), str(dst))
    if err == 0:
        return
    if err in (5, 32, 33):                     # access denied, sharing violation, lock violation: caller retries
        raise PermissionError(err, "replace", str(dst))
    if err in (1, 50, 87):                     # invalid function, not supported, invalid parameter: this Windows has no Ex rename
        os.replace(src, dst)
        return
    raise OSError(err, "replace", str(dst))


_WIN_K32 = None


def _win_k32():
    global _WIN_K32
    if _WIN_K32 is not None:
        return _WIN_K32
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                              ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    k.CreateFileW.restype = ctypes.c_void_p
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.CloseHandle.restype = ctypes.c_int
    k.SetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k.SetFileInformationByHandle.restype = ctypes.c_int
    _WIN_K32 = k
    return k


def _win_read(path):
    """CreateFileW GENERIC_READ with FILE_SHARE_READ|WRITE|DELETE, then a CRT fd. Python's open() does not share delete."""
    import ctypes
    import msvcrt
    k = _win_k32()
    h = k.CreateFileW(path, 0x80000000, 0x1 | 0x2 | 0x4, None, 3, 0x80, None)
    bad = ctypes.c_void_p(-1).value
    if not h or h == bad:
        err = ctypes.get_last_error()
        if err in (2, 3):
            raise FileNotFoundError(err, "open", path)
        if err in (5, 32, 33):
            raise PermissionError(err, "open", path)
        raise OSError(err or 5, "open", path)
    try:
        fd = msvcrt.open_osfhandle(int(h), os.O_BINARY)
    except OSError:
        k.CloseHandle(h)
        raise
    if fd == -1:
        k.CloseHandle(h)
        raise OSError("open_osfhandle")
    with os.fdopen(fd, "r", encoding="utf-8") as fh:
        return fh.read()


def _win_rename_type(nchars):
    """FILE_RENAME_INFO as the SDK defines it: a 4-byte flags union, then HANDLE, then the name.

    MS-FSCC 2.4.43 puts 4 reserved bytes between Flags and RootDirectory. On x64 that is the alignment hole
    before HANDLE. The Learn page also prints a second ReplaceIfExists BOOLEAN. The header does not. Do not pack.
    """
    import ctypes
    class Info(ctypes.Structure):
        _fields_ = [
            ("Flags", ctypes.c_uint32),
            ("RootDirectory", ctypes.c_void_p),
            ("FileNameLength", ctypes.c_uint32),
            ("FileName", ctypes.c_wchar * nchars),
        ]
    want = 20 if ctypes.sizeof(ctypes.c_void_p) == 8 else 12
    if Info.FileName.offset != want:
        raise OSError(f"FILE_RENAME_INFO FileName offset {Info.FileName.offset}, want {want}")
    return Info


def _win_posix_replace(src, dst):
    """Rename src onto dst. Existing handles of dst keep the old bytes. New opens see dst. 0, or a Win32 error."""
    import ctypes
    k = _win_k32()
    # DELETE access, share read/write/delete. FILE_FLAG_BACKUP_SEMANTICS so the same call works for a directory.
    h = k.CreateFileW(src, 0x00010000, 0x1 | 0x2 | 0x4, None, 3, 0x02000000, None)
    bad = ctypes.c_void_p(-1).value
    if not h or h == bad:
        return ctypes.get_last_error() or 5
    try:
        name = str(Path(dst).resolve())
        units = len(name.encode("utf-16-le")) // 2
        info = _win_rename_type(units + 1)()
        info.Flags = 0x1 | 0x2               # FILE_RENAME_FLAG_REPLACE_IF_EXISTS | FILE_RENAME_FLAG_POSIX_SEMANTICS
        info.RootDirectory = None
        info.FileNameLength = units * 2      # bytes, the terminating NUL is not counted
        info.FileName = name
        ok = k.SetFileInformationByHandle(h, 22, ctypes.addressof(info), ctypes.sizeof(info))  # FileRenameInfoEx
        return 0 if ok else (ctypes.get_last_error() or 5)
    finally:
        k.CloseHandle(h)


def load(pool):
    p = Path(pool) / STATE
    for _ in range(20):
        try:
            return json.loads(_read_text(p))
        except FileNotFoundError:
            return {"jobs": {}}
        except (ValueError, PermissionError):
            time.sleep(0.005)                 # a reader outside the lock caught a replace in progress
    return {"jobs": {}}


def save(pool, state):
    p = Path(pool) / STATE
    tmp = p.with_name(f"{STATE}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    for _ in range(200):
        try:
            _replace(tmp, p)
            return
        except PermissionError:               # a reader without share-delete, or an antivirus scan
            time.sleep(0.002)
    _replace(tmp, p)


def kinds(pool):
    reg = {k: dict(v) for k, v in KINDS.items()}
    f = Path(pool) / "kinds.json"
    if f.is_file():
        reg.update(json.loads(f.read_text(encoding="utf-8")))
    return reg


# ----------------------------------------------------------------------------- jobs
def overlaps(a, b):
    a, b = a.rstrip("/"), b.rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def add_jobs(pool, rows):
    """add job rows (ids already present are kept as they are). -> ids added."""
    Path(pool).mkdir(parents=True, exist_ok=True)
    added = []
    with PoolLock(pool):
        st = load(pool)
        reg = kinds(pool)
        for r in rows:
            if r["id"] in st["jobs"]:
                continue
            k = reg.get(r["kind"])
            if k is None:
                raise ValueError(f"unknown kind {r['kind']} (register it in {pool}/kinds.json)")
            st["jobs"][r["id"]] = {
                "id": r["id"], "kind": r["kind"], "args": r.get("args") or {}, "needs": list(r.get("needs") or []),
                "writes": list(r.get("writes") or []),
                "resources": dict(r.get("resources") or k.get("resources") or {}),
                "priority": r.get("priority", k.get("priority", BACKGROUND_PRIORITY if k.get("background") else 100)),
                "max_attempts": int(r.get("max_attempts") or k.get("max_attempts") or 3), "attempts": 0,
                "status": "ready", "lease": None, "result": None, "created": time.time()}
            added.append(r["id"])
        save(pool, st)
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


def expire(st, now):
    """running jobs whose lease ran out go back to ready (or fail after max_attempts). -> ids expired."""
    out = []
    for j in st["jobs"].values():
        if j["status"] == "running" and j["lease"] and j["lease"]["expiry"] < now:
            j["status"] = "failed" if j["attempts"] >= j["max_attempts"] else "ready"
            j["result"] = {"error": f"lease of {j['lease']['owner']} expired"} if j["status"] == "failed" else j["result"]
            j["lease"] = None
            out.append(j["id"])
    return out


def claimable(st, offers):
    """ready jobs a worker with these offers may take now, best first."""
    done = {i for i, j in st["jobs"].items() if j["status"] == "done"}
    busy = [w for j in st["jobs"].values() if j["status"] == "running" for w in j["writes"]]
    out = []
    for j in st["jobs"].values():
        if j["status"] != "ready" or any(n not in done for n in j["needs"]):
            continue
        if any(offers.get(k, 0) < v for k, v in j["resources"].items()):
            continue
        if any(overlaps(w, b) for w in j["writes"] for b in busy):
            continue
        out.append(j)
    return sorted(out, key=lambda j: (j["priority"], j["created"], j["id"]))


def claim(pool, owner, offers, ttl):
    peek = load(pool)                                       # unlocked look first: idle workers rarely take the lock
    now = time.time()
    stale = any(j["status"] == "running" and j["lease"] and j["lease"]["expiry"] < now
                for j in peek["jobs"].values())
    if not stale and not claimable(peek, offers):
        return None
    with PoolLock(pool):
        st = load(pool)
        now = time.time()
        expired = expire(st, now)
        c = claimable(st, offers)
        if not c:
            if expired:
                save(pool, st)
            return None
        j = c[0]
        j.update(status="running", attempts=j["attempts"] + 1,
                 lease={"owner": owner, "token": uuid.uuid4().hex, "expiry": now + ttl, "heartbeat": now})
        save(pool, st)
        return dict(j)


def heartbeat(pool, job_id, token, ttl):
    """extend the lease; False when it was lost (expired and taken back)."""
    with PoolLock(pool):
        st = load(pool)
        j = st["jobs"].get(job_id)
        if not j or j["status"] != "running" or not j["lease"] or j["lease"]["token"] != token:
            return False
        now = time.time()
        j["lease"].update(expiry=now + ttl, heartbeat=now)
        save(pool, st)
        return True


def release(pool, job_id, token, ok, result=None):
    """finish a job with its lease token. A failed job goes back to ready until max_attempts. False = lease lost."""
    with PoolLock(pool):
        st = load(pool)
        j = st["jobs"].get(job_id)
        if not j or not j["lease"] or j["lease"]["token"] != token:
            return False
        j["lease"] = None
        j["result"] = result
        j["status"] = "done" if ok else ("failed" if j["attempts"] >= j["max_attempts"] else "ready")
        save(pool, st)
        return True


def requeue(pool, job_id):
    with PoolLock(pool):
        st = load(pool)
        j = st["jobs"][job_id]
        j.update(status="ready", attempts=0, lease=None)
        save(pool, st)


def summary(st):
    n = {"ready": 0, "running": 0, "done": 0, "failed": 0}
    for j in st["jobs"].values():
        n[j["status"]] = n.get(j["status"], 0) + 1
    return n


# ----------------------------------------------------------------------------- running a job
def _append_line(path, line):
    """Append one complete line under an O_EXCL lock beside the file.

    A bare open(..., "a") from several processes on Windows seeks to the end and writes. Two writers then land on
    the same offset and one line never appears. The holder is presumed dead after 2 s (a kill mid-write).
    """
    lock = Path(str(path) + ".lock")
    while True:
        try:
            os.close(os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
            break
        except (FileExistsError, PermissionError):
            try:
                if time.time() - lock.stat().st_mtime > 2.0:
                    lock.unlink()
                    continue
            except OSError:
                pass
            time.sleep(0.001)
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
    finally:
        for _ in range(50):
            try:
                lock.unlink()
                break
            except PermissionError:
                time.sleep(0.001)
            except FileNotFoundError:
                break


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
            st = load(pool)
            if exit_when_done and all(j["status"] in ("done", "failed") for j in st["jobs"].values()):
                return
            if on_idle:
                on_idle()
            t0 = time.time()
            p = Path(pool) / STATE
            while not stop.is_set() and time.time() - t0 < wait:  # wake early when the pool changes
                try:
                    m = p.stat().st_mtime_ns
                except OSError:
                    m = None
                if last is not None and m != last:
                    last = m
                    break
                last = m
                time.sleep(min(poll_min, wait))
            wait = min(poll_max, wait * 2)
            continue
        wait = poll_min
        token, lost_flag = job["lease"]["token"], threading.Event()

        def beat():
            while not lost_flag.is_set() and not done.wait(max(0.05, ttl / 3)):
                if not heartbeat(pool, job["id"], token, ttl):
                    lost_flag.set()
        done = threading.Event()
        hb = threading.Thread(target=beat, daemon=True)
        hb.start()
        try:
            ok, res = run_job(pool, job, ctx, lost_flag.is_set)
        except Exception as exc:  # noqa: BLE001 - a crashing job fails, the worker goes on
            ok, res = False, {"error": f"{type(exc).__name__}: {exc}"}
        finally:                  # a worker that dies here stops beating: its lease runs out and the job comes back
            done.set()
            hb.join()
        if not release(pool, job["id"], token, ok, res):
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
