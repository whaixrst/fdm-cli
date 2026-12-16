# FDM workspace rules
- Read the target project's AGENTS.md and design.json before making changes.
- Use `fdm new-run SERIES/SLUG` before producing artifacts. Keep original references immutable.
- Never overwrite an earlier run or release; do not promote unreviewed artifacts.
- Use configured adapters; do not assume drive letters or install/replace engines without permission.
- Serialize GPU-intensive stages on the local GPU. Record model/checkpoint/workflow versions, seeds, and inputs.
- Preserve the high-quality textured GLB and use derived assets for physical printing.
- Do not silently lower fidelity, change silhouette, or merge color regions. Report deviations and blockers.
- Distinguish geometry validity, likeness, palette fidelity, and slice feasibility. Human review is required before sending a print.
- Run fdm plan, run, validate and release. Never approve on behalf of the user. Do not claim manual stages are automated.
- Read skills/fdm/SKILL.md and docs/fdm-workflow.md for execution. Project rules add constraints; do not bypass workspace quality gates.
- Prefer versioned ComfyUI workflows. Use `fdm workflow inspect/check/bind` with actual API graphs and contracts; never guess node IDs, use untracked reference images, or edit historical Run snapshots.

- Before operating on a Project, inspect `fdm session SERIES/SLUG` and the latest Run; keep decisions in `fdm session SERIES/SLUG --note "..."`.
- After reopening the Agent, load `fdm session SERIES/SLUG --context`; do not assume the Agent's external chat history was automatically restored.
