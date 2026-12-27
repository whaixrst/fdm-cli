# FDM CLI

**面向 AI 生成模型的 FDM 制造工作流 CLI**

FDM CLI 将三维模型生成、面向增材制造的几何处理（DFAM）、切片及质量验证组织为一条可追踪的生产流程。它通过适配器调用 ComfyUI、Blender 和 Bambu Studio，以 Project / Run 管理模型版本，通过结构化产物、执行日志和质量门禁控制阶段交付。

项目的目标是**降低从视觉模型到可打印工程的人工处理成本**，而不是用单一 AI 模型取代建模、制造和切片软件。目前已具备分段运行及受限几何改造能力，**尚未通过复杂多色模型的端到端实机验收**。

<p align="center">
  <img src="docs/assets/workflow-overview.svg" width="100%" alt="FDM CLI 工作流程：参考图、模型生成、制造处理、切片验证；底部为项目、产物和质量管理。">
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#本地可视化工作台">工作台预览</a> ·
  <a href="#实现进度">实现进度</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="docs/architecture.md">架构设计文档</a> ·
  <a href="docs/examples/huahua/README.md">花花测试案例</a>
</p>

## 快速开始

**从 GitHub 安装一次，之后在任意目录运行 `fdm web`。** 不需要手动下载源码、安装 Git 或创建虚拟环境。

1. 安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，重新打开终端。已有 uv 可跳过。
2. 在 Windows PowerShell、macOS 或 Linux 终端执行以下命令。uv 会准备 Python 3.12 和独立的工具环境。

```sh
uv tool install --python 3.12 "fdm-workbench @ https://github.com/whaixrst/fdm-cli/archive/refs/heads/main.zip"
fdm web
```

3. 浏览器自动打开本地工作台。首选端口是 `8765`，被占用时会自动换到空闲端口，并在终端显示实际地址。首次使用只需选工作空间并点击「保存并打开」。新建项目时再选择该项目的保存位置；留空使用工作空间下的 `projects/系列/项目编号`。

下次只需运行 `fdm web`。顶部「目录设置」可切换目录，原有文件不会被移动。保持终端开启，按 Ctrl+C 停止服务。

用 `fdm version` 查看安装版本，`fdm help` 查看命令，`fdm check` 检查更新。需要更新时先运行 `fdm update`，再运行 `fdm web`。

