# FDM CLI 源码开发

## 接到任务

每次执行里程碑任务前，先向用户复述本阶段目标、任务和验收范围，再核对当前代码。收尾逐项说明已验证内容和未完成项。当前 M4 见[制造交付与试打反馈](docs/dev/flows/manufacturing-delivery.md)。用户指定新阶段时按最新要求执行。

1. 先查 [开发索引](docs/dev/index.md) 中相符的一行，读相关专题、负责写入的函数和反例测试。跨域改动沿调用链补读涉及目录的局部规则。
2. [README](README.md) 说明用户操作，[架构](docs/architecture.md) 说明系统边界和契约。按需查阅对应章节。计划和历史文档不代表当前能力。
3. 判断当前行为以所在分支的实现和测试为据。文档与代码冲突时指出差异，保留人工授权、证据及兼容约束，勿仅凭旧记录推断当前状态。

本文件只指导工具开发。src/fdm/resources/templates 下的两份 AGENTS.md 是交付给用户的内容，只在改模板时编辑。不要在 build 副本中开发或索引本机工作空间。

## 选择修改位置

- CLI 和 Web 负责交互，复用 core 的业务决策、状态和事务。engine.py 只维护旧接口导出。
- 引擎接入实现 EngineAdapter，在 registry 注册，维护 kind 兼容性并提供测试。几何、拆件、切片分别查 dfam、parts、slicing。质量复核放在 validators。
- 局部规则见 [核心](src/fdm/core/AGENTS.md)、[适配器](src/fdm/adapters/AGENTS.md)、[Web](src/fdm/web/AGENTS.md)、[校验](src/fdm/validators/AGENTS.md) 和 [测试](tests/AGENTS.md)。

## 全局约束

- 默认保持 CLI 参数和 workspace / design / run / pipeline schema 兼容。破坏性变更必须明确迁移策略。
- 保留真实模型、来源和用户审核。禁止代用户审批、自动下发打印、用测试替身伪称真实 AI 重建或切片。不降低质量标准掩盖算法不足。
- 不提交个人参考图、模型资产、运行产物、本机配置或凭据。
- 增量执行保留 --until 兼容性，--target 仅使用已声明依赖。配色分支须校验冻结输入、保留来源和请求幂等，禁止继承审批或切片回执。
- 设计快照与活动 Run 分离。恢复须先校验副本和选择修订号，不得覆盖旧快照或沿用历史审批授权。快照列表仅做清单摘要检查，避免常规轮询深检大型模型。
- 项目对话通过 core/dialogue.py 在锁内写入。外部回复必须绑定最新用户消息和上下文。对话或提案不授权执行、审批、发布或打印。
- 本地模型默认关闭，只能建议。单步执行必须经独立确认并在写锁内重验基线。禁止通过对话传入任意命令、自动续跑、审批或打印。

## 交付前

- 先跑对应反例。每次修改运行 python -m unittest discover -s tests -v，检查安装后的 fdm --help 和 fdm --version。修改前端时运行 node --test tests/workflow.test.cjs。
- 入口、契约、写入条件或用例变化时同步相关导航和专题。按[维护指南](docs/dev/playbooks/maintain.md)更新生成索引，运行 python scripts/check_dev_docs.py。
- 报告实际验证结果、跳过项、已知缺陷与实机边界。
