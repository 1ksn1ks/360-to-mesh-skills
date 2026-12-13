#!/usr/bin/env python3
"""scene_route.py - scene_type on a queue row, and which skills that type follows.

Empty / missing cell -> exterior (queues written before this column keep today's path).
An unknown cell is mixed, not a silent exterior guess.
mixed/needs-review routes as mixed (both branches) and stays marked for review.

    scene_route.py --row "interior"          # prints the skill list
Stdlib only.
"""
import re
import sys
from pathlib import Path

TYPES = ("exterior", "interior", "mixed")
LABELS = ("exterior", "interior", "mixed", "mixed/needs-review")
ALIASES = {
    "exterior": "exterior", "outdoor": "exterior", "outside": "exterior",
    "interior": "interior", "indoor": "interior", "inside": "interior",
    "mixed": "mixed", "doorway": "mixed", "threshold": "mixed",
}
EXTERIOR_SKILLS = (
    "360-scene-wiki", "360-scene-classify", "360-outline-fit", "360-metric-grid",
    "360-staged-modelling", "360-visual-qa", "360-build-factory", "360-scene-merge",
)
INTERIOR_SKILLS = (
    "360-scene-wiki", "360-scene-classify", "360-interior", "360-metric-grid",
    "360-staged-modelling", "360-visual-qa", "360-build-factory", "360-scene-merge",
)
MIXED_SKILLS = (
    "360-scene-wiki", "360-scene-classify", "360-outline-fit", "360-interior", "360-metric-grid",
    "360-staged-modelling", "360-visual-qa", "360-build-factory", "360-scene-merge",
)


def cell(row):
    """The row's scene_type cell (header 'scene_type' or 'scene type...'). '' if the column is absent."""
    if not row:
        return ""
    if "scene_type" in row:
        return row.get("scene_type") or ""
    col = next((h for h in row if isinstance(h, str) and (h.startswith("scene_type") or h.startswith("scene type"))), None)
    return (row.get(col) or "") if col else ""


def parse_cell(value):
    """None = empty (caller treats that as the exterior default). 'invalid' = a value we will not guess."""
    v = str(value or "").strip().lower().replace("_", "-")
    if not v:
        return None
    if v.startswith("mixed"):
        return "mixed"
    if v in ALIASES:
        return ALIASES[v]
    return "invalid"


def needs_review(value):
    v = str(value or "").strip().lower().replace("_", "-")
    return "needs-review" in v


def route_type(value):
    """exterior | interior | mixed. Empty -> exterior. Unknown -> mixed (not a silent exterior)."""
    p = parse_cell(value)
    if p is None:
        return "exterior"
    if p == "invalid":
        return "mixed"
    return p


def skills(value):
    st = route_type(value)
    if st == "interior":
        return list(INTERIOR_SKILLS)
    if st == "mixed":
        return list(MIXED_SKILLS)
    return list(EXTERIOR_SKILLS)


def aggregate(records):
    """Building label from per-frame records (each has scene_type, needs_review).

    Confident frames vote. Both interior and exterior, or a confident mixed frame beside another
    type, -> mixed. Fewer than half the frames confident, or none -> mixed/needs-review.
    A minority of unconfident frames does not relabel a unanimous confident vote; needs_review
    stays true so the uncertain frames are not forgotten. They are already mixed/needs-review
    on their own rows in frame_scene.json.
    """
    records = list(records or [])
    if not records:
        return {"scene_type": "mixed", "label": "mixed/needs-review", "needs_review": True,
                "n": 0, "n_confident": 0, "reason": "no frames"}
    ok = [r for r in records if not r.get("needs_review")]
    kinds = {r.get("scene_type") for r in ok}
    base = {"n": len(records), "n_confident": len(ok)}
    if not ok or len(ok) * 2 < len(records):
        base.update(scene_type="mixed", label="mixed/needs-review", needs_review=True,
                    reason="fewer than half the frames are confident")
        return base
    if len(kinds) != 1:
        base.update(scene_type="mixed", label="mixed", needs_review=False,
                    reason="confident frames are " + ", ".join(sorted(kinds)))
        return base
    st = next(iter(kinds))
    review = len(ok) < len(records)
    base.update(scene_type=st, label=st, needs_review=review,
                reason=("unanimous confident %s; %d frame(s) still need review" % (st, len(records) - len(ok))
                        if review else "unanimous confident " + st))
    return base


def _cells(line):
    s = line.strip()
    if not s.startswith("|"):
        return None
    return [c.strip() for c in s.strip("|").split("|")]


def _sep(cells):
    return all(re.fullmatch(r":?-{2,}:?", c) or c == "" for c in cells)


def _join(cells):
    return "| " + " | ".join(cells) + " |"


def update_queue(path, labels):
    """Write scene_type cells. labels: {id: label} (id compared case-insensitively).

    Inserts a scene_type column before status when the table has none.
    Returns ids (lowered) that were not in the table. Refuses a path under a raw/ directory.
    """
    path = Path(path)
    if "raw" in path.resolve().parts or "raw" in path.parts:
        raise ValueError("refusing to write scene_type under raw/ (immutable): %s" % path)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    header = header_i = None
    for i, line in enumerate(lines):
        cells = _cells(line)
        if not cells:
            continue
        low = [c.lower() for c in cells]
        if "id" in low and "status" in low:
            header, header_i = low, i
            break
    if header is None:
        raise ValueError("queue has no markdown table with id and status: %s" % path)
    raw_header = _cells(lines[header_i])
    if any(h.startswith("scene_type") or h.startswith("scene type") for h in header):
        col = next(i for i, h in enumerate(header) if h.startswith("scene_type") or h.startswith("scene type"))
    else:
        col = header.index("status")
        raw_header.insert(col, "scene_type")
        lines[header_i] = _join(raw_header)
        header = header[:col] + ["scene_type"] + header[col:]
        for j in range(header_i + 1, len(lines)):
            cells = _cells(lines[j])
            if cells and _sep(cells):
                cells.insert(col, "---")
                lines[j] = _join(cells)
                break
    want = {str(k).strip().lower(): v for k, v in labels.items()}
    for lab in want.values():
        if lab not in LABELS:
            raise ValueError("not a scene label: %r (use %s)" % (lab, ", ".join(LABELS)))
    found = set()
    id_col = header.index("id")
    for i in range(header_i + 1, len(lines)):
        cells = _cells(lines[i])
        if not cells or _sep(cells) or len(cells) != len(header):
            continue
        bid = cells[id_col].strip().lower()
        if bid in want:
            cells[col] = want[bid]
            lines[i] = _join(cells)
            found.add(bid)
    path.write_text("\n".join(lines) + ("\n" if text.endswith("\n") or not text else ""), encoding="utf-8")
    return sorted(set(want) - found)


def main(argv=None):
    value = (argv or sys.argv[1:])
    value = value[1] if len(value) > 1 and value[0] == "--row" else (value[0] if value else "")
    st = route_type(value)
    print("scene_type=%s review=%s" % (st, needs_review(value) or parse_cell(value) == "invalid"))
    print("skills: " + " ".join(skills(value)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
