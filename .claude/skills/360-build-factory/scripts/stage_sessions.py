#!/usr/bin/env python3
"""stage_sessions.py - one fresh agent session per build stage, with the factory's own checks between them.

A long single session fills its context with old logs and renders and starts to forget the rules (settings log
entry 62). Here every stage is a separate one-shot agent call with fresh context. Only three files carry state
from one session to the next: HANDOFF.md, structure.json and the latest critic log. Each prompt holds only the
skill sections that stage needs (cut from the SKILL.md files by heading), and opens on the tight sbs crop and the
critic log.

After each stage session the FACTORY (not the agent) runs that stage's checks:
  card        structure.json exists, parses and has the structure-card schema
  fit         the newest outline-fit metrics.json (pf_fit.py) was written during this stage and every frame passes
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
import time
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
STATE_FILE = "stage_state.json"
CARRY = ("HANDOFF.md", "structure.json")

DEFAULT_STAGES = [
    {"name": "card", "goal": "Inventory and structure card: cross-sections of the cloud, the local ground, the "
     "compass and neighbour check, then structure.json with structure_card.py. Do not build anything in Blender.",
     "skills": ["360-outline-fit#1. Point-cloud cross-sections FIRST", "360-outline-fit#2. Per-building local ground plane",
                "360-outline-fit#3. Compass & neighbor check (before building)", "360-outline-fit#1b. Structure card BEFORE model.py"],
     "checks": ["card"]},
    {"name": "shell", "goal": "Outline fit from the approved card (model.py with the card's volumes, pf_fit.py, "
     "pf_critic.py), then Stage 1 Shell built with roof_kit.from_card. Save a new version.",
     "skills": ["360-outline-fit#4. Parametric outline fit", "360-outline-fit#5. Critic pass (after the numbers pass)",
                "360-staged-modelling#The 6 stages (strict order)"],
     "checks": ["fit", "mesh", "card:shell", "edges"]},
    {"name": "infill", "goal": "Stage 2 Infill: 1 m wall grids on every facade, then the openings from the grid. "
     "Save a new version.", "skills": ["360-metric-grid", "360-staged-modelling#The 6 stages (strict order)"],
     "checks": ["mesh", "edges"]},
    {"name": "roof", "goal": "Stage 3 Roof: overhangs, caps, trim, tiles or sheets on the card's roof. Save a new "
     "version.", "skills": ["360-staged-modelling#The 6 stages (strict order)",
                            "360-staged-modelling#Symmetry and shared parts"],
     "checks": ["fit", "mesh", "card:roof", "edges"]},
    {"name": "ends", "goal": "Stage 4 Ends and attached structures (lean-tos, porches, steps). Save a new version.",
     "skills": ["360-staged-modelling#The 6 stages (strict order)"], "checks": ["mesh", "edges"]},
    {"name": "attachments", "goal": "Stage 5 Attachments (gutters, downpipes, railings) via the shared parts_lib, and "
     "the measured materials. Save a new version.",
     "skills": ["360-staged-modelling#The 6 stages (strict order)", "360-staged-modelling#Materials: measured sRGB, stored linear"],
     "checks": ["mesh", "edges"]},
    {"name": "final", "goal": "Stage 6 Walk-around and final QA: sbs, close-ups, walk-around, HANDOFF.md, then the "
     "artifact gate until it exits 0.", "skills": ["360-visual-qa"], "checks": ["gate"]},
]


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
    """the latest critic evidence: pf_fit's fit.log next to the newest metrics.json, else the newest critic sheet."""
    m = newest(fit_metrics_files(bdir))
    if m is not None and (m.parent / "fit.log").is_file():
        return m.parent / "fit.log"
    return newest(list((Path(bdir) / "qa").glob("*critic*")))


def fit_metrics_files(bdir):
    """pf_fit metrics.json for this building: inside its folder, or <scene>/work/planefit/<id>/ (the skill's
    default --out-dir)."""
    bdir = Path(bdir)
    found = list(bdir.rglob("metrics.json"))
    scene = bdir.parent.parent
    found += list((scene / "work" / "planefit" / bdir.name).glob("metrics.json"))
    return found


