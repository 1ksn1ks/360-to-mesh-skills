# <Topic>

Copy this file to `docs/research/<topic>.md` and push it before the code. Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: draft | method chosen | implemented in <commit> | superseded by <note>
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

## 1. Root cause

What fails, seen where (CI run, log line, real output). Then the cause, with file and line numbers, quoting the code:

```python
# path/to/file.py:123
the line that is wrong
```

Why this line produces the failure. Separate what was measured from what is inferred.

## 2. Prior art

At least 3 sources. Read each licence from the project's own LICENSE file, not from a summary page.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| | | | | idea / rule / number; code copied: no |

## 3. Method

- Chosen method, in a few lines.
- Why it beats the alternatives above.
- Thresholds and where each one comes from (a cited source or the test set; never tuned until a test passes).
- What it will not handle (limits, inputs it refuses, cases left to a human).

## 4. Tests

Written as general rules, never as one building, file or machine.

Known-good (must pass):
- 

Known-bad (real failures, must fail; each one also goes in `tests/known_bad/`):
- 

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu", with the pass rule.
