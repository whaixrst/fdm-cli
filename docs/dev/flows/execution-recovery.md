# 排队和写入中断如何排查

## 尚未开始执行

`web/server.py::start_execution` 先取得计划，再在任务表锁下检查同一工作空间是否已有运行任务。此时被拒绝不能刷新流程。工作线程进入 `core/run_service.py::run_to_gate` 后取得工作空间写锁，比较 manifest.json 的 SHA-256 和请求基线。清单已变则要求刷新，不能沿用旧计划。

分别用 `tests/test_web_dashboard.py::test_busy_retry_cannot_refresh_pipeline` 和 `tests/test_pipeline_v3.py::test_queued_request_rejects_changed_manifest` 复现。两把锁保护的对象不同。

## 已经写入部分文件

| 观察到的记录 | 提交与恢复 | 故障注入点 |
| --- | --- | --- |
| .stage-transactions 下的可见阶段目录 | `core/stage_transactions.py::commit_stage` 准备替换目录。`core/stage_transactions.py::recover_transactions` 核对新旧文件及记录，按阶段补全提交。 | 目录已替换但清单没写，或清单已写但日志未清。 |
| .run-update | `core/run_update.py::prepare_update` 涉及流程、工作流副本及多个阶段。`core/run_update.py::recover` 校验日志摘要后继续发表。 | 归档了部分目录、快照已替换、清单已提交。 |

准备目录不等于已决定提交。存在待恢复的单阶段事务时不能准备多目录更新。若清单或文件与日志不符，保留现场，不能删除日志后强行继续。锁冲突也不能直接删锁。外部任务结果不明时，先查提交标识和引擎状态。本地恢复并未确认外部任务停止。

注意 `core/runtime.py::read_run` 发现 .run-update 时会复用或获取工作空间锁并执行恢复。诊断时不要假设读清单一定不会产生写入。多目录反例见 `tests/test_web_dashboard.py::test_repair_rename_interruption_and_tampered_replay` 和 `tests/test_web_dashboard.py::test_refresh_replay_after_manifest_commit`。

单阶段重点反例为 `tests/test_stage_transactions.py::test_manifest_already_committed_when_journal_retirement_is_interrupted` 与 `tests/test_stage_transactions.py::test_exact_import_replay_does_not_modify_approval_or_manifest`。
