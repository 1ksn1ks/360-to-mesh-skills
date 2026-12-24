#!/usr/bin/env python3
"""factory_runner.py - universal queue runner for 360-to-mesh building agents.

Hardware-agnostic and agent-agnostic: every worker is just "an agent CLI command template" plus an
optional LLM endpoint, an optional Blender port and an optional render GPU. Works for one cloud agent,
a few local GPUs, or a swarm of isolated workers. Python 3.8+, stdlib only.

What it does
  1. Reads the queue (wiki/index.md), skips rows with 0 photos, locked ids and SKIP rows.
  2. Each worker claims one building at a time: an atomic lease file <building>/.claim.json (O_CREAT|O_EXCL,
     Windows + POSIX, with heartbeat, stale-lease recovery and release on exit/crash) plus the queue lock; marks it RUNNING.
  3. Copies the Step-0 starter toolkit into <building>/scripts/ref/.
  4. Runs your agent command with a self-contained prompt (strict isolation: own BL_PORT, TEMP, TMPDIR).
  5. Runs artifact_gate.py. A miss writes FAILURE.md (EXPECTED / SAW / DEAD ENDS) next to HANDOFF.md
     and the same session tries again, up to max_attempts (default 3, the first build included). The same
     SAW twice in a row, or a spent budget, stops the row as NEEDS_REVIEW needs-human. The prompt is the same
     for every object. Optional blind VLM judge: "visual_judge_url"
     (+ "visual_judge_model", "visual_judge_max_fail_ratio", "visual_judge_timeout",
     "visual_judge_frames", "visual_judge_min_frames", "visual_judge_seed") in the config's "gate" block
     (or at top level) is passed to the worker's gate command AND to the runner's own gate checks.
     The gate renders the judged sheets itself from the outline-fit metrics; qa/sbs_* is not the judged set.
  6. Marks the row DONE / NEEDS_REVIEW (needs-human on a repeat or a spent budget) and rewrites qa_report.html.
     LLM circuit breaker: a worker checks its llm_endpoint before every claim and waits (llm_wait_max_sec) while it
     is down. While an agent runs, the endpoint is polled; down for llm_down_grace_sec stops the agent, and the row
     goes back to the status it had before the claim instead of being marked failed. llm_breaker_trips such stops
     in a row stop the worker. A dead server never burns through the queue.
  --pass2 upgrades already-started buildings that fail the gate instead of taking new ones. A row that a person set to
  "NEEDS_REVIEW splat-check" is resent too, with the flags of factory_logs/splat_check.json
  (360-scene-merge/scripts/splat_check.py), even when its gate passes.

Usage
  factory_runner.py --config factory.config.json [--quality sharp,soft] [--timeout 5400]
                    [--max-per-worker N] [--max-attempts N] [--pass2] [--only ID] [--workers N]
                    [--dry-run] [--no-health-check]
  factory_runner.py --claim-status DIR                       exit 0 = free, 3 = live claim (prints it)
  factory_runner.py --claim DIR --owner NAME [--ttl SEC]     manual lease for an agent outside the runner (renew = repeat)
  factory_runner.py --release DIR --owner NAME
"""
import argparse
import atexit
import datetime
import html
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from artifact_gate import check_building  # noqa: E402
import review_common  # noqa: F401,E402  registers visual_judge, judge_evidence, blind_naming, planted_defects
import visual_judge  # noqa: E402

try:
    import fcntl  # POSIX; elsewhere the queue lock falls back to an O_EXCL lock file
except ImportError:  # pragma: no cover
    fcntl = None

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
HERE = Path(__file__).resolve().parent              # .../.claude/skills/360-build-factory/scripts
SKILLS = HERE.parents[1]                            # .../.claude/skills  (also inside an installed plugin)
REPO = SKILLS.parents[1]                            # repo / plugin root (AGENTS.md, SCHEMA.md)
GATE = HERE / "artifact_gate.py"
DEFAULT_TOOLKIT = SKILLS / "360-metric-grid" / "scripts"
# flags that let an agent CLI act without asking: the factory runs them unattended for hours
UNATTENDED_FLAGS = ("--dangerously-skip-permissions", "--yolo", "--full-auto", "--dangerously-bypass-approvals-and-sandbox",
                    "--allow-all-tools", "--auto-approve", "--trust-all-tools", "--force")
THREAD_LOCK = threading.Lock()
STATE_LOCK = threading.Lock()
RECORDS = {}


def log(msg):
    print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ----------------------------------------------------------------------------- building leases
# One building = one lease file <building>/.claim.json, created with O_CREAT|O_EXCL: the OS lets exactly one process
# create it (Windows, Linux, macOS; also SMB and NFSv3+ shares, but NOT sync folders like Dropbox/OneDrive - use git
# branch claims there, see references/execution-modes.md). Fields: building, worker, pid, host, started_at,
# heartbeat_at, ttl_sec, mode, agent_pid, token. A lease is LIVE when
#   same host:  the agent process is alive, or the runner pid is alive with a heartbeat younger than ttl_sec;
#   other host: the heartbeat is younger than ttl_sec (keep the machines' clocks in sync).
# Anything else is STALE and the next claimer removes it - under a short O_EXCL mutex (.claim.json.lock) and only if
# the token is still the one judged stale, so two recoverers can never delete each other's fresh lease.
CLAIM_FILE = ".claim.json"
HOST = socket.gethostname()
HELD = {}                      # token -> Lease, released at exit / on a signal
HELD_LOCK = threading.Lock()
ACTIVE_PROCS = set()           # running agent processes, killed on a signal before the leases are released


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def parse_ts(s):
    try:
        return datetime.datetime.fromisoformat(str(s)).timestamp()
    except (TypeError, ValueError):
        return None


def pid_alive(pid):
    """True if a process with this pid exists on this machine (Windows: OpenProcess; POSIX: kill 0)."""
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
        h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5             # access denied: it exists
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(h))
        return bool(ok) and code.value == 259               # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _retry(fn, *args):
    """Windows refuses to replace/delete a file another process has open for a moment: retry briefly."""
    for i in range(100):
        try:
            return fn(*args)
        except PermissionError:
            if i == 99:
                raise
            time.sleep(0.02)


