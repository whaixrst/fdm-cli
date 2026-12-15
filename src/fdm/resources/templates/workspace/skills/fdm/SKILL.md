---
name: fdm
description: Manage a local AI 3D printing workspace and produce versioned model artifacts using FDM.
---

# FDM workflow

1. Read workspace and project AGENTS.md, then design.json and docs/fdm-workflow.md.
2. Inspect `fdm doctor`, `fdm status`, and `fdm plan SERIES/SLUG`. Verify actual workflow node IDs and output contracts.
3. Use `fdm new-run SERIES/SLUG` and retain its run ID. Execute `fdm run SERIES/SLUG --run ID`.
4. Inspect the manifest for blocked/failed stages; import real artifacts with `fdm import`, and record approvals only after the user has reviewed them. Resume with `fdm resume`; use `--retry` only after checking external processes have stopped.
5. Review actual geometry, semantic colors, scale, supports and slicer preview. Structural validation alone is insufficient.
6. Run `fdm validate` and `fdm release` only after real final review. Never submit a print automatically or fabricate approvals.

Do not invent workflow bindings, lower fidelity silently, overwrite historical runs, or treat simulated software calls as actual production. This file is a workspace resource; configure your Agent's skill discovery separately.
