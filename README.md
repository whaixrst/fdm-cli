# FDM CLI

**AI 驱动的 3D 打印模型生产工作台。**

**目标：** 把图片或文字需求转化为高质量、可制造、经过切片检查的多色 FDM 打印工程。FDM CLI 负责统一编排；ComfyUI、Blender 和 Bambu Studio 是底层执行工具。

## 一、当前进度

**当前开发版本：v1.1.0（P1+P2+P3 集成）。结论：编排底座已具备；DFAM 开始支持严格受限的实际几何修改，但三段式生产链路仍未全自动闭环。**

| 环节 | 已实现 | 未实现 / 当前缺口 |
|---|---|---|
| **FDM Core（编排）** | Project / Run、Pipeline v3、Typed Artifact、日志、哈希、审核、Release、失败控制 | 基于真实制造结果的多轮自动迭代 |
| **① Model Generation（生成模型）** | ComfyUI Workflow 注册、输入绑定、执行 Adapter | 新增注册式 ComfyUI → 固定 `source.glb` 的自动输出绑定与参考图快照；必须配置真实 Workflow 才能运行 |
| **P3 Agent 交接** | 新增 `fdm next` 只读状态协议，区分可执行、需人工审批及故障排查 | Agent 尚不能自行证明模型外观或打印质量；仍需人工与切片门禁 |
| **② DFAM（制造工程化）** | Blender 网格拓扑检测；按目标尺寸筛查薄特征、悬垂、采样厚度；风险分类与策略建议；保守清理、导出及复检 | **已新增：** 独立开放薄片的整体加厚、已确认多零件的连通壳拆分（需显式配置与复检）；**尚缺：** 任意局部加厚、结构重建、装配接口、语义分色及全面制造质量验证 |
| **P2 切片刀路审计** | 直接读取 Bambu 切片 3MF 内的 G-code，统计运动/挤出参数指令、层信息和工具号；生成带哈希的切片证据 | 仍无法凭此证明支撑可拆除、材料消耗准确或实际打印成功 |
| **P1 零件及耗材契约** | 从独立网格对象导出零件 GLB，生成带 SHA256 的 Parts Manifest，明确材料名到耗材 ID 的人工配置 | **没有**自动语义分区、零件连接器、颜色重投影；无法证明装配与外观已经合格 |
| **③ Slicing & Validation（切片验证）** | Bambu Studio CLI Adapter、基础 3MF 结构检查、人工审核 | 打印工程仍需人工准备；缺少真实切片质量和支撑/耗材反馈闭环 |

**当前通用模板的实际流程（仍需人工源模型和打包）：**

```text
人工导入 source.glb → Blender 检测 → 规则生成策略 → 保守清理 / 风险阻断
                    → 拓扑复检 → 人工准备 3MF → Bambu 切片 → 人工审核
```

**当前不能声称已实现：** 任意图片自动变成高质量打印模型、复杂几何自动修复、自动多色材料映射或真实打印成功率保证。检测结果 `topology_ok` / `manufacturing_screening_ok` 只代表通过已有的部分检查，不等于可打印认证。现有 CI 主要验证 Python 逻辑，真实 Blender、ComfyUI、Bambu Studio 和打印机仍需工作站验收。

## 二、整体架构

整个产品只有**三项生产能力**，由 **FDM CLI + AI Agent** 统一编排。不要把 Blender 操作、ComfyUI 节点或 CLI 命令当作独立的业务目标。

```mermaid
flowchart TB
    U["用户输入：图片 / 文字 / 打印约束"] --> G
    O["FDM CLI + AI Agent<br/>编排 · 产物 · 日志 · 审核 · 质量门禁"]
    O -. 调度 .-> G
    O -. 调度 .-> D
    O -. 调度 .-> S
    G["① Model Generation<br/>ComfyUI / 可替换生成器<br/>输出：source.glb"]
    D["② DFAM Engine<br/>分析 → 规划 → 制造操作 → 复检<br/>输出：零件 / 颜色 / 装配数据"]
    S["③ Slicing & Validation<br/>Bambu Studio<br/>输出：经审核的打印工程"]
    G --> D --> S
    D -. 源模型无法可靠修复 .-> G
    S -. 切片不合格 .-> D
```

| 业务模块 | 职责 | 输入 → 输出 | 主要实现位置 |
|---|---|---|---|
| **① Model Generation** | 将设计参考转为高保真三维视觉模型 | 参考图与设计要求 → 原始 GLB | `adapters/comfyui/`、Workflow Registry |
| **② DFAM Engine** | 把视觉模型转换为满足打印约束的制造零件；保留外观、处理结构、分色与装配 | GLB + 打印 Profile → 零件集合、制造方案、校验报告 | `dfam/`、Blender Headless |
| **③ Slicing & Validation** | 根据真实喷嘴、耗材、朝向、支撑与切片结果验证制造方案 | 制造零件 + 打印配置 → 打印工程与验证反馈 | `adapters/bambu/`、Quality Gate |
| **横向：FDM Core / Agent** | 决策编排、状态机、产物契约、可追溯性、失败回退与人工审核；不处理几何业务细节 | Stage / Artifact / Evidence | `core/`、`validators/`、`adapters/` |

**关键工程边界：**

- **模型生成 ≠ 模型可打印。** `source.glb` 是视觉模型，不直接视为制造交付。
- **DFAM 必须解决通用问题。** 薄片、悬垂、微小特征、薄壁、分件等是问题类型；不为某个角色或某朵花写专用生产线。
- **检测 ≠ 修复，修复 ≠ 验收。** 每次操作都应有位置、参数、前后指标和外观保真证据；不可靠就阻断并进入人工旁路。
- **保留原件，分阶段交付。** 一个模型一个 Project，每次实验一个 Run，经验证与审核的结果才可 Release。

**详细说明移出首页：** [快速开始](docs/quickstart.md) · [v0.8 几何算子](docs/dfam-operators-v0.8.md) · [下一阶段代码实施计划](docs/implementation-plan.md) · [通用 DFAM 设计](docs/manufacturability.md) · [Pipeline v3](docs/pipeline-v3.md) · [运维排查](docs/maintenance.md) · [更新记录](CHANGELOG.md)。
