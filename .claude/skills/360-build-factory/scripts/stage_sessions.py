#!/usr/bin/env python3
"""stage_sessions.py - one fresh agent session per build stage, with the factory's own checks between them.

A long single session fills its context with old logs and renders and starts to forget the rules (settings log
entry 62). Here every stage is a separate one-shot agent call with fresh context. Only three files carry state
from one session to the next: HANDOFF.md, structure.json and the latest critic log. Each prompt holds only the
skill sections that stage needs (cut from the SKILL.md files by heading), and opens on the tight sbs crop and the
critic log. Every stage has a role (inventory, build, review); REQUIRED_SECTIONS lists the universal method and the
review checks each role must carry, and stage_prompt adds any a configured stage leaves out (missing_sections
names them; docs/research/stage-sessions-universal-method.md).

After each stage session the FACTORY (not the agent) runs that stage's checks:
  card        structure.json exists, parses and has the structure-card schema
  fit         metrics.json stamped during this attempt (pf_fit.py _written_at), every frame passing;
              or an earlier all-PASS whose model.py and params.json are not newer than that stamp.
              A pre-existing failing file is not this attempt's verdict. With a PARTS.md, every PASS `fit` row also
              needs its per-part fit (parts_gate.part_fit, work/planefit/<id>/<part>/ included); with PARTS.md and no
              whole-model metrics.json, the per-part fits are the verdict.
  mesh        mesh_check.py on the newest .blend (hygiene + roof_logic + support contact)
  card:shell  card_check.py --stage shell against the approved card
  card:roof   card_check.py --stage roof
  edges       line_edges overlay audit (warn: an overlay must exist; block: unexplained lines fail too)
  gate        the full artifact gate
and refuses to start the next stage until they pass. A failed stage gets a fresh repair session with the
failures; max_attempts counts per stage. The results are written by the factory to stage_state.json in the
building folder; a later run resumes at the first stage without a pass. With structure.review_pause on, the
building is held after the card stage until the card is approved.

The stage list is data (config "sessions.stages"); adding a stage or a check kind needs no change to the runner
loop: register a check in CHECKS.
"""
import json
import re
import sys
import time
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
_OUTLINE = SKILLS / "360-outline-fit" / "scripts"
if str(_OUTLINE) not in sys.path:
    sys.path.insert(0, str(_OUTLINE))
_STAGED = SKILLS / "360-staged-modelling" / "scripts"
if str(_STAGED) not in sys.path:
    sys.path.insert(0, str(_STAGED))
import metrics_file  # noqa: E402
import fit_diag  # noqa: E402
import newest_blend  # noqa: E402
STATE_FILE = "stage_state.json"
CARRY = ("HANDOFF.md", "structure.json")

# The spec 016 sections each role needs in its prompt (docs/research/stage-sessions-universal-method.md).
# inventory = stage 0, build = stages 1-5, review = the walk-around. A stage names its role; an older config stage
# without one is read from its checks (stage_role).
UNIVERSAL = "360-staged-modelling#Universal method (every kind of object)"
PER_PART_FIT = "360-outline-fit#4b. Per-part fit (every part whose size source is `fit`)"
REVIEW = ("360-visual-qa#Part table (every part, before any verdict)", "360-visual-qa#Close-up rule for every part",
          "360-visual-qa#Checks that stop the builder approving its own work")
REQUIRED_SECTIONS = {
    "inventory": (UNIVERSAL,),
    "build": (UNIVERSAL, PER_PART_FIT) + REVIEW,
    "review": (UNIVERSAL,) + REVIEW,
}
STAGES_6 = "360-staged-modelling#The 6 stages (strict order)"
_ROWS = "Build only the PARTS.md rows of this kind, each anchored to its parent's fitted numbers, one part at a time. "

