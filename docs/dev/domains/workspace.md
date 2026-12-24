# 工作空间与项目目录

先区分启动位置、工作空间和项目根目录。在工作空间或已关联的项目目录内启动时，`core/locations.py::startup` 优先识别当前位置。其他位置可恢复上次保存的选择。偏好文件为 ~/.fdm/workbench.json。CLI 项目命令仍需正确的目录上下文。

- Web 入口 `web/server.py::DashboardHandler.configure` 检查后台任务，调用 `core/locations.py::configure` 后更新目录与令牌。旧标签页应刷新。切换不会搬迁项目。
- 路径解析走 `core/locations.py::projects_dir`，不要假设所有项目都在工作空间的 projects 子目录。工作流、配置和锁仍属于工作空间。
- 初始化走 `core/workspace.py::init`，建项目走 `core/project.py::create_project`。模板见 [workspace](../../../src/fdm/resources/templates/workspace/AGENTS.md) 和 [project](../../../src/fdm/resources/templates/project/AGENTS.md)，重复初始化保留用户定制。

改目录后检查 `tests/test_web_dashboard.py::test_web_setup_rejects_unsafe_or_busy_directory`。改模板后检查 `tests/test_templates.py::test_project_template` 和安装包资源。用户步骤见[工作台](../../web-ui.md)。