def _read_json(path):
    """(dict or None, exists). None + exists = empty or half-written file."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return None, False
    except OSError:                                         # being replaced right now (Windows)
        return None, True
    try:
        d = json.loads(raw)
        return (d if isinstance(d, dict) else None), True
    except ValueError:
        return None, True


def _age(path):
    try:
        return time.time() - os.path.getmtime(path)
    except OSError:
        return 0.0


class ExclLock:
    """Cross-process mutex from an O_CREAT|O_EXCL lock file (works where fcntl does not, e.g. Windows).
    A lock left by a crashed holder is broken when its pid is dead (same host) or it is older than stale_sec."""

    def __init__(self, path, timeout=60.0, stale_sec=120.0):
        self.path, self.timeout, self.stale_sec = str(path), timeout, stale_sec

    def __enter__(self):
        t0 = time.time()
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                busy = True
            except PermissionError:
                # Windows raises this, not FileExistsError, when another process still has the lock file open.
                if not os.path.exists(self.path):
                    raise
                busy = True
            else:
                busy = False
            if busy:
                if self._stale():
                    try:
                        _retry(os.remove, self.path)
                    except (FileNotFoundError, PermissionError):
                        pass
                    continue
                if time.time() - t0 > self.timeout:
                    raise TimeoutError(f"lock {self.path} held for more than {self.timeout:.0f} s")
                time.sleep(0.01 + 0.04 * (uuid.uuid4().int % 100) / 100)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"pid": os.getpid(), "host": HOST, "at": now_iso()}, fh)
            return self

    def _stale(self):
        d, exists = _read_json(self.path)
        if not exists:
            return False
        age = _age(self.path)
        if d is None:
            return age > 10
        if d.get("host") == HOST and not pid_alive(d.get("pid")):
            return True
        return age > self.stale_sec

    def __exit__(self, *exc):
        try:
            _retry(os.remove, self.path)
        except FileNotFoundError:
            pass


def claim_live(info, now=None):
    now = time.time() if now is None else now
    beat = parse_ts(info.get("heartbeat_at") or info.get("started_at"))
    try:
        ttl = float(info.get("ttl_sec") or 0)
    except (TypeError, ValueError):
        ttl = 0.0
    fresh = beat is not None and now - beat <= ttl
    if info.get("host") == HOST:
        if pid_alive(info.get("agent_pid")):                # an agent still works there, even if its runner died
            return True
        if info.get("pid") is None:                         # manual claim (--claim): heartbeat / ttl only
            return fresh
        return pid_alive(info.get("pid")) and fresh
    return fresh


def claim_state(bdir):
    """(info or None, 'free' | 'live' | 'stale') for a building folder."""
    path = Path(bdir) / CLAIM_FILE
    info, exists = _read_json(path)
    if not exists:
        return None, "free"
    if info is None:                                        # created a moment ago and not written yet, or garbage
        return None, ("stale" if _age(path) > 30 else "live")
    return info, ("live" if claim_live(info) else "stale")


class Lease:
    def __init__(self, path, info, heartbeat=True):
        self.path, self.info, self.token = Path(path), dict(info), info["token"]
        self.lost = False
        self._stop = threading.Event()
        with HELD_LOCK:
            HELD[self.token] = self
        if heartbeat:
            every = max(1.0, min(60.0, float(info["ttl_sec"]) / 3.0))
            threading.Thread(target=self._beat, args=(every,), daemon=True).start()

    def _mutex(self):
        return ExclLock(str(self.path) + ".lock", timeout=30, stale_sec=60)

    def update(self, **fields):
        """Rewrite the lease atomically (temp file + os.replace) if it is still ours; False = lost."""
        with self._mutex():
            cur, _ = _read_json(self.path)
            if not cur or cur.get("token") != self.token:
                self.lost = True
                return False
            self.info.update(fields)
            tmp = self.path.with_name(f".claim.{self.token}.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.info, fh, indent=1)
            _retry(os.replace, tmp, self.path)
            return True

    def _beat(self, every):
        while not self._stop.wait(every):
            try:
                ok = self.update(heartbeat_at=now_iso())
            except Exception as exc:                        # a missed beat is not fatal; ttl_sec covers a few
                log(f"heartbeat on {self.path} failed: {exc}")
                continue
            if not ok:
                log(f"WARNING: lease {self.path} was taken over (heartbeat stalled past ttl?)")
                return

    def release(self):
        self._stop.set()
        with HELD_LOCK:
            HELD.pop(self.token, None)
        try:
            with self._mutex():
                cur, _ = _read_json(self.path)
                if cur and cur.get("token") == self.token:
                    _retry(os.remove, self.path)
        except FileNotFoundError:
            pass


def try_claim(bdir, worker, ttl_sec, mode="queue", building=None, pid="self", heartbeat=True):
    """Atomically take the lease on a building folder. Returns a Lease, or None if someone else holds it."""
    bdir = Path(bdir)
    bdir.mkdir(parents=True, exist_ok=True)
    path = bdir / CLAIM_FILE
    for _ in range(3):
        info = {"building": building or bdir.name, "worker": str(worker), "pid": os.getpid() if pid == "self" else pid,
                "host": HOST, "started_at": now_iso(), "heartbeat_at": now_iso(), "ttl_sec": int(ttl_sec),
                "mode": mode, "agent_pid": None, "token": uuid.uuid4().hex}
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            old, state = claim_state(bdir)
            if state != "stale":
                return None
            with ExclLock(str(path) + ".lock", timeout=30, stale_sec=60):
                cur, st2 = claim_state(bdir)
                if st2 == "stale" and (cur or {}).get("token") == (old or {}).get("token"):
                    try:
                        _retry(os.remove, path)
                    except FileNotFoundError:
                        pass
                    who = f"{old.get('worker')}@{old.get('host')} pid {old.get('pid')}" if old else "unreadable"
                    log(f"recovered stale claim on {bdir.name} ({who})")
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(info, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        return Lease(path, info, heartbeat=heartbeat)
    return None


def release_all():
    with HELD_LOCK:
        leases = list(HELD.values())
    for lease in leases:
        try:
            lease.release()
        except Exception:
            pass


def stop_agents():
    for p in list(ACTIVE_PROCS):
        try:
            if os.name == "nt":
                p.kill()
            else:
                os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            pass


def install_stop_signals(handler):
    """Stop on SIGINT and SIGTERM only. SIGHUP is ignored.

    nohup sets SIGHUP to ignore, then Python installs whatever this function registers and
    that replaces the ignore. Treating SIGHUP as a stop made `nohup ... &` die with exit 129
    when the terminal closed. A detached run is stopped with SIGTERM (or Ctrl-C in the foreground).
    """
    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)
    if hasattr(signal, "SIGBREAK"):                     # Windows console close
        signal.signal(signal.SIGBREAK, handler)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)


def _on_signal(signum, frame):
    log(f"signal {signum}: stopping agents and releasing building claims")
    stop_agents()
    release_all()
    os._exit(128 + int(signum))


atexit.register(release_all)


# ----------------------------------------------------------------------------- one row, one session
NOTE_FILE = "FAILURE.md"
DEFAULT_MAX_ATTEMPTS = 3


def mismatch_key(text):
    """comparison key: case, counts, file names and punctuation do not make a new failure."""
    t = (text or "").lower()
    t = re.sub(r"\b[\w./\\-]+\.(?:jpg|jpeg|png|webp|blend)\b", " ", t)
    t = re.sub(r"\bcurrently\s+\d+\b", " ", t)
    t = re.sub(r"\b\d+(?:\.\d+)?\b", " ", t)
    t = re.sub(r"[^a-z+]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def saw_text(gate):
    missing = (gate or {}).get("missing") or []
    lines = [str(m).strip() for m in missing if str(m).strip()]
    return "\n".join(lines) or "gate not ok"


def read_saw(bdir):
    path = Path(bdir) / NOTE_FILE
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="ignore")
    found = re.search(r"(?ms)^SAW[ \t]+(.*?)(?=^DEAD ENDS\b|\Z)", text)
    return found.group(1).strip() if found else ""


def write_mismatch(bdir, saw, attempt, max_attempts):
    body = (
        "EXPECTED    the gate passes: the photo and the render agree, and every geometric check that ran passed\n"
        f"SAW         {saw}\n"
        f"DEAD ENDS   attempt {attempt} of {max_attempts}: the same mismatch again stops this row\n"
    )
    (Path(bdir) / NOTE_FILE).write_text(body, encoding="utf-8")


def clear_mismatch(bdir):
    path = Path(bdir) / NOTE_FILE
    if path.is_file():
        path.unlink()


def session_step(bdir, gate, attempt, max_attempts=DEFAULT_MAX_ATTEMPTS):
    """One attempt of the row. stop is None, 'repeat' or 'budget'. A pass removes FAILURE.md.

    The same normalised SAW as the note already on disk stops the row. A different SAW stops it
    only when this attempt is the last one allowed. A check that did not run is not a pass:
    the caller passes ok False and the missing line.
    """
    limit = max(1, int(max_attempts))
    if bool((gate or {}).get("ok")):
        clear_mismatch(bdir)
        return {"stop": None, "again": False, "saw": ""}
    saw = saw_text(gate)
    prev = read_saw(bdir)
    same = bool(prev) and mismatch_key(prev) == mismatch_key(saw)
    if same:
        stop, again = "repeat", False
    elif int(attempt) >= limit:
        stop, again = "budget", False
    else:
        stop, again = None, True
    write_mismatch(bdir, saw, attempt, limit)
    return {"stop": stop, "again": again, "saw": saw}


def queue_status(stop, pass2, wid, mins):
    """queue cell for a stopped row. None when the loop has not stopped."""
    if stop not in ("repeat", "budget"):
        return None
    p2 = "pass2 " if pass2 else ""
    return f"NEEDS_REVIEW {p2}needs-human {stop} (W{wid}, {mins:.0f}m)"


# ----------------------------------------------------------------------------- config
DEFAULTS = {
    "scene_root": ".", "wiki_dir": "wiki", "queue_path": "wiki/index.md", "report_path": "qa_report.html",
    "log_dir": "factory_logs", "toolkit_dir": "", "toolkit_files": ["frame.py", "grid.py", "sbs.py", "views.py"],
    "locked_ids": [], "qualities": ["sharp"], "timeout_sec": 5400, "repair_timeout_sec": 2400,
    "max_attempts": DEFAULT_MAX_ATTEMPTS,
    "min_blends": 3, "min_qa_images": 12, "command": [], "prompt_via_stdin": False,
    "llm_health_path": "/health", "blender_command": [], "workers": [],
    "gate": {},   # extra artifact_gate options: min_dim, strict, mesh_check, blender, max_tris, collection, fresh_slack
    "claim_ttl_sec": 900,   # a lease whose heartbeat is older than this is stale (heartbeat every min(60, ttl/3) s)
    "reset_blender": True,  # wipe the worker's Blender to an empty, unsaved scene before every building (no scene bleed)
    # LLM server circuit breaker (workers with an llm_endpoint; off with --no-health-check)
    "llm_watch_sec": 30,        # health poll while an agent runs
    "llm_down_grace_sec": 90,   # endpoint down this long during a run -> stop the agent, give the row back untouched
    "llm_wait_max_sec": 1800,   # before a claim, wait this long for a down endpoint, then stop the worker
    "llm_breaker_trips": 2,     # this many infra stops in a row (no build in between) stop the worker
    # per-stage sessions stay available. The template leaves per_stage false, so a run uses the row loop.
    "sessions": {"per_stage": False, "stage_timeout_sec": 0, "stages": []},
}
LLM_DOWN_RC = -3                # run_agent return code: the agent was stopped because its LLM endpoint went down
GATE_KEYS = ("strict", "min_dim", "fresh_slack", "mesh_check", "blender", "max_tris", "collection", "outlier_m",
             "colour_check", "colour_max_de", "require_fit_pass", "parts_check", "review_audit")


def resolve_toolkit(td, root, base):
    """Toolkit folder: absolute path, else relative to the scene root, the config file, or this repo/plugin.
    Empty -> the toolkit that ships next to this runner. Returns (path or None, list of places tried)."""
    if not td:
        return (DEFAULT_TOOLKIT if DEFAULT_TOOLKIT.is_dir() else None), [str(DEFAULT_TOOLKIT)]
    p = Path(td).expanduser()
    cands = [p] if p.is_absolute() else [root / p, base / p, REPO / p, SKILLS / p]
    for c in cands:
        if c.resolve().is_dir():
            return c.resolve(), [str(c) for c in cands]
    return None, [str(c.resolve()) for c in cands]


def toolkit_problems(cfg):
    if cfg["_toolkit"] is None:
        return [f"toolkit_dir '{cfg['toolkit_dir']}' not found; tried: " + "; ".join(cfg["_toolkit_tried"])
                + "  (leave toolkit_dir empty to use the toolkit that ships with this runner)"]
    miss = [fn for fn in cfg["toolkit_files"] if not (cfg["_toolkit"] / fn).is_file()]
    return [f"toolkit {cfg['_toolkit']} lacks: {', '.join(miss)}"] if miss else []


def unattended(cmd):
    return [t for t in cmd if str(t) in UNATTENDED_FLAGS]


def in_container():
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv") or bool(os.environ.get("container"))


def warn_unattended(workers):
    flagged = {w["id"]: unattended(w["command"]) for w in workers if unattended(w["command"])}
    if not flagged:
        return
    where = "a container was detected" if in_container() else "NO container detected"
    print("\n" + "!" * 100)
    print("WARNING: unattended agents with permission checks switched off: "
          + "; ".join(f"worker {k}: {' '.join(v)}" for k, v in flagged.items()))
    print(f"  ({where}.) These agents run shell commands for hours without asking anyone. Run the factory only")
    print("  * inside a container or VM that mounts just the scene folder (and this repo read-only), or")
    print("  * as a dedicated OS user that can write only the scene folder,")
    print("  with no SSH keys, cloud credentials, browser profiles or tokens in its environment or home folder.")
    print("  See .claude/skills/360-build-factory/references/execution-modes.md -> 'Unattended runs: sandbox first'.")
    print("!" * 100 + "\n", flush=True)


def gate_cmd(cfg, rel_dir):
    """The exact gate command the agent must run (absolute script path, same options as the factory uses)."""
    g = cfg.get("gate") or {}
    flags = [f"--min-blends {cfg['min_blends']}", f"--min-qa {cfg['min_qa_images']}"]
    if judge_mode(cfg) != "off":
        flags += [f'{flag} "{judge_opt(cfg, key)}"' for key, flag in JUDGE_FLAGS if judge_opt(cfg, key) not in (None, "")]
        flags.append(f"--visual-judge-mode {judge_mode(cfg)}")
    if g.get("strict"):
        flags.append("--strict")
    if g.get("min_dim"):
        flags.append(f"--min-dim {g['min_dim']}")
    if g.get("mesh_check"):
        flags.append("--mesh-check")
        if g.get("blender"):
            flags.append(f'--blender "{g["blender"]}"')
        if g.get("max_tris"):
            flags.append(f"--max-tris {g['max_tris']}")
        if g.get("collection"):
            flags.append(f'--collection "{g["collection"]}"')
        if g.get("outlier_m") is not None:
            flags.append(f"--outlier-m {g['outlier_m']}")
        flags.append(f'--queue "{cfg["_queue"]}"')
    if g.get("require_fit_pass"):
        flags.append("--require-fit-pass")
    flags.append(f"--parts-check {g.get('parts_check') or 'off'}")     # the same mode the factory's own check uses
    flags.append(f"--review-audit {g.get('review_audit') or 'off'}")
    if g.get("colour_check"):
        flags.append("--colour-check")
        if g.get("colour_max_de"):
            flags.append(f"--colour-max-de {g['colour_max_de']}")
        if g.get("blender") and not g.get("mesh_check"):
            flags.append(f'--blender "{g["blender"]}"')
    return f'python3 "{GATE}" {rel_dir} ' + " ".join(flags)


JUDGE_FLAGS = (("visual_judge_url", "--visual-judge-url"), ("visual_judge_model", "--visual-judge-model"),
               ("visual_judge_max_fail_ratio", "--visual-judge-max-fail-ratio"),
               ("visual_judge_timeout", "--visual-judge-timeout"),
               ("visual_judge_frames", "--judge-frames"),
               ("visual_judge_min_frames", "--min-judge-frames"),
               ("visual_judge_seed", "--visual-judge-seed"),
               ("visual_judge_prompt", "--visual-judge-prompt"))


def judge_opt(cfg, key):
    """a visual-judge option from the config's "gate" block, else from its top level (None = not set)."""
    g = cfg.get("gate") or {}
    return g[key] if g.get(key) not in (None, "") else cfg.get(key)


def judge_mode(cfg):
    """gate.visual_judge_mode: off (default) | advisory | block. off, or no visual_judge_url, = no judge call."""
    mode = str(judge_opt(cfg, "visual_judge_mode") or "off").lower()
    if mode not in visual_judge.MODES:
        raise SystemExit(f"gate.visual_judge_mode {mode!r}: use one of {visual_judge.MODES}")
    return mode if judge_opt(cfg, "visual_judge_url") else "off"


def with_visual_judge(check):
    """the runner's gate check + the optional blind VLM judge, with the same options as the worker's gate command."""
    def run(cfg, bdir):
        rep = check(cfg, bdir)
        url = judge_opt(cfg, "visual_judge_url")
        if judge_mode(cfg) != "off":
            visual_judge.load_prompt(judge_opt(cfg, "visual_judge_prompt"))
            g = cfg.get("gate") or {}
            ratio, tmo = judge_opt(cfg, "visual_judge_max_fail_ratio"), judge_opt(cfg, "visual_judge_timeout")
            n, minimum = judge_opt(cfg, "visual_judge_frames"), judge_opt(cfg, "visual_judge_min_frames")
            seed = judge_opt(cfg, "visual_judge_seed")
            sanity = {key: g["judge_" + key] for key in
                      ("uniform_frac", "flat_frac", "black_frac", "black_level", "min_cover", "max_cover", "min_px")
                      if g.get("judge_" + key) is not None}
            visual_judge.apply_to_report(
                rep, bdir, url, judge_opt(cfg, "visual_judge_model") or "qa-judge",
                visual_judge.DEFAULT_FAIL_RATIO if ratio is None else float(ratio),
                120 if tmo is None else float(tmo),
                blender=g.get("blender") or os.environ.get("BLENDER"),
                n=4 if n is None else int(n), min_frames=3 if minimum is None else int(minimum),
                seed=visual_judge.DEFAULT_SEED if seed is None else int(seed),
                collection=g.get("collection"), mode=judge_mode(cfg), **sanity)
        return rep
    return run


@with_visual_judge
def gate_check(cfg, bdir):
    opts = {k: v for k, v in (cfg.get("gate") or {}).items() if k in GATE_KEYS}
    return check_building(bdir, cfg["min_blends"], cfg["min_qa_images"], queue=cfg["_queue"], **opts)


