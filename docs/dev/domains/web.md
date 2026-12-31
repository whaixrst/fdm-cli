# Web 工作台

先确认症状属于浏览器展示、HTTP 请求、线程登记还是实际执行。

- [app.js](../../../src/fdm/web/static/app.js) 负责页面交互，[workflow.js](../../../src/fdm/web/static/workflow.js) 负责流程展示逻辑，[viewer.js](../../../src/fdm/web/static/viewer.js) 负责模型查看。试打比较另查[装配](assembly.md)。
- HTTP 读写查 `web/server.py::DashboardHandler.read_request` 和 `web/server.py::DashboardHandler.write_request`。检查当前目录、令牌和请求校验，切换目录见[工作空间](workspace.md)。
- `web/server.py::start_execution` 在任务表锁内检查同工作空间任务。`web/server.py::_run_execute_job` 将请求绑定到工作空间。清单变化的拒绝发生在[业务写锁内](../flows/execution-recovery.md)。
- GLB 预览按内容缓存。缺 Blender、渲染失败或源文件变化时检查 `tests/test_web_preview.py::test_missing_blender_and_failed_render_do_not_cache_partial_views`。3MF 内嵌图读取走 `web/preview.py::embedded_3mf_preview`。

浏览器交互与服务器测试分别记录。参见[局部规则](../../../src/fdm/web/AGENTS.md)和[用户手册](../../web-ui.md)。

标准上色流程在导入事务发布前检查源 3MF，重放导入和审批历史源时也会复核。网页按当前 Run 的冻结流程识别该关卡；打开待审源时，`/api/recolor-source` 先核对登记文件摘要，再用 `recolor.py::inspect_source` 检查网格、实例、耗材槽和整面涂装。未涂装本身不阻止按图上色。不可用的文件与请求出错分开显示，检查未通过时不提供确认。导入和配置颜色复用标题下同一处表单，轮询不重建相同状态的文件选择框或颜色草稿。反例见 `tests/test_web_dashboard.py::test_recolor_source_intake_and_legacy_review`。

标准上色项目的四步导航只切换展示，不修改 Run。上色完成且切片尚未开始时，页面先展示已登记的上色 3MF 与绑定的报告；失败或运行中的切片仍展示实际步骤。切片操作携带用户确认的步骤、活动 Run 和 context_id。后台的两种上色入口统一截停在 recolor，边界及排队重验见[单次运行](../flows/run-lifecycle.md)。非标准流程保留原来的阶段详情。

## 在三维视窗中修改

[spatial.js](../../../src/fdm/web/static/spatial.js) 按工作空间、项目、Run 和源摘要维持视窗。普通轮询不加载大模型。选区在 `core/selection.py::load_surface` 生成的三角面顺序中定位，绑定预览和源摘要。转接头选区来自冻结参数生成的截面代理，不能作为文件复测值。写消息时 `core/dialogue.py::send` 在锁内校验基线和选区。项目下 selections/ 保存面集，消息保存摘要。历史回看要验证原模型和面集。

`core/spatial.py::preview` 根据最新选区消息或绑定其上的无目标建议生成候选。确认后 `core/spatial.py::apply` 在锁内重新生成并核对内容，使用新 Run 保存结果。请求 ID 相同但参数不同必须拒绝，已建版本而复核中断时检查该子 Run，禁止重复应用相对修改。改色单独要求用户明确审核源和方案，执行仅到 recolor。CAD 仅执行到 measure。平滑结果停在 generate 人工审核。edit_verified 只表示本次编辑的局部复核结果，不能替代整体验收、切片和发布门禁。

## 显式保护与版本切换

- 选区可附 protected 有序面号数组。与 faces 分别校验类型、范围和唯一性，交集非空则拒绝。两者共同参与 selection_id。旧记录无需补字段。Agent 上下文包含顶面或底面、选区边界、是否整件、保护摘要，以及适用的安装结构信息。整件提示按共享顶点判断，执行前另验连通性和体积。
- `core/solid_edit.py::modify` 处理毫米实体编辑，`core/mount.py::modify` 处理加厚双孔。两条路径都回读 GLB。若面序变化，`validators/spatial.py::coverage` 把每个保护三角形投到自身平面，对照同向共面的候选三角形并集，拒绝缺失和超预算请求。上限为保护面数乘结果面数 1200 万。检查的是原处表面覆盖，允许向外延伸。同面序则直接核对位置和颜色。CAD 对比针对交互代理，应用后另验实际尺寸。
- `validators/spatial.py::screen_solids` 使用冻结的制造参数比较实体数和非底面悬垂面积占总面积的比例。仅作毫米操作初筛。角度和风险阈值沿用项目配置，不能替代切片、运动验证和实测。对比结果与提案摘要绑定，创建子版本后保存在 spatial_edit 中。
- `core/session.py::select_run` 显式切换 Run 时增加 run_revision。`core/dialogue.py::_baseline` 在有该修订号时将其纳入绑定，兼容旧项目。切换回来后能查看旧面集，继续修改要重发消息。历史已应用请求的幂等重放仍返回原子版本。
- 混合模型的选区计划见[安装孔修订](../flows/visual-design.md)。浏览器反例见 [C4、C5 脚本](../../../scripts/verify_spatial_web.py)。在已安装本仓库、assembly、Playwright 和本机 Chrome 的 Python 3.11+ 环境运行 `python scripts/verify_spatial_web.py`。仅使用临时工作空间，检查父清单、两个待审分支、混合模型重排和候选对比。

## 模型验收与跨版本复核

模型旁的「验收本版」限当前 generate 待审 GLB，核对视窗来源、阶段与摘要，复用阶段详情的人工确认表单，默认不续跑。两个表单都在渲染时捕获项目、版本与 context_id。`web/server.py::approve_stage` 透传给 `core/run_service.py::approve_stage`，工作空间锁内核对对话与活动版本，早于审核文本落盘。旧客户端未提供 context_id 时沿用原审批合同，仍需实际产物和依赖检查。浏览器回归只取消确认，不写入人工审核。

齿轮页按需请求两版 design-evidence，复核来源文件后才对照。workflow.js 的 gearComparison 校验采样计数，带保持架时要求五个间隙值齐全。前端反例见 tests/workflow.test.cjs。机械运动结果是几何采样。

## 模型旁的修改与主操作

`spatial.js` 的 `dock` 和 `close` 复用并归还原参数表单，`editMode` 仅切换可见性。打开模型对比或审核时保留退出入口。项目切换、版本变化、选区提交和轮询后应检查草稿、焦点与视窗是否符合当前上下文。`workflow.js` 的 `bindTaskEmphasis` 从可见按钮中挑选主操作，`preferredAction` 的优先级见 `tests/workflow.test.cjs`。强调样式不改变授权或执行范围。浏览器另验切换项目后表单归位、窄屏工具栏和模型预览。

模型工具栏的入口由 `workflow.js` 中的 `selectionTool` 按模型元数据、冻结生成阶段和设计记录判断。默认浏览。选区、测距和全屏下的操作由 `spatial.js` 的 `install` 和 `update` 管理。`viewer.js` 只对传入 interact 的视窗折叠工具。退出时先归还工具和提示节点，再销毁视窗。实际授权与可执行性仍由后端校验。
