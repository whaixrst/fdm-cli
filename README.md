# FDM CLI

**AI 3D 模型 → 多色 FDM 打印工程**的本地生产工作台。

将模型生成、制造改造和切片检查连接为可追踪的流程。FDM CLI 管理项目、每次运行、文件版本、质量门禁和人工审核；不负责替代 ComfyUI、Blender 或 Bambu Studio。

## 一、当前进度

**版本：v1.1.0 · 生产框架已实现 · 真实工作站端到端验收尚未完成**

| 环节 | 已实现 | 仍未实现 / 未验收 |
| :--- | :--- | :--- |
| **编排底座** | Project / Run、Pipeline v3、文件哈希、日志、失败恢复、审核与 Release；`fdm next` 提供 Agent 状态交接 | 根据制造反馈全自动迭代 |
| **① 模型生成** | 注册 ComfyUI Workflow，上传参考图，将指定输出绑定为 `source.glb` | 需要配置真实工作流；复杂角色生成质量未验证 |
| **② DFAM 制造** | Blender 网格分析；受限薄片加厚、已确认的独立组件拆分；复检与零件 GLB 导出 | 通用局部重建、自动装配连接件、语义分色、外观保真评分 |
| **③ 切片验证** | Bambu Studio 调用接口；读取切片 3MF 内的 G-code 并生成审计报告 | 3MF 打包仍需人工；支撑可拆性、耗材映射及真实打印质量未认证 |

**目前建议先做：** 已有 GLB → `analyze` → `plan`，检查制造风险与可执行操作。遇到 `manual_required` 应停止自动处理，不能绕过门禁。

**开始使用：** [Windows 快速开始](docs/quickstart.md) · [真实 ComfyUI 工作流接入](docs/p3-comfy-agent.md) · [详细命令](docs/fdm-workflow.md)

## 二、整体架构

生产流程只有三段，工具各司其职；**FDM CLI + AI Agent 位于横向编排层**，不把工具调用误认为制造质量已达标。

```mermaid
flowchart LR
    I["需求输入<br/>参考图 / 设计约束"]
    subgraph CORE["FDM CLI · Project / Run / Pipeline / Artifact / Gate / Agent"]
        direction LR
        G["① Model Generation<br/>ComfyUI<br/>source.glb"]
        D["② DFAM Engine<br/>Blender + Parts<br/>model.glb / parts.json"]
        S["③ Slicing & Validation<br/>Bambu Studio + Audit<br/>sliced.3mf / 报告"]
        G --> D --> S
    end
    I --> G
    S --> R["人工验收<br/>Release"]
```

| 业务模块 | 主要输入 | 职责与输出 |
| :--- | :--- | :--- |
| **① Model Generation** | 图片 / 设计约束 | 生成**视觉模型** `source.glb`；也允许人工导入已有 GLB |
| **② DFAM Engine** | `source.glb` + 制造 Profile | 检测 → 规划 → 受约束的几何修改 → 复检；生成候选制造模型及 `parts.json` |
| **③ Slicing & Validation** | 已审核零件 + 打印配置 | 切片、刀路审计与人工确认；最终产出 3MF / 验证报告 |

**设计边界：** Core 管编排与证据；DFAM 管通用制造算法；Adapter 管外部软件。源模型和每次 Run 保留，质量不合格则回到相应阶段，人工审核不能由 Agent 代签。已有 GLB 可以跳过模型生成阶段，从 DFAM 开始验证。

更多资料：[通用 DFAM 设计](docs/manufacturability.md) · [Pipeline v3](docs/pipeline-v3.md) · [开发与测试](docs/maintenance.md) · [变更记录](CHANGELOG.md)
