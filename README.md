# FDM CLI

**AI 驱动的多色 FDM 3D 打印工程工作台。** 用一个 CLI 管理从参考图、三维模型到制造零件、切片工程的生产过程，保存每次实验的输入、结果、审核和日志。

> **当前开发版本：v0.7.0。** 已有可执行的编排底座和有限的网格分析/保守处理能力；**尚不能自动把任意 AI 生成的 GLB 转换为高质量可打印模型**。真实 Blender、ComfyUI 和 Bambu Studio 的端到端验收仍需在工作站完成。

## 1. 我们要建设什么

目标是打通三项相互独立的能力，而非持续堆叠某个 ComfyUI Workflow：

| 生产环节 | 职责 | 核心产物 |
|---|---|---|
| **① Model Generation** | 将图片或设计约束转为高质量三维模型。当前主要集成 ComfyUI，也可以使用外部生成器或参数化建模 | 原始彩色 `source.glb` |
| **② DFAM / Manufacturing** | 分析制造风险，选择保留、修复、拆件、重建、分色和装配策略 | 可制造零件集合、制造方案及验证证据 |
| **③ Slicing & Validation** | 检查实际壁厚、悬垂、支撑、耗材映射、切片及打印工程 | 经审核的切片工程 |

**FDM CLI + AI Agent** 负责统一编排；**ComfyUI、Blender、Bambu Studio** 是可替换或可扩展的执行工具。Agent 负责设计判断，确定性程序负责可复现的执行和校验。

```mermaid
flowchart TD
    U["用户需求 / 参考图 / 制造约束"] --> AG["AI Agent + FDM CLI"]
    subgraph CORE["FDM Core · 已实现的编排底座"]
        AG --> P["Project / Run + Pipeline v3"]
        P --> ART["Typed Artifacts + 哈希 / 日志 / 审核"]
        P --> G["Quality Gates + Release"]
    end
    P --> GEN["① Model Generation<br/>ComfyUI / 外部模型"]
    GEN --> SRC["原始彩色 GLB"]
    SRC --> DF["② DFAM<br/>Analyze → Plan → Manufacture → Verify"]
    DF --> PART["制造零件 + 材料 / 装配信息"]
    PART --> SL["③ Slicing<br/>Bambu Studio"]
    SL --> REVIEW["切片质量检查 + 人工验收"]
    REVIEW --> G
    DF -. "不合格：修改方案或重新生成" .-> SRC
    SL -. "制造反馈" .-> DF
```

图中是**目标生产链路**；当前 v0.7 实际完成范围以第 2 节为准，不应把规划中的功能理解为已经可自动执行。

## 2. 当前实现到哪一步

| 能力 | 当前状态 |
|---|---|
| 项目、Run 快照、阶段状态、失败恢复、人工审核、Release、结构化日志 | **已实现** |
| Pipeline v3 DAG、类型化产物、文件哈希与可扩展质量门禁 | **已实现** |
| ComfyUI Workflow 注册、版本化、命名输入及环境预检 | **已实现** |
| DFAM 几何扫描：组件、面、边界/非流形边、退化面 | **已实现（Blender Worker）** |
| 通用制造风险筛查：目标尺寸、薄特征候选、采样厚度与悬垂 | **v0.7 新增，属近似检测** |
| 基于问题类型的制造策略建议与风险阻断 | **v0.7 新增；重建、加厚等算子未自动实现** |
| DFAM 规划与执行：安全策略判断、清理孤立顶点、重算法线、重新导出与复检 | **已实现基础能力** |
| 几何尺寸单位确认、壁厚、自交、悬垂、支撑可拆除性 | **未实现可靠的制造校验** |
| 语义拆件、复杂结构重设计、自动加厚、连接件、装配公差 | **未实现** |
| 角色特征分色、实际耗材映射、颜色重投影 | **未实现** |
| 完整自动化 Bambu 工程生成与切片质量反馈 | **未实现；当前打包/审核需要人工参与** |

**重要边界：** 当前 `topology_ok` 表示模型通过配置中的部分拓扑规则，**不代表**壁厚、支撑、色彩、外观或实际打印已合格。CI 使用测试替身验证流程，不能替代真实 Blender 和打印机验收。

实现说明：[通用 DFAM v0.7](docs/dfam-manufacturability-v0.7.md) · [DFAM v0.6](docs/dfam-v0.6.md) · [Pipeline v3](docs/pipeline-v3.md) · [ComfyUI Registry](docs/workflow-registry.md)

## 3. 快速开始（Windows / PowerShell）

### 3.1 安装与环境配置

需要 Python 3.10+。推荐使用独立的 Python 环境或 `pipx`，不要将 FDM CLI 装入 ComfyUI 的 Python 环境。

```powershell
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
py -3.12 -m pip install --user .
fdm --version
```

如果 `fdm` 尚未加入 `PATH`，可用 `py -3.12 -m fdm.cli --version` 检查安装。更新源码后重新安装即可。

在**自己选择的工作目录**初始化（无需固定在某个盘符）：

```powershell
mkdir D:\AI-3D
cd D:\AI-3D
fdm init
Copy-Item config.local.example.json config.local.json
```

在 `config.local.json` 配置实际软件路径：

```json
{
  "comfyui_url": "http://127.0.0.1:8188",
  "comfyui_dir": "D:/Apps/ComfyUI",
  "blender_exe": "D:/Apps/Blender/blender.exe",
  "bambu_studio_exe": "D:/Apps/Bambu Studio/bambu-studio.exe"
}
```

路径**仅为示例**，必须替换为真实位置。ComfyUI 服务需自行启动。检查配置：

```powershell
fdm doctor
fdm smoke --blender
```

