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
| Renewing or releasing a lease never waits for the pool lock (1000-worker run: 1072 double completions) | [job-claim-locking.md](../../docs/research/job-claim-locking.md) | `tests/test_job_pool.py::test_known_bad_renewal_and_release_never_wait_for_the_pool_lock` |
| A reader holding any pool file open never makes a write fail (WinError 5 at os.replace) | [job-claim-locking.md](../../docs/research/job-claim-locking.md) | `tests/test_job_pool.py::test_known_bad_open_readers_never_block_a_write` |
| A slow lock holder keeps its lock; a killed one frees it at once (lost log lines on Windows) | [job-claim-locking.md](../../docs/research/job-claim-locking.md) | `tests/test_job_pool.py::test_known_bad_lock_is_never_stolen_and_dies_with_its_holder` |
| A job is recorded done exactly once, whatever races | [job-claim-locking.md](../../docs/research/job-claim-locking.md) | `tests/test_job_pool.py::test_known_bad_one_completion_per_job` |
