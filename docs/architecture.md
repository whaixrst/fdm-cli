# FDM CLI 架构

这里讲的是当前代码如何组成、各模块负责什么，以及一份模型如何在模块之间传递。项目还在真实工作站验收阶段，文中的“支持”均指代码已有实现，不表示任意复杂模型都能自动打印成功。

![FDM CLI 分层架构](assets/system-architecture.svg)

## 从哪里开始理解

在 FDM CLI 里，三段是业务分工，十个 Stage 是执行步骤，两者不是同一级概念。

- **Model Generation** 负责拿到可用的三维视觉模型。
- **DFAM Engine** 检查制造问题，能安全修改就执行，并输出零件与材料信息。
- **Slicing & Validation** 把制造结果交给 Bambu Studio，读取真实切片刀路，再由人判断是否值得打印。

FDM CLI 控制这些步骤的顺序，保存每次输入、输出和审批。AI Agent 可以帮忙安排下一步，但不能绕过校验，也不会代签人工审核。

## 模块职责与代码位置

| 模块 | 代码入口 | 输入 | 输出 |
| --- | --- | --- | --- |
| **Workspace / Project** | `core/workspace.py`、`core/project.py` | 工作空间配置、设计文件、参考图 | Project 目录、独立 Run |
| **Pipeline / Execution** | `core/pipeline.py`、`core/v3.py`、`core/execution.py` | Pipeline DAG、Run 快照 | Stage 状态、可恢复的执行记录 |
| **ComfyUI Adapter** | `adapters/comfyui/` | API Workflow、参考图、输出节点 | `generate/source.glb` |
| **DFAM** | `dfam/`、`adapters/dfam.py` | GLB、制造 Profile、可执行 Plan | `analysis.json`、`model.glb`、复检报告 |
| **Parts / Materials** | `parts/`、`adapters/parts.py` | 制造模型、已声明耗材映射 | 独立零件 GLB、`parts.json` |
| **Bambu Adapter / Audit** | `adapters/bambu/`、`slicing/` | 3MF、Bambu 切片配置 | `sliced.3mf`、`slice-validation.json` |
| **Quality / Release** | `validators/`、`core/release.py` | 当前 Run 的模型、切片与证据 | 校验结果、已审批的 Release |
| **Agent handoff** | `core/agent_handoff.py` | Run 的阶段状态与质量结果 | `fdm next` JSON 建议 |

`Adapter` 只负责跟外部软件交互。制造策略留在 DFAM 中，运行状态留在 Core 中。不要让工具适配器决定是否跳过制造或人工审核。

## 实际执行的十个 Stage

| 阶段 | 执行者 | 主要产物 | 说明 |
| --- | --- | --- | --- |
| `generate` | ComfyUI / 人工 | `source.glb` | 视觉模型 |
| `analyze` | Blender | `analysis.json` | 拓扑与制造风险 |
| `plan` | DFAM | `manufacturing-plan.json` | 允许执行的操作；不合适则停止 |
| `manufacture` | Blender | `model.glb`、`execution.json` | 受限几何修改 |
| `verify` | Blender + DFAM | `verification.json` | 复检修改前后几何 |
| `parts` | Blender | `parts.json`、零件 GLB | 独立对象及明确耗材绑定 |
| `package` | **人工** | `model.3mf` | 当前需在 Bambu Studio 创建工程 |
| `slice` | Bambu Studio | `sliced.3mf` | 实际切片 |
| `slice-audit` | CLI | `slice-validation.json` | 读取刀路、检查层与挤出证据 |
| `review` | **人工** | `review.md` | 检查颜色、支撑、外观并记录结论 |

这个 Pipeline 不是必须一口气跑到底的脚本。执行会在人工节点等待；缺少合法操作、文件不符合契约或切片证据不一致时会失败。`fdm next` 只给出下一步建议，不自动批准。

## 工程目录怎么组织

一个模型一个 Project，多个模型放在一个 Workspace 下。同一个模型的每次尝试建立独立 Run。

```text
FDM-Workspace/
├── config.local.json                 # Blender / Bambu / ComfyUI 本地配置
├── workflows/                        # 可选 Pipeline 模板和注册工作流
├── profiles/                         # 打印/耗材配置
└── projects/
    └── series/model/
        ├── design.json               # 设计目标
        ├── AGENTS.md                 # 该模型的 Agent 说明
        ├── references/original/      # 原始输入
        ├── references/views/         # 生成或整理的四视图
        ├── pipeline.json             # 这个模型实际选择的 Pipeline
        ├── runs/
        │   └── <RUN_ID>/
        │       ├── manifest.json
        │       ├── pipeline.snapshot.json
        │       ├── generate/         # source.glb
        │       ├── analyze/          # analysis.json
        │       ├── plan/             # manufacturing-plan.json
        │       ├── manufacture/      # model.glb
        │       ├── verify/           # verification.json
        │       ├── parts/            # parts.json + parts/*.glb
        │       ├── package/          # model.3mf
        │       ├── slice/            # sliced.3mf
        │       ├── slice-audit/      # slice-validation.json
        │       └── review/           # review.md
        └── releases/                 # 校验并批准的版本
```

Run 一旦创建，会保存设计和 Pipeline 快照。调整参考图、参数或耗材映射后，应创建新的 Run。历史数据保留，方便对比失败与成功的差别。

## 产物与质量检查

每个 Stage 的输出都有明确格式、用途和文件哈希。`typed_artifacts` 把角色（比如 `source-mesh`、`slice-report`）与实际文件对应起来，后面的 Stage 不能随便拿另一份文件顶替。

几个重要边界：

- **视觉模型**：ComfyUI 生成的 GLB 可能有好看的贴图，但不一定闭合、足够厚或者方便拆支撑。
- **制造模型**：受限算子可以改薄片或拆独立壳。现在还做不了通用局部重建、装配连接器和语义分色。
- **切片报告**：CLI 会在最终验证时重新解析当前 3MF 的 G-code，并核对当前零件清单和审计策略，避免旧报告对应新产物。
- **人工验收**：颜色、复杂支撑、打印姿态和实物效果仍需要实际检查。审核是用户行为，不由 Agent 代签。

查看 [质量门禁说明](quality-gates.md) 和 [实际维护、诊断日志](maintenance.md)。

## 接入新工具时遵循什么

Model Generation 可以替换模型与 ComfyUI Workflow；DFAM 应增加通用制造算子和对应的前置条件、复检规则；Slicing Adapter 可以适配其他切片器。新增能力时仍要保留现有产物契约与历史 Run 的可核查性。

对复杂失败案例，先保存输入与日志，确定是生成、制造还是切片哪个阶段出了问题，再改对应模块。不要为了通过 CI 就放宽闭合检查或在 README 里声明已经解决。

[回到 README](../README.md) · [快速开始](quickstart.md) · [Agent / ComfyUI 工作流](p3-comfy-agent.md)
