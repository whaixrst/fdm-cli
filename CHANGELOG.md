# Changelog

## Unreleased

- Add reference-guided in-Run source refinement: when a completed `no_change` Run has a different validated candidate at `assets/repaired/source.glb`, the Workbench shows the candidate preview and confirm card in stages 01/03; explicit human confirmation archives the current source and all downstream stages under `repair-history/` and reruns analyze/plan onward in the same Run (CLI `fdm repair` remains strict for `manual_required` runs). Tuned the WebGL viewer lighting/exposure to stop over-brightening dark textures. Added an AI source-refinement script and promoted candidate (`b66e25ff…`, smoothed geometry + reference-guided leg color UV correction; harness `ready=true`, wall 2.166 mm, overhang 0.0734, textures/materials preserved).
- Add an offline interactive GLB viewer to the local workbench: a vendored three.js 0.187.0 bundle (`/vendor/fdm-three.js` + `THREE-LICENSE.txt`, no CDN or runtime dependency) renders recorded GLBs in-page with PBR environment lighting, orbit/zoom/pan, view presets, wireframe, fullscreen and screenshots. Parts are combined into one color-coded scene with per-filament toggles from `parts.json`; repair candidates use `/api/repair-model`; the viewer node survives polling and falls back to improved 960×960 neutral-background Blender four views on WebGL/parse failure. New read-only `/api/model` serves only recorded, hash-checked GLBs up to 512 MiB; CSP allows blob/data connects for embedded textures.
- Parts stage can split a textured single-mesh model into closed monochrome filament shells via explicit `auto_material_assignment` HSV rules (triangle UV sampling, adjacency majority smoothing, small-island cleanup, inward solidify and optional voxel cleanup). Each output GLB is a single-filament closed manifold with mapped material; semantic color/assembly/printability stay explicitly unverified, and `package-receipt` v1 still matches one placed object per part.
- Add in-Run Pipeline refresh for failed/pending stage options (`fdm refresh-pipeline`, and automatically before retrying a failed stage from CLI or Web). Completed/approved stages, DAG wiring and output declarations stay frozen; previous snapshots are archived under `pipeline-history/` and the Run identity is unchanged.
- Stage 03 now shows AI repair progress from the harness evaluation reports (attempts, ready count, latest wall/overhang metrics) above the auto-detected candidate preview and confirm button. In-Run repair loading also refreshes the frozen Pipeline snapshot from the current project config (archiving the previous snapshot in `repair-history`) so updated gates such as `allow_no_change` apply without creating a new Run.
- Repair iteration now happens inside the current Run instead of creating successor Runs. The dashboard auto-detects the repaired candidate GLB (no file picker), renders its four views through `/api/repair-preview`, and waits for a single explicit human confirmation to load it. Loading archives the previous source and downstream stage outputs under `repair-history/`, resets analyze/plan, records the attempt in the Run manifest, and the server automatically re-runs analyze/plan and chains later automatic stages until the next gate. CLI `fdm repair` loads the candidate into the current Run and still requires explicit approval.
- Add the AI geometry-repair harness: `fdm repair-brief` exposes design constraints, profile thresholds, analysis metrics and plan blockers as JSON; `fdm repair-eval` runs the official DFAM analyze profile and plan_v2 gate on a candidate GLB, records texture/UV/material preservation, optional cached four-view previews, and promotes only passing candidates to `assets/repaired/source.glb`. The harness never edits historical Runs, lowers thresholds, or approves the repaired source.
- Complete workbench stage actions: show manufacturability metrics (wall sample minimum, downward area ratio, dimensions) against the plan profile; show plan screening evidence and accept an uploaded repaired GLB; let text-evidence review stages confirm in one action with an optional note written to `review.md`; preview upstream artifacts for manual stages; retry failed or interrupted automatic stages after an explicit stopped-process confirmation; run final validation and publish a release from the dashboard; and start the next automatic stage server-side after approval or new-run creation so execution does not depend on the browser staying open.
- Wire stage gates into the local dashboard: manual stages accept multipart artifact imports for their declared outputs, recorded GLB artifacts are rendered offline as cached four-view previews (configured Blender) and 3MF archives expose their embedded preview image, `awaiting_review` stages are approved with a single explicit confirmation button (audit records `web` / 网页人工确认; CLI keeps `--by` / `--note`), and pending automatic stages run as a background job that stops at the next human or planning gate. Same loopback/CSRF checks, workspace lock, audit records and manual_required blocking apply; nothing is approved, sliced, printed or released automatically.
- Load the project's repaired GLB by default with `fdm repair` (no file argument), `fdm session --resume`, and the local dashboard when a plan is `manual_required`. The file is `assets/repaired/source.glb`, or the single GLB already under `assets/repaired/` or `assets/manual-repair/`. The load creates a successor Run, imports `source.glb` for explicit approval, and switches the session to that Run. It does not ask for a file, approve, resume manufacture, or change the manufacturing screen. A GLB identical to the source already recorded in the current Run or any repair predecessor is refused, so an unchanged file cannot spawn repeated successor Runs.
- Preserve byte-identical single-shell GLBs on the opt-in DFAM `no_change` path, and require a fresh Blender scan before Parts export.
- Share frozen evidence checks across validation, Agent readiness and Release; distinguish structural archives from independently checked manufacturing evidence.
- Require a human-reviewed, hash-bound Bambu assembly receipt in the recommended GLB/ComfyUI pipelines and verify object/plate/transform/configured filament metadata.
- Commit stage imports and retry archives with a recoverable journal; exact-byte replays while awaiting review recover the previous import receipt without overwriting files.