DEFAULT_STAGES = [
    {"name": "card", "role": "inventory",
     "goal": "Stage 0 Inventory: describe the object in words, then write wiki/<id>/PARTS.md under the universal "
     "method (one row per part: noun, parent, family, locked count, proof frames, size source). Then the "
     "cross-sections of the cloud, the local ground and the compass and neighbour check. The structure card is used "
     "only where the object has roofed volumes: run structure_card.py for structure.json either way; it holds those "
     "volumes, and for an object without any it writes a card with no parts (exit 1, 'no roof surface found') and "
     "PARTS.md alone is the inventory. Do not build anything in Blender.",
     "skills": [UNIVERSAL, "360-outline-fit#1. Point-cloud cross-sections FIRST",
                "360-outline-fit#2. Per-building local ground plane",
                "360-outline-fit#3. Compass & neighbor check (before building)",
                "360-outline-fit#1b. Structure card BEFORE model.py"],
     "checks": ["card"]},
    {"name": "shell", "role": "build",
     "goal": "Stage 1 Main volumes. " + _ROWS + "Fit each with pf_fit.py and pf_critic.py; roofed volumes on the "
     "approved card come from it (model.py by card_model.py, built with roof_kit.from_card). Save a new version.",
     "skills": [UNIVERSAL, "360-outline-fit#4. Parametric outline fit", PER_PART_FIT,
                "360-outline-fit#5. Critic pass (after the numbers pass)", STAGES_6, *REVIEW],
     "checks": ["fit", "mesh", "card:shell", "edges"]},
    {"name": "infill", "role": "build",
     "goal": "Stage 2 Openings and recesses. " + _ROWS + "Real cuts with real depth, placed from the 1 m metric grid "
     "on the parent face. Save a new version.",
     "skills": [UNIVERSAL, "360-metric-grid", STAGES_6, PER_PART_FIT, *REVIEW],
     "checks": ["mesh", "edges"]},
    {"name": "roof", "role": "build",
     "goal": "Stage 3 Covers and caps (roof, dome, lid, canopy, seat). " + _ROWS + "Covers of roofed volumes follow "
     "the card. Save a new version.",
     "skills": [UNIVERSAL, STAGES_6, "360-staged-modelling#Symmetry and shared parts", PER_PART_FIT, *REVIEW],
     "checks": ["fit", "mesh", "card:roof", "edges"]},
    {"name": "ends", "role": "build",
     "goal": "Stage 4 Secondary volumes (wings, annexes, bases, legs, plinths). " + _ROWS + "Save a new version.",
     "skills": [UNIVERSAL, STAGES_6, PER_PART_FIT, *REVIEW], "checks": ["mesh", "edges"]},
    {"name": "attachments", "role": "build",
     "goal": "Stage 5 Attachments and thin parts (small attached, thin and organic parts; a repeated row goes with "
     "the stage of its base part). " + _ROWS + "Siblings through the shared parts_lib; then the measured materials. "
     "Save a new version.",
     "skills": [UNIVERSAL, STAGES_6, "360-staged-modelling#Materials: measured sRGB, stored linear", PER_PART_FIT,
                *REVIEW],
     "checks": ["mesh", "edges"]},
    {"name": "final", "role": "review",
     "goal": "Stage 6 Walk-around and final QA: the part table for every PARTS.md row, close-ups, the walk-around, "
     "HANDOFF.md, then the artifact gate until it exits 0.",
     "skills": ["360-visual-qa", UNIVERSAL, *REVIEW, "360-visual-qa#Mandatory views"], "checks": ["gate"]},
]


def stage_role(stage):
    """inventory | build | review: the stage's own 'role', else from its checks (card -> inventory, gate -> review)."""
    role = stage.get("role")
    if role in REQUIRED_SECTIONS:
        return role
    checks = stage.get("checks") or []
    if "card" in checks:
        return "inventory"
    if "gate" in checks:
        return "review"
    return "build"


def required_sections(stage):
    return REQUIRED_SECTIONS[stage_role(stage)]


def prompt_sections(stage):
    """The stage's own sections, then every required section it leaves out, each once."""
    out = []
    for spec in list(stage.get("skills") or []) + list(required_sections(stage)):
        if spec not in out:
            out.append(spec)
    return out


def missing_sections(stage, prompt=None, skills_dir=SKILLS):
    """Required sections the stage leaves out: not in its skills list, not found in its SKILL.md, or (with a prompt)
    whose text is not in that prompt. [] = the stage carries everything its role needs."""
    have = stage.get("skills") or []
    out = []
    for spec in required_sections(stage):
        text = skill_section(spec, skills_dir)
        if spec not in have or text.startswith("(") or (prompt is not None and text not in prompt):
            out.append(spec)
    return out


