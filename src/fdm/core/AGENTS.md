# core 开发补充

- 修改下一步判断先读 run_policy，排队与锁内重验看 run_service，阶段执行看 execution。保留 CLI、Web 和 Agent 共享的判断。
- 写入沿用 runtime.lock 和显式 workspace。已持锁的调用沿用 locked 参数，检查清单摘要及输入基线。排队时的检查不能替代锁内检查。
- 单阶段导入和失败归档查 stage_transactions，多目录替换查 run_update。提交意图发布后按日志恢复，不能随意清暂存或凭产物存在推断成功。
- 调整持久化前先读[恢复流程](../../../docs/dev/flows/execution-recovery.md)，同时考虑旧清单、并发和中断后的重放。
