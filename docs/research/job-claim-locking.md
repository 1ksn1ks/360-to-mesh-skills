# Job claim locking: every job claimed once per attempt and completed once, on Windows and Linux

Status: method chosen, implemented on branch `step-g-pool`
Fix attempts: 2 before this note (fd25245, 843dd0e). Per the rule, the root cause below was rewritten before attempt 3.
Attempt 3 (cad115f, this method): CI 49390067248 failed the job-pool step on Linux and Windows. The run log needs a token and the annotations said only "exit code 1", so the failing test is not known yet. The test now writes each failure and each swarm result as a GitHub annotation, which the public checks API can read. No code change is made until that annotation names the failure.
a1dae16 (same pool code, annotations added): CI 49391220403 passed on both OSes. 1000 workers: Linux 1500/1500, 0 double completions, 56.4 s; Windows 1500/1500, 0 double completions, 57.2 s. So cad115f's failure was intermittent. CI now runs the whole file a second time (seeds 1 and 2, sizes 8 and 64, every known-bad test again), so a flake is caught and annotated before the merge.

## 1. Root cause

Failures seen:
- Windows: `PermissionError: [WinError 5] Access is denied` at `os.replace` in `save()`, after `claim()` had read `pool.json` without the lock (49594d1).
- 1000-worker simulation (`tests/test_job_pool.py`, 1500 jobs): 550 of 1500 finished and 1072 double completions. CI 49377207576 (fd25245) and CI 49382378121 (843dd0e) failed the job-pool step on Linux and on Windows.

Line numbers are `.claude/skills/360-build-factory/scripts/job_pool.py` at 843dd0e unless marked.

**A. One shared file, replaced on every change, read by processes that do not hold the lock.** Every claim, heartbeat and release loads the whole pool and writes it back:

```python
# job_pool.py:261-267 save()
tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
for _ in range(200):
    try:
        _replace(tmp, p)
```

and `claim()` looks at that file before it takes the lock:

```python
# job_pool.py:358 (49594d1:244)
peek = load(pool)                                       # unlocked look first: idle workers rarely take the lock
```

In 49594d1, `load()` used `Path.read_text` (49594d1:139), which opens without `FILE_SHARE_DELETE`. `os.replace` on Windows is `MoveFileExW(..., MOVEFILE_REPLACE_EXISTING)` (CPython 3.12 `Modules/posixmodule.c:5558`), and it fails with `ERROR_ACCESS_DENIED` while any handle has the destination open without share-delete (CPython issue 90161). That is the WinError 5 (measured). fd25245 moved the read under the lock (attempt 1). 843dd0e put the look back with a ctypes share-delete reader and a `FileRenameInfoEx` rename (attempt 2, `job_pool.py:144-246`). That still failed CI on Windows. The run log needs a token to read, so why is inferred, not measured. Any other open of `pool.json`, such as the test's own `jp.load()` sampler or an antivirus scan, hits the same rename. The fix cannot depend on every reader using a special open call.

**B. A lease is kept alive through the same global lock the whole swarm queues on.** A heartbeat needs the pool lock and a full rewrite:

```python
# job_pool.py:380-389 heartbeat()
with PoolLock(pool):
    st = load(pool)
    ...
    save(pool, st)
```

The lock is a process-wide `threading.Lock` (`job_pool.py:91`, not FIFO) in front of the file lock. Each holder parses and rewrites the whole JSON for 1500 jobs (`load` 249-258, `save` 261-271). Picking a job also compares every ready job with every running write (`claimable`, `job_pool.py:344-352`, O(ready × running)). With 1000 workers, one lock round is longer than the lease (the test uses `ttl = 0.01 × workers` = 10 s, `tests/test_job_pool.py:70`). A heartbeat then waits more than `ttl`, `expire()` (`job_pool.py:329-338`) hands the job to another worker while the first is still running it, and both executions complete. That is the 1072 double completions. The third expiry reaches `max_attempts` (`job_pool.py:334`) and fails the job, which is why only 550 finished. The worker also stops heartbeating before it releases (`job_pool.py:555-558`: `done.set(); hb.join()` and only then `release`), so a release that waits in the lock queue holds no live lease.

**C. Stealing a stale lock removes a live one.** Where `fcntl` is missing (Windows), the lock is an `O_EXCL` file that any waiter deletes once it looks old:

```python
# job_pool.py:109-111
if time.time() - ex.stat().st_mtime > self.stale_sec:
    ex.unlink()
```

Two waiters can both see the file as stale. The first deletes it and creates its own lock, then the second deletes that new lock and creates another, and now two processes hold the lock. A holder that is only slow (longer than `stale_sec`, which the process test sets to 2 s) loses its lock the same way. `_append_line` (`job_pool.py:430-441`) has the same pattern with 2 s. That is the most likely cause of the two log lines lost on Windows (p013, p015, row 81).

