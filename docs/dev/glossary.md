# 容易混淆的概念

| 名称 | 如何区分 |
| --- | --- |
| Workspace / Project | 前者持有工作流、设备配置与写锁，后者以 series/slug 标识，可放在独立项目根目录。 |
| Session / Dialogue | Session 保存活动 Run、版本选择等状态。Dialogue 记录消息及其上下文。恢复状态不等同于恢复外部聊天历史。 |
| Candidate / Run | 候选用于比较，选择后可冻结进 Run。Run 是一次执行记录，含固定输入和阶段清单。 |
| Pipeline / Stage / Adapter | Pipeline 描述依赖与契约，Stage 是一个执行或人工关卡，Adapter 处理具体引擎调用。 |
| Snapshot / Version / Release | Run 的输入快照用于复核。设计版本保存可独立读取的副本。Release 是通过发布检查后的交付目录。 |
| Manifest / Receipt | 清单描述当前执行状态和产物，回执用于证明一次具体交接或切片与输入的关联。 |
| Proposal / Approval | 提案可供用户选择。审批记录针对特定阶段及其证据，不能从建议、导入或历史选择推导。 |
| DFAM / Slice / Trial | 分别关注几何可制造性、刀路证据、实际试打与估算差异。任一层单独通过都不能证明实物效果。 |

遇到字段问题继续查[清单](contracts/manifest.md)、[执行图](contracts/pipeline.md)、[证据](contracts/evidence.md)。
