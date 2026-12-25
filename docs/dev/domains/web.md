# Web 工作台

先确认症状属于浏览器展示、HTTP 请求、线程登记还是实际执行。

- [app.js](../../../src/fdm/web/static/app.js) 负责页面交互，[workflow.js](../../../src/fdm/web/static/workflow.js) 负责流程展示逻辑，[viewer.js](../../../src/fdm/web/static/viewer.js) 负责模型查看。试打比较另查[装配](assembly.md)。
- HTTP 读写查 `web/server.py::DashboardHandler.read_request` 和 `web/server.py::DashboardHandler.write_request`。检查当前目录、令牌和请求校验，切换目录见[工作空间](workspace.md)。
- `web/server.py::start_execution` 在任务表锁内检查同工作空间任务。`web/server.py::_run_execute_job` 将请求绑定到工作空间。清单变化的拒绝发生在[业务写锁内](../flows/execution-recovery.md)。
- GLB 预览按内容缓存。缺 Blender、渲染失败或源文件变化时检查 `tests/test_web_preview.py::test_missing_blender_and_failed_render_do_not_cache_partial_views`。3MF 内嵌图读取走 `web/preview.py::embedded_3mf_preview`。

浏览器交互与服务器测试分别记录。参见[局部规则](../../../src/fdm/web/AGENTS.md)和[用户手册](../../web-ui.md)。

## 在三维视窗中修改

[spatial.js](../../../src/fdm/web/static/spatial.js) 按工作空间、项目、Run 和源摘要维持视窗。普通轮询不加载大模型。选区在 `core/selection.py::load_surface` 生成的三角面顺序中定位，绑定预览和源摘要。转接头选区来自冻结参数生成的截面代理，不能作为文件复测值。写消息时 `core/dialogue.py::send` 在锁内校验基线和选区。项目下 selections/ 保存面集，消息保存摘要。历史回看要验证原模型和面集。

`core/spatial.py::preview` 根据最新选区消息或绑定其上的无目标建议生成候选。确认后 `core/spatial.py::apply` 在锁内重新生成并核对内容，使用新 Run 保存结果。请求 ID 相同但参数不同必须拒绝，已建版本而复核中断时检查该子 Run，禁止重复应用相对修改。改色单独要求用户明确审核源和方案，执行仅到 recolor。CAD 仅执行到 measure。平滑结果停在 generate 人工审核。edit_verified 只表示本次编辑的局部复核结果，不能替代整体验收、切片和发布门禁。