- Create Runs atomically through one CLI/Web writer; recover committed Runs after Session write/readback errors and safely retry using a creation request ID.
- Separate editable project references from immutable Run snapshots in the Web dashboard; stage bindings define required inputs and Recolor has separate RGBA slots.
- Keep dashboard polling lightweight and hash-check artifacts on access; full CLI validation is unchanged.
- Recognize observed Bambu A1/N1 machine-block control commands without counting them as material tools or letting machine-block extrusion satisfy the layer gate.
- Bind v3 Bambu execution to a verified typed input/output pair and require its receipt for validation and Release. Older runs remain readable; re-slice in a new Run to obtain a receipt.
- Keep Release delivery packages free of frozen reference/workflow files by default. Opt into an offline-verifiable package with `release --include-evidence` and check it with `verify-release`.
- Fix template tests for the Recolor v3 route and restore lint.

## 1.3.0 (proposed — offline web workbench)

- `fdm web`: loopback-only, responsive local dashboard with real Pipeline stages, project/Run switching, artifact inspection and recent logs.
- Four-view PNG upload with previews, CRC and dimensional validation, archived replacements and immutable Run snapshots.
- Explicit new Run, no external JS/CDN or added Python runtime dependencies; Host/Origin/CSRF checks and SHA-bound artifact downloads.
- Web UI remains a presentation/input adapter; CLI quality gates and execution remain authoritative.


## 1.2.0 (proposed — project sessions and CLI visibility)

- Introduce a persistent project-scoped Session with active-Run selection, historical Run states, appended timeline/decisions, automatic adoption of existing projects, and an Agent context export.
- Display the complete pipeline stage table in session views and run/resume output; highlight the current stage and manual/failed boundaries.

## 1.2.0 (proposed — CLI visibility and operator experience)

- Real-time stage index, status, adapter, elapsed time and absolute output paths in `fdm run`/`fdm resume`; periodic ComfyUI wait status while inference is running.
- Add `fdm report PROJECT --run ID` and `--json`, including exact stage status, artifact integrity, DFAM geometry summary, plan blockers, log directory and Agent next action.
- `fdm status` includes latest-run progress and manufacturing-plan blockers.
- A successful plan with `manual_required` blocks automated manufacturing without marking the planned stage as failed, and `fdm next` returns a human-required action.
- Regression test for a three-stage generated/analyzed/planned Huahua run; this release is about observability, not expanded DFAM geometry capabilities.