Summary: the pool's correctness depended on lock-round time (B), on how other programs open a file (A), and on a time-based guess that a lock holder is dead (C). None of the three is a property the pool controls.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| filelock | https://github.com/tox-dev/filelock | MIT (`LICENSE`, "Copyright (c) 2025 Bernát Gábor and contributors") | `_native/_windows.py:89-99`: `LockFileEx` with `LOCKFILE_EXCLUSIVE_LOCK` on byte 0. `_native/_unix.py:70-72`: `flock`. `_soft/_lease.py:98-99`: a lease renewed every `lease_duration / 3` by a heartbeat thread. | A kernel lock, which the OS drops when the holder's process dies, so no lock is stolen on a timer. Heartbeat every third of the lease. No code copied (stdlib `msvcrt.locking` locks the same byte). |
| RQ | https://github.com/rq/rq | BSD-2-Clause (`LICENSE`, "Copyright 2012 Vincent Driessen", 2 clauses) | One key per job. `StartedJobRegistry` holds each running job with its own expiry. A worker heartbeat renews only its own job, and a cleanup pass moves expired jobs to failed or retry. | Per-job lease records, renewed without touching other jobs, and a sweep that turns an expired lease into an explicit event. |
| Celery | https://github.com/celery/celery | BSD-3-Clause (`LICENSE`, "The BSD License (3 Clause, also known as the new BSD license)") | `acks_late` plus the broker's `visibility_timeout`: a message not acknowledged in time is delivered again. The docs say tasks may run twice and should be idempotent. | Be exact about the guarantee: completion is recorded once, and the only way a job runs twice is a holder that stops renewing for a whole lease. |
| Kubernetes Lease (`coordination.k8s.io/v1`) | https://github.com/kubernetes/kubernetes | Apache-2.0 (`LICENSE`) | One Lease object per resource: `holderIdentity`, `leaseDurationSeconds`, `renewTime`, `leaseTransitions`. A candidate takes over only after `renewTime + leaseDurationSeconds`. | Lease per job. The attempt number plays the part of `leaseTransitions` and is the fencing token (Kleppmann, *How to do distributed locking*, 2016). |
| portalocker | https://github.com/wolph/portalocker | BSD-3-Clause (`LICENSE`, "Copyright 2022 Rick van Hattem") | Cross-platform kernel file locks (`msvcrt.locking` or `LockFileEx` on Windows, `fcntl` on POSIX). | Confirms that a stdlib-only kernel lock covers both OSes. No code copied. |
| SQLite `BEGIN IMMEDIATE` queues (persist-queue `SQLiteAckQueue`, litequeue, huey `SqliteHuey`) | https://www.sqlite.org/lang_transaction.html, https://github.com/peter-wangxu/persist-queue | SQLite: public domain (https://www.sqlite.org/copyright.html; the project has no LICENSE file). persist-queue: BSD-3-Clause (`LICENSE`). huey: MIT (`LICENSE`) | A write transaction makes the claim atomic. | Not used. Every write, heartbeats included, would still queue on one database lock, and SQLite's busy handler is a sleep-and-retry loop, not a queue. Problem B would come back as soon as claims are frequent. SQLite also warns against network filesystems (https://www.sqlite.org/useovernet.html), and WAL needs shared memory on one host. |
| Maildir (D. J. Bernstein) | https://cr.yp.to/proto/maildir.html | a protocol description, no licence | One file per message under unique names. A file is created complete and never rewritten, which is safe on NFS without locks. | One small file per state change, created once and never replaced. No reader ever blocks a writer. |
| `open(2)` `O_EXCL`; Win32 `CreateFileW` `CREATE_NEW` | https://man7.org/linux/man-pages/man2/open.2.html, https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-createfilew | Linux man-pages (documentation) | Create-if-absent is atomic: one creator wins and the others get `EEXIST` / `ERROR_FILE_EXISTS`. On NFS this holds for NFSv3 and later (man page). | Every claim, completion, failure and expiry is an atomic create of its own name. |
| git, "racy git" | https://github.com/git/git/blob/master/Documentation/technical/racy-git.txt | GPL-2.0 (`COPYING`) | Timestamps are coarse, so a file changed in the same tick as a cached stat looks unchanged. | A directory or file mtime is only a wake-up hint here. A claim decision never trusts a cached look. No code copied. |

## 3. Method

State moves out of one rewritten JSON file into **one immutable marker file per event**. The pool lock guards only the decision of *which* job to claim.

```
<pool>/jobs/<key>.json      spec, written once (id, kind, args, needs, writes, resources, priority, max_attempts, created)
<pool>/leases/<key>.<n>.<ttl_ms>   attempt n, created O_EXCL by the claimer; mtime = last heartbeat
<pool>/ends/<key>.<n>       attempt n is over without success (failed run, or lease expired), created O_EXCL
<pool>/done/<key>           the job is done, created O_EXCL (exactly one completion)
<pool>/resets/<key>.<n>     requeue of a failed job: attempts up to n no longer count
<pool>/pool.lock            kernel lock: flock (POSIX) or msvcrt.locking on byte 0 (Windows)
```

`<key>` is the id made filename-safe plus 12 hex characters of its SHA-1, so ids with `:` or that differ only in case stay distinct on Windows.

