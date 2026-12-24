# 执行决策、计划和执行

| 问题 | 应检查的边界 |
| --- | --- |
| next 或页面给错建议 | `core/run_policy.py::action_for_run` 读取当前图和证据。注意轮询可以跳过完成后的深检。 |
| 重试按钮可用但排队失败 | `core/run_service.py::plan_execution` 检查下一步、重试条件并绑定基线。并发冲突另查 Web 任务登记。 |
| 后台越过关卡 | `core/run_service.py::run_to_gate` 在写锁内核对摘要。普通执行按进展与下一动作决定是否继续。 |
| 选错阶段或错误调用引擎 | `core/execution.py::execute` 执行依赖检查和重试，`adapters/registry.py::run_adapter` 分派引擎。 |

图变化查[执行图契约](../contracts/pipeline.md)，清单不一致查[恢复](../flows/execution-recovery.md)。回归时比较 CLI 与 Web，保留 `tests/test_pipeline_v3.py::test_manual_done_without_approval` 对人工状态的约束。