# ----------------------------------------------------------------------------- skill sections
def skill_section(spec, skills_dir=SKILLS):
    """'360-outline-fit#4. Parametric outline fit' -> that section's text (heading to the next heading of the same
    or a higher level). A bare skill name -> the SKILL.md up to its second '## ' heading (the summary)."""
    name, _, heading = spec.partition("#")
    path = Path(skills_dir) / name / "SKILL.md"
    if not path.is_file():
        return f"({name}: no SKILL.md)"
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)       # drop the front matter
    lines = text.splitlines()
    if not heading:
        heads = [i for i, ln in enumerate(lines) if ln.startswith("## ")]
        return "\n".join(lines[: heads[1] if len(heads) > 1 else len(lines)]).strip()
    for i, ln in enumerate(lines):
        m = re.match(r"^(#+)\s+(.*)$", ln)
        if m and m.group(2).strip() == heading.strip():
            level = len(m.group(1))
            end = next((j for j in range(i + 1, len(lines))
                        if re.match(r"^(#+)\s", lines[j]) and len(re.match(r"^(#+)", lines[j]).group(1)) <= level),
                       len(lines))
            return "\n".join(lines[i:end]).strip()
    return f"({name}: no section '{heading}')"


# ----------------------------------------------------------------------------- state
def load_state(bdir):
    p = Path(bdir) / STATE_FILE
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"stages": {}}


def save_state(bdir, state):
    p = Path(bdir) / STATE_FILE
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(p)


def stages_of(cfg):
    s = (cfg.get("sessions") or {}).get("stages")
    return s if s else DEFAULT_STAGES


def enabled(cfg):
    return bool((cfg.get("sessions") or {}).get("per_stage"))


# ----------------------------------------------------------------------------- what a session opens on
def newest(paths):
    paths = [p for p in paths if p.is_file()]
    return max(paths, key=lambda p: p.stat().st_mtime) if paths else None


def critic_log(bdir):
    """the latest critic evidence: pf_fit's fit.log next to the chosen metrics.json, else the newest critic sheet."""
    choice, _err = metrics_choice(bdir)
    if choice is not None and (choice[0].parent / "fit.log").is_file():
        return choice[0].parent / "fit.log"
    return newest(list((Path(bdir) / "qa").glob("*critic*")))


def fit_metrics_files(bdir):
    """pf_fit metrics.json for this building: inside its folder, or <scene>/work/planefit/<id>/ (the skill's
    default --out-dir). The work folder is matched without regard to letter case (work/planefit/B01 for wiki/b01)."""
    bdir = Path(bdir)
    found = list(bdir.rglob("metrics.json"))
    for d in _work_dirs(bdir):
        found += list(d.glob("metrics.json"))
    return found


def part_metrics_files(bdir):
    """fit_metrics_files plus the per-part fits of 360-outline-fit section 4b: work/planefit/<id>/<part>/metrics.json.
    Only parts_gate reads these: a part's own model scores a partial silhouette, so its frame verdict is never the
    whole model's (docs/research/gate-checks-universal-method.md)."""
    found = fit_metrics_files(bdir)
    for d in _work_dirs(bdir):
        found += list(d.glob("*/metrics.json"))
    return found


def fit_check(bdir, since=None, newest_mtime=None, fresh_slack=5.0):
    """(ok, line) for the stage `fit` check: fit_result, and with a PARTS.md the per-part fit of every PASS `fit` row.
    PARTS.md and no whole-model metrics.json: the per-part fits decide, and at least one PASS `fit` row must exist."""
    import parts_gate
    rows, _probs = parts_gate.load(bdir)
    if rows is None:
        return fit_result(bdir, since)
    done = {r["id"] for r in rows if parts_gate.row_pass(r) and parts_gate.row_size(r) == "fit"}
    good = []
    fails = parts_gate.part_fits(bdir, rows, done, newest_mtime, fresh_slack, good)
    notes = [g for g in good if parts_gate.NOT_SHOWN in g]
    whole = metrics_choice(bdir)[0] is not None or _attempt_file(bdir, since or 0) is not None
    if whole:
        ok, line = fit_result(bdir, since)
        return ok and not fails, " | ".join(([] if ok else [line]) + fails) or " | ".join([line, *notes])
    if not done:
        return False, (f"fit: no whole-model metrics.json and no PASS `fit` row with a per-part fit in PARTS.md "
                       f"(looked in {searched_places(bdir)} and its <part>/ folders)")
    return not fails, " | ".join(fails) or " | ".join([f"fit: {len(done)} PASS part(s), every per-part fit <= 4 px",
                                                       *notes])