- **Status is a pure function of the names.** `done` if `done/<key>` exists. Otherwise take the latest attempt `n` and `attempts = n - last reset`. If `ends/<key>.<n>` exists, the job is `ready` (or `failed` once attempts reach `max_attempts`). An open lease means `running`, and no attempt means `ready`.
- **Claim** (under the pool lock): list the four folders, pick the best ready job whose needs are done, whose writes overlap no running job, and whose resources the worker offers, then create `leases/<key>.<n+1>.<ttl>` with `O_EXCL`. Write overlap uses ancestor sets, so it is O(depth) per job, not O(ready × running). The attempt number is the fencing token.
- **Heartbeat** (no lock): `os.utime` on the worker's own lease file, after checking that no `ends/<key>.<n>` and no `done/<key>` exist. It touches nothing shared, so 1000 queued claimers cannot delay it.
- **Expiry** (sweep, under the pool lock): a lease whose mtime is older than its ttl gets `ends/<key>.<n>` with "lease expired". The sweep runs at most every `min(ttl)/4` per process. The filesystem's own clock is read by touching `<pool>/.clock`, so lease ages compare like with like (coarse timestamps on ext4, a server's clock on a network share).
- **Release** (no lock): success creates `done/<key>` with `O_EXCL`, and failure creates `ends/<key>.<n>`. A second completer gets `FileExistsError` and its result is dropped. A worker keeps heartbeating until its release has returned.
- **Idle look** (no lock): the same name scan, cached in the process for at most 5 ms. The cache only decides whether to take the lock. A claim always re-lists under the lock.
- **Locks**: `flock` / `msvcrt.locking` on `pool.lock` and on `<log>.lock` for appends. The kernel releases both when the process dies, so there is no `stale_sec` and no stealing.
- **No file is ever replaced or deleted** while the pool runs, so no open handle in any program can make a write fail. Specs are written to `tmp/` and renamed to a name that does not exist yet, which is not a replace.

Why it wins: each of A, B and C is removed rather than tuned. A has no replace left to fail. B: a heartbeat shares no lock, and a claim round is a few directory listings, not a JSON rewrite. C: there is no time-based steal. Exactly-once completion comes from `O_EXCL` on `done/<key>`, which holds on NTFS, ext4, NFSv3+ and SMB (`CREATE_NEW`). Stdlib only, Python 3.8+.

Thresholds and where they come from:
- Heartbeat every `ttl / 3`: filelock `SoftFileLease` default (`_soft/_lease.py:98-99`), unchanged from the old pool.
- Sweep every `min(ttl) / 4`: arithmetic, not tuning. An expired lease is noticed within 1.25 × ttl.
- Idle-look cache 5 ms: below the smallest `poll_min` used anywhere (0.01 s in the test), so a cached look never delays a wake by more than one poll.
- `ttl = 0.01 × workers` in the simulation is unchanged from the test (`tests/test_job_pool.py:70`).

What it will not handle:
- A holder that is alive but makes no heartbeat for a whole ttl (frozen VM, `SIGSTOP`) loses its lease, and the job runs again elsewhere. Its completion is still recorded only once, because the second `done/` create fails. This is the same at-least-once limit Celery and RQ document. Exactly-once *execution* needs the job itself to be idempotent.
- Clock: lease ages are measured on the filesystem's clock (`.clock` probe). A network share whose server clock jumps is not handled.
- Folders on filesystems without atomic `O_EXCL` (NFSv2) or without byte-range or `flock` locks are not supported.
- `requeue` only takes a failed job back. A done job is never re-run by accident.
- The pool folder grows by a few small files per attempt. There is no compaction yet.

## 4. Tests

`tests/test_job_pool.py` runs on Linux and on Windows in CI (`compile, lint, gate` and `claims-windows`). The full 1000-worker run is also in `HANDOFF.md`, "Run on Ubuntu".

Known-good (must pass):
- Swarms of 1, 8, 64 and 1000 simulated workers on a job graph with needs, overlapping writes and background jobs, with 5 % of workers killed mid-job: every job done, zero double completions, zero missing, no job running twice at once, no overlapping writers, every killed worker's job finished after its lease ran out, and idle-while-work under 0.10.
- Fencing: after a lease expires and another worker takes the job, the old holder's heartbeat and release both return False. Failure at `max_attempts` marks the job failed, and requeue makes it ready.
- A new kind in `kinds.json` needs no code change. Resource offers filter jobs.
- 8 real CLI worker processes, 2 killed: 80 jobs done, each completed once by a live worker.

Known-bad (real failures, must fail on the old code and pass on the new):
- **Lease starvation** (the 1000-worker failure): one thread holds the pool lock for longer than a running job's ttl while that job heartbeats. The job must still be running afterwards, and its release must succeed. The old pool expired it.
- **Readers block writers** (the WinError 5 failure): a plain `open()` held on every pool file during claims and releases must not make any of them raise.
- **Stolen lock** (the row 81 failure): a process that holds the pool lock longer than the old 2 s stale limit keeps it, and a second process waits. When the holder is killed, the waiter gets the lock at once without a timer.
- **Double completion**: a second `release(ok=True)` for the same job, after the lease moved on, returns False and leaves exactly one `done/` record.