## 1.1.1 (proposed — release evidence hardening)

- Recompute sliced 3MF audit against the current published 3MF, parts manifest and frozen audit policy at validation and Release; reject manual substitution of independently generated slice reports.
- Count actual positive-deposition printing layers independently for every G-code plate, including G01 and M82/M83; exclude Z-hops, layer comments and retractions.
- Fail split-geometry verification if any exported piece is open, non-manifold or degenerate.
- Fix Pipeline v3 Run comparison and require validation before Agent recommends Release.
- Redesign README around a readable system architecture and two real CLI usage paths.
- Add real Blender 4.3.2 CI regression. Reproduced and fixed GLB seam-vertex float precision losses in controlled sheet/multi-shell fixtures; Windows and Bambu Studio/P3C real-model acceptance remains pending.


## 1.1.0 (proposed, P3)

- Bind exact single ComfyUI registered output node GLB to the DFAM typed `source.glb` artifact; reject ambiguous/missing output and preserve immutable reference snapshots.
- Add an opt-in four-view `auto-generation.v3.json` template requiring actual local Workflow Registry setup.
- Add read-only `fdm next` JSON Agent handoff with explicit manual and failure boundaries.
- HTTP integration test covers ComfyUI image upload -> GLB -> DFAM analysis; real model generation, slicer and physical print acceptance remain outside CI.


## 1.0.0 (proposed, P2)

- Read bounded, real G-code from sliced 3MF archives and produce provenance-bound layer, motion, extrusion and tool-selection evidence.
- Add a separate slice-audit stage and quality gate; physical printability, AMS mapping and support removability remain unverified and require human review.
- Keep P1 part/material evidence in the same immutable Run before slice auditing.


## 0.9.0 (proposed, P1)

- Export independent GLB mesh objects with parts manifest, explicit PLA/PETG/TPU filament profile mapping, and per-part SHA256 evidence.
- Fail closed on unknown material assignments, tampered part files and unreviewed assemblies; no semantic recoloring or automatic connectors.
- Add Parts adapter, Parts Manifest quality gate, P1 pipeline template and real Blender part-export acceptance.


## 0.8.0 (proposed)

- Introduce versioned, executable ManufacturingPlan v2 with source/analysis hashes, object-level targets, topology preconditions, operator parameters, and validation constraints.
- Add explicitly opted-in Blender operators for independent open-sheet solidification and acknowledged disconnected-shell separation; nonconforming geometry fails closed.
- Re-import output GLB, compare topology changes and UV/material slot counts, emit independent verification and block failed quality gates.
- Preserve v0.6/v0.7 pipelines; add optional operators.v3 template, deterministic CLI regression and real Blender Headless acceptance CI.


## 0.7.0 (proposed)

- Add generic, target-size-aware DFAM screening for independent shells, bbox-based thin-feature candidates, sampled opposing-surface distances and downfacing surfaces; estimates are not manufacturing certification.
- Add problem-class strategy recommendations and review-required blocking for risky or unmeasured geometry, without hardcoding any model/character or automatically deleting intentional parts.
- Introduce a dedicated v3 manufacturability pipeline with explicit size/nozzle-related thresholds, post-repair screening gate, and backward-compatible v0.6 workflow.
- Move adapter-specific stage validation out of Pipeline Core and into adapter interfaces.
- Add contract and lifecycle regression tests; real Blender and Bambu Studio acceptance remains required.


## 0.6.0 (proposed)

