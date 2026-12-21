# FDM CLI 开发规则

- 先阅读 README.md 与 docs/architecture.md，区分工具源码和用户工作空间。
- 在 core、adapters、validators 的职责模块内实现功能；engine.py 只维护旧接口导出，不堆积新逻辑。
- 新 Adapter 实现 EngineAdapter，注册到 registry，维护 kind 兼容性，并提供测试。
- 默认保持 CLI 参数和 workspace / design / run / pipeline schema 兼容；破坏性变更必须明确迁移策略。
- 保留真实模型、来源和用户审核；禁止用测试替身伪称真实 AI 重建/切片，禁止代用户审批或自动下发打印。
- 不提交个人参考图、模型资产、运行产物、本机配置或凭据。
- 每次修改运行 python -m unittest discover -s tests -v，并检查安装后的 fdm --help / --version。
- 不降低质量标准掩盖算法不足；记录已知缺陷和实机验证边界。
- 增量执行保留 --until 兼容性，--target 仅使用已声明依赖。配色分支须校验冻结输入、保留来源和请求幂等，禁止继承审批或切片回执。修改前端时运行 node --test tests/workflow.test.cjs。
- 设计快照与活动 Run 分离。恢复须先校验副本和选择修订号，不得覆盖旧快照或沿用历史审批授权。快照列表仅做清单摘要检查，避免常规轮询深检大型模型。
- 项目对话通过 core/dialogue.py 在锁内写入。外部回复必须绑定最新用户消息和上下文。不得把对话或提案解释为执行、审批、发布或打印授权。
- 本地模型默认关闭，模型输出只能生成建议。单步执行必须经独立确认并在写锁内重验基线，禁止通过对话传入任意命令、自动续跑、审批或打印。
