# Known-bad cases

A known-bad case is a real failure, kept so that it can never pass again. Every real failure becomes one (see [AGENTS.md, Research first](../../AGENTS.md#research-first)).

What counts as real: something that went wrong in a CI run, a pipeline run or a finished building, such as a wrong report line, a colour that passed but the photos disagree, or a race that lost jobs. A case made up to exercise the code is a unit test, not a known-bad case.

## How to add one

1. Write down the failure in the research note of the fix (`docs/research/<topic>.md`, section 4), as a general rule: "a report must name the highest version on disk", not "b07's report said v9".
2. Keep the smallest input that still shows it. Prefer a generated input (a script that builds the folder, the mesh or the image) over a copy of real data. Never commit photos, scans, personal paths, place names or hostnames.
3. Add it to the test that guards that rule, with an assertion that it **fails** the check. Name the case after the rule it breaks, and link the research note in a comment.
4. Show that the old code fails the case and the fixed code catches it. Heavy runs (Blender, simulations, the pipeline) go in `HANDOFF.md` under "Run on Ubuntu" as ready-to-paste bash with the pass rule; GitHub CI runs the rest.

## Rules

- A known-bad case is never deleted or relaxed to make CI green. If the rule itself was wrong, say so in the research note and replace the case with a better one.
- A threshold is never tuned until a known-bad case fails. It comes from a cited source or from the full test set, known-good and known-bad together.
- One case per failure mode, not per building.
- Inputs that need large or private data stay out of the repository: describe how to rebuild them in the research note.

## Index

One row per known-bad case: the rule it breaks, its research note and the test that holds it.

| Rule broken | Research note | Test |
|---|---|---|
| A roof that meets its support at one triangle, and sits above it everywhere else, still fails the gap | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_float_pattern`, `test_example_profile` |
| A wall or post whose base is above the terrain fails, including when one corner touches the ground | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_float_pattern`, `test_terrain_seat` |
| Roof or wall structure in the photos that the model silhouette does not cover fails | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_cover_and_near` |
| A detail with evidence in fewer than two photos fails when evidence is on | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_evidence` |
| An open front (scout type `opening`, not a door) that the model fills in two photos fails | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_evidence` |
