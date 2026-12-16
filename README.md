# FDM CLI

**AI 驱动的 3D 打印模型生产工作台。**

目标不是优化某个 ComfyUI Workflow，而是把**参考图 / 设计要求 → 高质量三维模型 → 可制造零件 → 经过切片验证的打印工程**组织为可追踪、可恢复、可审核的生产流程。

> **版本：v0.7.0。** 当前已经有生产编排底座、基础几何检测及制造风险筛查，**还不能自动把复杂 AI 模型修复成高质量多色可打印模型**。下文将“目标能力”和“已经实现”严格分开。

## 1. 系统只负责三件事

```mermaid
flowchart TD
    U["用户：图片 / 语言 / 制造约束"] --> O["FDM CLI + AI Agent<br/>统一编排：项目、运行、状态、产物、日志、审核"]
    O --> G["① 生成模型 · Model Generation<br/>参考输入 → 高质量彩色 source.glb"]
    G --> D["② 制造工程化 · DFAM Engine<br/>检测 → 规划 → 几何修改 → 分件 / 分色 → 复检"]
    D --> S["③ 切片验证 · Slicing & Validation<br/>打印方向 / 支撑 / 耗材 / 切片 → 打印工程"]
    S --> R["人工验收 → Release"]
    D -. "源模型无法修复" .-> G
    S -. "制造反馈" .-> D
```

| 业务环节 | 核心职责 | 主要执行工具 | 最终应交付 |
|---|---|---|---|
| **① 生成模型** | 将图片和设计规格转换成可靠的三维视觉模型 | ComfyUI / 可替换生成器 | 原始彩色 `source.glb` |
| **② DFAM 制造工程化** | 识别打印问题，制定并执行修复、拆件、重建、装配和语义分色方案 | Blender + 几何算法 + AI Agent | 可制造零件、颜色和装配数据、质量报告 |
| **③ 切片验证** | 在真实工艺条件下检查模型、支撑、悬垂和材料配置 | Bambu Studio | 经审核的切片工程 |

**三者是业务能力，不是软件名称。** ComfyUI、Blender、Bambu Studio 是执行工具；**FDM CLI** 只负责调度、追踪和安全门禁。Agent 可以提出设计方案，但不可把自己生成的报告或审批当成客观制造验证。

## 2. v0.7 真实做到了什么？

这是**当前代码的执行能力**，不是路线图：

| 环节 | 当前已完成 | 仍然缺失 |
|---|---|---|
| **生产编排** | Project / Run、Pipeline v3、Typed Artifacts、哈希、结构化日志、人工审批和 Release | 自动多轮制造修复的完整产品体验 |
| **① 模型生成** | ComfyUI Workflow 注册、命名绑定、执行 Adapter | **默认 DFAM Pipeline 的 Generate 仍是人工导入 GLB**；图片到 GLB 未在模板里打通 |
| **② 模型检测** | Blender 网格拓扑、连通壳、尺寸假设下的薄特征/悬垂/采样厚度风险筛查 | 可靠的真实壁厚、自交、支撑可拆除性、语义部件识别 |
| **② 制造规划** | 根据风险类别提出候选处理策略；无法安全自动处理时返回 `manual_required` | Agent 参与的通用制造策略求解、可执行的改造计划 |
| **② 制造执行** | 清理未被面引用的顶点、重算法线、GLB 导出与复检 | **自动加厚、拆件、局部重建、装配接口、语义分色** |
| **③ 切片验证** | Bambu Studio CLI Adapter、3MF 基础结构校验、人工审核 | 自动制造参数映射、支撑/薄壁/耗材质量反馈闭环 |

**所以当前状态是：编排底座基本完成；Model Generation 与 Slicing 已有工具接口；DFAM 有诊断雏形，但复杂模型的“真正制造改造”尚未实现。**

不能把 `topology_ok` 或 `manufacturing_screening_ok` 解释为“已经适合打印”。后者只表示通过了当前配置的**近似风险筛查**，不等于完整制造认证。CI 没有验证真实 Pixal3D、Blender 网格效果或物理打印。

## 3. 当前能够实际运行的流程

当前通用模板的真实阶段：

```text
generate（人工导入 GLB）
   → analyze（Blender 检测）
   → plan（风险判断 / 策略建议）
   → manufacture（仅保守清理；复杂情况可能阻断）
   → verify（重新检测）
   → package（人工生成 Bambu 3MF）
   → slice（Bambu Studio CLI）
   → review（人工审核）
```

### 3.1 安装与配置

需要 Python 3.10+；建议在独立环境中安装，不要安装到 ComfyUI 的 Python 环境中。