def fit_result(bdir, since=None):
    """(ok, line) from the newest metrics.json: every frame must pass; with since, it must be newer."""
    m = newest(fit_metrics_files(bdir))
    if m is None:
        return False, "fit: no outline-fit metrics.json (pf_fit.py) for this building"
    if since is not None and m.stat().st_mtime < since:
        return False, f"fit: newest metrics ({m}) is older than this stage: re-run pf_fit.py after the change"
    try:
        res = json.loads(m.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"fit: {m} unreadable ({exc})"
    frames = {k: v for k, v in res.items() if isinstance(v, dict) and "pass" in v}
    if not frames:
        return False, f"fit: {m} has no scored frames"
    bad = sorted(k for k, v in frames.items() if not v["pass"])
    if bad:
        return False, f"fit: {len(bad)}/{len(frames)} frames FAIL in {m.name}: " + ", ".join(bad[:8])
    return True, f"fit: {len(frames)}/{len(frames)} frames PASS ({m})"


# ----------------------------------------------------------------------------- prompts
def stage_prompt(header, stage, index, total, bdir, check_lines, failures=None, note=""):
    bdir = Path(bdir)
    sbs = newest(list((bdir / "qa").glob("sbs*")))
    log = critic_log(bdir)
    carry = [str(bdir / f) for f in CARRY if (bdir / f).is_file()]
    sections = "\n\n".join(skill_section(s) for s in stage.get("skills") or [])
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
    "fit": "python3 {skills}/360-outline-fit/scripts/pf_fit.py --model {rel}/scripts/planefit/model.py ... (every frame must PASS)",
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
            out.append(CHECK_HINTS[k].format(skills=skills, rel=rel, id=bid))
    return out


# ----------------------------------------------------------------------------- the loop
def run_building(bdir, stages, start_session, run_check, max_attempts, log=print, hold=None, clock=time.time):
    """Run every stage without a pass, in order. start_session(stage, index, failures) -> "ok" | "timeout" |
    "llm_down" (the agent call); run_check(kind, stage, since) -> (ok, line); hold() -> reason or None (asked after
    the card stage). Returns {"status": done|held|failed|timeout|llm_down|infra_error, "stage", "failures",
    "attempts"}. A check that returns ok None is an infra_error (a model did not load): the stage stops at once,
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
            st[name] = {"passed": not failures, "attempts": attempt, "at": clock(),
                        "checks": {k: {"ok": ok, "line": line} for k, ok, line in results}}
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


def make_checker(bdir, gate, cfg):
    """kind -> (ok, line) using the artifact gate's own runners. gate = the imported artifact_gate module.
    ok is None when a model did not load (the report's infra_errors): an infra_error, not a failure."""
    g = cfg.get("gate") or {}
    blender = g.get("blender")
    coll = g.get("collection")

    def blend():
        return gate_newest_blend(bdir, gate)

    def run(kind, stage, since):
        if kind == "card":
            return check_card_file(bdir)
        if kind == "fit":
            return fit_result(bdir, since)
        if kind == "mesh":
            b = blend()
            if b is None:
                return False, "mesh: no valid .blend saved"
            ok, line, _p = gate.run_mesh_check(b, blender, g.get("max_tris") or 15000, coll, building_id=Path(bdir).name,
                                               building_dir=bdir, support=True,
                                               evidence=bool(g.get("support_evidence", True)))
            return ok, line if not ok else "mesh: PASS"
        if kind.startswith("card:"):
            ok, line, _p = gate.run_card_check(bdir, blend(), blender, coll, kind.split(":", 1)[1])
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
            return bool(rep["ok"]), "; ".join(rep["missing"]) or "edges: overlay drawn"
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
    return max(blends, key=lambda p: p.stat().st_mtime) if blends else None
