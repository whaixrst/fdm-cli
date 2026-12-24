# 装配与试打

- 新装配版本从 `core/assembly.py::prepare`、`core/assembly.py::freeze` 追踪来源和配置。拆件入口在 [assembly adapter](../../../src/fdm/adapters/assembly.py)，实际配合检查在 `parts/assembly.py::verify_fit`。导出后仍需检查干涉。
- 朝向方案由 `parts/orientation.py::orient` 计算。区分几何约束、支撑估算和实际切片。在最终 gate 中核对装配证据，不能用人工导入取代计算阶段。
- CLI 的 `slicing/trial.py::trial` 读文件后与 Web 共用 `slicing/trial.py::trial_bytes`。没有实测表时生成草稿，有表时比较。报告字段同时核对 [trial.js](../../../src/fdm/web/static/trial.js) 与下载内容。估算不写制造切片回执。

重点检查 `tests/test_trial.py::test_changed_estimate_or_run` 以及 `tests/test_trial.py::test_mixed_directions_and_signed_clearances`。使用步骤见[装配说明](../../assembly.md)。