```powershell
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
py -3.12 -m pip install --user .
fdm --version
```

在**自选目录**创建工作空间；路径仅为示例：

```powershell
mkdir D:\AI-3D
cd D:\AI-3D
fdm init
Copy-Item config.local.example.json config.local.json
```

在 `config.local.json` 填写自己的 `comfyui_url`、`blender_exe`、`bambu_studio_exe` 等路径，然后运行 `fdm doctor` 检查基础环境。新版本默认不会覆盖已有工作空间设置。

### 3.2 创建一个通用 DFAM 试验

```powershell
fdm new model --series demo
Copy-Item workflows/pipelines/manufacturability.v3.json projects/demo/model/pipeline.json
fdm new-run demo/model
```

记下输出的 `RUN_ID`，把真实 GLB 的**副本**命名为 `source.glb` 后：

```powershell
fdm run demo/model --run <RUN_ID> --until generate
fdm import demo/model --run <RUN_ID> generate "D:/models/source.glb"
fdm approve demo/model --run <RUN_ID> generate --by owner --note "已检查源模型"
fdm resume demo/model --run <RUN_ID> --until verify --verbose
```

分析结果在对应 Run 的 `analyze/analysis.json`，制造建议在 `plan/manufacturing-plan.json`。如果返回 `manual_required`，代表这次自动处理**不能可靠解决问题**：应修订方案、使用人工旁路或启动新 Run，不能强行放行发布。

这个示例**不自动生成 Pixal3D 模型**，也不保证一定走到 `verify`；完整切片还需要真实的 Bambu 工程和人工检查。

## 4. DFAM 的设计原则：解决问题类型，不是解决某个角色

| 通用问题 | 目标处理能力（不等于 v0.7 已实现） |
|---|---|
| 薄壁、薄片、细长结构 | 检测位置 → 局部加厚 / 简化 / 重建 |
| 复杂悬垂、支撑难拆 | 选择打印方向 → 拆件 / 局部重建 |
| 多个独立组件 | 区分合法装配零件与无意义碎片，再决定保留、拆分或修复 |
| 自交、开口与退化网格 | 局部几何修复，修复后重新校验 |
| 万色贴图到有限耗材 | 语义分色、实际耗材映射、几何修改后颜色重投影 |
| 多零件组合 | 自动连接设计、装配公差和装配可达性校验 |

**始终保留源模型，优先局部处理。** 无法保持外观和制造质量时明确失败，不以低质量近似物冒充成品。

## 5. 代码如何分工

- **`core/`**：项目/运行、Pipeline、状态、产物、日志、质量门禁和发布。**不应知道花瓣、薄壁或角色语义。**
- **`dfam/`**：网格测量、制造问题分类、规划、受约束的几何处理与复检。
- **`adapters/`**：调用 ComfyUI、Blender、Bambu Studio 等外部程序；不承担跨工具制造策略。
- **`resources/templates/`**：公共 Pipeline、Workflow、项目脚手架和配置样例。
- **`tests/`**：状态机、契约、边界和回归测试。真实 Blender/打印机仍需额外验收。

模型项目以 `projects/<series>/<model>/` 隔离；一次实验对应一个 **Run**，经审核的交付对应一个不可覆盖的 **Release**。

## 6. 接下来的开发顺序

**先解决“能识别问题但不会修复”的瓶颈，再打通自动化：**

1. **DFAM Geometry Operators：** 实现受约束的局部加厚、几何修复、可控拆件与装配算子，产生**真正改变后的制造零件**，并复检外观与制造质量。
2. **语义分色与真实切片反馈：** 将改造后的零件映射到实际耗材，接入 Bambu Studio 的工艺结果与失败反馈。
3. **端到端集成：** 把已注册的 ComfyUI 模型生成 Workflow 绑定到 Generate，形成图片输入到打印工程的可恢复生产链路；引入 Agent 在可审核策略范围内迭代。

三个阶段可以分步集成，但**任何一个工具调用成功，都不代表整个生产链路已交付**。

## 7. 详细文档

- [通用 DFAM 设计](docs/manufacturability.md) · [v0.7 检测与规划](docs/dfam-manufacturability-v0.7.md)
- [v0.6 执行细节](docs/dfam-v0.6.md) · [Pipeline v3](docs/pipeline-v3.md)
- [ComfyUI Workflow Registry](docs/workflow-registry.md) · [运维与故障诊断](docs/maintenance.md)
- [版本变更](CHANGELOG.md)

测试命令：`python -m unittest discover -s tests -v`、`ruff check src tests`。CI 验证并不代替 Blender、Bambu Studio 和实际打印验收。
