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


def frames_of(doc):
    """Frame records only. STAMP is a float and is not a frame."""
    if not isinstance(doc, dict):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict) and "pass" in v}


def write_metrics(path, frames):
    """Write `frames` plus STAMP to `path`. The caller's dict is not modified.

    Returns the stamp. Raises the write error after removing the temp file.
    """
    doc = dict(frames)
    doc[STAMP] = time.time()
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
