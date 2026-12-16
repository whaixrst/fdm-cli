---
name: fdm
description: Manage a local AI 3D printing workspace and produce versioned model artifacts using FDM.
---

# FDM workflow

1. Read workspace and project AGENTS.md, then design.json and docs/fdm-workflow.md. Inspect `fdm session SERIES/SLUG --context` to recover the project's active Run, saved phase statuses and notes; do not invent a missing prior AI chat transcript.
2. Inspect `fdm doctor`, `fdm status`, and `fdm plan SERIES/SLUG`. For ComfyUI, use `fdm workflow inspect`, register an exact version with a verified contract, run `fdm workflow check`, then `fdm workflow bind`. Use tracked reference snapshots or previously approved outputs, not arbitrary image paths. Verify actual node IDs and output contracts; see docs/fdm-workflow.md.
3. Use `fdm session SERIES/SLUG --new-run` when starting another attempt; use `fdm session SERIES/SLUG --resume` to continue its active Run. The original `fdm new-run` / `fdm run` commands remain supported. Record project decisions using `fdm session SERIES/SLUG --note "..." `.
4. Inspect the manifest for blocked/failed stages; import real artifacts with `fdm import`, and record approvals only after the user has reviewed them. Resume with `fdm resume`; use `--retry` only after checking external processes have stopped.
5. Review actual geometry, semantic colors, scale, supports and slicer preview. Structural validation alone is insufficient.
6. Run `fdm validate` and `fdm release` only after real final review. Never submit a print automatically or fabricate approvals.

Do not invent workflow bindings, lower fidelity silently, overwrite historical runs, or treat simulated software calls as actual production. This file is a workspace resource; configure your Agent's skill discovery separately.