- Add typed DFAM engine stages: geometry analyze, deterministic safe plan, Blender manufacture and independent verify.
- Guard all DFAM inputs by Run typed-artifact SHA256 and executable-operation whitelist; write source/plan/output provenance.
- Add strict topology gate to DFAM v3 pipeline example; retain manual Bambu packaging, slicing and final human review.
- Add bounded plan contracts, Blender worker, test fixtures and operator documentation; no semantic part reconstruction or physical print claims.


## 0.5.0 (proposed)

- Add Pipeline v3 DAG stage dependencies without migrating existing v2 runs.
- Add typed artifact contracts and required named output roles with checks on execution, approval, and release.
- Add declarative min-bytes, structure, and JSON evidence gates; final human review remains mandatory.
- Add manufacturing v3 example, architecture guide, and v3 lifecycle regression tests.


## 0.4.0

- Add workspace-local immutable ComfyUI workflow versions with API/UI source files, named input/output contracts and SHA256 metadata.
- Add workflow inspect/register/list/show/check/bind commands, offline integrity and read-only /object_info preflight.
- Compile registered stages to the existing adapter options at new-run, snapshot workflow bytes and contract; preserve raw API pipeline compatibility.
- Require tracked reference/earlier-stage image inputs, declared node files and required extensions; retain existing prompt_id recovery.
- Add contract/binding templates, workflow documentation and registry/HTTP regression tests. Real Pixal3D and external software acceptance remain separate from CI.


## 0.3.3

- Configurable JSONL rotation (5 MiB) and retention (30 days); archive previous process logs and preserve active groups; add `logs-prune --dry-run`.
- Add isolated opt-in `smoke` command for actual configured ComfyUI, Blender and Bambu Studio adapters. No printer submission.
- Split multiple imports and compound statements; add Ruff configuration and CI lint job, keep explicit compatibility exports.
- Correct macOS connection-refusal test fixture without loosening ambiguous submission protection.
- 32 local regression tests pass; remote CI and actual engine acceptance are separate.


## 0.3.2

- Persistent per-invocation JSONL diagnostics with optional --verbose stderr output, run correlation, stage timing, ComfyUI request/prompt lifecycle, external process exit codes and stack frame locations.
- Require explicit import and unchanged artifact hashes before human approval; reject blank reviewer, archive failed attempts.
- Reject degenerate/out-of-range 3MF triangles, malformed/empty STL facets and sliced 3MF without an extrusion motion instruction.
- Reject linked artifacts and release only manifest-listed bytes with destination hash verification; lock compare.
- Recover from definite pre-submit ComfyUI connection/DNS failure without duplicate submission; deterministic names for colliding outputs and exact run-specific local paths.
- Validate configuration and timeouts; add slice --retry; document run --until/--retry; add package metadata and explicit compatibility exports.
- 26 tests pass in local source and installed-wheel environments. Cross-platform CI and actual printer/software integration remain separate validation gates.

## 0.3.1

- Package workspace and project AGENTS.md, Skill, configuration, profile and route templates under fdm.resources; remove duplicate embedded strings.
- Load resources through importlib.resources; preserve existing files during init and keep v0.2/v0.3 schemas unchanged.
- Build/install wheel and verify 12 tests outside source directory. Template upgrades and Agent-specific discovery remain separate tasks.

## 0.3.0

- Split CLI, project/workspace management, pipeline, runtime, artifact, release and validators into responsibility-specific modules.
- Introduce EngineAdapter, AdapterContext and adapter registry; split ComfyUI transport, workflow binding and execution; isolate Blender and Bambu adapters.
- Keep v0.2 command syntax, JSON schemas, templates and compatibility exports. Mock tests now target owning modules.
- 9 unit tests and 33-command mock integration audit pass locally; existing v0.2 Run can resume.
- Known limitations unchanged: no real AI reconstruction/slicing validation, no semantic palette conversion, structural validator can accept degenerate triangles and comment-only G-code.

## 0.2.0

- Initial file-backed CLI lifecycle, workflow adapters and review/release gates.