def load_config(path):
    cfg_path = Path(path).expanduser().resolve()
    with open(cfg_path, "r", encoding="utf-8") as fh:
        user = json.load(fh)
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in user.items() if not k.startswith("_")})
    base = cfg_path.parent
    root = (base / cfg["scene_root"]).resolve()
    cfg["_root"] = root
    cfg["_wiki"] = (root / cfg["wiki_dir"]).resolve()
    cfg["_queue"] = (root / cfg["queue_path"]).resolve()
    cfg["_report"] = (root / cfg["report_path"]).resolve()
    cfg["_logs"] = (root / cfg["log_dir"]).resolve()
    cfg["_toolkit"], cfg["_toolkit_tried"] = resolve_toolkit(cfg["toolkit_dir"], root, base)
    workers = []
    for i, w in enumerate(cfg["workers"] or [{}]):
        m = {"id": i, "command": cfg["command"], "model": "", "llm_endpoint": None, "blender_port": None,
             "render_gpu": None, "timeout_sec": cfg["timeout_sec"], "qualities": cfg["qualities"],
             "tmp_dir": None, "env": {}, "cwd": None, "blender_command": cfg["blender_command"]}
        m.update(w)
        m["tmp"] = Path(m["tmp_dir"]).expanduser() if m["tmp_dir"] else Path(os.environ.get("TMPDIR", "/tmp")) / f"factory_w{m['id']}"
        m["cwd_path"] = Path(m["cwd"]).expanduser() if m["cwd"] else root
        workers.append(m)
    cfg["_workers"] = workers
    return cfg


# ----------------------------------------------------------------------------- queue
class Queue:
    def __init__(self, path):
        self.path = Path(path)

    def _read(self):
        lines = self.path.read_text(encoding="utf-8", errors="ignore").splitlines()
        header, rows = None, []
        for idx, line in enumerate(lines):
            s = line.strip()
            if not s.startswith("|"):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            low = [c.lower() for c in cells]
            if header is None:
                if "id" in low and "status" in low:
                    header = low
                continue
            if all(re.fullmatch(r":?-{2,}:?", c) or c == "" for c in cells) or len(cells) != len(header):
                continue
            row = dict(zip(header, cells))
            row["_idx"] = idx
            row["_cells"] = cells
            row["_header"] = header
            pcol = next((h for h in header if h.startswith("photos")), None)   # "photos", "photos <25 m", ...
            if pcol:
                row["photos"] = row[pcol]
            m = re.search(r"\d+", row.get("photos", "") or "")
            row["photos_n"] = int(m.group(0)) if m else (0 if pcol else 1)
            rows.append(row)
        return lines, rows

    def rows(self):
        with self._lock():
            return self._read()[1]

    def _lock(self):
        q = self

        class _L:
            def __enter__(self_inner):
                THREAD_LOCK.acquire()
                self_inner.fh = self_inner.xl = None
                try:
                    if fcntl is not None:
                        self_inner.fh = open(str(q.path) + ".lock", "w")
                        fcntl.flock(self_inner.fh, fcntl.LOCK_EX)
                    else:                                   # Windows: atomic lock file instead of flock
                        self_inner.xl = ExclLock(str(q.path) + ".xlock", timeout=900, stale_sec=900).__enter__()
                except BaseException:
                    THREAD_LOCK.release()
                    raise
                return self_inner

            def __exit__(self_inner, *exc):
                try:
                    if self_inner.fh is not None:
                        fcntl.flock(self_inner.fh, fcntl.LOCK_UN)
                        self_inner.fh.close()
                    if self_inner.xl is not None:
                        self_inner.xl.__exit__()
                finally:
                    THREAD_LOCK.release()

        return _L()

    def _set_status(self, lines, row, status):
        cells = list(row["_cells"])
        cells[row["_header"].index("status")] = status
        lines[row["_idx"]] = "| " + " | ".join(cells) + " |"

    def set_status(self, bid, status):
        with self._lock():
            lines, rows = self._read()
            for r in rows:
                if r["id"] == bid:
                    self._set_status(lines, r, status)
                    break
            self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

def only_ids(only):
    """--only: one id or a comma-separated list (case-insensitive)."""
    return {t.strip().upper() for t in str(only or "").split(",") if t.strip()}


SPLAT_MARK = "NEEDS_REVIEW splat-check"


def splat_flags(path):
    """{id: [flag, ...]} for the buildings splat_check.py flagged; {} when there is no readable report."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = doc.get("buildings") or {}
    return {bid: list(rows.get(bid, {}).get("flags") or ["flagged by splat_check"]) for bid in doc.get("flagged") or []}


def order_candidates(rows, cfg, qualities, skip, pass2, only=None):
    """The rows claim() would consider, in the order it would try them.

    Live leases are skipped. In normal mode, a recovered RUNNING row and an IN PROGRESS row come
    before todo, and each of those groups keeps queue order. A SPLAT_MARK row (set by hand after
    splat_check.py flagged the building) is a pass-2 candidate even when the gate currently passes.
    """
    cands = []
    for r in rows:
        st = r.get("status", "")
        su = st.upper()
        if r["id"] in skip or r["id"] in cfg["locked_ids"] or (only and r["id"].upper() not in only_ids(only)):
            continue
        if r["photos_n"] <= 0 or su.startswith("SKIP"):
            continue
        if pass2 and su.startswith("NEEDS_REVIEW") and "PASS2" in su:
            continue
        if qualities is not None and "quality" in r and r["quality"] not in qualities:
            continue
        bdir = cfg["_wiki"] / r["id"].lower()
        if claim_state(bdir)[1] == "live":
            continue
        r["recovered"] = su.startswith(("RUNNING", "PASS2"))
        if pass2:
            if not bdir.is_dir():
                continue
            if su.startswith("NEEDS_REVIEW") and "SPLAT" in su:
                flags = splat_flags(Path(cfg["_logs"]) / "splat_check.json")
                r["gate_before"] = {"ok": False, "missing": ["splat check: " + f for f in
                                                             flags.get(r["id"], ["see factory_logs/splat_check.json"])]}
                cands.append(r)
                continue
            gate = gate_check(cfg, bdir)
            if gate_infra(gate):                            # a model did not load: not a rebuild reason
                record_infra_error(cfg, r["id"], "pass2 candidate", gate_infra(gate))
                continue
            if not gate["ok"]:
                r["gate_before"] = gate
                cands.append(r)
        elif r["recovered"] or su.startswith("IN PROGRESS") or st.lower() == "todo":
            cands.append(r)
    if not pass2:
        cands.sort(key=lambda r: 0 if r["recovered"] or r.get("status", "").upper().startswith("IN PROGRESS") else 1)
    return cands


def _queue_claim(self, worker, cfg, qualities, skip, pass2, only=None, dry=False):
    """(row, Lease) for the next building this worker may take, or (None, None). The lease is taken before the
    row is marked RUNNING and released after the final status is written, so a RUNNING row without a live lease
    was left by a crashed runner and is recovered here. The candidate order is order_candidates()."""
    wid = worker["id"]
    with self._lock():
        lines, rows = self._read()
        cands = order_candidates(rows, cfg, qualities, skip, pass2, only)
        if dry:
            return (cands[0] if cands else None), None
        for pick in cands:
            lease = try_claim(cfg["_wiki"] / pick["id"].lower(), f"W{wid}", cfg["claim_ttl_sec"],
                              mode="pass2" if pass2 else "queue", building=pick["id"])
            if lease is None:
                continue
            if pick["recovered"]:
                log(f"[W{wid}] {pick['id']} was '{pick.get('status', '')}' with no live claim (crashed run) -> recovering")
            tag = "PASS2" if pass2 else "RUNNING"
            self._set_status(lines, pick, f"{tag} (W{wid} {datetime.datetime.now().strftime('%Y-%m-%dT%H:%M')})")
            self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return pick, lease
        return None, None


Queue.claim = _queue_claim


# ----------------------------------------------------------------------------- infra
def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=2):
            return True
    except Exception:
        return False


def llm_healthy(endpoint, path):
    try:
        with urllib.request.urlopen(endpoint.rstrip("/") + path, timeout=5) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def llm_check_on(cfg, worker):
    return bool(worker.get("llm_endpoint")) and cfg.get("_health_check", True)


def wait_for_llm(cfg, worker, sleep=time.sleep, clock=time.monotonic):
    """True once the worker's endpoint is healthy (or not checked); False after llm_wait_max_sec."""
    if not llm_check_on(cfg, worker):
        return True
    ep, path, wid = worker["llm_endpoint"], cfg.get("llm_health_path") or "/health", worker["id"]
    if llm_healthy(ep, path):
        return True
    limit = float(cfg.get("llm_wait_max_sec", 1800))
    start, delay = clock(), 5.0
    log(f"[W{wid}] LLM endpoint {ep}{path} is down; pausing this worker (up to {limit:.0f} s)")
    while clock() - start < limit:
        sleep(min(delay, max(0.0, limit - (clock() - start))))
        if llm_healthy(ep, path):
            log(f"[W{wid}] LLM endpoint {ep} is back after {clock() - start:.0f} s; resuming")
            return True
        delay = min(delay * 2, 60.0)
    log(f"[W{wid}] LLM endpoint {ep} still down after {limit:.0f} s; stopping this worker (queue rows untouched)")
    return False


class LlmWatch:
    """Polls the worker's endpoint while its agent runs; kills the agent once it has been down for the grace time."""

    def __init__(self, cfg, worker, proc):
        self.cfg, self.worker, self.proc = cfg, worker, proc
        self.tripped = False
        self.done = threading.Event()
        self.thread = None
        if llm_check_on(cfg, worker):
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def _run(self):
        every = max(1.0, float(self.cfg.get("llm_watch_sec", 30)))
        grace = float(self.cfg.get("llm_down_grace_sec", 90))
        path = self.cfg.get("llm_health_path") or "/health"
        down_since = None
        while not self.done.wait(every):
            if llm_healthy(self.worker["llm_endpoint"], path):
                down_since = None
                continue
            now = time.monotonic()
            down_since = down_since or now
            if now - down_since >= grace:
                self.tripped = True
                log(f"[W{self.worker['id']}] LLM endpoint {self.worker['llm_endpoint']} down for {now - down_since:.0f} s; "
                    "stopping the agent")
                kill_tree(self.proc)
                return

    def stop(self):
        self.done.set()


def kill_tree(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def fill(template, mapping):
    out = []
    for item in template:
        s = str(item)
        for k, v in mapping.items():
            s = s.replace("{" + k + "}", str(v))
        out.append(s)
    return out


def worker_env(worker, building_id=None, building_dir=None):
    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in (worker.get("env") or {}).items()})
    env["FACTORY_WORKER_ID"] = str(worker["id"])
    env["TEMP"] = env["TMPDIR"] = env["TMP"] = str(worker["tmp"])
    if worker.get("blender_port"):
        env["BL_PORT"] = str(worker["blender_port"])
    if worker.get("llm_endpoint"):
        env["LLM_ENDPOINT"] = worker["llm_endpoint"]
    if building_id:
        env["FACTORY_BUILDING_ID"] = str(building_id)
    if building_dir:
        env["FACTORY_BUILDING_DIR"] = str(building_dir)
    return env