def _work_dirs(bdir):
    root = Path(bdir).parent.parent / "work" / "planefit"
    try:
        return sorted(d for d in root.iterdir() if d.is_dir() and d.name.lower() == Path(bdir).name.lower())
    except OSError:
        return []


def searched_places(bdir):
    """Where the factory looks for this building's metrics.json, for the failure line."""
    bdir = Path(bdir)
    return f"{bdir}/**/metrics.json or {bdir.parent.parent / 'work' / 'planefit' / bdir.name}/metrics.json"


def _read_metrics(path):
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, None, exc
    if not isinstance(obj, dict):
        return None, None, ValueError("not a JSON object")
    raw = obj.get(metrics_file.STAMP)
    stamp = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None
    return obj, stamp, None


def _frame_map(obj):
    return metrics_file.frames_of(obj)


def _score_frames(path, frames, doc):
    if not frames:
        return False, f"fit: {path} has no scored frames"
    bad = sorted(k for k, v in frames.items() if not v["pass"])
    if bad:
        head = f"fit: {len(bad)}/{len(frames)} frames FAIL in {Path(path).name}: " + ", ".join(bad[:8])
        why = fit_diag.summary(frames)
        return False, " | ".join([head] + why + [fit_diag.FIT_SCOPE_NOTE])
    good, why = metrics_file.displaced_ok(doc)
    if not good:
        return False, f"fit: {why} ({path})"
    return True, f"fit: {len(frames)}/{len(frames)} frames PASS, {why} ({path})"


def _outline_newer(bdir, metrics, stamp):
    """True when model.py or params.json is newer than the metrics stamp.

    Those are the outline inputs pf_fit reads. A Blender-only roof edit does not touch them.
    """
    bdir = Path(bdir)
    metrics = Path(metrics)
    candidates = (
        metrics.parent / "params.json",
        metrics.parent / "model.py",
        bdir / "scripts" / "planefit" / "model.py",
        bdir / "scripts" / "planefit" / "params.json",
    )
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
        return None, first_err
    stamped = [row for row in rows if row[2] is not None]
    pool = stamped or rows
    return max(pool, key=lambda row: row[3]), None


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
    return best[1], best[2], best[3]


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
            return False, f"fit: {path} unreadable ({exc})"
        return False, f"fit: no outline-fit metrics.json (pf_fit.py) for this building (looked in {searched_places(bdir)})"
    path, obj, stamp, when, frames = choice
    if since is not None and stamp is not None and stamp >= since:
        return _score_frames(path, frames, obj)
    passed = all(v["pass"] for v in frames.values())
    if passed and not _outline_newer(bdir, path, when):
        return _score_frames(path, frames, obj)
    if since is not None:
        return False, (f"fit: no metrics written this attempt (looked in {searched_places(bdir)}; pf_fit "
                       "--eval-only without --tag or a full fit writes metrics.json there, --init and --tag do not)")
    if passed:
        return False, "fit: metrics.json is older than model.py or params.json: re-run pf_fit.py"
    return _score_frames(path, frames, obj)


