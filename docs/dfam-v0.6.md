# DFAM v0.6: bounded geometry manufacturing loop

The v0.6 implementation adds an actual Blender-backed **analyze → plan →
manufacture → verify** loop on top of the v0.5 DAG. It deliberately does not
claim to produce printable character models automatically.

## Capabilities and outputs

| Stage | Implementation | Artifact | Failure policy |
|---|---|---|---|
| analyze | Blender headless | analysis.json | Detect but do not reject nonmanifold source |
| plan | Python deterministic planner | manufacturing-plan.json | Mark unsafe source manual_required |
| manufacture | Blender conservative operations | model.glb, execution.json | Refuse a manual_required plan |
| verify | Independent Blender reimport + scan | scan.json, verification.json | Topology gate prevents progression |
| package | Actual Bambu Studio project (manual) | model.3mf | Require Bambu metadata |
| slice | Bambu Adapter | sliced.3mf | Require embedded extrusion commands |
| review | Human | review.md | Required for release |

Use the new sample after installing v0.6 (no automatic v2/v3 conversion):

```powershell
fdm init
fdm new huahua-lotus --series panda
Copy-Item workflows/pipelines/dfam.v3.json projects/panda/huahua-lotus/pipeline.json
fdm new-run panda/huahua-lotus
fdm run panda/huahua-lotus --run <RUN_ID> --until generate
fdm import panda/huahua-lotus --run <RUN_ID> generate "D:/models/source.glb"
fdm approve panda/huahua-lotus --run <RUN_ID> generate --by owner --note "Source GLB reviewed"
fdm resume panda/huahua-lotus --run <RUN_ID> --until verify --verbose
```

The source file must be named `source.glb` to match the declared output
contract; rename a **copy** before importing. With the configured `blender_exe`
present, the `analyze` stage imports the real GLB and emits topology metrics.
No attempt is made to infer model scale in mm from a generated GLB.

### Contract and policy

All DFAM stage inputs are retrieved by declared **typed artifact roles**
from the same Run, not from freeform source paths. Checksums are verified before
the external process runs. The planner checks the analysis against
`max_components`, `require_closed` and `max_degenerate_faces`. A failed
screen produces a plan with `decision=manual_required` and blockers, **not a
corrupt, automatically fixed model**. The manufacturing stage then refuses to
proceed until the model/plan is explicitly corrected via a new Run or the
existing manual import and review process.

For eligible models, Blender performs only:
- remove vertices that are not referenced by any face;
- recalculate face normals;
- GLB export and reimport, preserving object/material data where Blender
  supports it (texture fidelity is **not** automatically scored).

An execution report records the input, plan and output hashes. The verify
stage independently reimports the generated GLB and remeasures its topology.
The `topology_ok` gate prevents the next stage from using a model that fails
the specified topology policy.

### Explicitly NOT verified

- millimeter calibration, layer height, nozzle/tool/material mapping;
- minimum wall thickness, self-intersections or support removal;
- whether a lotus petal is too thin or visually inaccurate;
- UV/texture/material/color fidelity after Blender round-trip;
- semantic segmentation, part rebuild, peg/socket design;
- actual Bambu slicing unless the independent slice stage runs;
- a physical print.

Topology checks do **not** prove FDM manufacturability. A clean-looking GLB
must still be reviewed in Bambu Studio before a printing release.
The conservative planner is deterministic, not a language-model Agent.
A future Agent may propose a plan but cannot bypass the whitelist and gates.

## Diagnostics and real-machine acceptance

Blender processes use the existing `fdm` JSONL events and per-stage log files.
If a stage fails, inspect `runs/<RUN>/logs/<STAGE>.log` and its stage artifacts.
Failed external stages still require explicit `--retry` after checking the
process has stopped. No automatic print submission exists.

Unit/integration tests exercise planning, typed provenance and the full
Run lifecycle with a Blender stub. **Real Blender and Pixal3D results have not
been verified in CI.** Run `fdm smoke --blender` on Windows first and then run
a known clean GLB through the v0.6 stages. The flower/panda case should first
produce a diagnostic report, not be silently converted to a low-quality model.
