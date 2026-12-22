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
  5. Runs artifact_gate.py. A miss writes FAILURE.md (EXPECTED / SAW / FENCE / DEAD ENDS) next to HANDOFF.md
     and repairs, up to max_attempts (default 3, the first build included). The same part + SAW twice in a row,
     or a spent budget, stops the building as NEEDS_REVIEW needs-human. Parts that passed are locked; an attempt
     that changes one is reverted. Optional blind VLM judge: "visual_judge_url"
     (+ "visual_judge_model", "visual_judge_max_fail_ratio", "visual_judge_timeout",
     "visual_judge_frames", "visual_judge_min_frames", "visual_judge_seed") in the config's "gate" block
     (or at top level) is passed to the worker's gate command AND to the runner's own gate checks.
     The gate renders the judged sheets itself from the outline-fit metrics; qa/sbs_* is not the judged set.
  6. Marks the row DONE / NEEDS_REVIEW (needs-human on a repeat or a spent budget) and rewrites qa_report.html.
     LLM circuit breaker: a worker checks its llm_endpoint before every claim and waits (llm_wait_max_sec) while it
     is down. While an agent runs, the endpoint is polled; down for llm_down_grace_sec stops the agent, and the row
     goes back to the status it had before the claim instead of being marked failed. llm_breaker_trips such stops
     in a row stop the worker. A dead server never burns through the queue.
     "learn" in the config (default on) stores a cleared judge miss in wiki/lessons.jsonl, copies a part that
     passed into the local wiki/parts_lib, and appends an accepted step to wiki/training_examples.jsonl.
     Those are prompt text only. They do not change the gate. --export on parts_library.py does not upload.
  --pass2 upgrades already-started buildings that fail the gate instead of taking new ones. A NEEDS_REVIEW reaudit
  row is resent only when factory_logs/reaudit_report.json holds a judge FAIL for it. Before every run (queue or
  --pass2) the runner sets NEEDS_REVIEW reaudit rows without a judge FAIL back to DONE, except rows that
  factory_logs/splat_check.json (360-scene-merge/scripts/splat_check.py) flags: those become NEEDS_REVIEW splat-check
  and --pass2 resends them with the flags. --restore-reaudit does only that and exits (--dry-run only lists them).
  Detail levels (detail_levels.py): the queue's `detail` column (low | high) > --detail-level > the config's
  "detail_level" > low. high = hero building: 60k triangles, 6 versions, 24 QA images, close-ups required, mesh_check,
  4x build time. The level reaches the builder prompt, the worker's gate command and every gate check of the runner.

Usage
  factory_runner.py --config factory.config.json [--quality sharp,soft] [--timeout 5400]
                    [--max-per-worker N] [--max-attempts N] [--pass2] [--only ID] [--workers N]
                    [--dry-run] [--no-health-check] [--restore-reaudit]
  factory_runner.py --claim-status DIR                       exit 0 = free, 3 = live claim (prints it)
  factory_runner.py --claim DIR --owner NAME [--ttl SEC]     manual lease for an agent outside the runner (renew = repeat)
  factory_runner.py --release DIR --owner NAME
  factory_runner.py --unlock DIR [--part OBJECT]             drop part locks (all of them if --part is omitted)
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
import repair_loop  # noqa: E402
import visual_judge  # noqa: E402
import learn  # noqa: E402  lessons, local parts library, training-example log (never a gate input)
import stage_sessions  # noqa: E402  one fresh agent session per build stage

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
sys.path.insert(0, str(SKILLS / "360-scene-classify" / "scripts"))
import scene_route  # noqa: E402  scene_type column; empty cell stays on the exterior path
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
GPU_LOOP = None                 # judge-card work loop (scout / photo tag / reaudit); stopped with the workers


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
    if GPU_LOOP is not None:
        GPU_LOOP.stop.set()
    stop_agents()
    release_all()
    os._exit(128 + int(signum))


atexit.register(release_all)


