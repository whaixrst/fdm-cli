# 一次 Run 如何推进

1. `core/project.py::create_run` 先处理请求重放，在 runs/.staging 下准备设计、流程、引用和清单。目录重命名后才对外可见。若 Session 后续更新失败，先查已提交目录，避免重复创建。
2. `core/runtime.py::load_run` 读取已发表的 Run，核对快照和适用的输入。`core/run_policy.py::action_for_run` 给出下一步建议。选择执行范围见[图契约](../contracts/pipeline.md)。
3. `core/execution.py::execute` 按依赖推进，遇人工步骤、阻断或失败停下。文件导入走 `core/execution.py::import_artifacts`，等待审核的记录需要明确批准。
4. `core/run_service.py::approve_stage` 可在同一写锁内先导入审核文本再批准，两次保存可分别成功或失败。审批成功后 Web 可按用户选择另行启动后台任务。CLI 的 approve 不能假设触发同一路径。
5. 全部阶段结束后仍有[最终校验和发布](../domains/quality-release.md)。完成状态、审核记录和实物验收分别检查。

对照 `tests/test_pipeline_v3.py::test_full_lifecycle_and_provenance`、`tests/test_pipeline_v3.py::test_cli_review_text_preserves_evidence_and_approval_note`。
