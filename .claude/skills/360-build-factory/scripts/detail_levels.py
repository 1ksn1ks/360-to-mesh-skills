#!/usr/bin/env python3
"""detail_levels.py - the two building detail levels and how they change the factory, the gate and the prompt.

  low   (default)  game-ready village building, about CityGML LoD3.1 (Biljecki et al. 2016): recessed openings,
                   simple frames/sills/lintels, roof with overhang, simple gutters. EXACTLY today's settings: the
                   config's own min_blends / min_qa_images / gate options / timeouts, <= 15k triangles.
  high             hero / close-up building, about LoD3.2-3.3: real reveals, profiled sills and lintels, glazing
                   bars, door hardware, cornices, fascia/soffit, tile courses, gutter brackets, chimney caps ...
                   <= 60k triangles, >= 6 versions (one per stage), >= 24 QA images, close-ups required (--strict),
                   mesh_check on, 4x the build time, 90 min repair; a high building under 15k triangles is a
                   WARNING (small hero buildings exist), never a fail.
Both: clean PBR materials only (measured colour, metallic, roughness); never photo-projected or baked textures.

Which level a building gets: the queue's `detail` column (low/high, any case) > the runner's --detail-level >
"detail_level" in factory.config.json > low. Empty cells take the run default; an unknown value is reported and
falls back to it. Preset values can be changed per level in factory.config.json:
    "detail_level": "low",
    "detail_levels": {"high": {"max_tris": 60000, "min_blends": 6, "min_qa_images": 24, "strict": true,
                               "mesh_check": true, "time_factor": 4, "repair_timeout_sec": 5400,
                               "warn_below_tris": 15000, "photo_reads_per_part": 16}}
For min_blends / min_qa_images a preset is a floor (max with the config's value); a value set in
"detail_levels" is used as given. artifact_gate.py --detail-level LEVEL applies the same preset to the flags you
did not type yourself. Stdlib only.
"""
import re

LEVELS = ("low", "high")
DEFAULT = "low"
LOW_MAX_TRIS = 15000
PRESETS = {
    "low": {},                                   # = the config as it is (unchanged behaviour)
    "high": {"max_tris": 60000, "min_blends": 6, "min_qa_images": 24, "strict": True, "mesh_check": True,
             "time_factor": 4, "repair_timeout_sec": 5400, "warn_below_tris": LOW_MAX_TRIS, "photo_reads_per_part": 16},
}
FLOOR_KEYS = ("min_blends", "min_qa_images")
GATE_KEYS = ("max_tris", "strict", "mesh_check")


def normalize(value):
    """'High ' -> 'high'; '' / None -> None; anything else -> ValueError."""
    v = str(value or "").strip().lower()
    if not v:
        return None
    if v not in LEVELS:
        raise ValueError(f"unknown detail level '{value}' (use low or high)")
    return v


def run_default(cfg):
    try:
        return normalize(cfg.get("detail_level")) or DEFAULT
    except ValueError:
        return DEFAULT


def row_cell(row):
    """the row's detail cell: column 'detail' or any header starting with 'detail' (e.g. 'detail level')."""
    if not row:
        return ""
    if "detail" in row:
        return row.get("detail") or ""
    col = next((h for h in row if isinstance(h, str) and h.startswith("detail")), None)
    return row.get(col, "") if col else ""


def level_for(row, cfg):
    """-> (level, note): the queue cell wins; empty -> run default; unknown -> run default + a note."""
    cell = row_cell(row)
    try:
        lv = normalize(cell)
    except ValueError as exc:
        return run_default(cfg), f"{(row or {}).get('id', '?')}: {exc}; using {run_default(cfg)}"
    return (lv or run_default(cfg)), None


def settings(level, cfg):
    """the preset of `level` with the config's "detail_levels" overrides on top."""
    s = dict(PRESETS[level])
    s.update(((cfg.get("detail_levels") or {}).get(level)) or {})
    return s


def row_config(cfg, row):
    """a per-building copy of the factory config with the building's level applied (cfg itself is not changed)."""
    level, note = level_for(row, cfg)
    user = ((cfg.get("detail_levels") or {}).get(level)) or {}
    s = settings(level, cfg)
    out = dict(cfg)
    out["gate"] = dict(cfg.get("gate") or {})
    for k in FLOOR_KEYS:
        if k in user:
            out[k] = int(user[k])
        elif k in s:
            out[k] = max(int(cfg.get(k) or 0), int(s[k]))
    for k in GATE_KEYS:
        if k in s:
            out["gate"][k] = s[k]
    if "repair_timeout_sec" in s:
        out["repair_timeout_sec"] = int(s["repair_timeout_sec"])
    out["_detail_level"], out["_detail"], out["_detail_note"] = level, s, note
    return out