# Measured on one low-detail per-stage run, three buildings (docs/research/stage-budget-hygiene.md).
# Tenths of a minute. Shell 43.3 and roof 15.3 already include one failed attempt each.
# Ends and attachments were seen once. Final was not finished; its ceiling is the longest measured stage.
STAGE_MAX_TENTHS = (
    ("card", 210),
    ("shell", 433),
    ("infill", 170),
    ("roof", 153),
    ("ends", 123),
    ("attachments", 157),
    ("final", 433),
)
BUILDING_BUDGET_SEC = sum(tenths for _name, tenths in STAGE_MAX_TENTHS) * 6  # 10074
# Shortest stage that finished in that run: roof, 8.7 min. 4.6 min left did not.
STAGE_START_FLOOR_SEC = 87 * 6  # 522
RESUME_STATUS = "IN PROGRESS"
# A call stopped by its own per-call cap (repair_timeout_sec / stage_timeout_sec) while building time is left.
# It is a stage attempt like a failed check, not the building clock (docs/research/line-edges-view-budget.md).
STAGE_CAP = "stage_cap"
STAGE_CAP_LINE = ("stage call cap reached: the session was stopped at its per-call time limit before these checks "
                  "passed. Finish only what they name; do not redo work that is already saved")


def building_budget(level, run_timeout_sec, configured=0):
    """Seconds for one per-stage building.

    Low: the measured sum, unless the run timeout is already longer.
    High: the run timeout the caller already multiplied by time_factor. 10074 is not scaled.
    """
    if level == "high":
        return int(run_timeout_sec)
    measured = int(configured or BUILDING_BUDGET_SEC)
    return max(int(run_timeout_sec), measured)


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
        return "ok"
    return STAGE_CAP if int(limit) >= int(stage_limit) else "timeout"


def timeout_queue_status(stage, attempts, max_attempts, wid, mins):
    """IN PROGRESS while a timed-out stage can still be resumed; otherwise NEEDS_REVIEW."""
    if int(attempts) < int(max_attempts):
        return RESUME_STATUS
    return f"NEEDS_REVIEW timeout stage-{stage} (W{wid}, {mins:.0f}m)"


# ----------------------------------------------------------------------------- prompts
def stage_prompt(header, stage, index, total, bdir, check_lines, failures=None, note=""):
    bdir = Path(bdir)
    sbs = newest(list((bdir / "qa").glob("sbs*")))
    log = critic_log(bdir)
    carry = [str(bdir / f) for f in CARRY if (bdir / f).is_file()]
    sections = "\n\n".join(skill_section(s) for s in prompt_sections(stage))
    fix = ""
    if failures:
        fix = ("\nREPAIR: the factory ran this stage's checks and they failed. Fix exactly these, nothing else:\n"
               + "\n".join(f"- {f}" for f in failures) + (f"\n{note}" if note else "") + "\n")
    return f"""{header}

STAGE {stage['name']} ({index}/{total}). This is a fresh session for this one stage. What earlier sessions did is in
these files only: {', '.join(carry) or '(none yet)'}; latest critic log: {log or '(none yet)'}.
Open first: the tight sbs crop {sbs or '(none yet)'} and the critic log above.
{fix}
GOAL: {stage.get('goal', '')}

Instructions for this stage (only these sections; do not load whole skill files):
{sections}

When done: save a new version with save_new.py, update HANDOFF.md (all 5 fields), then run
{chr(10).join('   ' + c for c in check_lines) or '   (no checks)'}
The factory re-runs these checks itself and does not start the next stage until they pass.
"""


CHECK_HINTS = {
    "card": "python3 {skills}/360-outline-fit/scripts/structure_card.py --cloud <dense cloud> --box=<x0,y0,x1,y1> --id {id} --out {rel}/structure.json",
    "fit": "python3 {skills}/360-outline-fit/scripts/card_model.py --card {rel}/structure.json --out "
           "{rel}/scripts/planefit/model.py (once, from the approved card; a BOUND hit means the card needs review), "
           "then python3 {skills}/360-outline-fit/scripts/pf_fit.py --model {rel}/scripts/planefit/model.py ... "
           "--out-dir <scene>/work/planefit/{id_low} (or a folder inside {rel}/; the factory reads metrics.json only "
           "there). After a parameter edit, --eval-only (no --tag) re-scores params.json into metrics.json. "
           "Re-run it only if you changed model.py or params.json. An earlier PASS still counts when those files "
           "are unchanged. A metrics.json from another attempt is not this attempt's result.",
    "mesh": "blender -b <newest>.blend --python {skills}/360-staged-modelling/scripts/mesh_check.py -- --support",
    "card:shell": "blender -b <newest>.blend --python {skills}/360-staged-modelling/scripts/card_check.py -- --card {rel}/structure.json --stage shell",
    "card:roof": "blender -b <newest>.blend --python {skills}/360-staged-modelling/scripts/card_check.py -- --card {rel}/structure.json --stage roof",
    "edges": "python3 {skills}/360-outline-fit/scripts/line_edges.py --building {rel}",
}


