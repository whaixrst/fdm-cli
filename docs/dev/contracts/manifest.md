# Run 持久化契约

`core/project.py::create_run` 创建 manifest.json。Pipeline v3 对应 fdm.run.v2，旧 Pipeline v2 对应 fdm.run.v1。二者版本号独立。初始清单含 id、project、route、created_at、design_sha256 和 stages，阶段初始为 pending 和空 artifacts。

- design.snapshot.json 与 pipeline.snapshot.json 的摘要由 `core/runtime.py::load_run` 对照清单检查。verify_inputs=False 仍检查两份快照，输入文件需要在适用的深检路径另行复核。
- 阶段产物记录路径、大小与摘要。审批、错误、外部提交 ID 和特定回执按阶段出现。区分缺字段的旧数据和当前不合法数据。
- 刷新配置走 `core/pipeline_refresh.py::refresh_run_pipeline_locked`，保留已完成阶段冻结配置。结构、接线或引擎类型变更应创建新 Run。修复与刷新是受控例外，勿直接改快照。

兼容检查见 `tests/test_architecture.py::test_doctor_and_schema`、`tests/test_pipeline_v3.py::test_v2_run_still_uses_legacy_stages`。
