# Job claim locking: every job claimed once per attempt and completed once, on Windows and Linux

Status: method replaced. The hand-made file locks, marker files and leases are gone. The pool is one SQLite table (stdlib `sqlite3`).
Fix attempts: 3 with file locks (fd25245, 843dd0e, cad115f). The owner stopped that approach after the failures below. Per AGENTS.md "Research first", this note was rewritten before the SQLite version.

## 1. Root cause

### Failures seen

| Attempt | Design | CI | Result |
|---|---|---|---|
| 49594d1 (first pool) | one `pool.json` rewritten under a `flock` / `O_EXCL` lock file; lock-free first read in `claim()` | local and CI | Windows: `WinError 5` at `os.replace`. 1000-worker simulation: **550 of 1500 jobs finished, 1072 double completions** |
| fd25245 (attempt 1) | read `pool.json` only under the lock | 49377207576 | Linux and Windows hit the 600 s deadline. A claim round took longer than the 10 s lease, so jobs ran twice and failed |
| 843dd0e (attempt 2) | unlocked look again, ctypes share-delete reader, `FileRenameInfoEx` rename, `O_EXCL` append lock | 49382378121 | job-pool step failed on Linux and Windows |
| cad115f (attempt 3) | one marker file per event, kernel lock, lock-free heartbeats | 49390067248 | job-pool step failed on Linux and Windows, cause not visible (the run log needs a token) |
| a1dae16 (same code as cad115f) | + failure annotations | 49391220403 | passed both OSes (1000 workers: 1500/1500, 0 double, 56 s Linux, 57 s Windows) |

The same code failed once and passed once, so the file-lock design had an intermittent fault that could not be found from CI alone.

### Why the file-lock design failed

Line numbers are `.claude/skills/360-build-factory/scripts/job_pool.py` at 843dd0e.

**A. One shared file, replaced on every change, read by processes without the lock.**

```python
# job_pool.py:358
peek = load(pool)                                       # unlocked look first: idle workers rarely take the lock
# job_pool.py:261-267 save()
tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
...
        _replace(tmp, p)
```

On Windows `os.replace` is `MoveFileExW(MOVEFILE_REPLACE_EXISTING)` (CPython 3.12 `Modules/posixmodule.c:5558`). It fails with `ERROR_ACCESS_DENIED` while any handle has the file open without `FILE_SHARE_DELETE`, as Python's `open()` does. Any reader in any program (the test's own sampler, an antivirus scan) can break a write.

**B. Lease renewal queued on the same lock as the whole swarm.**

```python
# job_pool.py:380-389 heartbeat()
with PoolLock(pool):
    st = load(pool)
    ...
    save(pool, st)
```

Every heartbeat parsed and rewrote all 1500 jobs behind a process-wide `threading.Lock` (`job_pool.py:91`), which is not first-come first-served. With 1000 workers a heartbeat waited longer than the 10 s lease (`tests/test_job_pool.py:70`, `ttl = 0.01 × workers`). `expire()` (`job_pool.py:329-338`) then gave the job to another worker while the first was still running it. That gave the 1072 double completions, and the third expiry failed the job, which is why only 550 finished.

**C. Stealing a stale lock removes a live one.**

```python
# job_pool.py:109-111
if time.time() - ex.stat().st_mtime > self.stale_sec:
    ex.unlink()
```

Two waiters can both judge the lock stale, and the second deletes the lock the first just took. A slow holder (more than 2 s in the process test) loses its lock the same way. `_append_line` (`job_pool.py:430-441`) has the same pattern, which explains the log lines lost on Windows (p013, p015).

**Common cause.** Each attempt rebuilt, by hand, a piece of what a database engine already does: atomic multi-row updates, a write lock that the OS frees when its holder dies, readers that never block writers, and crash rollback. Every hand-built piece was correct only under timing assumptions, such as how long a lock round takes, how other programs open a file, or how coarse an mtime is. Those cannot be tested reliably on CI.

## 2. Prior art

