# FDM CLI 使用指南

## 1. 从 GitHub 安装并启动

先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，打开新终端。以下命令适用于 Windows PowerShell、macOS 和 Linux。安装地址跟踪 GitHub 的 `main` 分支。工具包名是 `fdm-workbench`，安装后使用的命令是 `fdm`。

```sh
uv tool install --python 3.12 "fdm-workbench @ https://github.com/whaixrst/fdm-cli/archive/refs/heads/main.zip"
fdm version
fdm web
```

首次在网页中选择工作空间，新工作空间会自动初始化。创建项目时再为该项目选择保存位置，或者留空使用默认位置。之后从任意目录运行 `fdm web` 即可。详见[工作台目录设置](web-ui.md#目录设置)。

- 终端找不到 `fdm` 时运行 `uv tool update-shell`，然后重开终端。
- 浏览器没有自动打开时，访问终端显示的地址。工作台优先使用 `8765`；端口被占用时，会尝试到 `8775`。
- 若提示 `No FDM workspace found`，请按下方步骤更新旧版，再重新启动。

### 安装可选依赖

基础安装可启动 Web、管理项目和查看记录。需要上色、参考图建模、拆件装配或 CAD 时，可直接使用下方命令安装完整环境。也可以只保留方括号中需要的功能名，例如 `[recolor]`。已经安装基础版时先按 Ctrl+C 停止服务。

```sh
uv tool install --python 3.12 --reinstall "fdm-workbench[recolor,reference,assembly,cad] @ https://github.com/whaixrst/fdm-cli/archive/refs/heads/main.zip"
fdm web
```

Blender、Bambu Studio、ComfyUI 按流程需要另行安装和配置。

### 更新与卸载

用 `fdm help` 查看全部命令，`fdm version` 查看已装版本和可识别的提交。用下面三条命令检查、更新和启动：

```sh
fdm check
fdm update
fdm web
```

`fdm check` 只读取 GitHub 主分支的提交。`fdm update` 下载并验证该提交，更新当前 uv 安装，保留安装时选择的可选依赖和项目数据，不修改 Git 工作目录。已安装同一提交会跳过。当前工作台空闲时更新会关闭它；有任务在运行时，等任务结束后重试。

旧版没有 `fdm update` 时，先停止旧工作台，再按本节顶部的安装命令重装一次：在 `uv tool install` 后添加 `--reinstall`，并按需保留上方示例中的可选依赖。通过开发者编辑模式安装时，继续用自己的 Git 工作区更新源码。

卸载运行 `uv tool uninstall fdm-workbench`。工作空间、项目文件和 `~/.fdm/workbench.json` 保留在本机。

### 开发者从源码安装

仅在需要修改代码时克隆仓库。下面的安装方式会让工具直接使用本地源码。

```sh
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
uv tool install --python 3.12 --editable .
fdm web
```

## 2. 初始化工作空间并确认外部软件

以下是可选的 Windows PowerShell 命令行示例，采用默认项目布局。已在网页初始化的用户直接进入对应工作空间即可。仅在尚无 `config.local.json` 时复制配置样例。

```powershell
mkdir D:\FDM-Workspace
cd D:\FDM-Workspace
fdm init
if (!(Test-Path config.local.json)) { Copy-Item config.local.example.json config.local.json }
```

修改 `config.local.json`。下面仅为**示例路径**，按本机实际安装位置填写：

```json
{
  "comfyui_url": "http://127.0.0.1:8188",
  "comfyui_dir": "D:/Apps/ComfyUI",
  "blender_exe": "D:/Apps/Blender/blender.exe",
  "bambu_studio_exe": "D:/Apps/Bambu Studio/bambu-studio.exe"
}
```

```powershell
fdm doctor
fdm smoke --blender
```

`doctor` 用来核对路径和 ComfyUI 连接；`smoke --blender` 在隔离目录执行基本的真实 Blender 输入输出测试。**两者通过不等于模型具备打印质量。**

## 3. 第一次运行：已有 GLB → 分析 → 制造方案

这是当前最适合作为**第一轮本机验收**的路径，不依赖 Pixal3D 生成成功。

```powershell
fdm new demo --series testing

# 选择当前包含 DFAM、零件、切片审计的 v3 流水线
Copy-Item workflows/pipelines/operators.v3.json `
  projects/testing/demo/pipeline.json

# 确认阶段配置，再创建不可变的 Run 快照
fdm plan testing/demo
fdm new-run testing/demo
```

从 `new-run` 输出路径中复制真实的运行目录名，赋给变量 `$RUN_ID`。下面的示例字符串**必须替换**：

```powershell
$RUN_ID = "这里填写 new-run 输出的运行 ID"

# 源模型必须是有效的 GLB，文件名须为 source.glb
# 可以把已有模型复制、重命名为 source.glb
fdm run testing/demo --run $RUN_ID --until generate
fdm import testing/demo --run $RUN_ID generate "D:/models/source.glb"
fdm approve testing/demo --run $RUN_ID generate --by owner --note "已核对源模型"

# 建议第一轮只运行检测和规划
fdm resume testing/demo --run $RUN_ID --until plan --verbose
```

看两个产物（位于 `projects/testing/demo/runs/<运行 ID>/`）：

| 产物 | 用途 |
| :--- | :--- |
| `analyze/analysis.json` | 面数、连通组件、拓扑与近似制造风险检测 |
| `plan/manufacturing-plan.json` | 允许执行的操作、前置条件、拒绝原因 |

如果计划为 `manual_required`，表示筛查不通过或当前没有可以安全自动执行的算子，**不应继续自动制造**。对于结果为 `execute_reviewed`（有白名单操作）或 `no_change`（保持原字节、仍需 Blender 复检）的样件，可继续：

```powershell
fdm resume testing/demo --run $RUN_ID --until verify --verbose
fdm status testing/demo
fdm next testing/demo --run $RUN_ID
```

这一步产出 `manufacture/model.glb` 和 `verify/verification.json`。**真实 GLB 的外观、材质和颜色仍需人工复核。**

## 4. 延伸到零件和切片

如果希望继续执行 `parts → package → slice → slice-audit → review`，须在**创建 Run 之前**按实际模型修改 `pipeline.json`：

- `parts.material_map`：源模型的真实 Blender 材质名 → 耗材 ID。模板中的 `Test_Color`、`pla-red` 只是示例，不会自动为角色语义分色。
- `parts.filaments`：填入真实耗材材料种类及颜色参考；不要把示例写成已确认的打印材料。
- 单材质贴图模型如需按设计自动拆成多种耗材颜色，可配置 `parts.auto_material_assignment`（HSV 规则 + 三角形贴图采样 + 闭合壳体），详见 [P1 独立零件与自动纹理分色](p1-parts.md)。自动分色结果仍须人工核对语义颜色与 Bambu 工程。
- `plan.operator_policy` 与 `analyze.manufacturability`：根据模型和打印目标调整；当前算子只支持受限的薄片加厚/已确认组件拆分。

通过验证后，系统可以导出每个 Mesh 对象的 GLB 及 `parts.json`。`package` 仍需人工在 Bambu Studio 创建真实的 `model.3mf`；新版推荐模板同时要求 [Bambu 组装交接记录](package-receipt.md)。之后才能执行 `slice` 和 `slice-audit`，最后还须人工审核。

如果失败阶段只是项目 `pipeline.json` 中该失败/待执行阶段的选项已更新（例如修正 `parts.material_map` 或加入 `auto_material_assignment`），可在当前 Run 原地刷新冻结配置，不新建 Run：

```powershell
fdm refresh-pipeline testing/demo --run $RUN_ID --reason "修正 parts 自动分色配置"
fdm resume testing/demo --run $RUN_ID --retry --until package
```

`refresh-pipeline` 只更新冻结快照中状态为 `failed`/`pending` 的阶段选项；已完成/已批准阶段、DAG 依赖与输入输出声明保持不变，旧快照归档到 `pipeline-history/attempt-NNN/`。Web 重试失败阶段时也会在需要时自动做同样的原地刷新，并保留已完成阶段的冻结配置；外部进程未确认停止前仍不会重试。

如需要继续：

```powershell
fdm resume testing/demo --run $RUN_ID --until package
# 上一步会在 package 人工关卡等待
fdm package-receipt testing/demo --run $RUN_ID "D:/models/model.3mf"
# 参照输出的 project_objects 与 Studio 实际预览核对，手工补齐 receipt 并保存为 package-receipt.json
fdm import testing/demo --run $RUN_ID package "D:/models/model.3mf" "./package-receipt.json"
fdm approve testing/demo --run $RUN_ID package --by owner --note "已检查 Bambu 工程"
fdm resume testing/demo --run $RUN_ID --until slice-audit --verbose
```

### 项目会话与断点恢复

一个模型对应一个持久的 Project Session。Session 包含当前选中 Run、历史版本、人工备注，以及从各次 Run 记录的阶段变更。重新打开终端时可以执行：

```powershell
fdm session testing/demo
fdm session testing/demo --resume
fdm session testing/demo --context
```

Run 可恢复，但人工关卡不会自动批准。导入中断后可用原文件重试，已完整提交的同一批文件不会重复导入；如果外部引擎可能仍在运行，仍必须先确认其状态。当前版本保存的是工程会话，不会自动读取 Codex / Grok 的聊天历史。参见 [Session 设计与命令](session.md)。

### 实时进度、产物与问题说明

`fdm run` / `fdm resume` 现在直接显示 **当前阶段编号、引擎、输出文件的绝对路径、处理耗时以及制造方案结论**。例如 ComfyUI 正在执行时，控制台每隔约 20 秒提示仍在等待，避免长时间无输出。

即使你此前已经用旧版 CLI 完成了一个 Run，升级后也可以**直接查看同一个 Run，不需要重跑模型生成**：

```powershell
fdm report testing/demo --run $RUN_ID
fdm report testing/demo --run $RUN_ID --json
fdm next testing/demo --run $RUN_ID
```

`report` 按实际保存的 Manifest 显示各阶段状态、已保存产物与文件 SHA-256 完整性、几何分析概要、制造方案中的 `manual_required` 和 `blockers`、以及日志位置。若计划没有安全自动操作，CLI 会暂停于该阶段，而不是把 `DONE plan` 误当成制造过程可以继续。**这不是自动完成质量验收**，仍要打开真实 GLB/3MF 检查外观、颜色和支撑。

运行中断时不要盲目 `--retry`。先看日志、确认 Blender/Bambu 等外部任务已经停止，再按提示恢复。检查项目与执行历史：

```powershell
fdm status testing/demo
fdm next testing/demo --run $RUN_ID
fdm validate testing/demo --run $RUN_ID
```

**正式 Review 与 Release（完成真实预览后再执行）：**

```powershell
# 先确认真实 sliced.3mf 的模型、支撑、耗材与颜色
fdm resume testing/demo --run $RUN_ID --until review

# 在审核记录里填写真实检查结果；以下文件名只是一个例子
Set-Content -Path ./review.md -Encoding UTF8 -Value "已核对 Bambu 切片预览、颜色和支撑；记录实际结论"
fdm import testing/demo --run $RUN_ID review "./review.md"
fdm approve testing/demo --run $RUN_ID review --by owner --note "完成实际切片审核"

fdm validate testing/demo --run $RUN_ID
fdm release testing/demo --run $RUN_ID --version v1.0
```

只有发布前检查成功并且所有必要审核都通过，才允许 Release。没有明确声明 `manufacturing_evidence` 的旧模板按结构归档验证；若要使用新 `no_change` 和组装交接门禁，请在项目中显式更新模板并新建 Run，不要改历史快照。`fdm init` 不会覆盖工作空间已有模板；可从新版源码的 `src/fdm/resources/templates/workspace/workflows/pipelines/` 复制对应模板到项目并合并本地设置。

## 5. 进阶：让 ComfyUI 自动生成 `source.glb`

当第三节的真实 Blender 与 DFAM 路径可以运行后，再接入模型生成：

1. 在 ComfyUI 导出**API 格式** Workflow，用 `fdm workflow inspect "D:/workflow/pixal.api.json"` 查看真实节点 ID。
2. 为 Workflow 编写与节点匹配的 Contract，运行 `fdm workflow register pixal3d@1.0.0 --api ... --contract ...`；再用 `fdm workflow check pixal3d@1.0.0 --offline` 检查注册。
3. 将 `front.png`、`left.png`、`back.png`、`right.png` 放入模型项目的 `references/original/`；它们会在新建 Run 时进入输入快照。
4. 将 `workflows/pipelines/auto-generation.v3.json` 复制到项目的 `pipeline.json`，按实际 Workflow 修改 `generate.workflow_ref`、四个 `bindings` 和 `output_bindings.source.glb.node`，**再执行 `fdm new-run`**。
5. 运行 `fdm run <项目> --run <运行ID> --until generate`，确认生成的 `generate/source.glb` 确实是期望的模型，然后继续 DFAM。

**提醒：** 模板里的输出节点 ID 只是占位示例，必须以你实际注册的 Workflow 为准。复杂模型即使成功生成 GLB，也不代表当前 DFAM 有能力自动完成所有修复。

详细参考：[ComfyUI 与 Agent 接入](p3-comfy-agent.md) · [Workflow Registry](workflow-registry.md) · [故障诊断](maintenance.md)。
