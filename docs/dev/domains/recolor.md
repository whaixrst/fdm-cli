# 配色分支与保护区域

先区分新建配色分支、修改区域算法和确认对话提案三条路径。

- 分支沿 `core/changes.py::fork_recolor` → `core/project.py::create_run` → `core/changes.py::load_recolor_base` → `core/changes.py::freeze_recolor` 追踪基线和复用内容。核对父 Run、请求 ID、源工程和保护范围。过期或变化来源应拒绝，见 `tests/test_changes.py::test_stale_and_changed_source_rejected`。
- 面号只对原始 3MF 的具体字节有效。`regions.py::connected_faces` 按共享边和耗材槽扩选，`regions.py::resolve_regions` 解析选择。检查 [写回逻辑](../../../src/fdm/recolor.py) 是否保持其他面、几何及包成员。
- 验证从已审核的源与方案重算，避免只检查报告。反例见 `tests/test_recolor.py::test_geometry_tampering_detected`。对话确认另见[单步执行](../flows/proposal-execution.md)。

更多约束见[配色与回退](../../recolor.md)和[版本恢复](../flows/version-restore.md)。