def check_lines(stage, rel, bid, gate_cmd="", skills=SKILLS):
    out = []
    for k in stage.get("checks") or []:
        if k == "gate":
            out.append(gate_cmd or "artifact_gate.py (see the factory's gate command)")
        elif k in CHECK_HINTS:
            out.append(CHECK_HINTS[k].format(skills=skills, rel=rel, id=bid, id_low=str(bid).lower()))
    return out


# ----------------------------------------------------------------------------- the loop
def run_building(bdir, stages, start_session, run_check, max_attempts, log=print, hold=None, clock=time.time):
    """Run every stage without a pass, in order. start_session(stage, index, failures) -> "ok" | "stage_cap" |
    "timeout" | "llm_down" (the agent call). "stage_cap" (stopped at the per-call cap, building time left) is an
    attempt: the checks run, and a failure is repaired with STAGE_CAP_LINE added. Only "timeout" (the building
    clock) ends the building; run_check(kind, stage, since) -> (ok, line); hold() -> reason or None (asked after
    the card stage). Returns {"status": done|held|failed|timeout|llm_down|infra_error, "stage", "failures",
    "attempts"}. A check that returns ok None is an infra_error (it did not run): the stage stops at once,
    with no repair session and no attempt counted against the building (docs/research/model-load-infra-error.md)."""
    state = load_state(bdir)
    st = state.setdefault("stages", {})
    for i, stage in enumerate(stages, 1):
        name = stage["name"]
        if (st.get(name) or {}).get("passed"):
            log(f"stage {name}: passed earlier, skipped")
            if name == "card" and hold:
                why = hold()
                if why:
                    return {"status": "held", "stage": name, "failures": [why], "attempts": 0}
            continue
        failures, attempt = None, 0
        prev = st.get(name) or {}
        if prev.get("result") == "timeout":
            attempt = int(prev.get("attempts") or 0)
            if attempt >= max(1, int(max_attempts)):
                log(f"stage {name}: timeout budget spent ({attempt})")
                return {"status": "timeout", "stage": name, "failures": [], "attempts": attempt}
        while attempt < max(1, int(max_attempts)):
            attempt += 1
            t0 = clock()
            out = start_session(stage, i, failures)
            if out in ("timeout", "llm_down"):
                st[name] = {"passed": False, "attempts": attempt, "result": out, "at": clock()}
                save_state(bdir, state)
                return {"status": out, "stage": name, "failures": failures or [], "attempts": attempt}
            results = [(k, *run_check(k, stage, t0)) for k in stage.get("checks") or []]
            infra = [line for _k, ok, line in results if ok is None]
            if infra:
                st[name] = {"passed": False, "attempts": attempt - 1, "result": "infra_error", "at": clock(),
                            "infra_errors": infra}
                save_state(bdir, state)
                log(f"stage {name}: infra_error {'; '.join(infra)[:300]} (no repair; status unchanged)")
                return {"status": "infra_error", "stage": name, "failures": infra, "attempts": attempt - 1}
            failures = [line for _k, ok, line in results if not ok]
            if out == STAGE_CAP and failures:
                failures.append(STAGE_CAP_LINE)
            st[name] = {"passed": not failures, "attempts": attempt, "at": clock(),
                        "checks": {k: {"ok": ok, "line": line} for k, ok, line in results}}
            if out == STAGE_CAP:
                st[name]["result"] = STAGE_CAP
            save_state(bdir, state)
            log(f"stage {name} attempt {attempt}: {'PASS' if not failures else 'FAIL ' + '; '.join(failures)[:300]}")
            if not failures:
                break
        if failures:
            return {"status": "failed", "stage": name, "failures": failures, "attempts": attempt}
        if name == "card" and hold:
            why = hold()
            if why:
                return {"status": "held", "stage": name, "failures": [why], "attempts": attempt}
    return {"status": "done", "stage": stages[-1]["name"] if stages else None, "failures": [], "attempts": 0}


