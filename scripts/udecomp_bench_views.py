#!/usr/bin/env python3
"""Timing of the udecomp view evidence and pipeline at many views (research note section 18, item 6).

    python scripts/udecomp_bench_views.py --views 150 --width 1024 --height 768
    python scripts/udecomp_bench_views.py --views 12 --width 320 --height 240 --profile 30

Builds the synthetic W2 opening (a pier with a through opening), photographs it from a ring of cameras at three
elevations, then times each stage: photographs (synthetic only), observe_images, pipeline.run. Prints one JSON
line with the timings, the card's parts and a digest of the card, so two runs (before / after a speed change)
can be compared for identical results. --profile N prints the N most expensive functions of pipeline.run.
numpy + scipy only (the synthetic photographs need nothing else).
"""
import argparse
import cProfile
import hashlib
import io
import json
import pstats
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from udecomp import card as CD, cases, pipeline, render as RD, synth as S, views as VW  # noqa: E402


def _peak_mb():
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(r / 1024.0, 1) if sys.platform != "darwin" else round(r / 2 ** 20, 1)
    except ImportError:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--views", type=int, default=150)
    ap.add_argument("--width", type=int, default=1024)
    ap.add_argument("--height", type=int, default=768)
    ap.add_argument("--variant", default="opening")
    ap.add_argument("--profile", type=int, default=0)
    ap.add_argument("--no-pipeline", action="store_true")
    a = ap.parse_args(argv)
    t = {}
    cl = cases.make("W2", variant=a.variant)
    truth = cases.recess_wall_model(cl["gt"])
    cams = VW.ring_cameras([0, 0, 1.5], 2.2, n=a.views, elevations=(5.0, 12.0, 20.0), W=a.width, H=a.height)
    t0 = time.time()
    h = RD.scene_spacing([truth], cams)
    photos = [RD.photograph([truth], [(0.7, 0.6, 0.5)], c, h, rng=np.random.default_rng(i))[0]
              for i, c in enumerate(cams)]
    t["photographs_s"] = round(time.time() - t0, 1)
    t0 = time.time()
    ev = RD.observe_images(photos, cams, cl["points"], S.SIGMA, 2 * S.SIGMA)
    t["observe_s"] = round(time.time() - t0, 1)
    del photos
    out = {"views": a.views, "size": [a.width, a.height], "variant": a.variant, **t}
    if not a.no_pipeline:
        pr = cProfile.Profile() if a.profile else None
        t0 = time.time()
        if pr:
            pr.enable()
        res = pipeline.run(cl, evidence=ev)
        if pr:
            pr.disable()
        out["pipeline_s"] = round(time.time() - t0, 1)
        txt = CD.dumps(res["card"])
        out["card_sha1"] = hashlib.sha1(txt.encode()).hexdigest()[:16]
        out["parts"] = [(p["id"], p["kind"], p["model"].family) for p in res["parts"]]
        if pr:
            s = io.StringIO()
            pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(a.profile)
            print(s.getvalue())
    out["peak_mb"] = _peak_mb()
    print(json.dumps(out))


if __name__ == "__main__":
    main()
