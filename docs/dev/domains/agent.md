# 项目对话与 Agent

| 用户行为 | 入口和边界 |
| --- | --- |
| 查看项目状态 | `core/session.py::view` 组装上下文，`core/agent_handoff.py::next_action` 给出建议。 |
| 外部回复 | `core/dialogue.py::context` 取得上下文，`core/dialogue.py::send` 在锁内检查消息与请求标识。按 `tests/test_dialogue.py::test_bound_reply_and_idempotency_across_processes` 检查跨进程重放。 |
| 本地推理 | `core/assistant.py::suggest` 在锁外推理，写入前重新检查配置和对话基线。 |
| 确认建议 | 只走[单步确认流程](../flows/proposal-execution.md)。对话文本不能包含可直接执行的任意工具指令。 |

读取旧项目不得无故改写历史。检查 `tests/test_dialogue.py::test_old_project_is_read_only_until_first_message_and_invalid_history_preserved`。项目上下文的用户说明见[会话](../../session.md)。