# ----------------------------------------------------------------------------- config
DEFAULTS = {
    "scene_root": ".", "wiki_dir": "wiki", "queue_path": "wiki/index.md", "report_path": "qa_report.html",
    "log_dir": "factory_logs", "toolkit_dir": "", "toolkit_files": ["frame.py", "grid.py", "sbs.py", "views.py", "pick_sides.py"],
    "locked_ids": [], "qualities": ["sharp"], "timeout_sec": 5400, "repair_timeout_sec": 2400,
    "max_attempts": repair_loop.DEFAULT_MAX_ATTEMPTS,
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
    # repair locks: only objects one of these checks names as passing are frozen (gate passed_objects)
    "repair": {"lock_checks": list(repair_loop.DEFAULT_LOCK_CHECKS)},
    # structure card (360-outline-fit/scripts/structure_card.py): with review_pause a building whose structure.json
    # is not approved yet is held (queue status NEEDS_REVIEW card) instead of modelled on an unchecked card
    "structure": {"review_pause": True},
    # per-stage sessions (stage_sessions.py): a fresh agent call per stage, the factory's checks between stages
    "sessions": {"per_stage": False, "stage_timeout_sec": 0, "stages": []},
}
LLM_DOWN_RC = -3                # run_agent return code: the agent was stopped because its LLM endpoint went down
GATE_KEYS = ("strict", "min_dim", "fresh_slack", "mesh_check", "blender", "max_tris", "collection", "outlier_m",
             "colour_check", "colour_max_de", "card_check", "card_stage", "require_fit_pass", "support_evidence",
             "parts_check", "review_audit")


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
    if cfg.get("_vlm_slot") and judge_mode(cfg) != "off":
        flags.append(f'--vlm-slot-dir "{cfg["_vlm_slot"]}"')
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
        if g.get("support_evidence", True) is not False:
            flags.append("--evidence")
    if g.get("require_fit_pass"):
        flags.append("--require-fit-pass")
    flags.append(f"--parts-check {g.get('parts_check') or 'off'}")     # the same mode the factory's own check uses
    flags.append(f"--review-audit {g.get('review_audit') or 'off'}")
    if g.get("card_check") in ("auto", "require"):
        flags.append(f"--card-check {g['card_check']}")
        if g.get("card_stage"):
            flags.append(f"--card-stage {g['card_stage']}")
        if g.get("blender") and not g.get("mesh_check"):
            flags.append(f'--blender "{g["blender"]}"')
        if g.get("collection") and not g.get("mesh_check"):
            flags.append(f'--collection "{g["collection"]}"')
    if g.get("colour_check"):
        flags.append("--colour-check")
        if g.get("colour_max_de"):
            flags.append(f"--colour-max-de {g['colour_max_de']}")
        if g.get("blender") and not g.get("mesh_check") and g.get("card_check") not in ("auto", "require"):
            flags.append(f'--blender "{g["blender"]}"')
    mode = g.get("edge_gate_mode") or cfg.get("edge_gate_mode")
    if mode in ("warn", "block"):
        flags.append(f"--edge-gate-mode {mode}")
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
                collection=g.get("collection"), slot_dir=cfg.get("_vlm_slot") or "", mode=judge_mode(cfg), **sanity)
        return rep
    return run


def with_line_edges(check):
    """warn records unexplained lines; block fails the gate. A missing overlay always fails."""
    def run(cfg, bdir):
        rep = check(cfg, bdir)
        g = cfg.get("gate") or {}
        mode = g.get("edge_gate_mode") or cfg.get("edge_gate_mode")
        if mode not in ("warn", "block"):
            return rep
        scripts = HERE.parents[1] / "360-outline-fit" / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import line_edges
        return line_edges.apply_to_report(rep, bdir, mode, log=print)
    return run


