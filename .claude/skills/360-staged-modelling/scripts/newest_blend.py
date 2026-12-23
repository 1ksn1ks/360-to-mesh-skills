#!/usr/bin/env python3
"""The one rule for "the newest .blend", used by every gate, judge and tool.

Modification time decides, except in a tie: a git clone or a file copy gives every version the same time, and then the
newest time picks an old version (measured: _v1 over _v3). Files within SLACK_S of the newest are a tie, and the highest
_v<N> in the name wins it. SLACK_S is the clock slack the artifact gate already allows. Stdlib only.
Research: docs/research/honest-checks.md.
"""
import re
from pathlib import Path

SLACK_S = 5.0
_VERSION = re.compile(r"_v(\d+)$", re.I)


def version(path):
    m = _VERSION.search(Path(path).stem)
    return int(m.group(1)) if m else -1


def pick(paths, slack=SLACK_S):
    """The newest of these files, or None."""
    rows = [(p.stat().st_mtime, p) for p in map(Path, paths)]
    if not rows:
        return None
    top = max(t for t, _p in rows)
    return max((r for r in rows if r[0] >= top - slack), key=lambda r: (version(r[1]), r[0], str(r[1])))[1]


def find(bdir):
    """The newest non-empty .blend of an object folder (top level or blends/), or None."""
    bdir = Path(bdir)
    return pick(p for p in set(bdir.glob("*.blend")) | set(bdir.glob("blends/*.blend"))
                if p.is_file() and p.stat().st_size > 0)
