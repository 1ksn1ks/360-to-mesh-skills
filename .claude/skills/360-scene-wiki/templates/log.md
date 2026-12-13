# Scene log (append-only)

Entry format: `## [YYYY-MM-DD] <ingest|build|query|lint|lesson> | <id or -> | <title>` — then a few lines. Newest at the bottom.
Recent history: `grep "^## \[" log.md | tail -5`

## [YYYY-MM-DD] ingest | - | Scene created
- Footage: <n> clips in raw/footage, <n> frames in raw/frames.
- Reconstruction: <tool>, <n> registered images, scale from drone GPS telemetry.
- Queue: <n> buildings, <n> with 0 photos (skipped).
