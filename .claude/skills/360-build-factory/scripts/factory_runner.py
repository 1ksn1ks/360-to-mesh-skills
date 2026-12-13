#!/usr/bin/env python3
"""factory_runner.py - universal queue runner for 360-to-mesh building agents.

Hardware-agnostic and agent-agnostic: every worker is just "an agent CLI command template" plus an
optional LLM endpoint, an optional Blender port and an optional render GPU. Works for one cloud agent,
a few local GPUs, or a swarm of isolated workers. Python 3.8+, stdlib only.

What it does
  1. Reads the queue (wiki/index.md), skips rows with 0 photos, locked ids and SKIP rows.
  2. Each worker claims one building at a time (thread + cross-process file lock), marks it RUNNING.
  3. Copies the Step-0 starter toolkit into <building>/scripts/ref/.
  4. Runs your agent command with a self-contained prompt (strict isolation: own BL_PORT, TEMP, TMPDIR).
  5. Runs artifact_gate.py; if anything is missing runs ONE targeted auto-repair round, then re-checks.
  6. Marks the row DONE / NEEDS_REVIEW and rewrites the dark-theme qa_report.html after every step.
  --pass2 upgrades already-started buildings that fail the gate instead of taking new ones.

Usage
  factory_runner.py --config factory.config.json [--quality sharp,soft] [--timeout 5400]
                    [--max-per-worker N] [--pass2] [--only ID] [--workers N] [--dry-run] [--no-health-check]
"""
import argparse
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
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from artifact_gate import check_building  # noqa: E402

try:
    import fcntl  # POSIX only; falls back to the in-process lock elsewhere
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


# ----------------------------------------------------------------------------- config
DEFAULTS = {
    "scene_root": ".", "wiki_dir": "wiki", "queue_path": "wiki/index.md", "report_path": "qa_report.html",
    "log_dir": "factory_logs", "toolkit_dir": "", "toolkit_files": ["frame.py", "grid.py", "sbs.py", "views.py", "pick_sides.py"],
    "locked_ids": [], "qualities": ["sharp"], "timeout_sec": 5400, "repair_timeout_sec": 2400,
    "min_blends": 3, "min_qa_images": 12, "command": [], "prompt_via_stdin": False,
    "llm_health_path": "/health", "blender_command": [], "workers": [],
    "gate": {},   # extra artifact_gate options: min_dim, strict, mesh_check, blender, max_tris, collection, fresh_slack
}
GATE_KEYS = ("strict", "min_dim", "fresh_slack", "mesh_check", "blender", "max_tris", "collection")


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
    return f'python3 "{GATE}" {rel_dir} ' + " ".join(flags)


def gate_check(cfg, bdir):
    opts = {k: v for k, v in (cfg.get("gate") or {}).items() if k in GATE_KEYS}
    return check_building(bdir, cfg["min_blends"], cfg["min_qa_images"], **opts)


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
            m = re.search(r"\d+", row.get("photos", "") or "")
            row["photos_n"] = int(m.group(0)) if m else (0 if "photos" in header else 1)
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
                self_inner.fh = None
                if fcntl is not None:
                    self_inner.fh = open(str(q.path) + ".lock", "w")
                    fcntl.flock(self_inner.fh, fcntl.LOCK_EX)
                return self_inner

            def __exit__(self_inner, *exc):
                if self_inner.fh is not None:
                    fcntl.flock(self_inner.fh, fcntl.LOCK_UN)
                    self_inner.fh.close()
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

    def claim(self, worker, cfg, qualities, skip, pass2, only=None, dry=False):
        wid = worker["id"]
        with self._lock():
            lines, rows = self._read()
            cands = []
            for r in rows:
                st = r.get("status", "")
                su = st.upper()
                if r["id"] in skip or r["id"] in cfg["locked_ids"] or (only and r["id"] != only):
                    continue
                if r["photos_n"] <= 0 or su.startswith(("SKIP", "RUNNING", "PASS2")):
                    continue
                if "quality" in r and r["quality"] not in qualities:
                    continue
                if pass2:
                    bdir = cfg["_wiki"] / r["id"].lower()
                    if not bdir.is_dir():
                        continue
                    gate = gate_check(cfg, bdir)
                    if not gate["ok"]:
                        r["gate_before"] = gate
                        cands.append(r)
                elif su.startswith("IN PROGRESS") or st.lower() == "todo":
                    cands.append(r)
            if not pass2:
                cands.sort(key=lambda r: 0 if r.get("status", "").upper().startswith("IN PROGRESS") else 1)
            if not cands:
                return None
            pick = cands[0]
            if not dry:
                tag = "PASS2" if pass2 else "RUNNING"
                self._set_status(lines, pick, f"{tag} (W{wid} {datetime.datetime.now().strftime('%Y-%m-%dT%H:%M')})")
                self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return pick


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


