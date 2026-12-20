#!/usr/bin/env python3
"""card_model.py - write the outline model (model.py for pf_fit.py) from the approved structure card.

    card_model.py --card wiki/b01/structure.json --out wiki/b01/scripts/planefit/model.py [--force]

The Blender shell is built from the card (roof_kit.from_card). Before spec 009 the outline model was typed by hand,
so the fit could start from other numbers, or fewer volumes, than the shell it was meant to check
(docs/research/shell-fit-rootcause.md, R4). This writes one volume per kit part with card_outline.py, which mirrors
roof_kit's geometry: initial values = the card's numbers, bounds = the card's measurement resolution. Then run
pf_fit.py on it as usual. A parameter that ends on a bound (BOUND) means the photos disagree with the card beyond
what the card can measure: send the card back to review; never edit the card to fit.

Refuses (exit 2): a card that is not approved, a part with kit null (a person models it after review; its reason is
printed), an existing --out without --force, an unreadable card. Exit 0 = written.
The model sets CARD (the card path relative to model.py), so pf_fit.py takes the photo-side silhouette and the 3D
audit from the card's volumes, and no SIL_Z0, so the silhouette cut follows ground.json.
Kits: flat, shed/outshot, gable, hip, and (docs/research/roof-kit-primitives.md) pyramid, cone (N-gon or round,
whole or partial) and dome (dome or onion cap on a shaft); round parts get camera-dependent outline edges
(VIEW_PREFIXES, view_edges).
numpy only (card_outline.py).
"""
import argparse
import datetime
import json
import os
import pprint
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card_outline  # noqa: E402

TEMPLATE = '''"""{id} outline model, written by card_model.py from {card_rel} on {date}.

One volume per card part (card_outline.py mirrors roof_kit.from_card). Initial values are the card's numbers; bounds
are the card's measurement resolution. Do not retype numbers here: a BOUND hit in pf_fit.py means the photos
disagree with the card, so the card goes back to review (docs/research/shell-fit-rootcause.md).
"""
import numpy as np

try:
    from card_outline import build_parts, part_of as _part_of, view_edges as _view_edges, view_prefixes
except ImportError as exc:  # pf_fit.py, pf_critic.py and photo_index.py put 360-outline-fit/scripts on sys.path
    raise ImportError("card_outline.py (360-outline-fit/scripts) must be importable; run this model through "
                      "pf_fit.py, pf_critic.py or photo_index.py") from exc

FROM_CARD = True
CARD = {card_rel!r}
PARTS = {parts}
PARAMS = [  # (name, card value, lo, hi)
{params}
]
GROUP_W = {{"ground": 0.0, "roof_wall": 0.6}}
NO_SCORE_GROUPS = {{"ground", "roof_wall"}}
VIEW_PREFIXES = view_prefixes(PARTS)      # round shafts and cones: outline edges move with the camera


def part_of(name):
    return _part_of(name)


def view_edges(P, C, f):
    return _view_edges(PARTS, P, C)


def pose(P):
    return np.eye(3), np.zeros(3)


def build(P):
    return build_parts(PARTS, P)
'''


def render(card, card_path, out_path):
    parts, params = card_outline.model_spec(card)
    rel = os.path.relpath(os.path.abspath(card_path), os.path.dirname(os.path.abspath(out_path))).replace(os.sep, "/")
    lines = ["    ({!r}, {}, {}, {}),".format(n, x0, lo, hi) for n, x0, lo, hi in params]
    return TEMPLATE.format(id=card.get("id") or "building", card_rel=rel, date=datetime.date.today().isoformat(),
                           parts=pprint.pformat(parts, indent=1, width=110, sort_dicts=False), params="\n".join(lines))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--card", required=True, help="structure.json (approved)")
    ap.add_argument("--out", required=True, help="model.py to write")
    ap.add_argument("--force", action="store_true", help="overwrite an existing --out")
    a = ap.parse_args(argv)
    try:
        with open(a.card, encoding="utf-8") as fh:
            card = json.load(fh)
    except (OSError, ValueError) as exc:
        print("card_model: cannot read {}: {}".format(a.card, exc))
        return 2
    status = (card.get("review") or {}).get("status")
    if status != "approved":
        print("card_model: the card is not approved (review.status {!r}); approve it with structure_card.py "
              "--approve after the review, then write the model".format(status))
        return 2
    if os.path.exists(a.out) and not a.force:
        print("card_model: {} exists; pass --force to replace it".format(a.out))
        return 2
    try:
        text = render(card, a.card, a.out)
    except (KeyError, TypeError, ValueError) as exc:
        print("card_model: {}".format(exc))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(text)
    parts, params = card_outline.model_spec(card)
    print("card_model: wrote {} ({} volume(s): {}; {} parameters)".format(
        a.out, len(parts), ", ".join("{} {}".format(p["tag"], p["kind"]) for p in parts), len(params)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