def timeout(rcfg, timeout_sec):
    """the build timeout of a per-building config: the run's timeout x the level's time_factor."""
    return int(round(timeout_sec * float((rcfg.get("_detail") or {}).get("time_factor", 1))))


def max_tris(rcfg):
    return int((rcfg.get("gate") or {}).get("max_tris") or LOW_MAX_TRIS)


def prompt_block(rcfg):
    """the DETAIL LEVEL paragraph of the builder prompt."""
    level, s, mt = rcfg.get("_detail_level", DEFAULT), rcfg.get("_detail") or {}, max_tris(rcfg)
    pbr = ("Materials: clean PBR only - measured colour (median of whole-area averages over the 5 best close "
           "photos), metallic and roughness per part. Never photo-projected or baked textures.")
    if level != "high":
        return (f"DETAIL LEVEL: low (game-ready village building, about CityGML LoD3.1). <= {mt} triangles. Recessed "
                f"doors and windows with simple frames, sills and lintels; roof with real overhang, ridge caps and "
                f"simple tiles or ribs; simple gutters and downpipes from parts_lib. No per-tile, hardware or "
                f"moulding geometry. {pbr}")
    return (f"DETAIL LEVEL: high (hero / close-up building, about CityGML LoD3.2-3.3). <= {mt} triangles: a ceiling, "
            f"not a target (under {s.get('warn_below_tris', LOW_MAX_TRIS)} only earns a warning). On top of the normal "
            f"stages, model what the photos show: real wall-depth reveals (embrasures) at doors and windows; profiled "
            f"sills and lintels; frames with mullions and glazing bars; door panels, handles and hinges; cornices, "
            f"string courses, quoins and plinth profiles; fascia and soffit boards, rafter tails; roof tile courses "
            f"and ridge/hip tiles as geometry; gutter profiles with brackets, downpipes with brackets and shoes; "
            f"chimney caps and flashing. Photos win: never add a detail the photos do not show. Save each of the 6 "
            f"stages as its own version (>= {rcfg.get('min_blends')}); >= {rcfg.get('min_qa_images')} QA images; a "
            f"straight-on eye-level close-up of EVERY part from <= 3 m is required. Paid cloud agents may read up to "
            f"{s.get('photo_reads_per_part', 16)} photos per part. {pbr}")


def triangle_warning(mesh_report, warn_below):
    """'high' building under the low budget -> a warning text (never a fail); else None."""
    m = re.search(r"triangles=(\d+)", mesh_report or "")
    if not (warn_below and m) or int(m.group(1)) >= int(warn_below):
        return None
    return (f"detail level high but only {m.group(1)} triangles (< {warn_below}): check that the high-detail parts "
            f"are really built (fine for a small hero building)")


def post_check(rep, rcfg):
    """note the level in a gate report and add the high-detail triangle warning."""
    rep["detail_level"] = rcfg.get("_detail_level", DEFAULT)
    w = triangle_warning(rep.get("mesh_check"), (rcfg.get("_detail") or {}).get("warn_below_tris"))
    if w:
        rep.setdefault("warnings", []).append(w)
    if rcfg.get("_detail_note"):
        rep.setdefault("warnings", []).append(rcfg["_detail_note"])
    return rep


def apply_to_gate_args(a, argv, level):
    """artifact_gate.py --detail-level: the level's preset for every option NOT typed on the command line.
    -> the preset's warn_below_tris (or None)."""
    typed = {t.split("=", 1)[0] for t in argv if t.startswith("--")}
    s = settings(level, {})
    if "min_blends" in s and "--min-blends" not in typed:
        a.min_blends = max(a.min_blends, s["min_blends"])
    if "min_qa_images" in s and "--min-qa" not in typed:
        a.min_qa = max(a.min_qa, s["min_qa_images"])
    if s.get("strict"):
        a.strict = True
    if "max_tris" in s and "--max-tris" not in typed:
        a.max_tris = s["max_tris"]
    if s.get("mesh_check"):
        a.mesh_check = True
    return s.get("warn_below_tris")