def card_hold(cfg, bdir):
    """reason to hold a building before modelling, or None. With structure.review_pause on (default), a
    structure.json that is not approved holds the building: a person checks the card, then runs
    structure_card.py --approve. No card at all is not a hold here (card_check require fails it in the gate)."""
    if not (cfg.get("structure") or {}).get("review_pause", True):
        return None
    card = Path(bdir) / "structure.json"
    if not card.is_file():
        return None
    try:
        data = json.loads(card.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return f"structure.json unreadable ({exc})"
    status = (data.get("review") or {}).get("status")
    if status == "approved":
        return None
    flags = data.get("needs_review") or []
    return f"structure card awaiting review ({status or 'no status'}; {len(flags)} flag(s))"


@with_visual_judge
@with_line_edges
def gate_check(cfg, bdir):
    opts = {k: v for k, v in (cfg.get("gate") or {}).items() if k in GATE_KEYS}
    opts.setdefault("support_evidence", True)
    return check_building(bdir, cfg["min_blends"], cfg["min_qa_images"], queue=cfg["_queue"], **opts)


def detail_level_gate(check):
    """gate check with the building's detail level: the per-building config of build_one(), or else the level of
    the building's queue row (pass-2 selection, report)."""
    def run(cfg, bdir):
        import detail_levels
        rcfg = cfg
        if not cfg.get("_detail_level"):
            row = {}
            try:                                            # lock-free read: claim() calls this while holding the
                rows = Queue(cfg["_queue"])._read()[1] if cfg.get("_queue") else []      # queue lock (pass 2)
                row = next((r for r in rows if r["id"].lower() == Path(bdir).name.lower()), {})
            except OSError:
                pass
            rcfg = detail_levels.row_config(cfg, row)
        return detail_levels.post_check(check(rcfg, bdir), rcfg)
    return run


gate_check = detail_level_gate(gate_check)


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
    block = cfg.get("judge_gpu") or {}
    gate_url = (cfg.get("gate") or {}).get("visual_judge_url") or cfg.get("visual_judge_url") or ""
    if block.get("enabled") and (block.get("url") or gate_url):
        cfg["_vlm_slot"] = block.get("slot_dir") or str(cfg["_logs"] / "vlm_slot")
    else:
        cfg["_vlm_slot"] = ""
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


def order_candidates(rows, cfg, qualities, skip, pass2, only=None):
    """The rows claim() would consider, in the order it would try them.

    Live leases are skipped. In normal mode, a recovered RUNNING row and an IN PROGRESS row come
    before todo, and each of those groups keeps queue order. That is the order the judge-card
    scout and photo tagger walk, so the building a worker will take next is prepared first.
    A NEEDS_REVIEW reaudit row is a pass-2 candidate even when the mechanical gate currently passes,
    so a walk-around miss can be resent, but only when the re-audit report holds a judge FAIL for it:
    a skipped or errored re-audit never sends a DONE building back to the builders.
    """
    cands = []
    report_path = Path(cfg["_logs"]) / "reaudit_report.json" if cfg.get("_logs") else None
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
                import reaudit
                flags = reaudit.splat_flags(report_path.parent / "splat_check.json" if report_path else None)
                r["gate_before"] = {"ok": False, "missing": ["splat check: " + f for f in
                                                             flags.get(r["id"], ["see factory_logs/splat_check.json"])]}
                cands.append(r)
                continue
            if su.startswith("NEEDS_REVIEW") and "REAUDIT" in su:
                import reaudit
                if report_path is None or not reaudit.judge_failed(report_path, r["id"], reaudit_ratio(cfg)):
                    continue
                r["gate_before"] = {"ok": False, "missing": ["reaudit failed (see reaudit_queue.md)"]}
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


def reaudit_ratio(cfg):
    """The fail ratio the re-audit used: the judge-card block's, else the gate's, else the judge default."""
    for value in ((cfg.get("judge_gpu") or {}).get("max_fail_ratio"), judge_opt(cfg, "visual_judge_max_fail_ratio")):
        if value is not None:
            return float(value)
    return visual_judge.DEFAULT_FAIL_RATIO


def restore_reaudit(cfg, queue, dry=False):
    """NEEDS_REVIEW reaudit rows with no judge FAIL in the report go back to DONE (before any --pass2)."""
    import reaudit
    done = reaudit.restore_unverdicted(queue, Path(cfg["_logs"]) / "reaudit_report.json", reaudit_ratio(cfg), dry=dry,
                                       splat_report=Path(cfg["_logs"]) / "splat_check.json")
    for bid, why in done:
        target = reaudit.SPLAT_MARK if "held back by the splat check" in why else "DONE"
        log(f"reaudit restore: {bid} {'would go' if dry else 'set'} to {target} ({why})")
    return done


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
    st = scene_route.route_type(scene_route.cell(row))
    if pass2:
        miss = "\n".join("  - " + m for m in row.get("gate_before", {}).get("missing", []))
        mode = (f"PASS-2 UPGRADE: this building already has an earlier pass but FAILED the artifact gate:\n{miss}\n"
                f"Inspect the existing .blend, HANDOFF.md and qa/ first. Keep what is accurate, fix misaligned or floating/blocky geometry, "
                f"and bring it up to full fidelity with the metric wall grid, tight sbs overlays, critic pass, real openings/roof/attachments and measured materials.")
    elif row.get("status", "").upper().startswith("IN PROGRESS"):
        mode = f"This building is IN PROGRESS: read {wiki}/{low}/HANDOFF.md first and continue from its exact next step."
    elif st == "interior":
        mode = ("This building is new (todo): start with 360-interior (recorded reference scale, inward room shell). "
                "Do not use drone GPS for scale.")
    elif st == "mixed":
        mode = ("This building is new (todo): frames are mixed. Fit exterior frames with 360-outline-fit and interior "
                "frames with 360-interior. Join the rooms to the shell through doorways.")
    else:
        mode = "This building is new (todo): start from point-cloud cross-sections and the parametric outline fit, then build live in Blender."
    desc = ", ".join(f"{k}: {row[k]}" for k in ("name", "kind", "quality", "photos") if k in row)
    import detail_levels
    if not cfg.get("_detail_level"):
        cfg = detail_levels.row_config(cfg, row)
    desc += f", detail: {cfg['_detail_level']}, scene_type: {st}"
    skill_line = ", ".join(s for s in scene_route.skills(st) if s != "360-scene-merge")
    if st == "interior":
        scale_steps = (
            "1. Interior, no GPS. Scale from the recorded references in the building scale.json (two or more tape / door / known-size distances; exit 1 when they disagree) via scale_ref.py. Never city/GIS data and never an assumed size. Drop frames flagged blurry or dark in wiki/frame_scene.json. Original uncropped frames are the only source evidence.\n"
            "   Level the model first (colmap model_orientation_aligner, or room_planes.py --up cameras). Inward room shell from the dense cloud (room_planes.py --frames <scaled frames>): floor, ceiling, walls facing the cameras, closed floor polygon, ceiling height. Exit 1 = needs review, never invent a missing wall. Save a cross-section (qa/section_*.jpg).\n"
            "2. One building: join rooms through doorways (join_rooms.py). Model doors CLOSED and record swing and hinge. Where an exterior shell exists, shell-wall thickness must match it.\n")
        walk_extra = " Interior: views.py --mode room --planes <planes.json> (24 looks from inside the room, plus ceiling and floor). Run interior_qa.py on the recorded checklist (door swing, ceiling height, room connection, shell thickness)."
        light_extra = " Interior light is practicals and light through openings, not a flat studio and not an outdoor sun rig."
    elif st == "mixed":
        scale_steps = (
            "1. Mixed frames. Exterior frames: GPS-scaled COLMAP/GLOMAP + dense depth + RANSAC + LIMAP, outline fit at edge error <= 4 px AND silhouette IoU >= 0.9. Interior frames: scale_ref.py from recorded references, not GPS; measured in the GPS-scaled cloud it must give --expect-factor 1. Never city/GIS. Original uncropped frames only. Read wiki/frame_scene.json; do not relabel a mixed/needs-review frame.\n"
            "2. Inward room shell (room_planes.py) joined to the exterior shell through doorways (join_rooms.py). Shell-wall thickness must agree with the exterior shell.\n")
        walk_extra = " Mixed: outdoor walk-around for the shell and views.py --mode room --planes <planes.json> for each room. Run interior_qa.py where the checklist applies."
        light_extra = " Exterior parts under sun + sky; interior parts under practicals and light through openings."
    else:
        scale_steps = (
            "1. Drone data only (GPS-scaled COLMAP/GLOMAP + dense depth + RANSAC + LIMAP); never city/GIS data. Original uncropped frames are the only source evidence.\n"
            "   Cross-sections first (qa/section_*.jpg): wall positions, roof pitch, local ground = DENSEST point-cloud height per cell. Camera-position compass check (never sunlight) and neighbor check (wiki/neighbors.md).\n"
            "2. Parametric outline fit: pass only at edge error <= 4 px AND silhouette IoU >= 0.9 per frame. A parameter stuck at its bound: measure it from the point cloud, lock it, refit. Delete the stale silhouette cache whenever the outline changes. Up to 3 critic rounds on the 5 worst + 3 random frames in 2 montages (qa/*critic*.jpg). Every photo-matched view must draw the edge overlay (red model edges, cyan photo lines, magenta unexplained). A building of several volumes (a roof step, a parapet, a lower block) is several volumes; one box is wrong. Read the critic log: each view says whether the overlay was drawn and how many model, photo and unmatched lines. No camera, photo or overlay image is a hard fail: no edge overlay.\n")
        walk_extra = ""
        light_extra = ""
    text = f"""You are autonomous worker {worker['id']} of a 360-to-mesh build factory, running in {cfg['_root']}.
Your ONLY assigned building is {bid} ({desc}). Never ask which building is next; never stop to ask questions.

Read {REPO / 'AGENTS.md'} and {REPO / 'SCHEMA.md'}, then follow the skills in {SKILLS}/ ({skill_line}).

ISOLATION (strict):
{chr(10).join(iso)}

{mode}

STEP 0 - starter toolkit already copied to {wiki}/{low}/scripts/ref/ (frame.py, grid.py, sbs.py, views.py, pick_sides.py). Adapt them; never skip grid.py and never accept whole-scene wide shots instead of tight-framed sbs overlays.

PIPELINE (hard thresholds):
{scale_steps}3. Metric 1 m wall grid on EVERY visible facade BEFORE placing any opening (qa/grid_*.jpg). For an interior wall the normal points into the room and --min-dist can be under 1 m. If scripts/openings.json exists, place those openings (u, v = bottom-left corner in wall metres; one parts_lib function per "part") and do not measure them again. Otherwise read the grid; never eyeball.
4. Build live in Blender, in this order, saving every stage as a NEW version via save_new.py (>= 3 versions):
   1 Shell, 2 Infill (doors/gates CLOSED), 3 Roof, 4 Ends & attached structures, 5 Attachments (shared parts_lib), 6 Walk-around & final QA.
   <= {detail_levels.max_tris(cfg)} triangles; solid meshes nm 0 and closed (open card/plane geometry excepted but no stray/duplicate edges); inset floors ~2 cm; trim walls under slopes; cut post tops at the roof underside; hide_render=True on cutters/helpers. Photos win over the brief.
   Colours = median of whole-area averages over the 5 best-aligned close original photos (scripts/best_frames.json lists them when the factory has tagged the frames; pass it to sample_materials.py --frame-list). That median is sRGB: pass it through color_mgmt.apply_measured_color (360-staged-modelling/scripts/color_mgmt.py), or assign_linear with sample_materials.py's linear field. Never write the sRGB number into Base Color. QA renders use view transform Standard (render_cams.py); do not set a per-building view transform and do not project or bake photos onto the mesh. Set metallic/roughness; judge under sun + sky light.{light_extra}
   {detail_levels.prompt_block(cfg)}
5. Visual QA after every change: tight sbs (photo | model | 50% blend) -> qa/sbs_*.jpg; straight-on eye-level close-ups of EVERY part -> qa/closeup_*.jpg; full walk-around (8+ around, 2 above, 1 low) -> qa/walk_*.jpg.{walk_extra}
   Two questions per part: right place/size vs photo? would a stranger recognise it in a close-up? If NO: FAIL and fix before saving. A defect seen from even one angle fails the building; negative words (lumpy, blocky, fake, gap, floating) mean fix now.
   On every critic image read red (model edges, hidden lines removed), cyan (photo lines) and magenta (unexplained). Magenta means a long line offset from the model: explain it with geometry or as a shadow, stain or open door. Tile courses, wall shadows and a gutter within 0.3 m of an eave are not magenta. edge_gate_mode warn records them; block fails the gate.
   The blind judge does not read qa/sbs_*. Moving, renaming or deleting those sheets does not change what is judged. The gate picks the best-aligned frames from the outline-fit metrics and renders gate_judge/ itself. A frame is dropped only by {wiki}/{low}/judge_exclude.json with a reason (occluded, blur, motion, clipped, no_building) and a sentence, and never below 3 frames.
6. Finish: write {wiki}/{low}/HANDOFF.md with all 5 fields (current .blend, script rebuild order, locked parameters and why, exact next step, QA image list). Then run:
   {gate_cmd(cfg, wiki + '/' + low)}
   and fix everything it lists until it exits 0.
7. Repair loop: a failed gate writes {wiki}/{low}/FAILURE.md (EXPECTED, SAW, FENCE, DEAD ENDS) and repair_state.json.
   On a retry, change only the FENCE. Parts locked in repair_state.json already passed: do not move, edit or delete them
   (the attempt is reverted). The same failure twice, or the attempt budget, stops the building for a human.
   Unlock explicitly with: python3 factory_runner.py --unlock {wiki}/{low} [--part OBJECT].
{repair_loop.for_prompt(cfg['_wiki'] / low).replace('{', '{{').replace('}', '}}')}
"""
    return text + learn.prompt_block(cfg, row, repair=False)


def build_repair_prompt(cfg, worker, row, missing):
    bid, low = row["id"], row["id"].lower()
    wiki = os.path.relpath(cfg["_wiki"], cfg["_root"])
    bdir = cfg["_wiki"] / low
    miss = "\n".join(f"- {m}" for m in missing).replace("{", "{{").replace("}", "}}")
    bl = f"BL_PORT={worker['blender_port']} " if worker.get("blender_port") else ""
    note = repair_loop.for_prompt(bdir).rstrip().replace("{", "{{").replace("}", "}}")
    locked = sorted((repair_loop.load_state(bdir).get("locked") or {}))
    locked_line = ("Locked parts, already passed, do not modify: " + ", ".join(locked)) if locked else "No parts are locked yet."
    text = f"""REPAIR ROUND for {bid} in {wiki}/{low}/ (worker {worker['id']}; use {bl}TEMP={worker['tmp']} only).
Read this failure note and touch only the FENCE on this attempt.
{note if note else "(no FAILURE.md yet)"}
{locked_line}
An attempt that changes a locked part is reverted. Do not repeat a DEAD END.

The gate also reported:
{miss}
{"Unexplained lines list the frame and the 3D endpoints (or the photo pixels). Explain each with geometry (roof step, parapet, second volume, dormer) or as a shadow, a stain or an open door. no edge overlay means a photo-matched view produced no image: fix the camera match and redraw it." if ("line-edge" in miss or "no edge overlay" in miss) else ""}

Fix it inside the FENCE:
1. Use the toolkit in {wiki}/{low}/scripts/ref/ (frame.py, grid.py, sbs.py, views.py, pick_sides.py) to produce each missing artifact for real; no empty placeholder files.
2. If grid images were missing, project the 1 m wall grid on every facade, check the current model against it and fix misplaced or missing doors, windows, roof details and attachments that are inside the FENCE.
3. Render tight sbs overlays, straight-on eye-level close-ups of every part and the walk-around into {wiki}/{low}/qa/. Do not move or rename qa/sbs_* to try to change the judge: it renders gate_judge/ from the fit metrics and ignores those files.
4. Save a new version with save_new.py and update HANDOFF.md (all 5 fields). Leave FAILURE.md and repair_state.json to the factory.
5. Re-run: {gate_cmd(cfg, wiki + '/' + low)}
"""
    return text + learn.prompt_block(cfg, row, repair=True)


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
        note_path = bdir / repair_loop.NOTE_FILE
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
    """infra_error reasons in a gate report: a model did not load (the outline-fit model, or the judge's own).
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
    import detail_levels                                    # this building's detail level: limits, gate, prompt, time
    cfg = detail_levels.row_config(cfg, row)
    cfg["_credit_learn"] = True
    timeout_sec = detail_levels.timeout(cfg, timeout_sec)
    log(f"[W{wid}] {bid}: detail level {cfg['_detail_level']} (<= {detail_levels.max_tris(cfg)} tris, "
        f"timeout {timeout_sec // 60} min){' - ' + cfg['_detail_note'] if cfg['_detail_note'] else ''}")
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
    hold = card_hold(cfg, bdir)
    if hold:
        log(f"[W{wid}] {bid} held before modelling: {hold}")
        if not lease.lost:
            queue.set_status(bid, f"NEEDS_REVIEW card (W{wid})")
        with STATE_LOCK:
            RECORDS[bid].update(state="CARD REVIEW", minutes=0.0)
        write_report(cfg, queue)
        return
    max_attempts = max(1, int(cfg.get("max_attempts") or repair_loop.DEFAULT_MAX_ATTEMPTS))
    if stage_sessions.enabled(cfg):                         # pass 2 rebuilds through the same stages (resumes)
        return build_in_stages(cfg, queue, worker, row, lease, lf, timeout_sec, bdir, max_attempts)
    blender = repair_loop.blender_bin(cfg)
    worker["tmp"].mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    timed_out = False
    gate = {"ok": False, "missing": ["not run"], "checks": {"blends": 0, "qa_images": 0}}
    decision = {"stop": None, "failures": [], "repeated": []}
    attempt = 0
    while attempt < max_attempts and not timed_out:
        attempt += 1
        backup = repair_loop.backup_blends(bdir, worker["tmp"] / f"{bid}_backup")
        if attempt == 1:
            prompt, limit, append = build_prompt(cfg, worker, row, pass2), timeout_sec, False
        else:
            log(f"[W{wid}] {bid} repair {attempt}/{max_attempts} ({len(gate.get('missing') or [])} gate item(s))")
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
        observed = repair_loop.after_attempt(bdir, blender, backup)
        if observed["reverted"]:
            log(f"[W{wid}] {bid} attempt {attempt} changed a locked part "
                f"({', '.join(c['name'] for c in observed['changed'])}); reverted")
        gate = gate_check(cfg, bdir)
        if gate_infra(gate):                                # a model did not load: never a repair reason
            return infra_back(cfg, queue, worker, row, lease, attempt, gate_infra(gate))
        extra = repair_loop.lock_failures(observed)
        if extra:
            gate = dict(gate)
            gate["ok"] = False
        decision = repair_loop.record(bdir, gate, max_attempts=max_attempts, extra=extra,
                                      snapshot=observed.get("snapshot") or None,
                                      lock_checks=tuple((cfg.get("repair") or {}).get("lock_checks")
                                                        or repair_loop.DEFAULT_LOCK_CHECKS))
        gate_ok = bool(gate.get("ok"))
        try:
            learn.after_attempt(cfg, row, bdir, prompt, gate, decision, observed)
        except Exception as exc:
            log(f"[W{wid}] {bid} learn step failed; the gate result is unchanged: {exc}")
        if bool(gate.get("ok")) != gate_ok:
            gate["ok"] = gate_ok
            log(f"[W{wid}] {bid} learn step tried to change the gate result; restored")
        if gate["ok"]:
            break
        if decision.get("stop"):
            log(f"[W{wid}] {bid} stop ({decision['stop']}) after attempt {attempt}")
            break
    mins = (time.time() - t0) / 60.0
    p2 = "pass2 " if pass2 else ""
    human = repair_loop.queue_status(decision.get("stop"), pass2, wid, mins,
                                     repair_loop.repeat_label(decision.get("repeated") or
                                                               [f.get("part") for f in decision.get("failures") or []]))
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
    """one fresh agent session per stage (stage_sessions.py); the factory checks each stage before the next."""
    import artifact_gate
    wid, bid, low = worker["id"], row["id"], row["id"].lower()
    wiki = os.path.relpath(cfg["_wiki"], cfg["_root"])
    stages = stage_sessions.stages_of(cfg)
    header = (f"You are autonomous worker {wid} of a 360-to-mesh build factory, running in {cfg['_root']}. Your ONLY "
              f"assigned building is {bid}. Never ask questions; never work on another building.\nISOLATION (strict):\n"
              + "\n".join(isolation_lines(cfg, worker, bid)))
    ccfg = dict(cfg, _gate_check=lambda b: gate_check(cfg, b))
    check = stage_sessions.make_checker(bdir, artifact_gate, ccfg)
    stage_limit = int((cfg.get("sessions") or {}).get("stage_timeout_sec") or cfg["repair_timeout_sec"])
    budget = stage_sessions.building_budget(
        cfg.get("_detail_level") or "low", timeout_sec,
        int((cfg.get("sessions") or {}).get("building_timeout_sec") or 0))
    log(f"[W{wid}] {bid} per-stage building budget {budget} s, stage call <= {stage_limit} s, "
        f"no new stage under {stage_sessions.STAGE_START_FLOOR_SEC} s left")
    t0, first = time.time(), [True]

    def start(stage, i, failures):
        lines = stage_sessions.check_lines(stage, f"{wiki}/{low}", bid, gate_cmd(cfg, f"{wiki}/{low}"))
        prompt = stage_sessions.stage_prompt(header, stage, i, len(stages), bdir, lines, failures)
        left = budget - (time.time() - t0)
        limit = stage_sessions.stage_call_seconds(left, stage_limit)
        if limit is None:
            log(f"[W{wid}] {bid} stage {stage['name']} not started: {left:.0f} s of the building budget left "
                f"(under {stage_sessions.STAGE_START_FLOOR_SEC} s)")
            return "timeout"
        with STATE_LOCK:
            RECORDS[bid]["state"] = f"STAGE {stage['name']}{' REPAIR' if failures else ''}"
        write_report(cfg, queue)
        rc, timed_out = run_agent(cfg, worker, prompt, lf, limit, not first[0], row, lease)
        first[0] = False
        if rc == LLM_DOWN_RC:
            return "llm_down"
        out = stage_sessions.call_outcome(timed_out, limit, stage_limit)
        if out == stage_sessions.STAGE_CAP:
            log(f"[W{wid}] {bid} stage {stage['name']} call stopped at the {stage_limit} s call cap; "
                f"{budget - (time.time() - t0):.0f} s of the building budget left: checking it as an attempt")
        return out

    res = stage_sessions.run_building(bdir, stages, start, check, max_attempts,
                                      log=lambda m: log(f"[W{wid}] {bid} {m}"), hold=lambda: card_hold(cfg, bdir))
    if res["status"] == "llm_down":
        return give_back(cfg, queue, worker, row, lease, res["attempts"])
    if res["status"] == "infra_error":
        return infra_back(cfg, queue, worker, row, lease, res["attempts"], res["failures"])
    mins = (time.time() - t0) / 60.0
    if res["status"] == "timeout":
        status = stage_sessions.timeout_queue_status(res["stage"], res["attempts"], max_attempts, wid, mins)
        state = "IN PROGRESS" if status == stage_sessions.RESUME_STATUS else "TIMEOUT"
        outcome = "resume" if status == stage_sessions.RESUME_STATUS else "timeout"
    else:
        outcome = res["status"]
        state, status = {
            "done": ("DONE", f"DONE gated (W{wid}, {mins:.0f}m)"),
            "held": ("CARD REVIEW", f"NEEDS_REVIEW card (W{wid})"),
        }.get(res["status"], ("NEEDS_HUMAN",
                              f"NEEDS_REVIEW stage-{res['stage']} x{res['attempts']} (W{wid}, {mins:.0f}m)"))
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
    ap.add_argument("--max-attempts", type=int, help="build + repair attempts per building (default 3); "
                    "the same failure twice in a row stops earlier")
    ap.add_argument("--pass2", action="store_true", help="upgrade started buildings that fail the artifact gate")
    ap.add_argument("--only", help="process only this building id (or a comma-separated list)")
    ap.add_argument("--detail-level", choices=("low", "high"),
                    help="detail level for queue rows with an empty 'detail' cell (overrides the config's default)")
    ap.add_argument("--workers", type=int, help="use only the first N configured workers")
    ap.add_argument("--no-health-check", action="store_true", help="skip LLM endpoint health checks")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and write the report; run nothing")
    ap.add_argument("--restore-reaudit", action="store_true",
                    help="set NEEDS_REVIEW reaudit rows without a judge FAIL back to DONE, then exit "
                         "(every run does this first; with --dry-run only list them)")
    ap.add_argument("--claim-status", metavar="DIR", help="show the lease on a building folder; exit 0 free/stale, 3 live")
    ap.add_argument("--claim", metavar="DIR", help="take (or renew) a manual lease on a building folder for --owner")
    ap.add_argument("--release", metavar="DIR", help="release the manual lease of --owner on a building folder")
    ap.add_argument("--unlock", metavar="DIR", help="unlock parts that passed the gate in a building folder")
    ap.add_argument("--part", action="append", help="with --unlock, only these object names; omit to unlock all")
    ap.add_argument("--owner", help="who holds a manual lease (agent / session name)")
    ap.add_argument("--ttl", type=int, default=4 * 3600, help="manual lease lifetime in seconds; renew by claiming again")
    a = ap.parse_args(argv)
    if a.claim_status or a.claim or a.release:
        return manual_claim(a)
    if a.unlock:
        if a.part and not a.unlock:
            ap.error("--part requires --unlock")
        left = repair_loop.unlock(a.unlock, a.part)
        print(f"unlocked {a.unlock}" + (f"; still locked: {', '.join(left)}" if left else "; no parts locked"))
        return 0
    if not a.config:
        ap.error("--config is required")

    cfg = load_config(a.config)
    if a.max_attempts:
        cfg["max_attempts"] = max(1, int(a.max_attempts))
    if a.detail_level:
        cfg["detail_level"] = a.detail_level
    queue = Queue(cfg["_queue"])
    if not queue.path.exists():
        print(f"error: queue file not found: {queue.path}", file=sys.stderr)
        return 1
    if a.restore_reaudit:
        done = restore_reaudit(cfg, queue, dry=a.dry_run)
        log(f"reaudit restore: {len(done)} row(s) {'would be ' if a.dry_run else ''}restored")
        return 0
    restore_reaudit(cfg, queue, dry=a.dry_run)
    workers = cfg["_workers"][: a.workers] if a.workers else cfg["_workers"]
    log(f"scene={cfg['_root']} queue={queue.path.name} workers={len(workers)} mode={'PASS-2' if a.pass2 else 'QUEUE'}")
    tk = toolkit_problems(cfg)
    if tk:
        for m in tk:
            log("ERROR: " + m)
        log("ERROR: workers would start without the Step-0 toolkit (grid/sbs/views/pick_sides) -> refusing to run")
        return 1
    log(f"toolkit: {cfg['_toolkit']} ({len(cfg['toolkit_files'])} files OK)")
    lc = learn.settings(cfg)
    log("learn: lessons=%s parts_library=%s training_log=%s" % (lc["lessons"], lc["parts_library"], lc["training_log"]))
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
            import detail_levels
            lv, note = detail_levels.level_for(r, cfg)
            shown = scene_route.cell(r).strip() or "exterior"
            print(f"  {r['id']:<8} photos={r['photos_n']:<4} scene={shown:<18} detail={lv:<4} status={r.get('status', ''):<24} "
                  f"{'-> ' + why if why else '-> eligible'}{'  (WARNING ' + note + ')' if note else ''}")
        for w in workers:
            ex = fill(w["command"], {"prompt": "<PROMPT>", "prompt_file": "<PROMPT_FILE>", "model": w.get("model", ""),
                                     "llm_endpoint": w.get("llm_endpoint") or "", "llm_base_url": "", "blender_port": w.get("blender_port") or "",
                                     "worker_id": w["id"], "building_id": "<ID>", "building_dir": "<DIR>", "scene_root": cfg["_root"]})
            print(f"  worker {w['id']}: {' '.join(ex)} | llm={w.get('llm_endpoint')} blender={w.get('blender_port')} gpu={w.get('render_gpu')} tmp={w['tmp']}")
        write_report(cfg, queue)
        import judge_gpu
        qset = {q.strip() for q in a.quality.split(",")} if a.quality else None
        for line in judge_gpu.plan_lines(cfg, queue, qset, a.only):
            print(line)
        if stage_sessions.enabled(cfg):
            print("sessions: one fresh agent call per stage: "
                  + " -> ".join(f"{st['name']}[{','.join(st.get('checks') or [])}]" for st in stage_sessions.stages_of(cfg)))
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
    import judge_gpu
    global GPU_LOOP
    GPU_LOOP = judge_gpu.start(cfg, queue, qualities, a.only, log)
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
    if GPU_LOOP is not None:
        GPU_LOOP.stop.set()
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


if __name__ == "__main__":
    sys.exit(main())
