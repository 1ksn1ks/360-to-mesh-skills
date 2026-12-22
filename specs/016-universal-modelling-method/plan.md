# Implementation Plan: universal modelling method and review checks

**Branch**: `016-universal-modelling-method` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/universal-modelling-method.md](../../docs/research/universal-modelling-method.md)

## Summary

The method and the review checks go into three SKILL.md files as new sections. No code changes. The later steps
automate the checks.

## Technical Context

Markdown only. The section cutter is `stage_sessions.skill_section`: a heading's text runs to the next heading of the
same or a higher level, and a bare skill name gives the text up to the second `##` heading. New `##` sections are
added only after the first `##` heading, or before it where the first heading's own text stays unchanged. That way
every reference and every bare summary is unchanged.

## Changes

| File | Change |
|---|---|
| `docs/research/universal-modelling-method.md` (new) | Root cause, prior art with licences, method, tests |
| `.claude/skills/360-staged-modelling/SKILL.md` | New section "Universal method (every kind of object)" after the title block |
| `.claude/skills/360-outline-fit/SKILL.md` | New section "4b. Per-part fit (every part whose size source is `fit`)" after §4 |
| `.claude/skills/360-visual-qa/SKILL.md` | New sections "Part table …", "Close-up rule …", "Checks that stop the builder approving its own work" after "The two-question rule" |
| `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` | Row 127 |
| `specs/016-universal-modelling-method/` | This spec, plan and tasks |

## Constitution Check

- **Research note first.** It is committed before the skill text.
- **Universal.** No place, person, building or object-instance names. The method names classes of objects only as
  examples.
- **Drone data only.** No city, GIS or OSM data; no SAM; no photo-projected texture.
- **Thresholds.** None new. Every number is an existing one (see the note §3).
- **Merge.** Only a fast-forward of `main` after every CI job on the branch head is green.

## Later steps (not in this change)

1. Stage wording and new section references in `stage_sessions.py`.
2. Gate checks in `artifact_gate.py`: the `PARTS.md` registry and counts, the negative-word scan, and the per-part fit
   pass.
3. A held-out frame split next to `view_budget.py`.
4. Planted defects and blind naming, reusing `render_cams.py` and the judge endpoint plumbing.
5. The thin-part width tool, an unrolled grid for curved parents, and curved-edge matching in `pf_fit.py`.
6. Calibrate the edge gate on finished known-good and known-bad objects before any change to `block`.
