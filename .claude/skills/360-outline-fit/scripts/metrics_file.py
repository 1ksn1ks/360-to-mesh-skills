#!/usr/bin/env python3
"""Write pf_fit's metrics.json so a later reader can tell a copy from a new fit.

The document gains `_written_at` (seconds, time of this write). The file is
replaced with os.replace, so a reader never sees a half-written document. A
copy of an old file keeps the old stamp; touching the mtime does not.
Stdlib only.
"""
import json
import os
import time

STAMP = "_written_at"
DISPLACED = "_displaced"        # displaced.py's table: {part or "all": {p, along, score, copies, n, loose}}
LEVEL = 0.05                    # the photos show a position when p <= LEVEL (docs/research/honest-checks.md B2)


def frames_of(doc):
    """Frame records only. STAMP is a float and is not a frame."""
    if not isinstance(doc, dict):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict) and "pass" in v}


def _displaced_row(doc, name):
    table = doc.get(DISPLACED) if isinstance(doc, dict) else None
    row = {str(k).lower(): v for k, v in table.items()}.get(str(name).lower()) if isinstance(table, dict) else None
    return row if isinstance(row, dict) else None


def displaced_p(doc, name="all"):
    """p of the displaced-copy test: 1.0 when too few samples could tell the position, None when it was not run."""
    row = _displaced_row(doc, name)
    if row is None:
        return None
    return float(row["p"]) if isinstance(row.get("p"), (int, float)) else 1.0


def shown_together(ps):
    """True when the p values of all fitted parts together show that the object is in place (Simes' test at LEVEL). One
    part of many passes by luck, so the k-th smallest p may be at most LEVEL * k / number of parts."""
    ps = sorted(ps)
    return any(p <= LEVEL * k / len(ps) + 1e-9 for k, p in enumerate(ps, 1))


def displaced_ok(doc, name="all"):
    """(True | False | None, why) of the displaced-copy test. True: the photo lines show this position. False: copies
    moved aside fit as well. None: not run, which is never a pass.

    A whole model that is False fails. One part of a right model is often False (half hidden, or beside a parallel
    line): the callers report it, and the whole model, or all parts together (shown_together), decide.
    """
    row = _displaced_row(doc, name)
    if row is None:
        return None, "displaced-copy test not run (score again with pf_fit.py --eval-only)"
    p, loose = row.get("p"), ", ".join(map(str, row.get("loose") or []))
    if not isinstance(p, (int, float)):
        return False, "too few visible edge samples to tell its position"
    if p <= LEVEL:
        return True, f"p {p:g}" + (f" (position along {loose} not shown by the photos)" if loose else "")
    return False, (f"the photo lines do not tell it from copies moved 8-24 px along {row.get('along')} (p {p:g} > {LEVEL:g}; "
                   f"score {row.get('score')} px, copies {row.get('copies')} px): wrong position, or only texture there")


def write_metrics(path, frames, displaced=None):
    """Write `frames` plus STAMP, and the displaced-copy table, to `path`. The caller's dict is not modified.

    Returns the stamp. Raises the write error after removing the temp file.
    """
    doc = dict(frames)
    doc[STAMP] = time.time()
    if displaced is not None:
        doc[DISPLACED] = displaced
    path = os.fspath(path)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return doc[STAMP]
