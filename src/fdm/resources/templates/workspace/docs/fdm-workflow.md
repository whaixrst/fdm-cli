# FDM workflow
Use fdm plan PROJECT, fdm new-run PROJECT, fdm run PROJECT --run ID.
Manual stages require fdm import and fdm approve. Review must be human-approved.
Use fdm validate, compare, slice and release. See distribution README for adapter config.

For registered ComfyUI workflows: inspect API JSON, register NAME@VERSION with a contract, check server catalog, bind named inputs to a project stage, then create a fresh run. See distribution docs/workflow-registry.md. Examples are under workflows/comfyui/; do not invent actual node IDs.