def ensure_blender(cfg, worker):
    port = worker.get("blender_port")
    if not port:
        return True
    if port_open(port):
        log(f"[W{worker['id']}] Blender bridge already on :{port}")
        return True
    if not worker.get("blender_command"):
        log(f"ERROR: nothing listens on blender_port {port} and no blender_command is configured")
        return False
    worker["tmp"].mkdir(parents=True, exist_ok=True)
    env = worker_env(worker)
    if worker.get("render_gpu") not in (None, ""):
        env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
        env["CUDA_VISIBLE_DEVICES"] = str(worker["render_gpu"])
    cmd = fill(worker["blender_command"], {"blender_port": port, "scene_root": cfg["_root"], "worker_id": worker["id"],
                                          "skills_dir": SKILLS})
    cfg["_logs"].mkdir(parents=True, exist_ok=True)
    blog = cfg["_logs"] / f"blender_W{worker['id']}.log"
    log(f"[W{worker['id']}] launching Blender on :{port} (render GPU {worker.get('render_gpu')}) -> {blog.name}")
    with open(blog, "w") as lf:
        subprocess.Popen(cmd, cwd=str(cfg["_root"]), env=env, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(60):
        if port_open(port):
            return True
        time.sleep(1)
    log(f"ERROR: Blender did not open :{port} within 60 s (see {blog})")
    return False


def reset_blender(cfg, worker):
    """-> (ok, message). Before every building: the worker's Blender is wiped to an empty, unsaved scene (see
    blender_client.RESET_CODE), so meshes of the previous building cannot leak into the next .blend. Starts the bridge
    if nothing listens yet; one retry. Off with "reset_blender": false (or no blender_port)."""
    port = worker.get("blender_port")
    if not port or not cfg.get("reset_blender", True):
        return True, "no reset (no blender_port or reset_blender off)"
    sys.path.insert(0, str(SKILLS / "360-staged-modelling" / "scripts"))
    import blender_client
    token = (worker.get("env") or {}).get("BLENDER_BRIDGE_TOKEN") or os.environ.get("BLENDER_BRIDGE_TOKEN")
    msg = "not tried"
    for attempt in (1, 2):
        if not port_open(port) and not ensure_blender(cfg, worker):
            msg = f"no Blender on :{port}"
            continue
        ok, msg = blender_client.reset(port, 120, token)
        if ok:
            return True, msg
        log(f"[W{worker['id']}] Blender reset on :{port} failed (attempt {attempt}): {msg}")
        time.sleep(2)
    return False, msg


def claim_session(cfg, worker, bid, bdir):
    """Tell this worker's Blender that saves belong to `bid` only. -> (ok, message).

    Runs after the reset, so a session that was switched to another building's file cannot be
    saved under this id. No blender_port: nothing to claim.
    """
    port = worker.get("blender_port")
    if not port:
        return True, "no blender port"
    sys.path.insert(0, str(SKILLS / "360-staged-modelling" / "scripts"))
    import blender_client
    token = (worker.get("env") or {}).get("BLENDER_BRIDGE_TOKEN") or os.environ.get("BLENDER_BRIDGE_TOKEN")
    return blender_client.claim_building(port, bid, str(bdir), 60, token)


def scaffold_toolkit(cfg, bid):
    src = cfg.get("_toolkit")
    dst = cfg["_wiki"] / bid.lower() / "scripts" / "ref"
    copied = []
    if not src or not src.exists():
        return copied
    dst.mkdir(parents=True, exist_ok=True)
    for fn in cfg["toolkit_files"]:
        if (src / fn).exists() and not (dst / fn).exists():
            shutil.copy2(src / fn, dst / fn)
            copied.append(fn)
    return copied


def run_agent(cfg, worker, prompt, log_file, timeout_sec, append, row, lease=None):
    bid = row["id"]
    bdir = cfg["_wiki"] / bid.lower()
    worker["tmp"].mkdir(parents=True, exist_ok=True)
    pf = worker["tmp"] / f"prompt_{bid}.txt"
    pf.write_text(prompt, encoding="utf-8")
    ep = worker.get("llm_endpoint") or ""
    mapping = {"prompt": prompt, "prompt_file": pf, "building_id": bid, "building_dir": bdir,
               "scene_root": cfg["_root"], "worker_id": worker["id"], "llm_endpoint": ep,
               "llm_base_url": (ep.rstrip("/") + "/v1") if ep else "", "model": worker.get("model", ""),
               "blender_port": worker.get("blender_port") or "", "skills_dir": SKILLS}
    cmd = fill(worker["command"], mapping)
    if not cmd:
        raise RuntimeError("no agent 'command' configured for worker %s" % worker["id"])
    try:
        with open(log_file, "a" if append else "w", encoding="utf-8") as lf:
            if append:
                lf.write("\n\n================ AUTO REPAIR ROUND ================\n\n")
            proc = subprocess.Popen(cmd, cwd=str(worker["cwd_path"]),
                                    env=worker_env(worker, bid, str(bdir)),
                                    stdin=subprocess.PIPE if cfg["prompt_via_stdin"] else subprocess.DEVNULL,
                                    stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
            ACTIVE_PROCS.add(proc)
            if lease is not None:
                lease.update(agent_pid=proc.pid)
            watch = LlmWatch(cfg, worker, proc)
            try:
                proc.communicate(prompt.encode("utf-8") if cfg["prompt_via_stdin"] else None, timeout=timeout_sec)
                if watch.tripped:
                    lf.write(f"\n[FACTORY] agent stopped: LLM endpoint {worker.get('llm_endpoint')} went down\n")
                    return LLM_DOWN_RC, False
                return proc.returncode, False
            except subprocess.TimeoutExpired:
                kill_tree(proc)
                try:
                    proc.wait(timeout=15)
                except Exception:
                    pass
                return -1, True
            finally:
                watch.stop()
                ACTIVE_PROCS.discard(proc)
                if lease is not None and not lease.lost:
                    lease.update(agent_pid=None)
    except Exception as exc:  # command not found, etc.
        with open(log_file, "a", encoding="utf-8") as lf:
            lf.write(f"\n[FACTORY EXCEPTION] {exc}\n")
        return -2, False


# ----------------------------------------------------------------------------- prompts
def isolation_lines(cfg, worker, bid):
    low = bid.lower()
    wiki = os.path.relpath(cfg["_wiki"], cfg["_root"])
    bl = worker.get("blender_port")
    iso = [f"- Work only inside {wiki}/{low}/ (scripts/, qa/, HANDOFF.md). Never edit another building's folder or the queue file.",
           f"- {wiki}/{low}/{CLAIM_FILE} is this worker's lease on the building: never edit or delete it. Never touch a building folder that holds a live {CLAIM_FILE} of someone else."]
    if bl:
        iso.append(f"- Blender bridge: BL_PORT={bl}. Always pass BL_PORT={bl} TEMP={worker['tmp']} TMPDIR={worker['tmp']} to anything that talks to Blender. Never use another Blender port.")
        iso.append(f"- That Blender was wiped to an empty, unsaved scene for {bid} and claimed for {bid}. Open or build only {bid}'s own files; never append, link or import another building's .blend or objects. Name every object {bid}_<part> and always save with save_new.py. A save is aborted when the open file or an object name belongs to another building.")
    else:
        iso.append(f"- Use TEMP={worker['tmp']} for scratch files. Never touch other workers' folders.")
    return iso


def build_prompt(cfg, worker, row, pass2):
    bid, low = row["id"], row["id"].lower()
    wiki = os.path.relpath(cfg["_wiki"], cfg["_root"])
    iso = isolation_lines(cfg, worker, bid)
    desc = ", ".join(f"{k}: {row[k]}" for k in ("name", "kind", "quality", "photos") if k in row)
    max_tris = (cfg.get("gate") or {}).get("max_tris") or 15000
    if pass2:
        miss = "\n".join("  - " + m for m in row.get("gate_before", {}).get("missing", []))
        mode = (f"PASS-2 UPGRADE: an earlier pass FAILED the artifact gate:\n{miss}\n"
                "Keep what is accurate. Fix the mismatch. Do not start a different object.")
    elif row.get("status", "").upper().startswith("IN PROGRESS"):
        mode = f"This object is IN PROGRESS: read {wiki}/{low}/HANDOFF.md first and continue from its exact next step."
    else:
        mode = "This object is new. Model it freely in bpy."
    text = f"""You are autonomous worker {worker['id']} of a 360-to-mesh build factory, running in {cfg['_root']}.
Your ONLY assigned object is {bid} ({desc}). It may be a building, a tower, a dome, a gate, a fence, a bridge, a statue, a vehicle, furniture, an interior, vegetation, or an object you have not seen. Never ask which row is next; never stop to ask questions.

Read {REPO / 'AGENTS.md'} and {REPO / 'SCHEMA.md'}, then follow the skills in {SKILLS}/.

ISOLATION (strict):
{chr(10).join(iso)}

{mode}

Scale from {wiki}/{low}/scale.json when that file exists. Otherwise scale from the drone GPS. Never city/GIS data and never an assumed size. Use the sparse GLOMAP cloud (points.ply) only. Do not run a dense reconstruction. Materials are procedural PBR: do not project or bake photos onto the mesh.

STEP 0 - starter toolkit already copied to {wiki}/{low}/scripts/ref/ (frame.py, grid.py, sbs.py, views.py).

1. Model freely in bpy. Name every object {bid}_<part>. Stay at or under {max_tris} triangles. Save every version with save_new.py (a new file, never an overwrite). A save is refused when the open file or an object name belongs to another row.
2. Render one photo | render | blend sheet with {wiki}/{low}/scripts/ref/sbs.py into {wiki}/{low}/qa/. The red model edges must lie on the photo edges. A long photo edge with no red line is a missing part.
3. The factory then runs the geometric checks (contact, size, coverage, the mesh):
   {gate_cmd(cfg, wiki + '/' + low)}
   A check that was not run is not a pass. Fix every line it lists until it exits 0.
4. If {wiki}/{low}/FAILURE.md is present, this is a retry. Read EXPECTED, SAW and DEAD ENDS and change the model so that SAW does not come back. The same mismatch again stops the row.
5. Write {wiki}/{low}/HANDOFF.md with all 5 fields (current .blend, script rebuild order, locked parameters and why, exact next step, QA image list).
"""
    return text


def build_repair_prompt(cfg, worker, row, missing):
    """The same prompt, plus the last gate miss, so the retry can see it before it opens the note."""
    text = build_prompt(cfg, worker, row, False)
    miss = "\n".join(f"- {m}" for m in (missing or [])).replace("{", "{{").replace("}", "}}")
    return text + f"\nLast gate miss:\n{miss}\n"


# ----------------------------------------------------------------------------- report
def write_report(cfg, queue):
    with STATE_LOCK:
        recs = list(RECORDS.values())
    rep_dir = cfg["_report"].parent
    try:
        rows = queue.rows()
    except Exception:
        rows = []
    done = sum(1 for r in recs if r["state"] == "DONE")
    run = sum(1 for r in recs if r["state"] in ("RUNNING", "REPAIRING"))
    bad = len(recs) - done - run
    cards = []
    for r in recs:
        bid = r["id"]
        bdir = cfg["_wiki"] / bid.lower()
        gate = gate_check(cfg, bdir)
        c = gate["checks"]
        qa = bdir / "qa"
        imgs = sorted(p for p in qa.rglob("*") if p.suffix.lower() in IMG_EXT) if qa.is_dir() else []
        blends = sorted(bdir.glob("*.blend"))
        hand = bdir / "HANDOFF.md"
        htxt = hand.read_text(encoding="utf-8", errors="ignore")[:1800] if hand.exists() else "(no HANDOFF.md yet)"

        def pill(label, ok):
            return f'<span class="pill {"ok" if ok else "miss"}">{html.escape(label)}</span>'

        pills = "".join([pill("SECTION", c["section"]), pill("GRID", c["grid"]), pill("CRITIC", c["critic"]),
                         pill("SBS", c["sbs"]), pill("WALK", c["walk"]), pill("CLOSEUPS", c["closeup"]),
                         pill(f"BLENDS:{c['blends']}", c["blends"] >= cfg["min_blends"]),
                         pill(f"QA:{c['qa_images']}", c["qa_images"] >= cfg["min_qa_images"]),
                         pill("FRESH QA", c["fresh_sbs"] and c["fresh_walk"]),
                         pill(f"INVALID:{c['invalid_files']}", c["invalid_files"] == 0),
                         pill("HANDOFF", c["handoff"])])
        thumbs = "".join(
            f'<a class="thumb" target="_blank" href="{html.escape(os.path.relpath(p, rep_dir))}">'
            f'<img loading="lazy" src="{html.escape(os.path.relpath(p, rep_dir))}" alt="{html.escape(p.name)}">'
            f'<span>{html.escape(p.name)}</span></a>' for p in imgs[:36]) or '<p class="muted">No QA images yet.</p>'
        cls = "done" if r["state"] == "DONE" else ("run" if r["state"] in ("RUNNING", "REPAIRING") else "fail")
        dur = f"{r['minutes']:.1f} min" if r.get("minutes") is not None else "running..."
        latest = blends[-1].name if blends else "none yet"
        miss = "".join(f"<li>{html.escape(m)}</li>" for m in gate["missing"])
        note_path = bdir / NOTE_FILE
        note_html = ""
        if note_path.is_file():
            note_html = "<h3>Failure note</h3><pre>" + html.escape(note_path.read_text(encoding="utf-8", errors="ignore")[:1500]) + "</pre>"
        badge = r["state"]
        cards.append(f"""<section class="card"><div class="head"><div>
<h2>{html.escape(bid)} - {html.escape(r['name'])}</h2>
<div class="meta">worker {r['worker']} - {html.escape(r['mode'])} - {dur} - latest <code>{html.escape(latest)}</code></div>
<div class="pills">{pills}</div></div><span class="badge {cls}">{html.escape(badge)}</span></div>
{('<ul class="missing">' + miss + '</ul>') if miss else ''}
{note_html}
<div class="gallery">{thumbs}</div>
<details><summary>HANDOFF.md and log ({html.escape(r['log_rel'])})</summary><pre>{html.escape(htxt)}</pre></details></section>""")
    qrows = "".join(f"<tr><td>{html.escape(r.get('id', ''))}</td><td>{html.escape(r.get('name', ''))}</td>"
                    f"<td>{html.escape(r.get('photos', ''))}</td><td>{html.escape(r.get('status', ''))}</td></tr>" for r in rows)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="60">
<title>360-to-mesh factory - QA report</title><style>
body{{background:#0d1117;color:#e6edf3;font-family:system-ui,-apple-system,sans-serif;margin:0;padding:24px}}
h1{{margin:0 0 8px;font-size:22px}} .bar{{display:flex;gap:16px;flex-wrap:wrap;margin-bottom:20px;color:#8b949e;font-size:14px}}
.card{{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:16px;margin-bottom:18px}}
.head{{display:flex;justify-content:space-between;gap:12px}} h2{{margin:0 0 4px;font-size:18px}} .meta{{color:#8b949e;font-size:13px}}
.pills{{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}} .pill{{padding:2px 8px;border-radius:6px;font-size:11px;font-weight:700}}
.pill.ok{{background:#183a24;color:#7ee787;border:1px solid #2ea043}} .pill.miss{{background:#3a1c1c;color:#ffa198;border:1px solid #da3633}}
.badge{{padding:4px 10px;border-radius:999px;font-size:12px;font-weight:700;height:fit-content}}
.badge.done{{background:#1f6f3b;color:#aff5b4}} .badge.run{{background:#1f4b8f;color:#a5d6ff}} .badge.fail{{background:#7a2424;color:#ffc1c0}}
.gallery{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px;margin:14px 0}}
.thumb{{display:flex;flex-direction:column;text-decoration:none;color:#c9d1d9;background:#0d1117;border:1px solid #30363d;border-radius:6px;overflow:hidden}}
.thumb img{{width:100%;height:150px;object-fit:cover;display:block}} .thumb span{{padding:6px 8px;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
details{{margin-top:8px}} summary{{cursor:pointer;color:#58a6ff;font-size:13px}}
pre{{background:#0d1117;border:1px solid #30363d;padding:10px;border-radius:6px;overflow:auto;max-height:320px;font-size:12px;white-space:pre-wrap}}
.muted{{color:#8b949e;font-size:13px}} code{{background:#21262d;padding:2px 5px;border-radius:4px}}
.missing{{color:#ffa198;font-size:13px}} table{{border-collapse:collapse;font-size:13px}} td,th{{border:1px solid #30363d;padding:4px 10px;text-align:left}}
</style></head><body><h1>360-to-mesh factory - artifact-gated QA report</h1>
<div class="bar"><span>Updated <strong>{now}</strong> (auto-refresh 60 s)</span><span>Passed gate: <strong>{done}</strong></span>
<span>Running: <strong>{run}</strong></span><span>Needs review: <strong>{bad}</strong></span></div>
{''.join(cards) or '<p class="muted">Waiting for the first building to start...</p>'}
<details><summary>Queue ({len(rows)} rows)</summary><table><tr><th>id</th><th>name</th><th>photos</th><th>status</th></tr>{qrows}</table></details>
</body></html>"""
    cfg["_report"].parent.mkdir(parents=True, exist_ok=True)
    cfg["_report"].write_text(doc, encoding="utf-8")


# ----------------------------------------------------------------------------- worker loop
def worker_loop(cfg, queue, worker, qualities, timeout_sec, max_n, pass2, only):
    wid, done_n, skip, trips = worker["id"], 0, set(), 0
    worker["tmp"].mkdir(parents=True, exist_ok=True)
    max_trips = max(1, int(cfg.get("llm_breaker_trips", 2)))
    while max_n <= 0 or done_n < max_n:
        if not wait_for_llm(cfg, worker):
            return
        row, lease = queue.claim(worker, cfg, qualities, skip, pass2, only)
        if not row:
            log(f"[W{wid}] no more matching buildings; exiting")
            return
        bid = row["id"]
        skip.add(bid)
        try:
            result = build_one(cfg, queue, worker, row, lease, timeout_sec, pass2)
        finally:
            lease.release()
        if result == "infra_error":                     # a model did not load: kept in skip, retried next run
            continue
        if result == "llm_down":
            skip.discard(bid)                               # not built: it may be taken again once the server is back
            trips += 1
            if trips >= max_trips:
                log(f"[W{wid}] circuit breaker: LLM endpoint failed {trips} run(s) in a row; stopping this worker")
                return
            continue
        if result == "resume":                              # passed stages kept; claim this building again
            skip.discard(bid)
            trips = 0
            continue
        trips = 0
        done_n += 1


def give_back(cfg, queue, worker, row, lease, attempt):
    """The LLM server died under this build: no gate, no failure note, the row gets its old status back."""
    wid, bid = worker["id"], row["id"]
    before = row.get("status") or "todo"
    if before.upper().startswith(("RUNNING", "PASS2")):
        before = "todo"
    log(f"[W{wid}] {bid}: LLM endpoint {worker.get('llm_endpoint')} is down after attempt {attempt}; "
        f"row goes back to '{before}' (not a build failure)")
    if not lease.lost:
        queue.set_status(bid, before)
    with STATE_LOCK:
        RECORDS[bid].update(state="LLM DOWN", minutes=0.0)
    write_report(cfg, queue)
    return "llm_down"


def gate_infra(rep):
    """infra_error reasons in a gate report: a model did not load (the outline-fit model, or the judge's own), or a scene
    input is missing (no point cloud beside the solved photos, docs/research/honest-checks.md B1).
    Never a verdict on the building (docs/research/model-load-infra-error.md)."""
    return [str(x) for x in ((rep or {}).get("infra_errors") or [])]


def record_infra_error(cfg, bid, where, reasons):
    """log the infra_error and append it to <logs>/infra_errors.jsonl (status infra_error, the reasons, when)."""
    log(f"{bid}: infra_error at {where}: {'; '.join(reasons)} (status unchanged, no repair, retried next run)")
    try:
        logs = Path(cfg["_logs"])
        logs.mkdir(parents=True, exist_ok=True)
        with open(logs / "infra_errors.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": bid, "status": "infra_error", "where": where, "reasons": reasons,
                                 "at": now_iso()}) + "\n")
    except (OSError, KeyError, TypeError):
        pass


def infra_back(cfg, queue, worker, row, lease, attempt, reasons):
    """A model did not load during this build: not a build failure. No gate verdict, no failure note, no repair,
    no attempt counted; the row gets its old status back and the worker leaves it until the next run."""
    wid, bid = worker["id"], row["id"]
    before = row.get("status") or "todo"
    if before.upper().startswith(("RUNNING", "PASS2")):
        before = "todo"
    record_infra_error(cfg, bid, f"W{wid} attempt {attempt}", reasons)
    if not lease.lost:
        queue.set_status(bid, before)
    with STATE_LOCK:
        RECORDS[bid].update(state="INFRA_ERROR", minutes=0.0)
    write_report(cfg, queue)
    return "infra_error"


def build_one(cfg, queue, worker, row, lease, timeout_sec, pass2):
    wid, bid = worker["id"], row["id"]
    copied = scaffold_toolkit(cfg, bid)
    bdir = cfg["_wiki"] / bid.lower()
    (bdir / "qa").mkdir(parents=True, exist_ok=True)
    tag = "P2" if pass2 else "P1"
    cfg["_logs"].mkdir(parents=True, exist_ok=True)
    lf = cfg["_logs"] / f"W{wid}_{tag}_{bid}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    log(f"[W{wid}] starting {tag} {bid} (toolkit copied: {copied or 'none'}) -> {lf.name}")
    with STATE_LOCK:
        RECORDS[bid] = {"id": bid, "name": row.get("name", ""), "worker": wid, "state": "RUNNING", "minutes": None,
                        "mode": "pass2" if pass2 else "queue", "log_rel": os.path.relpath(lf, cfg["_root"])}
    write_report(cfg, queue)
    ok, msg = reset_blender(cfg, worker)
    if not ok:                                              # never build on top of another building's scene
        log(f"[W{wid}] {bid} NOT started: Blender on :{worker['blender_port']} could not be reset ({msg})")
        if not lease.lost:
            queue.set_status(bid, f"NEEDS_REVIEW blender-reset-failed (W{wid})")
        with STATE_LOCK:
            RECORDS[bid].update(state="BLENDER RESET FAILED", minutes=0.0)
        write_report(cfg, queue)
        return
    if "RESET_OK" in msg:
        log(f"[W{wid}] Blender :{worker['blender_port']} reset to an empty scene")
    elif worker.get("blender_port"):
        log(f"[W{wid}] WARNING: Blender :{worker['blender_port']} NOT reset (reset_blender is off): {bid} may start "
            f"inside the previous building's scene")
    cok, cmsg = claim_session(cfg, worker, bid, bdir)
    if not cok:
        log(f"[W{wid}] {bid} NOT started: Blender on :{worker.get('blender_port')} rejected the session claim ({cmsg})")
        if not lease.lost:
            queue.set_status(bid, f"NEEDS_REVIEW blender-claim-failed (W{wid})")
        with STATE_LOCK:
            RECORDS[bid].update(state="BLENDER CLAIM FAILED", minutes=0.0)
        write_report(cfg, queue)
        return
    if "CLAIM_OK" in str(cmsg):
        log(f"[W{wid}] Blender :{worker.get('blender_port')} claimed for {bid}")
    max_attempts = max(1, int(cfg.get("max_attempts") or DEFAULT_MAX_ATTEMPTS))
    if enabled(cfg):                         # pass 2 rebuilds through the same stages (resumes)
        return build_in_stages(cfg, queue, worker, row, lease, lf, timeout_sec, bdir, max_attempts)
    worker["tmp"].mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    timed_out = False
    gate = {"ok": False, "missing": ["not run"], "checks": {"blends": 0, "qa_images": 0}}
    decision = {"stop": None, "again": False, "saw": ""}
    attempt = 0
    while attempt < max_attempts and not timed_out:
        attempt += 1
        if attempt == 1:
            prompt, limit, append = build_prompt(cfg, worker, row, pass2), timeout_sec, False
        else:
            log(f"[W{wid}] {bid} retry {attempt}/{max_attempts} ({len(gate.get('missing') or [])} gate item(s))")
            with STATE_LOCK:
                RECORDS[bid]["state"] = "REPAIRING"
            write_report(cfg, queue)
            prompt = build_repair_prompt(cfg, worker, row, gate.get("missing") or [])
            limit, append = min(cfg["repair_timeout_sec"], timeout_sec), True
        _rc, timed_out = run_agent(cfg, worker, prompt, lf, limit, append, row, lease)
        if _rc == LLM_DOWN_RC:
            return give_back(cfg, queue, worker, row, lease, attempt)
        if (not timed_out and llm_check_on(cfg, worker)
                and not llm_healthy(worker["llm_endpoint"], cfg.get("llm_health_path") or "/health")
                and not gate_check(cfg, bdir).get("ok")):     # the agent quit because its server died
            return give_back(cfg, queue, worker, row, lease, attempt)
        if timed_out:
            break
        gate = gate_check(cfg, bdir)
        if gate_infra(gate):                                # a model did not load: never a repair reason
            return infra_back(cfg, queue, worker, row, lease, attempt, gate_infra(gate))
        decision = session_step(bdir, gate, attempt, max_attempts)
        if gate["ok"]:
            break
        if decision.get("stop"):
            log(f"[W{wid}] {bid} stop ({decision['stop']}) after attempt {attempt}")
            break
    mins = (time.time() - t0) / 60.0
    p2 = "pass2 " if pass2 else ""
    human = queue_status(decision.get("stop"), pass2, wid, mins)
    if gate["ok"] and not timed_out:
        state, status = "DONE", f"DONE gated {p2}(W{wid}, {mins:.0f}m)"
    elif timed_out:
        state, status = "TIMEOUT", f"NEEDS_REVIEW {p2}timeout (W{wid}, {mins:.0f}m)"
    elif human:
        state, status = "NEEDS_HUMAN", human
    else:
        state, status = (f"PARTIAL ({len(gate.get('missing') or [])} missing)",
                         f"NEEDS_REVIEW {p2}gate-miss={len(gate.get('missing') or [])} (W{wid}, {mins:.0f}m)")
    if lease.lost:
        log(f"[W{wid}] WARNING: lost the lease on {bid} during the run; leaving its queue row to the new holder")
    else:
        queue.set_status(bid, status)
    with STATE_LOCK:
        RECORDS[bid].update(state=state, minutes=mins)
    write_report(cfg, queue)
    log(f"[W{wid}] finished {bid} -> {state} in {mins:.1f} min (blends={gate['checks']['blends']}, qa={gate['checks']['qa_images']})")


def build_in_stages(cfg, queue, worker, row, lease, lf, timeout_sec, bdir, max_attempts):
    """one fresh agent session per stage (in this file, only when per_stage is true); the factory checks each stage before the next."""
    import artifact_gate
    wid, bid, low = worker["id"], row["id"], row["id"].lower()
    wiki = os.path.relpath(cfg["_wiki"], cfg["_root"])
    stages = stages_of(cfg)
    header = (f"You are autonomous worker {wid} of a 360-to-mesh build factory, running in {cfg['_root']}. Your ONLY "
              f"assigned building is {bid}. Never ask questions; never work on another building.\nISOLATION (strict):\n"
              + "\n".join(isolation_lines(cfg, worker, bid)))
    ccfg = dict(cfg, _gate_check=lambda b: gate_check(cfg, b))
    check = make_checker(bdir, artifact_gate, ccfg)
    stage_limit = int((cfg.get("sessions") or {}).get("stage_timeout_sec") or cfg["repair_timeout_sec"])
    budget = building_budget(timeout_sec, int((cfg.get("sessions") or {}).get("building_timeout_sec") or 0))
    log(f"[W{wid}] {bid} per-stage building budget {budget} s, stage call <= {stage_limit} s, "
        f"no new stage under {STAGE_START_FLOOR_SEC} s left")
    t0, first = time.time(), [True]

    def start(stage, i, failures):
        lines = check_lines(stage, f"{wiki}/{low}", bid, gate_cmd(cfg, f"{wiki}/{low}"))
        prompt = stage_prompt(header, stage, i, len(stages), bdir, lines, failures)
        left = budget - (time.time() - t0)
        limit = stage_call_seconds(left, stage_limit)
        if limit is None:
            log(f"[W{wid}] {bid} stage {stage['name']} not started: {left:.0f} s of the building budget left "
                f"(under {STAGE_START_FLOOR_SEC} s)")
            return "timeout"
        with STATE_LOCK:
            RECORDS[bid]["state"] = f"STAGE {stage['name']}{' REPAIR' if failures else ''}"
        write_report(cfg, queue)
        rc, timed_out = run_agent(cfg, worker, prompt, lf, limit, not first[0], row, lease)
        first[0] = False
        if rc == LLM_DOWN_RC:
            return "llm_down"
        out = call_outcome(timed_out, limit, stage_limit)
        if out == STAGE_CAP:
            log(f"[W{wid}] {bid} stage {stage['name']} call stopped at the {stage_limit} s call cap; "
                f"{budget - (time.time() - t0):.0f} s of the building budget left: checking it as an attempt")
        return out

    res = run_building(bdir, stages, start, check, max_attempts,
                                      log=lambda m: log(f"[W{wid}] {bid} {m}"))
    if res["status"] == "llm_down":
        return give_back(cfg, queue, worker, row, lease, res["attempts"])
    if res["status"] == "infra_error":
        return infra_back(cfg, queue, worker, row, lease, res["attempts"], res["failures"])
    mins = (time.time() - t0) / 60.0
    if res["status"] == "timeout":
        status = timeout_queue_status(res["stage"], res["attempts"], max_attempts, wid, mins)
        state = "IN PROGRESS" if status == RESUME_STATUS else "TIMEOUT"
        outcome = "resume" if status == RESUME_STATUS else "timeout"
    else:
        outcome = res["status"]
        state, status = ("DONE", f"DONE gated (W{wid}, {mins:.0f}m)") if outcome == "done" else (
            "NEEDS_HUMAN", f"NEEDS_REVIEW stage-{res['stage']} x{res['attempts']} (W{wid}, {mins:.0f}m)")
    if outcome == "resume":
        log(f"[W{wid}] {bid} stage {res['stage']} stopped with the building clock; passed stages stay passed "
            f"({res['attempts']}/{max_attempts})")
    if lease.lost:
        log(f"[W{wid}] WARNING: lost the lease on {bid} during the run; leaving its queue row to the new holder")
    else:
        queue.set_status(bid, status)
    with STATE_LOCK:
        RECORDS[bid].update(state=state, minutes=mins)
    write_report(cfg, queue)
    log(f"[W{wid}] finished {bid} -> {state} at stage {res['stage']} in {mins:.1f} min")
    return outcome


def main(argv=None):
    ap = argparse.ArgumentParser(description="Universal 360-to-mesh queue runner (any agent CLI, any hardware).")
    ap.add_argument("--config", help="path to factory.config.json")
    ap.add_argument("--quality", help="comma-separated qualities to process (overrides config)")
    ap.add_argument("--timeout", type=int, help="seconds per building (overrides config)")
    ap.add_argument("--max-per-worker", type=int, default=0, help="stop a worker after N buildings (0 = unlimited)")
    ap.add_argument("--max-attempts", type=int, help="attempts per row (default 3); "
                    "the same mismatch twice in a row stops earlier")
    ap.add_argument("--pass2", action="store_true", help="upgrade started buildings that fail the artifact gate")
    ap.add_argument("--only", help="process only this building id (or a comma-separated list)")
    ap.add_argument("--workers", type=int, help="use only the first N configured workers")
    ap.add_argument("--no-health-check", action="store_true", help="skip LLM endpoint health checks")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and write the report; run nothing")
    ap.add_argument("--claim-status", metavar="DIR", help="show the lease on a building folder; exit 0 free/stale, 3 live")
    ap.add_argument("--claim", metavar="DIR", help="take (or renew) a manual lease on a building folder for --owner")
    ap.add_argument("--release", metavar="DIR", help="release the manual lease of --owner on a building folder")
    ap.add_argument("--owner", help="who holds a manual lease (agent / session name)")
    ap.add_argument("--ttl", type=int, default=4 * 3600, help="manual lease lifetime in seconds; renew by claiming again")
    a = ap.parse_args(argv)
    if a.claim_status or a.claim or a.release:
        return manual_claim(a)
    if not a.config:
        ap.error("--config is required")

    cfg = load_config(a.config)
    if a.max_attempts:
        cfg["max_attempts"] = max(1, int(a.max_attempts))
    queue = Queue(cfg["_queue"])
    if not queue.path.exists():
        print(f"error: queue file not found: {queue.path}", file=sys.stderr)
        return 1
    workers = cfg["_workers"][: a.workers] if a.workers else cfg["_workers"]
    log(f"scene={cfg['_root']} queue={queue.path.name} workers={len(workers)} mode={'PASS-2' if a.pass2 else 'QUEUE'}")
    tk = toolkit_problems(cfg)
    if tk:
        for m in tk:
            log("ERROR: " + m)
        log("ERROR: workers would start without the Step-0 toolkit (frame/grid/sbs/views) -> refusing to run")
        return 1
    log(f"toolkit: {cfg['_toolkit']} ({len(cfg['toolkit_files'])} files OK)")
    warn_unattended(workers)

    if a.dry_run:
        rows = queue.rows()
        dqset = ({q.strip() for q in a.quality.split(",")} if a.quality
                 else {q.strip() for w in workers for q in w["qualities"]})
        for r in rows:
            su = r.get("status", "").upper()
            why = None
            if r["id"] in cfg["locked_ids"]:
                why = "locked"
            elif r["photos_n"] <= 0:
                why = "0 photos -> skipped"
            elif su.startswith("SKIP"):
                why = "SKIP row"
            elif "quality" in r and r["quality"] not in dqset:
                why = f"quality {r['quality']} not in {sorted(dqset)}"
            elif claim_state(cfg["_wiki"] / r["id"].lower())[1] == "live":
                info = claim_state(cfg["_wiki"] / r["id"].lower())[0] or {}
                why = f"claimed by {info.get('worker')}@{info.get('host')} pid {info.get('pid')}"
            elif su.startswith(("RUNNING", "PASS2")):
                why = "RUNNING with no live claim -> would be recovered"
            elif su.startswith("DONE"):
                why = "done"
            elif not su.startswith(("TODO", "RUNNING", "PASS2", "IN PROGRESS")):
                why = "status not claimable in normal mode"
            print(f"  {r['id']:<8} photos={r['photos_n']:<4} status={r.get('status', ''):<24} "
                  f"{'-> ' + why if why else '-> eligible'}")
        for w in workers:
            ex = fill(w["command"], {"prompt": "<PROMPT>", "prompt_file": "<PROMPT_FILE>", "model": w.get("model", ""),
                                     "llm_endpoint": w.get("llm_endpoint") or "", "llm_base_url": "", "blender_port": w.get("blender_port") or "",
                                     "worker_id": w["id"], "building_id": "<ID>", "building_dir": "<DIR>", "scene_root": cfg["_root"]})
            print(f"  worker {w['id']}: {' '.join(ex)} | llm={w.get('llm_endpoint')} blender={w.get('blender_port')} gpu={w.get('render_gpu')} tmp={w['tmp']}")
        write_report(cfg, queue)
        if enabled(cfg):
            print("sessions: one fresh agent call per stage: "
                  + " -> ".join(f"{st['name']}[{','.join(st.get('checks') or [])}]" for st in stages_of(cfg)))
        else:
            print("sessions: one agent call per building (sessions.per_stage false)")
        print("dry-run OK; report written to", cfg["_report"])
        return 0

    install_stop_signals(_on_signal)
    cfg["_health_check"] = not a.no_health_check
    qualities = {q.strip() for q in a.quality.split(",")} if a.quality else None
    for w in workers:
        if w.get("llm_endpoint") and not a.no_health_check:
            if not llm_healthy(w["llm_endpoint"], cfg["llm_health_path"]):
                log(f"ERROR: LLM endpoint {w['llm_endpoint']}{cfg['llm_health_path']} is not healthy (worker {w['id']})")
                return 1
            log(f"[W{w['id']}] LLM endpoint healthy: {w['llm_endpoint']}")
        if not ensure_blender(cfg, w):
            return 1
    write_report(cfg, queue)
    log(f"QA report: file://{cfg['_report']}")
    threads = []
    for w in workers:
        q = qualities or set(w["qualities"])
        t = threading.Thread(target=worker_loop, args=(cfg, queue, w, q, a.timeout or w["timeout_sec"], a.max_per_worker, a.pass2, a.only))
        t.start()
        threads.append(t)
        time.sleep(1)
    for t in threads:
        while t.is_alive():                                 # short joins keep Ctrl-C / SIGTERM responsive
            t.join(0.5)
    write_report(cfg, queue)
    log(f"all workers finished; report: file://{cfg['_report']}")
    return 0


def manual_claim(a):
    """--claim-status / --claim / --release: the lease protocol for agents that do not run under the factory."""
    bdir = Path(a.claim_status or a.claim or a.release)
    info, state = claim_state(bdir)
    if a.claim_status:
        print(json.dumps({"dir": str(bdir), "state": state, "claim": info}, indent=1))
        return 3 if state == "live" else 0
    if not a.owner:
        print("error: --owner is required", file=sys.stderr)
        return 2
    mine = state == "live" and info is not None and info.get("worker") == a.owner and info.get("pid") is None
    if a.release:
        if state != "live":
            return 0
        if not mine:
            print(f"error: {bdir} is claimed by {info and info.get('worker')}, not {a.owner}", file=sys.stderr)
            return 3
        Lease(bdir / CLAIM_FILE, info, heartbeat=False).release()
        print(f"released {bdir}")
        return 0
    if mine:                                                # renew
        lease = Lease(bdir / CLAIM_FILE, info, heartbeat=False)
        ok = lease.update(heartbeat_at=now_iso(), ttl_sec=int(a.ttl))
        with HELD_LOCK:
            HELD.pop(lease.token, None)                     # keep it after this process exits
        print(f"renewed {bdir} for {a.owner}" if ok else f"lost {bdir}")
        return 0 if ok else 3
    lease = try_claim(bdir, a.owner, a.ttl, mode="manual", pid=None, heartbeat=False)
    if lease is None:
        info, _ = claim_state(bdir)
        print(f"error: {bdir} is claimed by {info and info.get('worker')}@{info and info.get('host')}", file=sys.stderr)
        return 3
    with HELD_LOCK:
        HELD.pop(lease.token, None)                         # a manual lease outlives this process
    print(f"claimed {bdir} for {a.owner} (ttl {a.ttl} s; claim again to renew, --release when done)")
    return 0




# --- stage machine (was stage_sessions.py). Off unless sessions.per_stage is true.
ss_SKILLS = Path(__file__).resolve().parents[2]
_OUTLINE = ss_SKILLS / '360-outline-fit' / 'scripts'
if str(_OUTLINE) not in sys.path:
    sys.path.insert(0, str(_OUTLINE))
_STAGED = ss_SKILLS / '360-staged-modelling' / 'scripts'
if str(_STAGED) not in sys.path:
    sys.path.insert(0, str(_STAGED))
import metrics_file
import newest_blend
STATE_FILE = 'stage_state.json'
CARRY = ('HANDOFF.md', 'PARTS.md', 'region.json')
UNIVERSAL = '360-staged-modelling#Universal method (every kind of object)'
PER_PART_FIT = '360-outline-fit#4b. Per-part fit (every part whose size source is `fit`)'
REVIEW = ('360-visual-qa#Part table (every part, before any verdict)', '360-visual-qa#Close-up rule for every part', '360-visual-qa#Checks that stop the builder approving its own work')
REQUIRED_SECTIONS = {'inventory': (UNIVERSAL,), 'build': (UNIVERSAL, PER_PART_FIT) + REVIEW, 'review': (UNIVERSAL,) + REVIEW}
STAGES_6 = '360-staged-modelling#The 6 stages (strict order)'
_ROWS = "Build only the PARTS.md rows of this kind, each anchored to its parent's fitted numbers, one part at a time. "
DEFAULT_STAGES = [{'name': 'inventory', 'role': 'inventory', 'goal': 'Stage 0 Inventory: describe the object in words, then write wiki/<id>/PARTS.md under the universal method (one row per part: noun, parent, family, locked count, held by, proof frames, size source) and wiki/<id>/region.json (where the object is in its photos, and what else stands in those boxes). Then the cross-sections of the cloud, the local ground and the compass and neighbour check. Do not build anything in Blender.', 'skills': [UNIVERSAL, '360-outline-fit#1. Point-cloud cross-sections FIRST', '360-outline-fit#1b. Where the object is in its photos: region.json', '360-outline-fit#2. Per-building local ground plane', '360-outline-fit#3. Compass & neighbor check (before building)'], 'checks': ['inventory']}, {'name': 'shell', 'role': 'build', 'goal': 'Stage 1 Main volumes. ' + _ROWS + 'Fit each with pf_fit.py and sbs.py, and build it from the fitted params.json. Save a new version.', 'skills': [UNIVERSAL, '360-outline-fit#4. Parametric outline fit', PER_PART_FIT, '360-outline-fit#5. Critic pass (after the numbers pass)', STAGES_6, *REVIEW], 'checks': ['fit', 'mesh']}, {'name': 'infill', 'role': 'build', 'goal': 'Stage 2 Openings and recesses. ' + _ROWS + 'Real cuts with real depth, placed from the 1 m metric grid on the parent face. Save a new version.', 'skills': [UNIVERSAL, '360-metric-grid', STAGES_6, PER_PART_FIT, *REVIEW], 'checks': ['mesh']}, {'name': 'roof', 'role': 'build', 'goal': 'Stage 3 Covers and caps (roof, dome, lid, canopy, seat). ' + _ROWS + 'Save a new version.', 'skills': [UNIVERSAL, STAGES_6, '360-staged-modelling#Symmetry and shared parts', PER_PART_FIT, *REVIEW], 'checks': ['fit', 'mesh']}, {'name': 'ends', 'role': 'build', 'goal': 'Stage 4 Secondary volumes (wings, annexes, bases, legs, plinths). ' + _ROWS + 'Save a new version.', 'skills': [UNIVERSAL, STAGES_6, PER_PART_FIT, *REVIEW], 'checks': ['mesh']}, {'name': 'attachments', 'role': 'build', 'goal': 'Stage 5 Attachments and thin parts (small attached, thin and organic parts; a repeated row goes with the stage of its base part). ' + _ROWS + 'Siblings through the shared parts_lib; then the measured materials. Save a new version.', 'skills': [UNIVERSAL, STAGES_6, '360-staged-modelling#Materials: measured sRGB, stored linear', PER_PART_FIT, *REVIEW], 'checks': ['mesh']}, {'name': 'final', 'role': 'review', 'goal': 'Stage 6 Walk-around and final QA: the part table for every PARTS.md row, close-ups, the walk-around, HANDOFF.md, then the artifact gate until it exits 0.', 'skills': ['360-visual-qa', UNIVERSAL, *REVIEW, '360-visual-qa#Mandatory views'], 'checks': ['gate']}]

def stage_role(stage):
    """inventory | build | review: the stage's own 'role', else from its checks (inventory, gate -> review)."""
    role = stage.get('role')
    if role in REQUIRED_SECTIONS:
        return role
    checks = stage.get('checks') or []
    if 'inventory' in checks:
        return 'inventory'
    if 'gate' in checks:
        return 'review'
    return 'build'

def required_sections(stage):
    return REQUIRED_SECTIONS[stage_role(stage)]

def prompt_sections(stage):
    """The stage's own sections, then every required section it leaves out, each once."""
    out = []
    for spec in list(stage.get('skills') or []) + list(required_sections(stage)):
        if spec not in out:
            out.append(spec)
    return out

def missing_sections(stage, prompt=None, skills_dir=ss_SKILLS):
    """Required sections the stage leaves out: not in its skills list, not found in its SKILL.md, or (with a prompt)
    whose text is not in that prompt. [] = the stage carries everything its role needs."""
    have = stage.get('skills') or []
    out = []
    for spec in required_sections(stage):
        text = skill_section(spec, skills_dir)
        if spec not in have or text.startswith('(') or (prompt is not None and text not in prompt):
            out.append(spec)
    return out

def skill_section(spec, skills_dir=ss_SKILLS):
    """'360-outline-fit#4. Parametric outline fit' -> that section's text (heading to the next heading of the same
    or a higher level). A bare skill name -> the SKILL.md up to its second '## ' heading (the summary)."""
    name, _, heading = spec.partition('#')
    path = Path(skills_dir) / name / 'SKILL.md'
    if not path.is_file():
        return f'({name}: no SKILL.md)'
    text = path.read_text(encoding='utf-8')
    text = re.sub('^---\\n.*?\\n---\\n', '', text, flags=re.S)
    lines = text.splitlines()
    if not heading:
        heads = [i for i, ln in enumerate(lines) if ln.startswith('## ')]
        return '\n'.join(lines[:heads[1] if len(heads) > 1 else len(lines)]).strip()
    for i, ln in enumerate(lines):
        m = re.match('^(#+)\\s+(.*)$', ln)
        if m and m.group(2).strip() == heading.strip():
            level = len(m.group(1))
            end = next((j for j in range(i + 1, len(lines)) if re.match('^(#+)\\s', lines[j]) and len(re.match('^(#+)', lines[j]).group(1)) <= level), len(lines))
            return '\n'.join(lines[i:end]).strip()
    return f"({name}: no section '{heading}')"

def load_state(bdir):
    p = Path(bdir) / STATE_FILE
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'stages': {}}

def save_state(bdir, state):
    p = Path(bdir) / STATE_FILE
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, indent=1), encoding='utf-8')
    tmp.replace(p)

def stages_of(cfg):
    s = (cfg.get('sessions') or {}).get('stages')
    return s if s else DEFAULT_STAGES

def enabled(cfg):
    return bool((cfg.get('sessions') or {}).get('per_stage'))

def newest(paths):
    paths = [p for p in paths if p.is_file()]
    return max(paths, key=lambda p: p.stat().st_mtime) if paths else None

def critic_log(bdir):
    """the latest critic evidence: pf_fit's fit.log next to the chosen metrics.json, else the newest critic sheet."""
    choice, _err = metrics_choice(bdir)
    if choice is not None and (choice[0].parent / 'fit.log').is_file():
        return choice[0].parent / 'fit.log'
    return newest(list((Path(bdir) / 'qa').glob('*critic*')))

def fit_metrics_files(bdir):
    """pf_fit metrics.json for this building: inside its folder, or <scene>/work/planefit/<id>/ (the skill's
    default --out-dir). The work folder is matched without regard to letter case (work/planefit/B01 for wiki/b01)."""
    bdir = Path(bdir)
    found = list(bdir.rglob('metrics.json'))
    for d in _work_dirs(bdir):
        found += list(d.glob('metrics.json'))
    return found

def part_metrics_files(bdir):
    """fit_metrics_files plus the per-part fits of 360-outline-fit section 4b: work/planefit/<id>/<part>/metrics.json.
    Only parts_gate reads these: a part's own model scores that part alone, so its frame verdict is never the
    whole model's (docs/research/gate-checks-universal-method.md)."""
    found = fit_metrics_files(bdir)
    for d in _work_dirs(bdir):
        found += list(d.glob('*/metrics.json'))
    return found

def fit_check(bdir, since=None, newest_mtime=None, fresh_slack=5.0):
    """(ok, line) for the stage `fit` check: fit_result, and with a PARTS.md the per-part fit of every PASS `fit` row.
    PARTS.md and no whole-model metrics.json: the per-part fits decide, and at least one PASS `fit` row must exist."""
    import parts_gate
    rows, _probs = parts_gate.load(bdir)
    if rows is None:
        return fit_result(bdir, since)
    done = {r['id'] for r in rows if parts_gate.row_pass(r) and parts_gate.row_size(r) == 'fit'}
    good = []
    fails = parts_gate.part_fits(bdir, rows, done, newest_mtime, fresh_slack, good)
    notes = [g for g in good if parts_gate.NOT_SHOWN in g]
    whole = metrics_choice(bdir)[0] is not None or _attempt_file(bdir, since or 0) is not None
    if whole:
        ok, line = fit_result(bdir, since)
        return (ok and (not fails), ' | '.join(([] if ok else [line]) + fails) or ' | '.join([line, *notes]))
    if not done:
        return (False, f'fit: no whole-model metrics.json and no PASS `fit` row with a per-part fit in PARTS.md (looked in {searched_places(bdir)} and its <part>/ folders)')
    return (not fails, ' | '.join(fails) or ' | '.join([f'fit: {len(done)} PASS part(s), every per-part fit <= 4 px', *notes]))

def _work_dirs(bdir):
    root = Path(bdir).parent.parent / 'work' / 'planefit'
    try:
        return sorted((d for d in root.iterdir() if d.is_dir() and d.name.lower() == Path(bdir).name.lower()))
    except OSError:
        return []

def searched_places(bdir):
    """Where the factory looks for this building's metrics.json, for the failure line."""
    bdir = Path(bdir)
    return f"{bdir}/**/metrics.json or {bdir.parent.parent / 'work' / 'planefit' / bdir.name}/metrics.json"

def _read_metrics(path):
    try:
        obj = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return (None, None, exc)
    if not isinstance(obj, dict):
        return (None, None, ValueError('not a JSON object'))
    raw = obj.get(metrics_file.STAMP)
    stamp = float(raw) if isinstance(raw, (int, float)) and (not isinstance(raw, bool)) else None
    return (obj, stamp, None)

def _frame_map(obj):
    return metrics_file.frames_of(obj)

def _score_frames(path, frames, doc):
    import pf_fit as fit_diag
    if not frames:
        return (False, f'fit: {path} has no scored frames')
    bad = sorted((k for k, v in frames.items() if not v['pass']))
    if bad:
        head = f'fit: {len(bad)}/{len(frames)} frames FAIL in {Path(path).name}: ' + ', '.join(bad[:8])
        why = fit_diag.summary(frames)
        return (False, ' | '.join([head] + why + [fit_diag.FIT_SCOPE_NOTE]))
    good, why = metrics_file.displaced_ok(doc)
    if not good:
        return (False, f'fit: {why} ({path})')
    return (True, f'fit: {len(frames)}/{len(frames)} frames PASS, {why} ({path})')

def _outline_newer(bdir, metrics, stamp):
    """True when model.py or params.json is newer than the metrics stamp.

    Those are the outline inputs pf_fit reads. A Blender-only roof edit does not touch them.
    """
    bdir = Path(bdir)
    metrics = Path(metrics)
    candidates = (metrics.parent / 'params.json', metrics.parent / 'model.py', bdir / 'scripts' / 'planefit' / 'model.py', bdir / 'scripts' / 'planefit' / 'params.json')
    for p in candidates:
        try:
            if p.is_file() and p.stat().st_mtime > stamp:
                return True
        except OSError:
            continue
    return False

def metrics_choice(bdir):
    """The metrics.json a check should read, or (None, (path, error)).

    A `_written_at` stamp beats a newer mtime. Among unstamped files, newest mtime wins.
    Files with no scored frames are skipped.
    """
    rows = []
    first_err = None
    for path in fit_metrics_files(bdir):
        obj, stamp, err = _read_metrics(path)
        if err is not None:
            if first_err is None:
                first_err = (path, err)
            continue
        frames = _frame_map(obj)
        if not frames:
            continue
        when = stamp if stamp is not None else path.stat().st_mtime
        rows.append((path, obj, stamp, when, frames))
    if not rows:
        return (None, first_err)
    stamped = [row for row in rows if row[2] is not None]
    pool = stamped or rows
    return (max(pool, key=lambda row: row[3]), None)

def _attempt_file(bdir, since):
    """The metrics file stamped at or after `since`, or None.

    The greatest stamp wins, including a file with no scored frames. That file is
    this attempt's verdict and must not fall through to an older PASS.
    """
    best = None
    for path in fit_metrics_files(bdir):
        obj, stamp, err = _read_metrics(path)
        if err is not None or stamp is None or stamp < since:
            continue
        frames = _frame_map(obj)
        if best is None or stamp >= best[0]:
            best = (stamp, path, frames, obj)
    if best is None:
        return None
    return (best[1], best[2], best[3])

def fit_result(bdir, since=None):
    """(ok, line) for the outline fit.

    With `since` (a stage attempt): a file stamped at or after `since` is the verdict, pass or fail.
    Otherwise an earlier all-PASS is accepted when model.py and params.json are not newer than its
    stamp. A pre-existing failing file is not this attempt: the line is
    "fit: no metrics written this attempt" and does not name the old frames.
    Without `since` (the gate): the same chosen file is scored. A PASS older than the outline files
    fails asking for a new pf_fit, and a real FAIL names its frames.
    """
    if since is not None:
        fresh = _attempt_file(bdir, since)
        if fresh is not None:
            return _score_frames(*fresh)
    choice, err = metrics_choice(bdir)
    if choice is None:
        if err is not None:
            path, exc = err
            return (False, f'fit: {path} unreadable ({exc})')
        return (False, f'fit: no outline-fit metrics.json (pf_fit.py) for this building (looked in {searched_places(bdir)})')
    path, obj, stamp, when, frames = choice
    if since is not None and stamp is not None and (stamp >= since):
        return _score_frames(path, frames, obj)
    passed = all((v['pass'] for v in frames.values()))
    if passed and (not _outline_newer(bdir, path, when)):
        return _score_frames(path, frames, obj)
    if since is not None:
        return (False, f'fit: no metrics written this attempt (looked in {searched_places(bdir)}; pf_fit --eval-only without --tag or a full fit writes metrics.json there, --init and --tag do not)')
    if passed:
        return (False, 'fit: metrics.json is older than model.py or params.json: re-run pf_fit.py')
    return _score_frames(path, frames, obj)
STAGE_MAX_TENTHS = (('inventory', 210), ('shell', 433), ('infill', 170), ('roof', 153), ('ends', 123), ('attachments', 157), ('final', 433))
BUILDING_BUDGET_SEC = sum((tenths for _name, tenths in STAGE_MAX_TENTHS)) * 6
STAGE_START_FLOOR_SEC = 87 * 6
RESUME_STATUS = 'IN PROGRESS'
STAGE_CAP = 'stage_cap'
STAGE_CAP_LINE = 'stage call cap reached: the session was stopped at its per-call time limit before these checks passed. Finish only what they name; do not redo work that is already saved'

def building_budget(run_timeout_sec, configured=0):
    """Seconds for one per-stage building: the measured sum, unless the run timeout is already longer."""
    return max(int(run_timeout_sec), int(configured or BUILDING_BUDGET_SEC))

def stage_call_seconds(left, stage_limit, floor=STAGE_START_FLOOR_SEC):
    """Seconds to give the agent, or None when the building time left is under `floor`."""
    if left < floor:
        return None
    return int(min(int(stage_limit), left))

def call_outcome(timed_out, limit, stage_limit):
    """What an agent call that ended means for the stage loop.

    ok        the call returned by itself.
    stage_cap it was stopped at the per-call cap (limit == stage_limit): the building budget still had time.
    timeout   it was stopped at a limit below the cap, which is the building time left: the building clock ran out.
    """
    if not timed_out:
        return 'ok'
    return STAGE_CAP if int(limit) >= int(stage_limit) else 'timeout'

def timeout_queue_status(stage, attempts, max_attempts, wid, mins):
    """IN PROGRESS while a timed-out stage can still be resumed; otherwise NEEDS_REVIEW."""
    if int(attempts) < int(max_attempts):
        return RESUME_STATUS
    return f'NEEDS_REVIEW timeout stage-{stage} (W{wid}, {mins:.0f}m)'

def stage_prompt(header, stage, index, total, bdir, check_lines, failures=None, note=''):
    bdir = Path(bdir)
    sbs = newest(list((bdir / 'qa').glob('sbs*')))
    log = critic_log(bdir)
    carry = [str(bdir / f) for f in CARRY if (bdir / f).is_file()]
    sections = '\n\n'.join((skill_section(s) for s in prompt_sections(stage)))
    fix = ''
    if failures:
        fix = "\nREPAIR: the factory ran this stage's checks and they failed. Fix exactly these, nothing else:\n" + '\n'.join((f'- {f}' for f in failures)) + (f'\n{note}' if note else '') + '\n'
    return f"{header}\n\nSTAGE {stage['name']} ({index}/{total}). This is a fresh session for this one stage. What earlier sessions did is in\nthese files only: {', '.join(carry) or '(none yet)'}; latest critic log: {log or '(none yet)'}.\nOpen first: the tight sbs crop {sbs or '(none yet)'} and the critic log above.\n{fix}\nGOAL: {stage.get('goal', '')}\n\nInstructions for this stage (only these sections; do not load whole skill files):\n{sections}\n\nWhen done: save a new version with save_new.py, update HANDOFF.md (all 5 fields), then run\n{chr(10).join(('   ' + c for c in check_lines)) or '   (no checks)'}\nThe factory re-runs these checks itself and does not start the next stage until they pass.\n"
CHECK_HINTS = {'inventory': "(the factory reads {rel}/PARTS.md and {rel}/region.json: every row has a count, >= 2 proof frames, a size source and a `held by` that leads to the ground; the region's boxes agree on the cloud)", 'fit': "python3 {skills}/360-outline-fit/scripts/pf_fit.py --model {rel}/scripts/planefit/model.py ... --out-dir <scene>/work/planefit/{id_low} (or a folder inside {rel}/; the factory reads metrics.json only there). After a parameter edit, --eval-only (no --tag) re-scores params.json into metrics.json. Re-run it only if you changed model.py or params.json. An earlier PASS still counts when those files are unchanged. A metrics.json from another attempt is not this attempt's result.", 'mesh': 'blender -b <newest>.blend --python {skills}/360-staged-modelling/scripts/mesh_check.py -- --building-id {id} --parts {rel}/PARTS.md --ground terrain/dem.npz --frames raw/frames.json --points raw/reconstruction/points.ply --region {rel}/region.json (and --early while a later stage still adds parts)'}

def check_lines(stage, rel, bid, gate_cmd='', skills=ss_SKILLS):
    out = []
    for k in stage.get('checks') or []:
        if k == 'gate':
            out.append(gate_cmd or "artifact_gate.py (see the factory's gate command)")
        elif k in CHECK_HINTS:
            out.append(CHECK_HINTS[k].format(skills=skills, rel=rel, id=bid, id_low=str(bid).lower()))
    return out

def run_building(bdir, stages, start_session, run_check, max_attempts, log=print, clock=time.time):
    """Run every stage without a pass, in order. start_session(stage, index, failures) -> "ok" | "stage_cap" |
    "timeout" | "llm_down" (the agent call). "stage_cap" (stopped at the per-call cap, building time left) is an
    attempt: the checks run, and a failure is repaired with STAGE_CAP_LINE added. Only "timeout" (the building
    clock) ends the building; run_check(kind, stage, since) -> (ok, line). Returns {"status": done|failed|timeout|
    llm_down|infra_error, "stage", "failures", "attempts"}. A check that returns ok None is an infra_error (it did not run): the stage stops at once,
    with no repair session and no attempt counted against the building (docs/research/model-load-infra-error.md)."""
    state = load_state(bdir)
    st = state.setdefault('stages', {})
    for i, stage in enumerate(stages, 1):
        name = stage['name']
        if (st.get(name) or {}).get('passed'):
            log(f'stage {name}: passed earlier, skipped')
            continue
        failures, attempt = (None, 0)
        prev = st.get(name) or {}
        if prev.get('result') == 'timeout':
            attempt = int(prev.get('attempts') or 0)
            if attempt >= max(1, int(max_attempts)):
                log(f'stage {name}: timeout budget spent ({attempt})')
                return {'status': 'timeout', 'stage': name, 'failures': [], 'attempts': attempt}
        while attempt < max(1, int(max_attempts)):
            attempt += 1
            t0 = clock()
            out = start_session(stage, i, failures)
            if out in ('timeout', 'llm_down'):
                st[name] = {'passed': False, 'attempts': attempt, 'result': out, 'at': clock()}
                save_state(bdir, state)
                return {'status': out, 'stage': name, 'failures': failures or [], 'attempts': attempt}
            results = [(k, *run_check(k, stage, t0)) for k in stage.get('checks') or []]
            infra = [line for _k, ok, line in results if ok is None]
            if infra:
                st[name] = {'passed': False, 'attempts': attempt - 1, 'result': 'infra_error', 'at': clock(), 'infra_errors': infra}
                save_state(bdir, state)
                log(f"stage {name}: infra_error {'; '.join(infra)[:300]} (no repair; status unchanged)")
                return {'status': 'infra_error', 'stage': name, 'failures': infra, 'attempts': attempt - 1}
            failures = [line for _k, ok, line in results if not ok]
            if out == STAGE_CAP and failures:
                failures.append(STAGE_CAP_LINE)
            st[name] = {'passed': not failures, 'attempts': attempt, 'at': clock(), 'checks': {k: {'ok': ok, 'line': line} for k, ok, line in results}}
            if out == STAGE_CAP:
                st[name]['result'] = STAGE_CAP
            save_state(bdir, state)
            log(f"stage {name} attempt {attempt}: {('PASS' if not failures else 'FAIL ' + '; '.join(failures)[:300])}")
            if not failures:
                break
        if failures:
            return {'status': 'failed', 'stage': name, 'failures': failures, 'attempts': attempt}
    return {'status': 'done', 'stage': stages[-1]['name'] if stages else None, 'failures': [], 'attempts': 0}

def check_inventory(bdir, gate):
    """(ok, line) of stage 0: PARTS.md, and region.json when the scene has solved photos and a cloud."""
    import parts_gate
    broken = gate.cover_input_problem(bdir)
    if broken:
        return (None, 'infra_error: ' + broken)
    rows, fails = parts_gate.load(bdir)
    if rows:
        fails = fails + [x for x in parts_gate.registry(rows, None, Path(bdir).name) if 'no object list' not in x]
    found = gate.mesh_check_files(bdir)
    off, notes = parts_gate.region_lines(bdir, found['frames'], found['points'], found['ground'])
    return (not fails + off, ' | '.join(fails + off or [f'inventory: {len(rows)} part(s)', *notes]))

def later_mesh(stage, stages):
    """True when a later stage still adds geometry and has its own mesh check. Until the last one, size, coverage and
    the distance to the fit are notes: an unfinished model cannot cover the photos (docs/research/honest-checks.md B1)."""
    names = [s.get('name') for s in stages]
    if stage.get('name') not in names:
        return False
    return any(('mesh' in (s.get('checks') or []) for s in stages[names.index(stage['name']) + 1:]))

def make_checker(bdir, gate, cfg):
    """kind -> (ok, line) using the artifact gate's own runners. gate = the imported artifact_gate module.
    ok is None when a check did not run (a model did not load, a scene input is missing, the check crashed): an
    infra_error, not a failure."""
    g = cfg.get('gate') or {}
    blender = g.get('blender')
    coll = g.get('collection')

    def blend():
        return gate_newest_blend(bdir, gate)

    def run(kind, stage, since):
        if kind == 'inventory':
            return check_inventory(bdir, gate)
        if kind == 'fit':
            b = blend()
            return fit_check(bdir, since, b.stat().st_mtime if b is not None else None, float(g.get('fresh_slack') or 5.0))
        if kind == 'mesh':
            b = blend()
            if b is None:
                return (False, 'mesh: no valid .blend saved')
            early, no_cloud = (later_mesh(stage, stages_of(cfg)), gate.cover_input_problem(bdir))
            ok, line, _p = gate.run_mesh_check(b, blender, g.get('max_tris') or 15000, coll, building_id=Path(bdir).name, building_dir=bdir, early=early, cover=not no_cloud)
            if ok is None:
                return (None, 'infra_error: ' + line)
            if no_cloud and ok:
                return (None, 'infra_error: ' + no_cloud)
            return (ok, line if not ok else ' | '.join(['mesh: PASS'] + gate.mesh_notes(line)))
        if kind == 'gate':
            rep = cfg['_gate_check'](Path(bdir))
            if rep.get('infra_errors'):
                return (None, 'infra_error: ' + '; '.join(rep['infra_errors']))
            return (bool(rep.get('ok')), '; '.join(rep.get('missing') or []) or 'gate: PASS')
        return (False, f"unknown check kind '{kind}' (factory_runner.make_checker)")
    return run

def gate_newest_blend(bdir, gate):
    bdir = Path(bdir)
    blends = [p for p in set(bdir.glob('*.blend')) | set(bdir.glob('blends/*.blend')) if not gate.blend_problem(p)]
    return newest_blend.pick(blends)


if __name__ == "__main__":
    sys.exit(main())
