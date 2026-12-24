# 修复候选如何进入当前 Run

- 了解阻断原因用 `core/repair_harness.py::repair_brief`。评估用 `core/repair_harness.py::evaluate_repair_candidate`。先检查实际分析配置、保真要求及制造方案，筛选通过不等于人工批准。
- 找不到候选时查 `core/geometry_repair.py::default_repaired_source`。优先 assets/repaired/source.glb，多文件歧义应显式处理。拒绝重复来源，检查制造阶段是否仍允许替换。
- `core/geometry_repair.py::submit_repaired_source` 在当前 Run 内归档旧源和受影响下游，重置相关阶段。多目录提交见[中断恢复](execution-recovery.md)。调用方决定后续分析与方案执行，替换函数本身不批准或制造。

核对 repair-history、清单和旧来源摘要，确认未影响无关分支。反例见 `tests/test_repair_harness.py::test_failing_screen_reports_blockers_and_refuses_promotion`、`tests/test_run_visibility.py::test_identical_source_is_refused_and_does_not_loop`。详见[修复工具](../../geometry-repair-harness.md)。
