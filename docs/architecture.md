# v0.3.0 架构重构

本版本为兼容性重构，不改变 CLI 命令、默认流水线、工作空间布局和已有 v0.2 Run 的 JSON schema。新版在原始 v0.2 的基础上抽离职责：

- core/common.py: 文件读写、常量、工作空间/项目定位。
- core/workspace.py / project.py: 初始化、环境诊断、项目与运行管理。
- core/pipeline.py: 路线模板、解析、快照。
- core/runtime.py / artifact.py: 锁、运行校验、哈希和产物契约。
- core/execution.py: 阶段状态机、自动执行、人工导入和审核。
- core/process.py: 无 shell 子进程与日志。
- core/release.py: 版本比较和发布。
- adapters/base.py: EngineAdapter / AdapterContext；registry.py 负责注册及调度。
- adapters/comfyui: client（HTTP）、workflow（节点字段绑定）、adapter（提交、恢复、产物）。
- adapters/blender: 后台调用和 Blender worker；adapters/bambu: 切片调用；command.py: 扩展脚本。
- validators/structure.py / gate.py: 结构检查和最终审核门禁。

manual/skip 是状态机控制分支，不伪装成外部软件 Adapter。只有 ComfyUI 支持复用已提交的 prompt_id，外部进程仍要求显式 --retry。新增适配器需同时更新 ADAPTER_KINDS 和注册表，编写实际测试，并保持已有 Pipeline 的 kind 向后兼容。engine.py 是旧调用者的兼容导出层；新增代码直接从职责模块导入，测试 mock 应在实际调用模块上设置。

## 依赖方向

```mermaid
flowchart TD
    CLI --> Commands
    Commands --> Execution
    Commands --> Project
    Commands --> Pipeline
    Execution --> Registry
    Execution --> Runtime
    Execution --> Artifact
    Registry --> ComfyUIAdapter
    Registry --> BlenderAdapter
    Registry --> BambuAdapter
    Registry --> CommandAdapter
    ComfyUIAdapter --> Client
    ComfyUIAdapter --> Workflow
    Execution --> Validators
    BambuAdapter --> Validators
    Commands --> Release
    Release --> Gate
    Gate --> Validators
```

## 验证与边界

- Linux Python 3.13：安装 wheel、9/9 单元测试（原有 7 项 + 架构/doctor 回归 2 项）。
- 独立集成审计：33 次命令检查；4 次图片上传、1 次推理提交、2 次历史查询、1 次模型下载。HTTP 503 后恢复未重复提交。GLB 立方体独立网格校验通过。
- 用原版 v0.2 创建工作空间/Run，再用 v0.3 resume：保留 schema、跳过状态与人工等待状态。
- 外部软件均为测试替身。未验证真实 Pixal3D、bpy 或 P3C 切片。
- v0.2 已知的退化 3MF、仅注释 G-code 验证缺陷仍存在；此版本专注架构，不把旧结构检查当成真实制造验证。
- 后续再推进 workflow registry、语义分色、打印工程转换、智能修复、拆件、状态 JSON 协议；不要在 engine.py 中增加业务逻辑。

## 脚手架模板与升级边界（v0.3.1）

模板源统一放在 [src/fdm/resources/templates](../src/fdm/resources/templates)，随 Wheel 安装，不再把规则、Skill、Pipeline 作为 Python 字符串维护。

| 模板源 | 生成命令 | 目标文件 |
|---|---|---|
| workspace/AGENTS.md | fdm init | 工作空间根目录/AGENTS.md |
| project/AGENTS.md | fdm new | projects/SERIES/SLUG/AGENTS.md |
| workspace/skills/fdm/SKILL.md | fdm init | skills/fdm/SKILL.md |
| workspace/workflows/pipelines/*.v2.json | fdm init | workflows/pipelines/ |
| project/design.json | fdm new | 项目 design.json（填充 ID、标题、route） |

仓库根目录 AGENTS.md 仅规范 FDM CLI 源码开发。init 只创建缺失文件；已有规则、Skill、配置与运行快照不会自动覆盖或升级。模板版本记录、差异检测及安全合并仍待开发；Agent 专属 Skill 安装/发现配置也需另行适配。

本次在 Linux Python 3.13 构建并安装 Wheel，从源码目录之外运行 12 项单元测试全部通过，确认 15 份模板打包在 Wheel 中。跨平台 CI 结果以 PR 为准。未运行真实三维重建及切片。

## v0.3.2 执行诊断和安全门禁

core/diagnostics.py 负责一次 CLI invocation 的结构化事件、Run 关联和错误堆栈；CLI、runtime、execution、process、adapter、validator、release 只调用 event()。使用 contextvars 关联调用和阶段，默认持久化 JSONL，verbose 仅在 stderr 回显，不影响 stdout 契约。外部进程原始输出保留在阶段日志中。详见 README 的执行日志章节。

历史 v0.3.0 中列出的 3MF 退化面、无挤出 G-code 和审批绕过已在 v0.3.2 针对性加固，仍不是完整制造质量证明。发布按 manifest 白名单复制并复核哈希；符号链接和重解析点拒绝。模板及 JSON schema 不变，但旧审批若缺少来源证明可能需要重新建立 Run。

## v0.3.3 运维

core/log_policy.py 管理诊断分段、active 标记、历史外部日志和保留期清理；core/smoke.py 调用现有真实 Adapter，在 runtime/smoke 中保存验收报告而不进入生产 Run。详见 [运维与实机验收](maintenance.md)。

## v0.4.0 工作流注册与契约

`adapters/comfyui/registry.py` 负责版本、完整性、命名绑定和低级 Adapter 参数编译；`compatibility.py` 负责 `/object_info` 静态环境检查；`core/workflow_commands.py` 管理 CLI。Pipeline 在 new-run 固定工作流身份、原始 API JSON 与契约，运行时 Adapter 只使用该快照。注册式输入必须来自已跟踪的 Run 参考或先前阶段产物。首次提交前预检；已有 prompt_id 恢复不重复提交。Registry 与 adapter registry 职责不同。详见 [Workflow Registry](workflow-registry.md)。
