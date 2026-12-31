# 从任务定位源码

先读[根规则](../../AGENTS.md)，按下表选一行。第一列链接到专题，第二列从 src/fdm 起算，第三列给出可用 unittest -k 筛选的用例。先看入口和失败断言，再按需要追踪上下游。

新会话可先看 [R019 开发交接](../agent-handoff.md)。继续里程碑时先看[执行台账](progress.md)、[产品与架构目标](decisions/0002-agent-workflows.md)和[六个案例的验收记录](acceptance.md)。下表用于定位具体实现。

| 任务 | 首查代码 | 回归入口 |
| --- | --- | --- |
| [版本检查与安装失败恢复](domains/tool-lifecycle.md) | `tool_update.py::apply_update` | `tests/test_tool_lifecycle.py::test_update_stages_before_stopping_web_and_restores_install_on_failure` |
| [端口冲突、工作台复用和空闲退出](domains/tool-lifecycle.md) | `web/server.py::serve` | `tests/test_tool_lifecycle.py::test_web_skips_foreign_port_reuses_instance_and_refuses_busy_update` |
| [多视图失败重建与复测](flows/visual-design.md) | `core/visual_plan.py::execute` | `tests/test_visual_plan.py::test_visual_retry` |
| [参考变化与计划失效](flows/visual-design.md) | `core/visual_plan.py::verify` | `tests/test_visual_plan.py::test_visual_stale` |
| [投影遮挡](flows/visual-design.md) | `validators/projection.py::frontmost` | `tests/test_visual_plan.py::test_hidden_face_not_painted` |
| [指定区域配色验收](flows/visual-design.md) | `validators/projection.py::evaluate` | `tests/test_visual_plan.py::test_named_color_gate` |
| [保留贴图的曲面修改](flows/visual-design.md) | `core/mesh_edit.py::replace_geometry` | `tests/test_spatial.py::test_textured_curve_preserves_uv` |
| [等厚板轮廓和曲面偏移](flows/visual-design.md) | `core/mesh_edit.py::displace` | `tests/test_spatial.py::test_round_plate_and_curve` |
| [候选面色和选区重涂](flows/visual-design.md) | `core/visual_color.py::project` | `tests/test_visual_plan.py::test_visual_paint_and_selected_revision` |
| [孔壁选区重排与保护复测](flows/visual-design.md) | `core/mount.py::revision` | `tests/test_visual_plan.py::test_hybrid_base` |
| [外观与安装底座合并](flows/visual-design.md) | `core/mount.py::combine` | `tests/test_visual_plan.py::test_hybrid_base` |
| [选平板顶面加厚开孔](flows/visual-design.md) | `core/mount.py::modify` | `tests/test_spatial.py::test_plate_holes` |
| [滑动与卡扣干涉](flows/mechanical.md) | `validators/mechanical.py::translate` | `tests/test_mechanical.py::test_slide_and_snap_interference` |
| [通用设计与旧流程调度](flows/mechanical.md) | `core/harness.py::dispatch` | `tests/test_pipeline_v3.py::test_dispatch_pipeline_to_gate` |
| [流程任务上下文变化](flows/mechanical.md) | `core/harness.py::pipeline_plan` | `tests/test_pipeline_v3.py::test_harness_pipeline_context` |
| [机械零件建模和修订](flows/mechanical.md) | `core/harness.py::mechanical_spec` | `tests/test_mechanical.py::test_budget_and_revision` |
| [旋转间隙与导出复测](flows/mechanical.md) | `validators/mechanical.py::rotate` | `tests/test_mechanical.py::test_repair` |
| [暂停和撤销机械计划](flows/mechanical.md) | `core/harness.py::control` | `tests/test_mechanical.py::test_control` |
| [支撑困料与退出方向](flows/manufacturing-delivery.md) | `validators/support.py::assess` | `tests/test_support_access.py::test_closed_and_open_exit` |
| [切片后拆件建议](flows/manufacturing-delivery.md) | `validators/support.py::recommend` | `tests/test_support_access.py::test_enclosed_respects_joint_and_assembly` |
| [M4 统一交付与归档等级](flows/manufacturing-delivery.md) | `core/delivery.py::inspect` | `tests/test_delivery.py::test_archive_and_tamper` |
| [自动生成分盘和多色候选](flows/manufacturing-delivery.md) | `core/delivery.py::prepare` | `tests/test_delivery.py::test_prepared_rejects_changed_baseline_before_publishing` |
| [逐盘对象及漏切](flows/manufacturing-delivery.md) | `slicing/plates.py::check_objects` | `tests/test_delivery.py::test_plate_assignments_reject_missing_duplicate_and_skipped_parts` |
| [大刀路分组](flows/manufacturing-delivery.md) | `core/delivery.py::toolpath` | `tests/test_delivery.py::test_large_toolpath_window_preserves_full_layer` |
| [单色实体工程草稿](flows/manufacturing-delivery.md) | `core/delivery.py::production_draft` | `tests/test_web_dashboard.py::test_delivery_requires_current_run_and_confirmation` |
| [保留验收模型与原始设计证据](contracts/evidence.md) | `validators/frozen_evidence.py::verify_design_receipt` | `tests/test_harness.py::test_design_release_includes_original_geometry` |
| [终审绑定制造证据](contracts/evidence.md) | `core/delivery_policy.py::review_binding` | `tests/test_package_receipt.py::test_final_review_rechecks_manufacturing_chain_before_save` |
| [拆分与朝向约束](flows/manufacturing-delivery.md) | `slicing/preflight.py::prepare` | `tests/test_delivery.py::test_preparation_respects_load_finish_and_joint` |
| [双轮试算与过期请求](flows/manufacturing-delivery.md) | `core/delivery.py::optimize` | `tests/test_delivery.py::test_two_rounds_require_confirmation_and_current_baseline` |
| [工程网格与模型坐标](flows/manufacturing-delivery.md) | `slicing/experiment.py::model_frame` | `tests/test_delivery.py::test_model_frame_rejects_wrong_geometry_and_scale` |
| [从异常层指导机械修订](flows/manufacturing-delivery.md) | `core/slice_risk.py::guide` | `tests/test_risk_recheck.py::test_guide_requires_fresh_annotated_layer_and_replays_once` |
| [修订后同区复切](flows/manufacturing-delivery.md) | `core/slice_risk.py::compare` | `tests/test_risk_recheck.py::test_recheck_uses_original_round_and_frame_not_layer_number` |
| [按模型区域裁剪刀路](flows/manufacturing-delivery.md) | `slicing/experiment.py::regional_metrics` | `tests/test_risk_recheck.py::test_crossing_and_adjacent_layers` |
| [沉积层和风险定位](flows/manufacturing-delivery.md) | `slicing/experiment.py::layers` | `tests/test_delivery.py::test_toolpath_excludes_retractions_and_z_hops` |
| [换色与冲刷量估计](flows/manufacturing-delivery.md) | `slicing/experiment.py::color_cost` | `tests/test_delivery.py::test_color_cost_excludes_idle_tools_and_missing_matrix` |
| [打印方向与诊断切片](flows/manufacturing-delivery.md) | `core/delivery.py::diagnose` | `tests/test_delivery.py::test_diagnostic_never_overwrites_a_newer_baseline` |
| [已拆件排盘建议](flows/manufacturing-delivery.md) | `slicing/preflight.py::assembly_layout` | `tests/test_web_dashboard.py::test_delivery_assembly_layout_uses_verified_parts` |
| [核对盘号、材料与刀路](flows/manufacturing-delivery.md) | `slicing/preflight.py::slice_summary` | `tests/test_delivery.py::test_sliced_plate_mismatch` |
| [试打记录与间隙修订](flows/manufacturing-delivery.md) | `core/delivery.py::trial_plan` | `tests/test_delivery.py::test_gear_trial_plan` |
| [五类工作流与当前待办](flows/design-harness.md) | `core/capabilities.py::guidance` | `tests/test_planetary.py::test_five_routes_guide_without_execution` |
| [非圆行星齿轮的设计范围](flows/design-harness.md) | `core/planetary.py::proposal` | `tests/test_planetary.py::test_plan_safety` |
| [运动干涉和间隙复测](flows/design-harness.md) | `validators/motion.py::measure` | `tests/test_planetary.py::test_motion_repair` |
| [保持架建模与轴向止挡](flows/design-harness.md) | `core/carrier.py::solids` | `tests/test_planetary.py::test_motion_repair` |
| [复测数据与结论核对](flows/design-harness.md) | `validators/motion.py::validate_report` | `tests/test_planetary.py::test_reject_incomplete_bearing_evidence` |
| [失败诊断和修订授权](flows/design-harness.md) | `core/harness.py::redesign` | `tests/test_planetary.py::test_redesign_requires_new_confirmation` |
| [选件改色与耗材槽交接](flows/design-harness.md) | `core/gear_handoff.py::matching_slots` | `tests/test_planetary.py::test_handoff_rejects_reordered_geometry` |
| [能力发现与阶段契约](flows/design-harness.md) | `core/capabilities.py::discover` | `tests/test_harness.py::test_discovery` |
| [收纳盒建模、复测和修正](flows/design-harness.md) | `core/harness.py::execute` | `tests/test_harness.py::test_repair_then_human_review` |
| [外部计划与独立授权](flows/design-harness.md) | `core/harness.py::plan` | `tests/test_web_dashboard.py::test_design_plan_requires_separate_confirmation` |
| [首次设置、切换工作空间、项目保存位置](domains/workspace.md) | `core/locations.py::configure` | `tests/test_web_dashboard.py::test_web_setup_defers_project_directories_to_creation` |
| [初始化或生成用户规则](domains/workspace.md) | `core/workspace.py::init` | `tests/test_templates.py::test_resource_and_init` |
| [新建 Run、找回历史](flows/run-lifecycle.md) | `core/project.py::create_run` | `tests/test_project_session.py::test_legacy_project_rebuilds_session_from_saved_runs` |
| [下一步或重试提示](domains/pipeline.md) | `core/run_policy.py::action_for_run` | `tests/test_pipeline_v3.py::test_retry_decision_and_cli_agree_before_refresh` |
| [增量目标、依赖](contracts/pipeline.md) | `core/changes.py::scope` | `tests/test_changes.py::test_target_skips_unrelated_gate_but_keeps_final_review` |
| [排队后 Run 已改变](flows/execution-recovery.md) | `core/run_service.py::run_to_gate` | `tests/test_pipeline_v3.py::test_queued_request_rejects_changed_manifest` |
| [重试时工作空间正忙](domains/web.md) | `web/server.py::start_execution` | `tests/test_web_dashboard.py::test_busy_retry_cannot_refresh_pipeline` |
| [模型旁验收与旧请求拒绝](domains/web.md) | `core/run_service.py::approve_stage` | `tests/test_web_dashboard.py::test_review_rechecks_dialogue_and_run_before_writing` |
| [审批后自动续跑](flows/run-lifecycle.md) | `core/run_service.py::approve_stage` | `tests/test_web_dashboard.py::test_approval_continue_starts_background_execution_server_side` |
| [导入中断与重放](flows/execution-recovery.md) | `core/stage_transactions.py::recover_transactions` | `tests/test_stage_transactions.py::test_retry_after_directory_rename_before_manifest_is_idempotent` |
| [刷新流程配置](contracts/manifest.md) | `core/pipeline_refresh.py::refresh_run_pipeline_locked` | `tests/test_run_visibility.py::test_refresh_pipeline_rejects_completed_or_structural_changes` |
| [原地加载修复 GLB](flows/repair-iteration.md) | `core/geometry_repair.py::submit_repaired_source` | `tests/test_run_visibility.py::test_repair_iterates_in_current_run_and_waits_for_approval` |
| [保存、恢复版本](flows/version-restore.md) | `core/versions.py::restore_version` | `tests/test_versions.py::test_concurrent_selection_and_aba` |
| [改色分支、请求重放](domains/recolor.md) | `core/changes.py::fork_recolor` | `tests/test_changes.py::test_recolor_fork_replay_and_return` |
| [导入 3MF 时页面跳动、历史多实例工程误提示审核](domains/web.md) | `recolor.py::inspect_source` | `tests/test_web_dashboard.py::test_recolor_source_intake_and_legacy_review` |
| [配色方案确认、上色结果与切片单独确认](flows/run-lifecycle.md) | `core/run_service.py::plan_execution` | `tests/test_web_dashboard.py::test_dashboard_paint_stops_before_separate_slice_confirmation` |
| [局部选色和保护面](domains/recolor.md) | `regions.py::resolve_regions` | `tests/test_regions.py::test_audit_recomputes_protected_faces` |
| [三维选区、消息绑定与回显](domains/web.md) | `core/selection.py::resolve` | `tests/test_web_dashboard.py::test_region_selection_and_review_bind_source_and_plan` |
| [选区与保护区重叠、异拓扑覆盖](domains/web.md) | `validators/spatial.py::coverage` | `tests/test_spatial.py::test_plate_holes` |
| [整件编辑与顶边倒角](domains/web.md) | `core/solid_edit.py::modify` | `tests/test_spatial.py::test_component_edits` |
| [实体数量和悬垂对照](domains/web.md) | `validators/spatial.py::screen_solids` | `tests/test_spatial.py::test_component_edits` |
| [切回上版后旧提案失效](domains/web.md) | `core/session.py::select_run` | `tests/test_spatial.py::test_plate_holes` |
| [选区修改内径与过期确认](domains/web.md) | `core/spatial.py::apply` | `tests/test_spatial.py::test_spatial_diameter_and_stale_confirmation` |
| [选区改色和保护区域](domains/web.md) | `core/spatial.py::paint_change` | `tests/test_spatial.py::test_spatial_paint` |
| [选区网格平滑](domains/web.md) | `core/spatial.py::smooth_change` | `tests/test_spatial.py::test_spatial_smoothing` |
| [外部 Agent 回复过期](domains/agent.md) | `core/dialogue.py::send` | `tests/test_dialogue.py::test_stale_reply_and_preview_only` |
| [本地模型建议与确认](flows/proposal-execution.md) | `core/assistant.py::suggest` | `tests/test_dialogue.py::test_local_model_is_opt_in_and_bound_to_original_context` |
| [新增引擎](playbooks/adapter.md) | `adapters/registry.py::run_adapter` | `tests/test_architecture.py::test_registry_and_facade` |
| [ComfyUI 工作流注册](domains/generation.md) | `adapters/comfyui/registry.py::compile_stage` | `tests/test_workflow_registry.py::test_bind_types_and_snapshot_pin` |
| [素材准备与首个版本选择流程](domains/generation.md) | `core/reference_intake.py::choose` | `tests/test_web_dashboard.py::test_web_reference_intake_selects_workflow_before_first_run` |
| [参考图候选](domains/generation.md) | `core/candidates.py::freeze` | `tests/test_candidates.py::test_bad_masks_and_changed_candidate` |
| [工程文字建模](domains/generation.md) | `core/cad.py::prepare` | `tests/test_cad.py::test_preview_rejects_ambiguous_input_and_missing_engine` |
| [制造风险与算子](domains/dfam.md) | `dfam/operators.py::apply_operations` | `tests/test_geometry_operators.py::test_no_opt_in_does_not_silently_modify` |
| [拆件、装配配合](domains/assembly.md) | `parts/assembly.py::verify_fit` | `tests/test_assembly.py::test_shells_and_guard` |
| [试打比较与报告下载](domains/assembly.md) | `slicing/trial.py::trial_bytes` | `tests/test_web_dashboard.py::test_trial_matches_cli_and_rechecks_artifacts` |
| [切片审计](domains/slicing.md) | `slicing/evidence.py::verify_slice_evidence` | `tests/test_slicing_audit.py::test_empty_or_comment_only_toolpath_blocked` |
| [工程交接与耗材槽](contracts/evidence.md) | `slicing/package_receipt.py::verify_package_handoff` | `tests/test_package_receipt.py::test_wrong_slot_rejected` |
| [最终校验与发布](domains/quality-release.md) | `validators/gate.py::validate_run` | `tests/test_pipeline_v3.py::test_tamper_blocks_release` |
| [离线证据包](domains/quality-release.md) | `core/release.py::verify_release` | `tests/test_release_evidence.py::test_evidence_release_verifies_without_original_run_and_detects_changes` |
| [GLB 缓存与预览](domains/web.md) | `web/preview.py::glb_views` | `tests/test_web_preview.py::test_changed_source_does_not_populate_old_preview_cache` |
| [日志、冲突与重试指标](module-map.md) | `core/metrics.py::summarize` | `tests/test_metrics.py::test_conflict_failure_and_retry` |

[模型旁修改与主操作](domains/web.md) 查 `web/static/spatial.js` 的 `dock` 与 `web/static/workflow.js` 的 `preferredAction`，回归运行 `node --test tests/workflow.test.cjs`。

## 找不到任务时

- 按概念查[术语](glossary.md)、[模块地图](module-map.md)和[决策背景](decisions/0001-run-consistency.md)。按命令、类或用例名局部搜索[生成表](generated/code.md)，例如 `rg -n 'fdm repair|submit_repaired_source' docs/dev/generated/code.md`。
- 用户操作看 [README](../../README.md)，边界看[架构](../architecture.md)。[路线计划](../implementation-plan.md)、[演进提案](../agent-harness-design.md)、[历史架构](../history/architecture-v0.3.md)只提供背景。
- 提交前读[验证命令](playbooks/verify.md)与[维护指南](playbooks/maintain.md)。迭代导航时可做[新会话对照](playbooks/evaluate.md)。
