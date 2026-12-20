#!/usr/bin/env python3
"""kit_checkers.py - which checks verify a structure-card part, by its kit's domain.

A card part names a kit such as "building.gable". The text before the first dot is the domain. Each domain
registers its checks here:
  card   - module whose check_card() compares the built model with the card's parts of that domain
  rules  - module of the domain's shape rules that mesh_check runs on every save (HOW it is built)
  kits   - kit names the domain's builder can make (roof_kit.KITS for buildings)

A part whose domain has no entry cannot be verified: card_check reports it and fails, the same as a part with no
kit (needs-review). Adding a domain means adding one entry here and its modules, never a change to the gate or
the factory.

    python3 kit_checkers.py            # list the registry
"""
import json
import sys

REGISTRY = {
    "building": {
        "card": "card_check",
        "rules": "roof_logic",
        "support": "support",
        "kits": ["building.flat", "building.shed", "building.outshot", "building.gable", "building.hip",
                 "building.pyramid", "building.cone", "building.dome"],
    },
}


def domain_of(kit):
    return str(kit).split(".", 1)[0] if kit else None


def checker_for(kit):
    """registry entry for a kit name, or None when no domain checks it."""
    entry = REGISTRY.get(domain_of(kit))
    if entry is None or kit not in entry["kits"]:
        return None
    return entry


def register(domain, card, rules, kits):
    """add or replace a domain (tests and plug-ins; the repo's own domains are listed above)."""
    REGISTRY[domain] = {"card": card, "rules": rules, "kits": list(kits)}


if __name__ == "__main__":
    json.dump(REGISTRY, sys.stdout, indent=1)
    print()
