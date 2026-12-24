# 从接口追踪到写入点

下列目录都位于 [src/fdm](../../src/fdm/)。按职责找第一处断点，再通过[代码检索表](generated/code.md)确认具体导入。

| 入口 | 业务决策或写入者 | 交叉检查 |
| --- | --- | --- |
| cli.main、web/server | core/commands 注册命令，core/run_service 管理审批与后台续跑 | core/run_policy 的决策与 core/execution 的执行范围 |
| core/locations、workspace | core/project 创建项目和 Run，core/session 保存选择 | core/runtime 的路径、锁、加载，core/artifact 的文件安全 |
| core/pipeline、v3 | core/changes 计算影响，pipeline_refresh 处理配置变化 | stage_transactions 负责单阶段，run_update 负责多目录 |
| adapters/registry | adapters 下各引擎通过 AdapterContext 接收输入 | dfam、parts、slicing 负责具体领域算法，validators 复核 |
| core/dialogue、assistant | 消息入库与执行分开，显式确认另走 run_service | core/agent_handoff 提供下一步建议 |
| validators/gate | core/release 组装与验证发布包 | slicing/evidence、validators/frozen_evidence |

## 诊断入口

先按调用关联日志与 Run。`core/diagnostics.py::invocation` 建立调用范围，`core/diagnostics.py::stage_scope` 标记阶段。聚合看 `core/metrics.py::summarize`，保留策略看 [log_policy](../../src/fdm/core/log_policy.py)。修改详细日志时用 `tests/test_diagnostics.py::test_verbose_keeps_stdout_unchanged` 检查命令输出兼容性。日志只提供排障线索，不能替代清单和产物复核。
