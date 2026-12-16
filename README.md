# FDM CLI

**从参考图到可打印工程：面向 AI 模型的 FDM 生产工作台**

将 **Model Generation → DFAM → Slicing & Validation** 三种业务能力组织为可追溯、可恢复、可人工介入的生产流程。FDM CLI 不取代 ComfyUI、Blender 或 Bambu Studio；它负责让这些工具以正确的顺序协作，并防止不可信结果被当作成品发布。

> **当前定位：工程集成与分段验收阶段。** 生产管线已经打通了主要数据接口，受限几何算子和质量门禁已有实现；高精度角色的自动修复、语义分色与真实打印质量还不能保证。建议先用已知正确的测试模型在工作站逐段验收。

## 一、当前进度

### 1.1 哪些能力已经实现

| 能力域 | 当前具备的能力 | 尚未完成 / 需要验证 |
| :--- | :--- | :--- |
| **FDM CLI / Agent** | Workspace、Project、Run、Pipeline v3 DAG、Typed Artifacts、哈希、日志、质量门禁、人工审核、Release；`fdm next` 提供只读状态交接 | 自动多轮制造策略迭代；Agent 不能代替用户完成审核 |
| **① Model Generation** | 注册版本化 ComfyUI API Workflow、快照参考图、提交任务，明确绑定输出节点的 `source.glb` | 未在你的真实 Pixal3D / 四视图工作流上完成质量验收；生成视觉模型不代表可制造 |
| **② DFAM Engine** | Blender 网格分析、风险筛查、受限开放薄片整体加厚、合法独立壳拆分、修改后复检 | 一般复杂模型的局部加厚/重建、语义拆件、装配连接器、视觉保真评估 |
| **② Parts / Materials** | 按现有独立 Mesh 导出零件 GLB、`parts.json`、显式材料→耗材映射及哈希校验 | 自动颜色重投影、真正的多色区域制造、零件装配验证 |
| **③ Slicing & Validation** | Bambu Studio Adapter、切片 3MF 结构检查、独立读取 G-code、报告及人工 Release 门禁 | 3MF 工程打包仍有人工步骤；不能自动验证支撑可拆性、打印强度及实物效果 |

**代码修复中的重点：** 当前质量校验会在最终验证阶段重新读取**正在交付的 3MF**，用该 Run 的耗材/零件清单和切片策略重新计算审计，而不是只相信已有 JSON 报告；同时完善逐盘真实挤出层统计和拆件闭合检查。详见 [质量门禁与验收范围](docs/quality-gates.md)。

### 1.2 如何判断“完成”

| 验收层次 | 关注点 | 当前结论 |
| :--- | :--- | :--- |
| **代码与 CI** | Python 单测、契约、GitHub Blender 样件 | 已有覆盖；不能代替实际工作站 |
| **单引擎实机验收** | Windows ComfyUI / Blender / Bambu 的真实安装、模型、版本 | **待 Windows 实机验收**；Blender 4.3.2 的受控 GLB 回归已通过 |
| **端到端生产验收** | 参考图 → GLB → 制造零件 → 3MF → 实际切片 | **待验收**；仍含人工步骤 |
| **打印成品验收** | 外观、颜色、尺寸、支撑、装配及实物质量 | **尚未达成通用自动化** |

> [!IMPORTANT]
> **通过 CI ≠ 通过真实制造验收。** 模型可能拓扑有效却不适合 FDM，也可能刀路有效却颜色不对、支撑难拆。任何已知的证据不一致都必须阻断发布。

## 二、整体架构与使用方法

### 2.1 核心设计思路

我们不是开发一个特定角色的“莲花修复脚本”，而是让不同模型共享一套**基于制造问题类型的能力**：薄片、细长结构、悬垂、开放网格、多零件、颜色与装配。

架构坚持三条边界：

1. **业务能力和执行工具分离。** Model Generation、DFAM、Slicing 是三项业务能力；ComfyUI、Blender、Bambu Studio 是可替换的执行工具（Adapter）。
2. **视觉正确、制造可行、打印合格分别判断。** 生成的 `source.glb` 是视觉模型；只有经过制造处理、复检、真实切片与人工审核，才能形成可交付工程。
3. **人工旁路是正常分支。** 无安全算子时返回 `manual_required`；保留原始数据和每次 Run，不以牺牲外观或跳过检查换取“流程成功”。

### 2.2 总体架构

```mermaid
flowchart LR
    IN["输入需求<br/>参考图 · 设计规格 · 打印约束"]:::input
    subgraph PIPELINE["FDM CLI · 生产管线"]
        direction LR
        GEN["① Model Generation<br/><b>ComfyUI / 手动导入</b><br/>高质量视觉模型"]:::generation
        DFAM["② DFAM Engine<br/><b>Blender + Parts</b><br/>分析 · 规划 · 修改 · 复检"]:::manufacturing
        SLICE["③ Slicing & Validation<br/><b>Bambu Studio + Audit</b><br/>切片 · 刀路审计"]:::slicing
        GEN -->|"source.glb"| DFAM
        DFAM -->|"model.glb + parts.json"| SLICE
    end
    REVIEW["人工确认<br/>Release"]:::release
    IN --> GEN
    SLICE -->|"sliced.3mf + report"| REVIEW

    classDef input fill:#F2F4F8,stroke:#8796A8,color:#23334A,stroke-width:1px
    classDef generation fill:#E9F3FF,stroke:#387BB5,color:#173B60,stroke-width:2px
    classDef manufacturing fill:#EBF6F3,stroke:#21886E,color:#174B40,stroke-width:2px
    classDef slicing fill:#FFF4E6,stroke:#BE8532,color:#634619,stroke-width:2px
    classDef release fill:#EEF0FF,stroke:#7569B7,color:#342E65,stroke-width:2px
    style PIPELINE fill:#FAFBFD,stroke:#A8B6C8,stroke-width:1px
```