| Source | Link | Licence (from its own licence file) | What it does | What we take |
|---|---|---|---|---|
| SQLite (Python's built-in `sqlite3`) | https://www.sqlite.org/lang_transaction.html, https://www.sqlite.org/wal.html | Public domain (https://www.sqlite.org/copyright.html; SQLite ships no LICENSE file, and its copyright page is the licence) | `BEGIN IMMEDIATE` takes the single write lock at the start of a transaction. In WAL mode readers never block the writer and the writer never blocks readers. A crashed writer's transaction is rolled back. Its locks are OS file locks, which go away with the process. | The whole method. No new dependency: `sqlite3` is in the standard library on every CPython build. |
| persist-queue `SQLiteAckQueue` | https://github.com/peter-wangxu/persist-queue | BSD-3-Clause (`LICENSE`) | A work queue on SQLite: `get()` marks a row unack'd, then `ack()`/`nack()`. | Status-column state machine (queued → claimed → done/failed) in one table. No lease expiry there; ours adds it. No code copied. |
| huey `SqliteHuey` | https://github.com/coleifer/huey | MIT (`LICENSE`, "Copyright (c) 2017 Charles Leifer") | A task queue whose SQLite storage dequeues inside a write transaction. | Claim = select then update in the same write transaction. No code copied. |
| RQ | https://github.com/rq/rq | BSD-2-Clause (`LICENSE`, "Copyright 2012 Vincent Driessen") | `StartedJobRegistry` holds each running job with its own expiry. A cleanup pass returns expired jobs. | Per-row lease expiry, cleaned up by the next claim. |
| Celery | https://github.com/celery/celery | BSD-3-Clause (`LICENSE`) | `acks_late` plus a visibility timeout: at-least-once delivery, so tasks may run twice. | Honest guarantee: completion is recorded once. A job runs twice only if its holder stops renewing for a whole lease. |
| Kubernetes Lease | https://github.com/kubernetes/kubernetes | Apache-2.0 (`LICENSE`) | holderIdentity, leaseDurationSeconds, renewTime. | Columns `worker`, `expiry`, `heartbeat` and a `token` per claim (fencing token, Kleppmann 2016). |

## 3. Method

One table `jobs` in `<pool>/pool.db`, WAL mode (`PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout` 60 s). Columns: `id` (primary key), `kind`, `args`, `needs`, `writes`, `resources`, `priority`, `max_attempts`, `attempts`, `status` (`queued` | `claimed` | `done` | `failed`), `worker`, `token`, `expiry`, `heartbeat`, `result`, `created`. The public API is unchanged: `add_jobs`, `plan`, `claim`, `heartbeat`, `release`, `requeue`, `load`, `claimable`, `summary`, `worker`, the CLI. `load()` still reports `ready` / `running` / `done` / `failed`.

Every state change is one short write transaction:
- **claim**: `BEGIN IMMEDIATE`. Expire claimed rows whose `expiry < now`: back to `queued`, or `failed` at `max_attempts`. Then `SELECT id, status`, pick the best queued job (needs done, writes not overlapping a claimed job, resources offered, then priority, created, id), and run `UPDATE jobs SET status='claimed', worker=?, token=?, attempts=attempts+1, expiry=? WHERE id=? AND status='queued'`, then `COMMIT`. Select and update are in one transaction holding the only write lock, so each attempt is claimed once. `RETURNING` is not used, because it needs SQLite 3.35 and Python 3.8 builds can be older.
- **heartbeat**: `UPDATE jobs SET expiry=?, heartbeat=? WHERE id=? AND status='claimed' AND token=?`. One row means the lease is held.
- **release**: `UPDATE jobs SET status = done | queued | failed, result=?, token=NULL WHERE id=? AND status='claimed' AND token=?`. The token belongs to one claim by one worker, so the second release of a job matches no row and it is completed once.
- **look** (no write): an idle worker reads `id, status` and the earliest `expiry` on its own read connection. It opens a write transaction only when something is claimable for its offers or a lease has run out. The look is shared by the threads of a process while `PRAGMA data_version` is unchanged. Idle workers wake when `data_version` changes.
- **Threads of one process** share one writer connection and take turns first come, first served (`_FifoLock`). A heartbeat that is waiting is served before claims that arrived after it, which closes B inside a process. Across processes, SQLite's busy handler arbitrates. Each transaction is milliseconds, not a 1500-row JSON rewrite.
- The smoke-test kind's log append uses the same write lock, so no hand-made lock file is left.

Why SQLite wins:
- **A is gone.** Nothing is replaced on disk. WAL readers never block the writer, whatever else holds the file open.
- **B is gone.** A transaction touches one or a few rows, so a write round is milliseconds instead of a full rewrite, and in-process turns are first come, first served.
- **C is gone.** The write lock is SQLite's OS file lock, freed when the holder dies. There is no stale timer, and a killed writer's transaction rolls back.
- It is the standard, tested engine (SQLite's own test suite covers crash and power-loss recovery), not new code. It is stdlib only, the same on Linux and Windows, and Python 3.8+.

Thresholds and where they come from:
- Heartbeat every `ttl / 3`: filelock `SoftFileLease` default (MIT, `_soft/_lease.py:98-99`), unchanged.
- `busy_timeout` 60 s: far above the longest transaction (milliseconds). It only bounds how long a waiter sleeps before retrying.
- `synchronous=NORMAL` in WAL: SQLite's documented recommendation for WAL (https://www.sqlite.org/pragma.html#pragma_synchronous). It is atomic and consistent after a process crash, and may lose the last commits on power loss.
- Simulation lease `ttl = 0.01 × workers` is unchanged (`tests/test_job_pool.py`).

What it will not handle:
- **No network shares.** SQLite's locks are unreliable over NFS and SMB (https://www.sqlite.org/useovernet.html), and WAL needs shared memory on one host (https://www.sqlite.org/wal.html). Every worker process must run on the machine that holds the pool's disk. Workers on other machines use git branch claims (execution-modes.md).
- Sync folders (OneDrive, Dropbox) must not hold `pool.db`.
- Power loss may lose the last few commits (`synchronous=NORMAL`). A job completed just before it may run again. Its completion is still recorded once.
- A holder alive but silent for a whole ttl loses its lease, and the job runs again elsewhere. That is the at-least-once limit Celery and RQ document. Exactly-once *execution* needs idempotent jobs.
- A pool folder from the file-lock versions (`pool.json`, `leases/`) is not read. Start a new pool.

## 4. Tests

`tests/test_job_pool.py` runs on Linux and Windows in CI, twice (seed 0 with sizes 1, 8, 64 and 1000, then seeds 1 and 2 with sizes 8 and 64). The 1000-worker run with three seeds is also in `HANDOFF.md`, "Run on Ubuntu".

Known-good (must pass):
- Swarms of 1, 8, 64 and 1000 simulated workers on a job graph with needs, overlapping writes and background jobs, with 5 % of workers killed mid-job: every job done, zero double completions, zero missing, no job running twice at once, no overlapping writers, every killed worker's job finished after its lease ran out, and idle-while-work under 0.10.
- Fencing: an expired lease's old holder can neither renew nor release. Failure at `max_attempts` marks the job failed, and requeue makes it ready. A new kind in `kinds.json` needs no code change.
- 8 real CLI worker processes, 2 killed: 80 jobs done, each completed once by a live worker.

Known-bad (real failures, must fail on the earlier pools):
- **Renewal behind later claims** (the 1000-worker failure): a heartbeat that waits for the write lock is served before a claim that started waiting after it, so that claim does not expire the lease.
- **Readers block writers** (WinError 5): an open read transaction and a plain `open()` on `pool.db` never make a claim, heartbeat or release fail.
- **Stolen lock** (lost lines on Windows): a slow holder of the write lock keeps it (a second process waits more than 2 s), and a killed holder frees it at once.
- **Double completion** (1072): of 16 racing releases of one claim exactly one succeeds, and a late holder whose lease moved on cannot finish the job.
