# 从建议到一次确认执行

1. 本地推理默认关闭。`core/assistant.py::suggest` 生成结构化建议，保存时需确认配置和基线没有变化。外部 Agent 回复也要绑定当前消息与上下文。
2. 用户显式确认后，服务端按提案身份排队。进入 `core/run_service.py::run_to_gate` 后先校验清单基线，再将目标限定为 recolor。
3. `core/assistant.py::check_proposal` 在执行锁内核对最新消息、角色、目标、上下文和绑定。`core/assistant.py::ready` 检查标准流程、未决事务、外部提交和阶段状态。source 与 color-plan 必须有有效人工审批，其他阶段仍待执行。
4. `core/execution.py::execute` 仍检查依赖和输出，记录 confirmed_proposal。此分支执行后立即返回，不能继续切片。重试走正常故障恢复入口。

改动确认接口时覆盖消息更新、切换活动 Run、版本修订变化、未审批和重复确认。协议测试从 `tests/test_dialogue.py::test_structured_reply_validation_and_replay` 开始，单步范围看 `tests/test_web_dashboard.py::test_confirmed_proposal_only_runs_frozen_paint`。
