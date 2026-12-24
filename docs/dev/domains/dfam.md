# 制造风险与算子

沿证据顺序定位问题。首先确定当前 Pipeline 实际使用的分析和方案版本，避免把 v2 方案的字段直接用于其他路线。

1. 风险漏报从 `dfam/manufacturability.py::inspect_risks` 查扫描数据、设备配置、阈值与证据。参见[风险说明](../../manufacturability.md)。
2. 操作选择看 `dfam/plan_v2.py::make_plan_v2` 和 `dfam/plan_v2.py::validate_plan_v2`。新算子明确适用对象、用户选择、参数限制和前置条件。
3. 实际修改看 `dfam/operators.py::apply_operations`。保留源模型、记录目标和变化，再用 `dfam/plan_v2.py::verify_v2` 核对后验条件。参见[算子范围](../../dfam-operators-v0.8.md)。

修改后同时跑 `tests/test_geometry_operators.py::test_no_change_needs_complete_measurements_and_matching_profile` 和 [Blender 集成测试](../../../tests/test_blender_live.py)。当前算子无法处理时走[人工修复](../flows/repair-iteration.md)。