def fill(template, mapping):
    out = []
    for item in template:
        s = str(item)
        for k, v in mapping.items():
            s = s.replace("{" + k + "}", str(v))
        out.append(s)
    return out


def worker_env(worker):
    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in (worker.get("env") or {}).items()})
    env["FACTORY_WORKER_ID"] = str(worker["id"])
    env["TEMP"] = env["TMPDIR"] = env["TMP"] = str(worker["tmp"])
    if worker.get("blender_port"):
        env["BL_PORT"] = str(worker["blender_port"])
    if worker.get("llm_endpoint"):
        env["LLM_ENDPOINT"] = worker["llm_endpoint"]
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


def run_agent(cfg, worker, prompt, log_file, timeout_sec, append, row):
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
            proc = subprocess.Popen(cmd, cwd=str(worker["cwd_path"]), env=worker_env(worker),
                                    stdin=subprocess.PIPE if cfg["prompt_via_stdin"] else subprocess.DEVNULL,
                                    stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                proc.communicate(prompt.encode("utf-8") if cfg["prompt_via_stdin"] else None, timeout=timeout_sec)
                return proc.returncode, False
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except Exception:
                    proc.kill()
                try:
                    proc.wait(timeout=15)
                except Exception:
                    pass
                return -1, True
    except Exception as exc:  # command not found, etc.
        with open(log_file, "a", encoding="utf-8") as lf:
            lf.write(f"\n[FACTORY EXCEPTION] {exc}\n")
        return -2, False


# ----------------------------------------------------------------------------- prompts
def build_prompt(cfg, worker, row, pass2):
    bid, low = row["id"], row["id"].lower()
    wiki = os.path.relpath(cfg["_wiki"], cfg["_root"])
    bl = worker.get("blender_port")
    iso = [f"- Work only inside {wiki}/{low}/ (scripts/, qa/, HANDOFF.md). Never edit another building's folder or the queue file."]
    if bl:
        iso.append(f"- Blender bridge: BL_PORT={bl}. Always pass BL_PORT={bl} TEMP={worker['tmp']} TMPDIR={worker['tmp']} to anything that talks to Blender. Never use another Blender port.")
    else:
        iso.append(f"- Use TEMP={worker['tmp']} for scratch files. Never touch other workers' folders.")
    if pass2:
        miss = "\n".join("  - " + m for m in row.get("gate_before", {}).get("missing", []))
        mode = (f"PASS-2 UPGRADE: this building already has an earlier pass but FAILED the artifact gate:\n{miss}\n"
                f"Inspect the existing .blend, HANDOFF.md and qa/ first. Keep what is accurate, fix misaligned or floating/blocky geometry, "
                f"and bring it up to full fidelity with the metric wall grid, tight sbs overlays, critic pass, real openings/roof/attachments and measured materials.")
    elif row.get("status", "").upper().startswith("IN PROGRESS"):
        mode = f"This building is IN PROGRESS: read {wiki}/{low}/HANDOFF.md first and continue from its exact next step."
    else:
        mode = "This building is new (todo): start from point-cloud cross-sections and the parametric outline fit, then build live in Blender."
    desc = ", ".join(f"{k}: {row[k]}" for k in ("name", "kind", "quality", "photos") if k in row)
    return f"""You are autonomous worker {worker['id']} of a 360-to-mesh build factory, running in {cfg['_root']}.
Your ONLY assigned building is {bid} ({desc}). Never ask which building is next; never stop to ask questions.

Read {REPO / 'AGENTS.md'} and {REPO / 'SCHEMA.md'}, then follow the skills in {SKILLS}/ (360-scene-wiki, 360-outline-fit, 360-metric-grid, 360-staged-modelling, 360-visual-qa, 360-build-factory).

ISOLATION (strict):
{chr(10).join(iso)}

{mode}

STEP 0 - starter toolkit already copied to {wiki}/{low}/scripts/ref/ (frame.py, grid.py, sbs.py, views.py, pick_sides.py). Adapt them; never skip grid.py and never accept whole-scene wide shots instead of tight-framed sbs overlays.

PIPELINE (hard thresholds):
1. Drone data only (GPS-scaled COLMAP/GLOMAP + dense depth + RANSAC + LIMAP); never city/GIS data. Original uncropped frames are the only source evidence.
   Cross-sections first (qa/section_*.jpg): wall positions, roof pitch, local ground = DENSEST point-cloud height per cell. Camera-position compass check (never sunlight) and neighbor check (wiki/neighbors.md).
2. Parametric outline fit: pass only at edge error <= 4 px AND silhouette IoU >= 0.9 per frame. A parameter stuck at its bound: measure it from the point cloud, lock it, refit. Delete the stale silhouette cache whenever the outline changes. Up to 3 critic rounds on the 5 worst + 3 random frames in 2 montages (qa/*critic*.jpg).
3. Metric 1 m wall grid on EVERY visible facade BEFORE placing any opening (qa/grid_*.jpg). Read coordinates from the grid; never eyeball.
4. Build live in Blender, in this order, saving every stage as a NEW version via save_new.py (>= 3 versions):
   1 Shell, 2 Infill (doors/gates CLOSED), 3 Roof, 4 Ends & attached structures, 5 Attachments (shared parts_lib), 6 Walk-around & final QA.
   <= 15k triangles; solid meshes nm 0 and closed (open card/plane geometry excepted but no stray/duplicate edges); inset floors ~2 cm; trim walls under slopes; cut post tops at the roof underside; hide_render=True on cutters/helpers. Photos win over the brief.
   Colours = median of whole-area averages over the 5 best-aligned close original photos; set metallic/roughness; judge under sun + sky light.
5. Visual QA after every change: tight sbs (photo | model | 50% blend) -> qa/sbs_*.jpg; straight-on eye-level close-ups of EVERY part -> qa/closeup_*.jpg; full walk-around (8+ around, 2 above, 1 low) -> qa/walk_*.jpg.
   Two questions per part: right place/size vs photo? would a stranger recognise it in a close-up? If NO: FAIL and fix before saving. A defect seen from even one angle fails the building; negative words (lumpy, blocky, fake, gap, floating) mean fix now.
6. Finish: write {wiki}/{low}/HANDOFF.md with all 5 fields (current .blend, script rebuild order, locked parameters and why, exact next step, QA image list). Then run:
   {gate_cmd(cfg, wiki + '/' + low)}
   and fix everything it lists until it exits 0.
"""


def build_repair_prompt(cfg, worker, row, missing):
    bid, low = row["id"], row["id"].lower()
    wiki = os.path.relpath(cfg["_wiki"], cfg["_root"])
    miss = "\n".join(f"- {m}" for m in missing)
    bl = f"BL_PORT={worker['blender_port']} " if worker.get("blender_port") else ""
    return f"""REPAIR ROUND for {bid} in {wiki}/{low}/ (worker {worker['id']}; use {bl}TEMP={worker['tmp']} only).
Your previous run ended but the mechanical artifact gate FAILED. Still missing:
{miss}

Fix ALL of it now:
1. Use the toolkit in {wiki}/{low}/scripts/ref/ (frame.py, grid.py, sbs.py, views.py, pick_sides.py) to produce each missing artifact for real; no empty placeholder files.
2. If grid images were missing, project the 1 m wall grid on every facade, check the current model against it and fix misplaced or missing doors, windows, roof details and attachments.
3. Render tight sbs overlays, straight-on eye-level close-ups of every part and the walk-around into {wiki}/{low}/qa/.
4. Save a new version with save_new.py and update HANDOFF.md (all 5 fields).
5. Re-run: {gate_cmd(cfg, wiki + '/' + low)}
"""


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
        cards.append(f"""<section class="card"><div class="head"><div>
<h2>{html.escape(bid)} - {html.escape(r['name'])}</h2>
<div class="meta">worker {r['worker']} - {html.escape(r['mode'])} - {dur} - latest <code>{html.escape(latest)}</code></div>
<div class="pills">{pills}</div></div><span class="badge {cls}">{html.escape(r['state'])}</span></div>
{('<ul class="missing">' + miss + '</ul>') if miss else ''}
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
    wid, done_n, skip = worker["id"], 0, set()
    worker["tmp"].mkdir(parents=True, exist_ok=True)
    while max_n <= 0 or done_n < max_n:
        row = queue.claim(worker, cfg, qualities, skip, pass2, only)
        if not row:
            log(f"[W{wid}] no more matching buildings; exiting")
            return
        bid = row["id"]
        skip.add(bid)
        copied = scaffold_toolkit(cfg, bid)
        (cfg["_wiki"] / bid.lower() / "qa").mkdir(parents=True, exist_ok=True)
        tag = "P2" if pass2 else "P1"
        cfg["_logs"].mkdir(parents=True, exist_ok=True)
        lf = cfg["_logs"] / f"W{wid}_{tag}_{bid}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        log(f"[W{wid}] starting {tag} {bid} (toolkit copied: {copied or 'none'}) -> {lf.name}")
        with STATE_LOCK:
            RECORDS[bid] = {"id": bid, "name": row.get("name", ""), "worker": wid, "state": "RUNNING", "minutes": None,
                            "mode": "pass2" if pass2 else "queue", "log_rel": os.path.relpath(lf, cfg["_root"])}
        write_report(cfg, queue)
        if worker.get("blender_port") and not port_open(worker["blender_port"]):
            ensure_blender(cfg, worker)
        t0 = time.time()
        rc, timed_out = run_agent(cfg, worker, build_prompt(cfg, worker, row, pass2), lf, timeout_sec, False, row)
        gate = gate_check(cfg, cfg["_wiki"] / bid.lower())
        if not timed_out and not gate["ok"]:
            log(f"[W{wid}] {bid} missed the gate ({len(gate['missing'])} items) -> 1 auto-repair round")
            with STATE_LOCK:
                RECORDS[bid]["state"] = "REPAIRING"
            write_report(cfg, queue)
            rc2, to2 = run_agent(cfg, worker, build_repair_prompt(cfg, worker, row, gate["missing"]), lf,
                                 min(cfg["repair_timeout_sec"], timeout_sec), True, row)
            timed_out = timed_out or to2
            gate = gate_check(cfg, cfg["_wiki"] / bid.lower())
        mins = (time.time() - t0) / 60.0
        if gate["ok"] and not timed_out:
            state, status = "DONE", f"DONE gated (W{wid}, {mins:.0f}m)"
        elif timed_out:
            state, status = "TIMEOUT", f"NEEDS_REVIEW timeout (W{wid}, {mins:.0f}m)"
        else:
            state, status = f"PARTIAL ({len(gate['missing'])} missing)", f"NEEDS_REVIEW gate-miss={len(gate['missing'])} (W{wid}, {mins:.0f}m)"
        queue.set_status(bid, status)
        with STATE_LOCK:
            RECORDS[bid].update(state=state, minutes=mins)
        write_report(cfg, queue)
        log(f"[W{wid}] finished {bid} -> {state} in {mins:.1f} min (blends={gate['checks']['blends']}, qa={gate['checks']['qa_images']})")
        done_n += 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Universal 360-to-mesh queue runner (any agent CLI, any hardware).")
    ap.add_argument("--config", required=True, help="path to factory.config.json")
    ap.add_argument("--quality", help="comma-separated qualities to process (overrides config)")
    ap.add_argument("--timeout", type=int, help="seconds per building (overrides config)")
    ap.add_argument("--max-per-worker", type=int, default=0, help="stop a worker after N buildings (0 = unlimited)")
    ap.add_argument("--pass2", action="store_true", help="upgrade started buildings that fail the artifact gate")
    ap.add_argument("--only", help="process only this building id")
    ap.add_argument("--workers", type=int, help="use only the first N configured workers")
    ap.add_argument("--no-health-check", action="store_true", help="skip LLM endpoint health checks")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and write the report; run nothing")
    a = ap.parse_args(argv)

    cfg = load_config(a.config)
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
        log("ERROR: workers would start without the Step-0 toolkit (grid/sbs/views/pick_sides) -> refusing to run")
        return 1
    log(f"toolkit: {cfg['_toolkit']} ({len(cfg['toolkit_files'])} files OK)")
    warn_unattended(workers)

    if a.dry_run:
        rows = queue.rows()
        for r in rows:
            su = r.get("status", "").upper()
            why = None
            if r["id"] in cfg["locked_ids"]:
                why = "locked"
            elif r["photos_n"] <= 0:
                why = "0 photos -> skipped"
            elif su.startswith("SKIP"):
                why = "SKIP row"
            elif su.startswith(("RUNNING", "PASS2")):
                why = "already running"
            elif su.startswith("DONE"):
                why = "done"
            print(f"  {r['id']:<8} photos={r['photos_n']:<4} status={r.get('status', ''):<24} {'-> ' + why if why else '-> eligible'}")
        for w in workers:
            ex = fill(w["command"], {"prompt": "<PROMPT>", "prompt_file": "<PROMPT_FILE>", "model": w.get("model", ""),
                                     "llm_endpoint": w.get("llm_endpoint") or "", "llm_base_url": "", "blender_port": w.get("blender_port") or "",
                                     "worker_id": w["id"], "building_id": "<ID>", "building_dir": "<DIR>", "scene_root": cfg["_root"]})
            print(f"  worker {w['id']}: {' '.join(ex)} | llm={w.get('llm_endpoint')} blender={w.get('blender_port')} gpu={w.get('render_gpu')} tmp={w['tmp']}")
        write_report(cfg, queue)
        print("dry-run OK; report written to", cfg["_report"])
        return 0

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
        t.join()
    write_report(cfg, queue)
    log(f"all workers finished; report: file://{cfg['_report']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