`doctor` 和 `smoke` 是基础环境诊断，不代表 Pixal3D 或 DFAM 的真实模型验证通过。macOS/Linux 可使用 venv 或 pipx，具体见[运维文档](docs/maintenance.md)。

### 3.2 创建一个 DFAM 工程

以下使用通用 `demo/model` 项目，不绑定任何角色或造型：

```powershell
fdm new model --series demo
Copy-Item workflows/pipelines/manufacturability.v3.json projects/demo/model/pipeline.json
fdm new-run demo/model
```

复制上一步输出的真实 `RUN_ID`，将待检测的 GLB **副本**命名为 `source.glb`，再运行：

```powershell
fdm run demo/model --run <RUN_ID> --until generate
fdm import demo/model --run <RUN_ID> generate "D:/models/source.glb"
fdm approve demo/model --run <RUN_ID> generate --by owner --note "已审核源模型"
fdm resume demo/model --run <RUN_ID> --until verify --verbose
```

如果源模型为复杂、多组件或非流形结构，Planner 可能生成 `manual_required` 并阻断自动制造，这是**设计的安全行为**，不是应当强行绕过的错误。可在对应 Run 中查看：

```text
generate/source.glb
analyze/analysis.json
plan/manufacturing-plan.json
manufacture/model.glb
manufacture/execution.json
verify/scan.json
verify/verification.json
logs/
```

这些是各阶段**正常成功时可能出现**的产物，不表示每次运行都会全部生成。复杂模型应根据报告修订方案、手工旁路或创建新 Run；不得把拓扑通过当作可打印认证。

## 4. DFAM 应解决的是通用制造问题

不是为某个角色或某朵花单独写修复脚本，而是根据**问题类型和工艺约束**选择操作：

| 制造问题类型 | 推荐的通用处理策略（目标能力） |
|---|---|
| 漂浮碎片、无意义孤立组件 | 连通分量分析、语义判断、删除或合并；保留有意设计的多零件 |
| 薄壁、薄片、脆弱连接 | 厚度场检测、局部加厚、特征重建 |
| 大悬垂、复杂装饰、支撑难拆 | 重新选择朝向、结构简化、拆件、局部参数化重建 |
| 过细纹理及不稳定微小特征 | 基于喷嘴/层高/目标尺寸的特征筛选，保留关键外观 |
| 自交、开口、退化几何 | 有范围约束的网格修复；修复后重新校验 |
| 多色模型 | 语义分区、耗材色板映射、几何修改后颜色重投影 |
| 多零件装配 | 自动连接设计、公差测试、方向与装配可达性检查 |

**统一处理原则：** 先检测问题和目标尺寸 → 制定带约束的制造方案 → 选择通用几何操作 → 重新检测 → 切片验证。只有当模型特征明确、通用算子无法保持设计目标时，才引入受控的局部参数化重建；无法可靠完成时明确阻断。

这些是通用制造策略的**目标能力**，其中几何风险筛查与策略建议已在 v0.7 落地，自动加厚、拆件和重建仍未实现。接口和策略见[通用可制造性设计](docs/manufacturability.md)。

## 5. 工程与审核规则

```text
workspace/
├── workflows/          # 公共 Pipeline / ComfyUI Workflow Registry
├── profiles/           # 打印机、耗材配置
├── projects/
│   └── SERIES/MODEL/
│       ├── design.json
│       ├── references/
│       ├── pipeline.json
│       ├── runs/       # 每次实验，源文件/方案/产物/日志
│       └── releases/   # 经过审核、不可覆盖的版本
├── skills/fdm/
└── runtime/logs/
```

- **一个模型一个 Project**；同一模型的不同尝试作为独立 Run。
- **原始模型不覆盖**；修复模型、零件和颜色结果保留来源与版本。
- **Agent 不自行伪造审核**；人工审核与几何、切片门禁分开。
- **失败不能直接 approve**；检查日志、明确导入/重试，必要时建立新 Run。
- **不自动发送打印任务**；最终在 Bambu Studio 检查工艺和打印预览。
- **兼容旧项目**：默认新项目仍使用 Pipeline v2；v3 需显式复制并配置，历史 Run 不静默迁移。

常用命令：`fdm plan`、`fdm status`、`fdm run`、`fdm resume --retry`、`fdm import`、`fdm approve`、`fdm validate`、`fdm release`。完整命令与失败排查见下方文档。

## 6. 下一阶段优先级

1. **建立真正的制造诊断能力**：尺寸标定、壁厚/微特征、连通组件角色、自交、悬垂及支撑风险，并提供定位证据。
2. **实现通用制造方案及可复用算子**：保留、加厚、简化、拆件、局部重建、装配，而非固定两项清理操作。
3. **补齐语义分色及切片反馈**：以 Bambu Studio 实际打印结果为约束，闭环验证；保留必要的人工审核。

设计必须保持**角色无关、工艺约束驱动、可局部修复、可回退、质量不合格则拒绝交付**。

## 7. 技术文档

- [架构与历史兼容](docs/architecture.md) · [Pipeline v3](docs/pipeline-v3.md)
- [DFAM v0.6 执行细节](docs/dfam-v0.6.md) · [通用制造风险筛查 v0.7](docs/dfam-manufacturability-v0.7.md) · [通用可制造性设计](docs/manufacturability.md)
- [ComfyUI Workflow Registry](docs/workflow-registry.md) · [运行和故障排查](docs/maintenance.md)
- [版本变更记录](CHANGELOG.md)

开发及 CI：`python -m pip install -e .` → `python -m unittest discover -s tests -v` → `ruff check src tests`。GitHub CI 的测试不包含真实 Pixal3D、Blender 制造结果和物理打印。
