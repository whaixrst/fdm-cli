# Pipeline v3 (v0.5)

## Purpose

Pipeline v3 adds explicit DAG dependencies, named cross-stage artifact roles,
type/format/unit metadata, and fail-closed declarative quality gates. It does
**not** supply an automatic DFAM algorithm or certify printability.

The v2 schema and historical run layout are still supported.

## Upgrade without rewriting an existing run

From the workspace root, create a new project (or use a project without a
custom pipeline), then copy the packaged example before creating a new run:

```powershell
fdm new huahua --series panda
Copy-Item workflows/pipelines/manufacturing.v3.json projects/panda/huahua/pipeline.json
fdm new-run panda/huahua
fdm run panda/huahua --run <RUN_ID> --until generate
```

The example contains manual model/analysis/plan/manufacturing/package stages.
Supply genuine outputs through `fdm import` and `fdm approve`; configure the
existing adapters to automate them. Never fabricate analysis or approvals.

## Schema

```json
{
  "schema": "fdm.pipeline.v3",
  "route": "reconstruction",
  "stages": {
    "generate": {
      "kind": "manual",
      "depends_on": [],
      "outputs": [
        {"path": "source.glb", "role": "source-mesh", "format": "glb", "units": "unitless"}
      ]
    },
    "review": {
      "kind": "manual",
      "depends_on": ["generate"],
      "inputs": [{"from_stage": "generate", "role": "source-mesh"}],
      "outputs": [
        {"path": "review.md", "role": "review-evidence", "format": "md", "units": "unitless"}
      ]
    }
  }
}
```

Stage IDs and roles are lowercase portable slugs; each stage declares direct
dependencies. Inputs refer to output roles from ancestor stages. All stages
must lead to the manual `review` stage. DAG cycles, unsafe output paths,
undefined roles and unsupported quality gates fail before a run is created.
Stage output declarations define **required** files; extra files are still
tracked, checked, and released through the existing artifact manifest.

Run snapshots freeze the selected pipeline and workflows. v3 stage records
add `typed_artifacts` (path, role, format, units, SHA256, bytes). On resume,
validation, and release the system rechecks their bytes and declared quality
rules. Completed stages are not overwritten; use a new Run for changed
plans, geometry, or upstream work.

The `bambu` adapter takes exactly one typed `bambu-project` 3MF and emits one
`sliced-project` 3MF. Optional legacy `input` and `output` fields may repeat
the declared paths but cannot select a different file. Completed Bambu stages
record the actual input/output digests in `slicer_receipt`; a historical v3 run
without that receipt is still readable, but needs a new run to validate/release.
To review a slice made externally, use a stage explicitly declared `manual`;
it does not acquire a Bambu execution receipt. The v2 adapter is unchanged.

## Quality gates (v0.5)

A stage's `quality_gates` can contain:

- `{"kind":"min_bytes","role":"manufactured-mesh","minimum":128}`
- `{"kind":"structure","role":"bambu-project","package":true}`
- `{"kind":"structure","role":"sliced-project","sliced":true}`
- `{"kind":"json_equals","role":"analysis-report","field":"ok","value":true}`

These gates are basic, declarative checks. `json_equals` checks only the
contents of supplied evidence; a report from an untrusted generator is not
an independent geometric inspection. Do not treat `units` metadata as proof
that source geometry has been measured or transformed. Wall thickness,
self-intersections, overhangs, semantic colors and actual P3C printing require
real analyzers, tool-backed evidence, slicer inspection and final human review.

Existing v2 pipelines continue using fixed eight stages and are not silently
migrated. No data file is overwritten when a workspace is re-initialized.
