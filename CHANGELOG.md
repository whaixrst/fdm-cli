# Changelog

## 0.3.0

- Split CLI, project/workspace management, pipeline, runtime, artifact, release and validators into responsibility-specific modules.
- Introduce EngineAdapter, AdapterContext and adapter registry; split ComfyUI transport, workflow binding and execution; isolate Blender and Bambu adapters.
- Keep v0.2 command syntax, JSON schemas, templates and compatibility exports. Mock tests now target owning modules.
- 9 unit tests and 33-command mock integration audit pass locally; existing v0.2 Run can resume.
- Known limitations unchanged: no real AI reconstruction/slicing validation, no semantic palette conversion, structural validator can accept degenerate triangles and comment-only G-code.

## 0.2.0

- Initial file-backed CLI lifecycle, workflow adapters and review/release gates.