**横向控制层：FDM CLI + AI Agent** 管理 Project / Run / Stage、配置快照、Artifact、日志、失败恢复与 Quality Gate；它并不直接生成模型、修改网格或执行打印。Agent 可以协助制定和执行方案，但不得越过质量门禁、替用户批准人工审核。

### 2.3 三项能力如何协作

| 模块 | 输入 | 主要处理 | 可追踪产物 |
| :--- | :--- | :--- | :--- |
| **① Model Generation** | 原始图片 / 多视图 / Workflow / Prompt | 运行注册的 ComfyUI 工作流，或人工导入 GLB | `generate/source.glb` |
| **② DFAM Engine** | `source.glb`、目标尺寸、打印 Profile | Analyze → Plan → Manufacture → Verify；再导出零件、绑定材料 | `analysis.json`、`manufacturing-plan.json`、`model.glb`、`parts.json` |
| **③ Slicing & Validation** | 零件集合、Bambu 3MF、喷嘴与耗材配置 | Package（当前人工）→ Slice → G-code Audit → Review | `sliced.3mf`、`slice-validation.json`、Release |

实际默认流水线比图上三段更细，按顺序有 **10 个 Stage**：

```text
generate → analyze → plan → manufacture → verify
         → parts → package → slice → slice-audit → review
```

`package` 与 `review` 当前是人工关卡。`generate` 可选人工 GLB 或已注册的 ComfyUI Workflow；DFAM 若无安全制造操作，就会停止在该阶段，而不是猜测如何改造。

### 2.4 工程目录与执行边界

```text
FDM-Workspace/                          # 一台工作站的统一空间
├── config.local.json                   # 本机引擎地址 / 路径
├── workflows/                          # 版本化 ComfyUI / Pipeline
├── profiles/                           # 打印机、耗材配置
└── projects/
    └── series/model/                   # 一个模型一个 Project
        ├── references/original/        # 原始图片，不覆盖
        ├── pipeline.json               # 此模型选择的生产流程
        ├── AGENTS.md                   # 模型级 Agent 规则
        ├── runs/<RUN_ID>/               # 每次实验独立 Run
        │   ├── manifest.json
        │   ├── pipeline.snapshot.json
        │   ├── analyze/ · plan/ · manufacture/ · ...
        │   └── logs/
        └── releases/v1.0/              # 人工审核通过后发布
```

**Project** 对应一个模型；**Run** 对应一次可重试的实验；**Stage** 对应独立生产步骤；**Artifact** 是带来源和 SHA256 的产物；**Release** 是不可覆盖的已审核交付。失败、修改参数或替换参考图时，优先创建新 Run，不直接改历史快照。

### 2.5 第一次使用：先用已有 GLB 走通 DFAM

这是推荐的**第一轮 Windows 实机联调**。安装 Python 3.10+，不要把 CLI 安装到 ComfyUI 自带的 Python 环境：

```powershell
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
py -3.12 -m pip install --user .

# 在你自己选择的目录创建工作空间
mkdir D:\FDM-Workspace
cd D:\FDM-Workspace
fdm init
Copy-Item config.local.example.json config.local.json
```

在 `config.local.json` 填写实际的 `blender_exe`、`bambu_studio_exe` 与 `comfyui_url`；路径只是本机配置，不写死在代码里。然后核查环境、建立工程：

```powershell
fdm doctor
fdm smoke --blender
fdm new demo --series testing
Copy-Item workflows/pipelines/operators.v3.json projects/testing/demo/pipeline.json

# 首先检查制造参数和材料映射，再固化 Pipeline 快照
fdm plan testing/demo
fdm new-run testing/demo
```

记录输出的真实 `RUN_ID`（例如 `20261216T...Z-xxxxxxxx`），导入已有 GLB 并只执行到 Plan：

```powershell
$RUN_ID = "替换为实际 Run ID"
fdm run testing/demo --run $RUN_ID --until generate
fdm import testing/demo --run $RUN_ID generate "D:/models/source.glb"
fdm approve testing/demo --run $RUN_ID generate --by owner --note "已检查源模型"
fdm resume testing/demo --run $RUN_ID --until plan --verbose
```

检查 `runs/<RUN_ID>/analyze/analysis.json` 和 `plan/manufacturing-plan.json`。如果 `decision=manual_required`，不要继续自动修改。只有计划明确可执行、且源模型符合算子前提时才考虑运行到 `verify`。

完整操作、如何接入四视图 Pixal3D、人工导入 Bambu 3MF 和恢复失败任务，见 **[Windows 使用指南](docs/quickstart.md)**。

### 2.6 最终验收应该看什么

按 **已知正确的简单多色样件 → 各引擎实机验收 → 真实复杂模型** 的顺序执行。至少检查：原始 GLB 外观、几何修复前后、独立零件是否闭合、材料与颜色分区、实际 Bambu 切片预览和支持材料是否可拆。高精度角色与复杂装饰是综合验收模型，不应拿它们替代基础质量门禁测试。

> [!NOTE]
> GitHub CI 已在 **Blender 4.3.2** 上复现并修复受控样件的 GLB 导出/回读接缝问题，新增同版本回归测试并通过；但复杂 AI GLB 与 Windows 实机仍需验收。**本机联调通过前，不建议用于正式生产发布。**

---

更多资料：[Workflow Registry](docs/workflow-registry.md) · [DFAM 通用策略](docs/manufacturability.md) · [质量门禁设计](docs/quality-gates.md) · [Pipeline v3](docs/pipeline-v3.md) · [维护与日志](docs/maintenance.md) · [CHANGELOG](CHANGELOG.md)
