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