# ----------------------------------------------------------------------------- checks
def check_card_file(bdir):
    p = Path(bdir) / "structure.json"
    if not p.is_file():
        return False, "card: no structure.json (360-outline-fit/scripts/structure_card.py)"
    try:
        c = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"card: structure.json unreadable ({exc})"
    if not str(c.get("schema", "")).startswith("structure-card/"):
        return False, "card: structure.json has no structure-card schema"
    return True, f"card: {len(c.get('parts') or [])} part(s), {len(c.get('needs_review') or [])} review flag(s)"


def later_mesh(stage, stages):
    """True when a later stage still adds geometry and has its own mesh check. Until the last one, photo coverage and the
    distance to the fit are notes: an unfinished model cannot cover the photos (docs/research/honest-checks.md B1)."""
    names = [s.get("name") for s in stages]
    if stage.get("name") not in names:
        return False
    return any("mesh" in (s.get("checks") or []) for s in stages[names.index(stage["name"]) + 1:])


def make_checker(bdir, gate, cfg):
    """kind -> (ok, line) using the artifact gate's own runners. gate = the imported artifact_gate module.
    ok is None when a check did not run (a model did not load, a scene input is missing, the check crashed): an
    infra_error, not a failure."""
    g = cfg.get("gate") or {}
    blender = g.get("blender")
    coll = g.get("collection")

    def blend():
        return gate_newest_blend(bdir, gate)

    def run(kind, stage, since):
        if kind == "card":
            return check_card_file(bdir)
        if kind == "fit":
            b = blend()
            return fit_check(bdir, since, b.stat().st_mtime if b is not None else None,
                             float(g.get("fresh_slack") or 5.0))
        if kind == "mesh":
            b = blend()
            if b is None:
                return False, "mesh: no valid .blend saved"
            early, no_cloud = later_mesh(stage, stages_of(cfg)), gate.cover_input_problem(bdir)
            ok, line, _p = gate.run_mesh_check(b, blender, g.get("max_tris") or 15000, coll, building_id=Path(bdir).name,
                                               building_dir=bdir, support=True,
                                               evidence=bool(g.get("support_evidence", True)), early=early,
                                               cover=not no_cloud)
            if ok is None:
                return None, "infra_error: " + line
            if no_cloud and ok:
                return None, "infra_error: " + no_cloud
            return ok, line if not ok else " | ".join(["mesh: PASS"] + gate.mesh_notes(line))
        if kind.startswith("card:"):
            ok, line, _p = gate.run_card_check(bdir, blend(), blender, coll, kind.split(":", 1)[1])
            if ok is None:
                return None, "infra_error: " + line
            return ok, line if not ok else f"{kind}: PASS"
        if kind == "edges":
            import sys
            sys.path.insert(0, str(SKILLS / "360-outline-fit" / "scripts"))
            import line_edges
            rep = {"ok": True, "missing": [], "warnings": [], "checks": {}}
            mode = g.get("edge_gate_mode") or cfg.get("edge_gate_mode") or "warn"
            line_edges.apply_to_report(rep, Path(bdir), mode, log=lambda *a: None)
            if rep.get("infra_errors"):
                return None, "infra_error: " + "; ".join(rep["infra_errors"])
            return bool(rep["ok"]), "; ".join(rep["missing"]) or line_edges.summary(rep["line_edges"])
        if kind == "gate":
            rep = cfg["_gate_check"](Path(bdir))
            if rep.get("infra_errors"):
                return None, "infra_error: " + "; ".join(rep["infra_errors"])
            return bool(rep.get("ok")), "; ".join(rep.get("missing") or []) or "gate: PASS"
        return False, f"unknown check kind '{kind}' (stage_sessions.make_checker)"
    return run


def gate_newest_blend(bdir, gate):
    bdir = Path(bdir)
    blends = [p for p in set(bdir.glob("*.blend")) | set(bdir.glob("blends/*.blend")) if not gate.blend_problem(p)]
    return newest_blend.pick(blends)
