# Web 工作台

先确认症状属于浏览器展示、HTTP 请求、线程登记还是实际执行。

- [app.js](../../../src/fdm/web/static/app.js) 负责页面交互，[workflow.js](../../../src/fdm/web/static/workflow.js) 负责流程展示逻辑，[viewer.js](../../../src/fdm/web/static/viewer.js) 负责模型查看。试打比较另查[装配](assembly.md)。
- HTTP 读写查 `web/server.py::DashboardHandler.read_request` 和 `web/server.py::DashboardHandler.write_request`。检查当前目录、令牌和请求校验，切换目录见[工作空间](workspace.md)。
- `web/server.py::start_execution` 在任务表锁内检查同工作空间任务。`web/server.py::_run_execute_job` 将请求绑定到工作空间。清单变化的拒绝发生在[业务写锁内](../flows/execution-recovery.md)。
- GLB 预览按内容缓存。缺 Blender、渲染失败或源文件变化时检查 `tests/test_web_preview.py::test_missing_blender_and_failed_render_do_not_cache_partial_views`。3MF 内嵌图读取走 `web/preview.py::embedded_3mf_preview`。

浏览器交互与服务器测试分别记录。参见[局部规则](../../../src/fdm/web/AGENTS.md)和[用户手册](../../web-ui.md)。
