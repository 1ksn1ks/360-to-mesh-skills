# Workflow

Spec Kit ([github/spec-kit](https://github.com/github/spec-kit), MIT) is installed with Grok as the default integration and Claude as the second. Both agents use the same skill names. Run one step in the agent's chat, read the file it wrote, then run the next step. The rules are the [constitution](../.specify/memory/constitution.md).

A research note for a code change stays in `docs/research/<topic>.md`. A bug verdict needs Ubuntu evidence.

## Feature

1. `/speckit-specify` — what to build, and why.
2. `/speckit-clarify` — optional. Resolve open questions.
3. `/speckit-plan` — how to build it.
4. `/speckit-checklist` — optional. A requirements checklist.
5. `/speckit-tasks` — ordered tasks.
6. `/speckit-analyze` — optional. A read-only consistency check.
7. `/speckit-implement` — do the tasks.
8. `/speckit-converge` — find what is left. Repeat implement until nothing is left.

Amend the constitution with `/speckit-constitution`.

## Bug

1. `/speckit-bug-assess` with the symptom and `slug=<name>`.
2. `/speckit-bug-fix slug=<name>`.
3. `/speckit-bug-test slug=<name>`.

The report stays in `.specify/bugs/<name>/`. The verdict `valid`, and the result `verified`, need an Ubuntu run. A Windows CI result is not that evidence.

## Idea

1. `/speckit-assess-intake` with the idea and `slug=<name>`.
2. `/speckit-assess-research slug=<name>`.
3. `/speckit-assess-define slug=<name>`.
4. `/speckit-assess-shape slug=<name>`.
5. `/speckit-assess-decide slug=<name>`.

The decision is `go`, `needs-clarification`, or `kill`. A `go` continues at `/speckit-specify`. These steps do not implement the idea.

## Grok and Claude

| Step | Grok | Claude |
|---|---|---|
| Feature | `/speckit-specify` `/speckit-plan` `/speckit-tasks` `/speckit-implement` | `/speckit-specify` `/speckit-plan` `/speckit-tasks` `/speckit-implement` |
| Bug | `/speckit-bug-assess` `/speckit-bug-fix` `/speckit-bug-test` | `/speckit-bug-assess` `/speckit-bug-fix` `/speckit-bug-test` |
| Idea | `/speckit-assess-intake` `/speckit-assess-research` `/speckit-assess-define` `/speckit-assess-shape` `/speckit-assess-decide` | `/speckit-assess-intake` `/speckit-assess-research` `/speckit-assess-define` `/speckit-assess-shape` `/speckit-assess-decide` |

Optional feature steps, on either agent: `/speckit-clarify`, `/speckit-checklist`, `/speckit-analyze`, `/speckit-converge`.

A workflow step that shells out to the Grok CLI needs `grok` on PATH. The chat skills do not.
