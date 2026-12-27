# 工作空间与项目目录

在工作空间或已关联的项目目录内启动时，`core/locations.py::startup` 优先识别当前位置。其他位置可恢复上次保存的选择。偏好文件为 `~/.fdm/workbench.json`。CLI 项目命令仍需正确的目录上下文。

- Web 入口 `web/server.py::DashboardHandler.configure` 检查后台任务，调用 `core/locations.py::configure` 后更新目录与令牌。旧标签页应刷新。切换不会搬迁项目。
- 项目查找和枚举走 `core/locations.py::find_project`、`core/locations.py::project_paths`。先查按工作空间和项目 ID 记录的独立路径，再查旧版共享项目目录和默认布局。已登记的独立路径不可用时，不回退到另一个同 ID 的目录。旧客户端省略 `directory` 仍使用旧版共享目录；新版网页提交空字符串明确选择默认布局。
- 初始化走 `core/workspace.py::init`，不建立项目目录。项目创建走 `core/project.py::create_project`，在拥有者的工作空间锁内构建模板并发布。设置目录和保存独立项目关联时，先获取本机目录设置锁。带关联的项目中断后可核实原位置，再用同一编号和路径重试。重复初始化保留用户定制。

改目录后检查 `tests/test_web_dashboard.py::test_web_setup_defers_project_directories_to_creation`、`tests/test_web_dashboard.py::test_web_project_directory_rejects_conflicts` 和旧客户端兼容场景。改模板后检查 `tests/test_templates.py::test_project_template` 和安装包资源。用户步骤见[工作台](../../web-ui.md)。