如果找不到 `fdm`，执行 `uv tool update-shell` 后重新打开终端。基础安装可启动工作台和管理项目。上色、参考图建模、装配和 CAD 需要[安装可选依赖](docs/quickstart.md#安装可选依赖)。[更新与卸载](docs/quickstart.md#更新与卸载)

## 本地可视化工作台

运行 `fdm web` 后，浏览器会自动打开本地工作台。首页提供三个入口，按手头的素材选择即可。已有项目可从「继续制作」直接打开。

![工作台首页提供参考图建模、已有模型编辑和文字描述建模三个入口，下方列出可继续制作的项目](docs/assets/workbench/homepage.png)

- **参考图建模**可用正面图拉伸或多视图轮廓求交，支持[比较候选与局部平滑](docs/candidates.md)。也可导入 GLB 或使用已注册的 ComfyUI 工作流。已有模型可[拆件、设计插销配孔并比较独立打印方向](docs/assembly.md)。
- **已有模型编辑**目前支持单网格 Bambu 3MF 上色，需要安装[上色依赖](docs/quickstart.md#安装可选依赖)，可按对齐参考图上色，也可在已有整面涂装上[选择区域改色](docs/recolor.md#局部改色)。
- **文字描述建模**可选择艺术或工程。艺术项目先保存描述，再由外部工具建模并导入 GLB。工程项目可用 [CadQuery 生成圆形变径转接头](docs/cad.md)，复测 STEP 和 STL 尺寸，按旧版本修改参数。

### 在项目中查看模型和进度

以瓶形测试件为例，左侧「制作流程」显示已完成的素材准备和当前的模型生成阶段。中间可以旋转、缩放模型，或切换到正面、左侧等固定视角。右侧「项目对话」可以记录修改需求。

![瓶形测试件的项目页，左侧为制作流程，中间为 GLB 交互预览，右侧为项目对话](docs/assets/workbench/workspace.png)

<details>
<summary>已有模型编辑 · 查看 3MF 上色效果和切片用料</summary>

左图显示测试件各面的耗材颜色，右图列出切片后每个槽位的预计用量。打印前仍需在 Bambu Studio 核对走线、颜色和 AMS 映射。

| 上色工程预览 | 切片用料核对 |
| --- | --- |
| ![红蓝双色 3MF 测试件](docs/assets/workbench/paint.png) | ![红色槽预计用料 6.48 克，蓝色槽预计用料 4.08 克](docs/assets/workbench/materials.png) |

</details>

<details>
<summary>文字描述建模 · 查看圆形变径转接头的尺寸确认页</summary>

输入工程需求后，先核对两端内径、直段长度、过渡长度和壁厚，确认后再生成模型。

![圆形变径转接头的需求、尺寸解析结果和确认按钮](docs/assets/workbench/cad.png)

</details>

<details>
<summary>拆件与装配 · 查看装配预览和试打记录表</summary>

左图用两种颜色区分花形顶盖和底座。右图已载入切片估算文件，试打后可填写各零件的实际用料、耗时及销孔尺寸，计算偏差。图中实测栏为空，尚无实机验收结果。

| 装配预览 | 试打记录与偏差分析 |
| --- | --- |
| ![花形顶盖与底座的装配模型](docs/assets/workbench/assembly.png) | ![载入切片估算后等待填写实测数据的试打记录表](docs/assets/workbench/trial.png) |

</details>

### 记录需求与确认阶段

项目对话保存在工作空间。外部 Agent 可用 `fdm agent PROJECT context` 读取需求并通过 `reply` 写回建议。也可按需[配置本地 Ollama](docs/session.md#可选的本地模型回复)，从网页请求回复，核对建议后仅执行已审核的上色方案。默认关闭，不自动切片。详见[项目对话与接入](docs/session.md#项目对话与外部-agent)。

页面按当前 Run 的 Pipeline 展示阶段、产物和错误，并按项目 Workflow 提示必填素材。「项目待用参考图」与「当前 Run 冻结参考图」分开展示。

- **导入与确认**。人工阶段可导入声明的产物。待确认阶段可查看产物和制造筛查指标。GLB 优先使用交互式预览，也可回退到本地 Blender 离线渲染并缓存的四视图。普通 3MF 预览读取内嵌图片。
- **修复模型**。制造方案需要人工处理时，可查看 AI 修复进度、通过的候选数和最近的壁厚、悬垂指标。页面自动识别 `assets/repaired/source.glb`，也兼容 `assets/repaired/` 或 `assets/manual-repair/` 中唯一的 GLB。核对候选四视图后再确认加载。若文件或 Run 已变化，请刷新并重新预览。
- **继续运行**。确认加载修复模型后，系统在**当前 Run 内**归档上一轮源模型、分析与制造方案，替换源模型并重新执行 analyze/plan。后续自动阶段在后台执行，到下一处需要人工处理或确认时停止。失败后请先确认外部进程已停止再重试。
- **验收与发布**。人工验收可直接确认，也可填写验收记录生成 `review.md`。最终校验与版本发布均可在页面完成。网页不会自动代替用户审核、向打印机发起任务或自动发布。

[查看 FDM Workbench 使用与设计说明](docs/web-ui.md)

## 可选的命令行工作流

完成上方安装后，也可全程使用命令行。以下命令针对 Windows PowerShell。首次验证建议使用**已有 GLB 模型**，先确认 Blender 与 DFAM 的实际运行结果，再接入 ComfyUI 图生模型工作流。

**环境要求**：Python 3.10+；Blender、Bambu Studio 按需要独立安装。CLI 与 ComfyUI 不要求共用 Python 环境。

```powershell
# 示例使用默认项目布局。已在网页中初始化的用户只需进入对应工作空间。
mkdir D:\FDM-Workspace
cd D:\FDM-Workspace
fdm init
if (!(Test-Path config.local.json)) { Copy-Item config.local.example.json config.local.json }
```

先在 `config.local.json` 中配置实际的 `blender_exe` 等软件路径，再执行环境检查和测试：

```powershell
fdm doctor
fdm smoke --blender

# 一个模型对应一个 Project
fdm new panda --series examples
Copy-Item workflows/pipelines/operators.v3.json projects/examples/panda/pipeline.json
fdm new-run examples/panda

$RUN_ID = (Get-ChildItem "projects/examples/panda/runs" -Directory |
  Sort-Object Name -Descending | Select-Object -First 1).Name

# 采用人工导入 GLB 的生成阶段
fdm run examples/panda --run $RUN_ID --until generate
fdm import examples/panda --run $RUN_ID generate "D:/models/source.glb"
fdm approve examples/panda --run $RUN_ID generate --by owner --note "已确认源模型"

# 执行几何分析与制造方案生成
fdm resume examples/panda --run $RUN_ID --until plan --verbose
```

将示例路径 `D:/models/source.glb` 替换为真实 GLB。执行完成后，检查以下两份文件：

| 产物 | 主要内容 |
| --- | --- |
| `analyze/analysis.json` | 网格拓扑、连通组件及近似制造风险指标 |
| `plan/manufacturing-plan.json` | 可执行操作、前置条件和拒绝原因 |

如方案返回 `no_change`，表示闭合单壳通过指定 Profile 的保守筛查，原始 GLB 会逐字节保留并重新扫描；`manual_required` 则表示现有证据不足或没有适用处理方式。**CLI 会保留分析产物并阻断不合格的交付**，不以跳过复检代替验证。

**中断恢复与人工验收**

运行 `fdm next examples/panda --run $RUN_ID` 查看下一步。只有 `retry_allowed` 为真且已确认外部进程停止时，才使用 `fdm resume examples/panda --run $RUN_ID --retry`。已有 ComfyUI 任务 ID 时，先核对队列，再用不带 `--retry` 的 `fdm resume` 继续原任务。提交结果未知时先检查外部队列，避免重复提交。

到达人工验收阶段后，若阶段只声明一个顶层 Markdown 或 TXT 文件且尚未导入，可在人工检查后使用以下命令。已有验收文件时省略 `--review-text`，保留原始证据。

```powershell
fdm approve examples/panda --run $RUN_ID review --by owner --note "人工验收通过" --review-text "已核对尺寸、材料分配和切片预览"
```


修复与流程刷新支持[中断后恢复](docs/architecture.md#同一-run-内的多阶段更新)。恢复只完成已登记的文件切换，审批仍需人工确认。

### 增量执行与重新配色

使用 `fdm impact PROJECT --run ID --stage STAGE` 查看目标依赖和下游影响。使用 `fdm run PROJECT --run ID --target STAGE` 仅执行该阶段及所需依赖，仍须通过人工关卡。旧的 `--until` 行为保持不变。

标准上色项目确认源工程后，可在 Web 选择「基于此版本重新配色」，复用冻结的原件和参考图，并保留历史版本。详见[配色分支与回退](docs/recolor.md)。

### 设计快照

在工作台「设计快照」中保存或恢复已完成的模型和报告。恢复会保留当前工作版本。CLI 使用 `fdm version PROJECT list` 查看快照和选择修订号。使用方法及限制见[设计快照与恢复](docs/session.md)。

### 项目会话与恢复

每个 Project 有独立的持久 Session，保留当前 Run、历史 Run、阶段进度和备注。重新打开 PowerShell 后直接恢复：

```powershell
fdm session panda/huahua                 # 显示所有阶段和当前阶段
fdm session panda/huahua --new-run       # 在项目会话下开始新的实验
fdm session panda/huahua --resume        # 恢复当前 Run
fdm session panda/huahua --note "保留原始纹理与五官比例"
fdm session panda/huahua --context       # 导出给 Codex/Grok/Trae 的上下文
```

Session 保存的是工程状态与备注；外部大模型客户端的原始聊天记录仍由各客户端管理。详情见 [项目会话](docs/session.md)。

### 运行进度与结果查询

执行时会显示当前 Stage、适配器、完成耗时和各个产物的完整路径；ComfyUI 推理期间每隔约 20 秒提示仍在等待。查看某次 Run 的所有阶段、分析指标、制造方案、阻断原因和日志目录：

```powershell
fdm status panda/huahua
fdm report panda/huahua --run $RUN_ID
fdm report panda/huahua --run $RUN_ID --json   # 供 Codex / Grok 等 Agent 解析
fdm next panda/huahua --run $RUN_ID            # 只读下一步建议
fdm metrics panda/huahua --run $RUN_ID         # 汇总锁占用、引擎耗时与失败重跑
```

省略 `--run` 可查看项目汇总，直接运行 `fdm metrics` 可查看整个工作空间。各层耗时相互包含，统计范围和示例见[运行诊断](docs/maintenance.md#运行诊断)。

`report` 不修改历史 Run，也不等于完整质量验收；需正式检查或发布时，使用 `fdm validate`。

从已有 GLB 继续运行至零件导出、Bambu Studio 3MF 和切片审计，或者改为 ComfyUI 自动生成，参见 [Windows 操作指南](docs/quickstart.md)。

## 实现进度

**当前版本：v1.3.0。** 已有跨平台单元测试及受控 Blender Headless 集成测试；真实 Pixal3D、多色 Bambu 工程与 P3C 打印仍需单独验收。

| 业务能力 | 已实现 | 尚未实现 / 未完成验收 |
| --- | --- | --- |
| **模型生成** | 版本化 ComfyUI Workflow 注册、参考图输入绑定、GLB 输出绑定；允许人工导入源模型 | 复杂角色的几何与纹理还原质量验证 |
| **DFAM** | 网格分析、受限整体薄片加厚、经确认的独立闭合组件拆分、修改后几何复检 | 通用局部几何重建、自动语义分割、视觉保真量化 |
| **拆件与装配** | 按已有壳体及节点名拆分、水平切割、单圆销与盲孔、干涉及间隙复测、六向比较、逐件离线切片估算、[试打记录与偏差分析](docs/assembly.md#试打记录与偏差分析) | 任意曲面拆分、防转与锁紧结构、实物装配与试打 |
| **零件与材料** | 独立 Mesh 导出、零件 Manifest、显式材质至耗材映射、哈希校验 | 纹理自动转换为少量实际耗材颜色、装配公差验证 |
| **切片与验证** | Bambu Studio Adapter、切片 3MF 的 G-code 审计、产物与审计证据绑定 | 3MF 工程自动打包、支撑可拆除性与真实打印效果验证 |
| **流程编排** | Pipeline v3、Run 快照、Typed Artifact、执行日志、失败恢复、人工审批、Release 校验、`fdm next` | 无人值守的制造闭环与自动质量迭代 |

**验收范围**：当前的结构和刀路校验只能证明指定技术条件成立，不能直接推导模型外观、颜色、可装配性及物理打印质量已经合格。参见 [质量门禁说明](docs/quality-gates.md)。

## 系统架构

开发者可从[源码任务索引](docs/dev/index.md)定位实现、约束和回归用例，修改前请阅读[开发规则](AGENTS.md)。

系统采用**控制层与业务能力分离**的设计。FDM CLI 负责工作流调度、状态管理、产物溯源和发布验证；三项业务能力分别完成模型生成、制造处理、切片验证。外部软件以 Adapter 方式接入。

<p align="center">
  <a href="docs/architecture.md">
    <img src="docs/assets/system-architecture.svg" width="100%" alt="系统分层架构：FDM CLI 控制层、三个业务模块及 Run 数据层。">
  </a>
</p>

### 业务模块与交付契约

| 模块 | 输入 | 职责 | 主要输出 |
| --- | --- | --- | --- |
| **01 · Model Generation** | 图片、多视图、Workflow / 已有 GLB | 获取视觉模型，明确模型来源 | `generate/source.glb` |
| **02 · DFAM Engine** | 源 GLB、制造 Profile、算子策略 | Analyze → Plan → Manufacture → Verify；导出零件并绑定材料 | `model.glb`、`verification.json`、`parts.json` |
| **03 · Slicing & Validation** | 已验证的制造产物、3MF、切片配置 | 切片、逐盘刀路审计、人工复核 | `sliced.3mf`、`slice-validation.json`、Release |

图中只有三个业务模块；实际 Pipeline 细化为 10 个 Stage：

```text
generate → analyze → plan → manufacture → verify
         → parts → package → slice → slice-audit → review
```

其中 `package`（当前人工创建 Bambu 3MF）和 `review`（人工确认切片预览与制造要求）是显式审核环节。其他阶段由前置依赖和质量门禁决定是否能够继续执行。

### 运行与数据管理

- **Workspace**：软件配置、工作流模板、打印机及耗材 Profile 的管理范围。
- **Project**：一个模型的设计目标、参考素材和工作流配置；目录约定为 `projects/<series>/<model>/`。
- **Run**：一次独立制造尝试。创建时保存设计与 Pipeline 快照，保留每个 Stage 的产物和执行记录。
- **Artifact**：以文件角色、格式、路径和 SHA-256 定义阶段输入输出；后续 Stage 按契约读取，而非按文件名猜测。
- **Release**：在产物完整、审计证据与当前文件一致且最终人工审核通过后生成的版本化交付。结构归档和制造证据有不同门槛，与是否附原始参考和 Workflow 是两回事；需离线复核时，显式用 `fdm release --include-evidence`，再用 `fdm verify-release` 校验。详见[发布等级与证据包](docs/quality-gates.md#5-release-交付包与证据包)。

质量门禁采用**不满足条件即阻断**的策略。例如，制造操作没有达到前置条件、拆件后出现开放几何，或切片报告与当前 3MF 不匹配，都会阻止相应阶段或发布完成。`fdm next` 只提供机器可读的后续动作建议，不自动代表用户批准。

模块依赖、具体代码目录、Stage 输入输出、状态流转与扩展约束详见 **[架构设计文档](docs/architecture.md)**。

## 典型工作方式

**已有单色 3MF → 多色 3MF（Recolor v1）**：使用 `fdm new <model> --route recolor`，基于已配准的透明参考图为原始网格分配原生 Bambu 面级颜色，保留几何并复用切片与审核。当前只支持单网格单实例、整面涂装，尚未完成自动配准和实机验收。参见 [Recolor 操作指南](docs/recolor.md)。

**已有 GLB → DFAM**：导入模型，执行 Analyze / Plan；确认安全制造方案后继续 Manufacture / Verify。适合作为第一轮本机联调与几何算子验收。

**AI 几何修复 Harness**：`plan` 返回 `manual_required` 时，使用 `fdm repair-brief` 读取修复要求与失败证据，AI 生成候选 GLB 后用 `fdm repair-eval` 按官方 analyze Profile 与 plan 门禁评估并渲染四视图预览；只有通过筛查且保留贴图/UV/材质的候选才可提升并经 `fdm repair` 进入后继 Run 等待人工确认。参见 [几何修复 Harness](docs/geometry-repair-harness.md)。

**参考图 → ComfyUI → DFAM**：注册 API Workflow 与输入/输出节点，将生成的 `source.glb` 接入同一制造流程。实际模型精度取决于工作流和模型本身，参见 [ComfyUI 集成](docs/p3-comfy-agent.md)。

**复杂模型回归案例**：[花花抱莲花](docs/examples/huahua/README.md) 用于验证多视图一致性、薄壁及悬垂结构、拆件和多色材料映射。相关原图、GLB、切片和打印效果以真实产物为准，不使用概念插画作为测试结果。

---

**文档导航**　[快速开始](docs/quickstart.md) · [技术架构](docs/architecture.md) · [DFAM 算子](docs/dfam-operators-v0.8.md) · [质量与发布](docs/quality-gates.md) · [Workflow Registry](docs/workflow-registry.md) · [日志与故障排查](docs/maintenance.md) · [更新记录](CHANGELOG.md)
