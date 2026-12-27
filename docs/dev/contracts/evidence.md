# 证据与有效范围

| 要证明什么 | 从哪里取证 | 常见误判 |
| --- | --- | --- |
| 当前输入与冻结记录一致 | `validators/frozen_evidence.py::verify_frozen_evidence` | 仅信路径存在或历史校验成功 |
| 工程与已交接零件、耗材匹配 | `slicing/package_receipt.py::verify_package_handoff` | 文件摘要相同就忽略槽位或配置 |
| 实际切片符合要求 | `slicing/evidence.py::verify_slice_evidence` | 只检查 3MF 可解压，不查每盘有效刀路 |
| 最终可交付 | `validators/gate.py::report` 和 `core/release.py::release` | 将摘要页、人工备注或旧 validation.json 当作完整校验 |
| 可脱离原 Run 核验 | `core/release.py::verify_release` | 把未包含所有输入的 delivery 包当作 evidence 包 |

改字段时从生产者追到导入、复核、发布复制和离线消费端。至少准备一次产物变化后的拒绝用例，例如 `tests/test_package_receipt.py::test_changed_project_rejected_before_approval`。

## 制造终审

对声明 manufacturing_evidence 的 v3 流程，`core/execution.py::approve` 仅在收到明确的终审指令后，在写锁内构造候选状态并重新运行完整门禁。任何错误均阻止保存该审批。已上传的审核材料仍可保留待核对。新终审的 approval.delivery_binding 记录 Run、各阶段文件路径及摘要和切片执行回执。验证、发布、离线核验复用 `validators/gate.py::report`。旧记录未提供该字段时仍走已有回执、工件与审计校验，不追补用户授权。该字段用于一致性检查，不是签名。单色试算、多色诊断、分盘试算均不进入正式回执。

## 修订前后的切片风险证据

通用机械项目的 `slice_risk` 消息保存原 Run、清单摘要、设计计划编号、试算基线和轮次、设备预设、朝向、填充、3MF 与刀路摘要、模型范围及原始指标。机械计划的 `dependencies.slice_risk` 将这份记录纳入计划摘要。旧计划无需补字段。读取修订 Run 的交付报告时重新验证原清单、模型和试算目录。详见[制造流程](../flows/manufacturing-delivery.md)。

`risk_recheck` 仅用于诊断。pending 表示待复切，measured 表示已取得同区指标，unavailable 表示来源变化、条件不一致或没有可比路径。仅 measured 提供 after。若当前 Run 自身证据不完整，仍按交付入口原有检查拒绝读取。所有状态均不授权生产、模型验收或实物放行。

## 单色 Agent 设计与生产工程

收纳盒及通用机械版本的 `agent/body.step`、`body.stl`、`body.glb`、`record.json` 进入冻结证据索引。执行、导入、审批、最终校验和完整包复核须匹配计划摘要、最后一轮复测与文件摘要，generate/source.glb 须与设计 GLB 一致。不允许用手工导入替换该源模型。齿轮沿用 inputs/agent 及运动回执。旧包缺少上述设计文件时不能证明该链路，需从保留原证据的 Run 重新核验和组包。

指定 body_filament 的新计划要求制造阶段保留原始 GLB。工程交接时在原对象、槽位和耗材核对之外，`slicing/production.py::verify` 以毫米 STL 为准按三角面次序检查工程网格，接受六轴摆放和盘内旋转、平移。正式切片须保留相同位置、方向、设备、耗材、盘与对象，且仅有第一盘 G-code。还需 Bambu 执行回执和从当前刀路重算的审计。该路径终审强制绑定计划与模型、设计及流程快照摘要、上游审批、各阶段文件和执行回执。已有其他流程的终审按原契约处理。证据一致性检查不提供数字签名或实物证明。
