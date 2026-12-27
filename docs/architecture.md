# FDM CLI · 技术架构

**适用范围：本地 Workbench · Pipeline v3 与旧 v2 兼容**

本文定义系统边界、业务模块职责、阶段契约和执行约束，并标注当前实现与目标能力之间的差异。与使用操作相关的命令参见 [Quickstart](quickstart.md)；历史 v0.3 架构说明保存在 [history/architecture-v0.3.md](history/architecture-v0.3.md)。

## 1. 架构目标与范围

FDM CLI 面向 **AI 生成的三维视觉模型向 FDM 制造工程的转换**。系统需要解决的问题不是单纯获得一个 GLB，而是把其来源、制造修改、零件材料信息、切片证据及人工审核组织为一致、可复核的生产记录。

核心设计约束如下：

1. **业务能力与工具实现解耦**：Model Generation、DFAM、Slicing & Validation 是稳定的业务边界；ComfyUI、Blender 和 Bambu Studio 是可替换的外部执行引擎。
2. **分离三类质量判断**：视觉还原、几何制造可行性、切片与打印质量采用不同证据和验收条件，不能将文件格式或拓扑检查视为完整可打印性认证。
3. **固定执行输入与历史证据**：每次 Run 保存设计和 Pipeline 快照，阶段产物记录类型、路径与 SHA-256；修改输入或策略应使用新的 Run。
4. **执行失败时不隐式降级**：无法满足算子前置条件时停止；外部执行失败保留日志与结果；人工导入和审批通过显式命令进行。
5. **自动化不替代最终责任判断**：Agent 可以读取状态并提出下一步动作，但最终外观、颜色、支撑和成品质量仍需要真实检查。

**当前范围**：受限几何算子、显式材料分配、真实切片 G-code 基础审计与分段执行。自动语义拆件、局部重建、通用连接件设计、纹理分色和物理打印验收尚不属于已验证能力。

### Web UI · 表现层适配器

`fdm web` 提供仅监听本机的轻量级 HTTP 服务，负责项目/运行进度展示、报告与产物预览、项目参考图输入、显式新建 Run。制造方案为 `manual_required` 时，流程在项目内产出的修复候选 GLB 会被自动识别并渲染四视图，操作者只需确认是否加载；加载在当前 Run 内原地迭代：上一轮源模型与下游阶段产物归档到 Run 的 `repair-history/`，分析/方案阶段重置并自动重跑，不新建 Run，保留每次尝试的哈希与归档证据。页面的阶段关卡直接调用同一套 core 审核、导入与执行入口：人工阶段按声明的输出导入文件，待确认阶段在页面渲染当前产物（GLB 由本地 Blender 离线渲染并缓存，3MF 读取内嵌预览图）后由操作者显式确认，自动阶段在后台任务中执行并在关卡间自动续跑，停在下一人工或方案关卡。网页不会自动批准、发布或向打印机发起任务。它与 CLI 共享锁、快照、审核门禁和产物契约，不复制执行状态机，详见 [Web 工作台](web-ui.md)。

### Run 决策与执行

- `core/run_policy.py` 根据冻结的阶段图、清单和制造方案计算下一步。Web 会话、CLI 的 `fdm next` 和 Agent 使用同一套判断。页面轮询只检查审批字段等摘要信息，完成后提示执行校验。完整检查通过后，`fdm next` 才会建议发布。建议本身没有写权限。
- `core/run_service.py` 处理审批和后台续跑。普通续跑先记录 Run 清单摘要和下一关卡。Web 登记任务，工作线程取得工作空间写锁并重新核对摘要。排队期间 Run 已变化时终止任务，用户刷新后可以重新发起。返回忙碌冲突的请求不会刷新 Pipeline。
- `core/execution.py` 在锁内检查依赖、处理重试和调用适配器。只有符合条件的重试才会在此刷新配置。Web 每次执行至下一个方案或人工阶段，根据新的决策继续或停止。方案要求人工处理时停止，阶段状态没有变化时也停止。已确认的改色提案只执行一次 `recolor`。CLI 保留 `--until` 和 `--target` 的执行范围。
- 人工验收可在同一把锁内导入文本证据并显式批准。导入和批准分别保存，导入成功本身不代表审批通过。Web 与 CLI 都使用 `validators/gate.validate_run` 在锁内读取并校验当前清单，写入 `validation.json`。

## 2. 系统上下文与边界

![FDM CLI 分层架构](assets/system-architecture.svg)

架构分为三个逻辑区域：

| 区域 | 职责 | 不承担的职责 |
| --- | --- | --- |
| **控制层 · FDM CLI / Agent** | Pipeline DAG、任务状态、工作流注册、运行锁、产物契约、日志、质量门禁、版本发布；`fdm next` 输出建议 | 不直接生成几何或替用户完成审核 |
| **业务执行层** | Model Generation、DFAM Engine、Slicing & Validation，通过对应 Adapter 使用外部软件 | 不私自跳过上一阶段的契约和审核 |
| **Run 数据层** | 设计与工作流快照、模型和报告、SHA-256、执行记录及人工审批 | 不把历史审计报告当作当前文件的有效证据 |

外部依赖为 ComfyUI（图像/文本驱动的模型生成）、Blender（网格分析和几何运算）、Bambu Studio（工程配置与切片）。**Adapter 是工具调用边界，非第四类业务能力。**

### 2.1 主要代码组件

| 组件 | 代码位置 | 对外契约 / 职责 |
| --- | --- | --- |
| CLI | `src/fdm/cli.py`、`core/commands.py` | 解析命令、调用业务模块、返回状态/错误与诊断信息 |
| Workspace / Project | `core/locations.py`、`core/workspace.py`、`core/project.py` | 工作空间初始化、Project、Run、参考图与快照 |
| Pipeline / Execution | `core/pipeline.py`、`core/v3.py`、`core/execution.py` | Pipeline v3 校验、依赖拓扑顺序、执行状态和人工审核 |
| Runtime / Artifact | `core/runtime.py`、`core/artifact.py` | 运行锁、输入定位、不可变快照检查、文件哈希和安全路径 |
| ComfyUI | `adapters/comfyui/` | 工作流注册、输入节点绑定、任务提交/恢复、GLB 输出 |
| DFAM | `dfam/`、`adapters/dfam.py` | 制造风险分析、受限算子规划、Blender 修改与复检 |
| Parts / Materials | `parts/`、`adapters/parts.py` | 独立 Mesh 导出、零件 Manifest、显式材料映射 |
| Bambu + Slice Audit | `adapters/bambu/`、`slicing/` | 切片外部调用、逐盘 G-code 审计和切片证据关联 |
| Validator / Release | `validators/`、`core/release.py` | 阶段质量门禁、当前产物复核、最终人工审核与版本化交付 |
| Agent handoff | `core/agent_handoff.py` | 只读运行状态协议；不执行未审批的发布操作 |
| Geometry repair harness | `core/repair_harness.py` | AI 修复需求摘要、候选 GLB 的官方分析/方案模拟/保真检查、通过候选提升；不修改历史 Run、不批准 |

当前代码中制造业务逻辑由 DFAM 模块维护；外部软件调用通过 Adapter 隔离。新增制造能力应先定义制造策略、算子前置条件及后验验证，再考虑在 Blender Worker 中实现具体操作。

## 3. 业务模块与数据接口

### 3.1 Model Generation

**目标**：将参考图/多视图及工作流配置转为具有可追溯来源的三维视觉模型。

- 输入：Project 参考图、ComfyUI API Workflow、输入节点与输出节点契约；或人工提供的 GLB。
- 处理：注册工作流绑定参考图，提交 ComfyUI 任务，校验唯一输出并保存到 Run；支持独立人工导入路径。
- 输出：`generate/source.glb`，Typed Artifact 角色为 `source-mesh`。
- 质量界限：当前文件结构与节点返回检查不等于模型视觉还原通过。多视图一致性、细节还原和纹理质量尚需另行评估。

### 3.2 DFAM Engine

**目标**：识别三维视觉模型与 FDM 制造要求之间的差异，并在明确可控的范围内执行网格改造。

内部责任按 `Analyze → Plan → Manufacture → Verify` 分离：

| 子模块 | 输入 | 输出 | 核心约束 |
| --- | --- | --- | --- |
| Analyze | GLB、制造 Profile | `analysis.json` | 拓扑指标、连通壳、近似特征/悬垂风险；不能替代精确物理测量 |
| Plan | 源模型、分析报告、Operator Policy | `manufacturing-plan.json` | 白名单操作、有证据的 `no_change`，否则 `manual_required` |
| Manufacture | 已验证方案与源 GLB | `model.glb`、`execution.json` | 仅执行白名单内操作，不接受任意 AI 生成的 Blender 代码作为制造计划 |
| Verify | 制造前后的网格与执行记录 | `verification.json`、`scan.json` | 重导入并核对拓扑、尺寸效果、零件闭合与来源；仍需视觉复核 |

当前可执行的受限操作为 `solidify_open_sheet`（符合条件的整个开放薄片加厚）及 `split_disconnected`（已确认意图、拓扑合法的独立闭合组件拆分）。对于复杂局部重建、面级修改、悬浮装饰连接器设计，不能将 `plan` 的风险建议当作已实现的自动修复。

`parts` 阶段位于 DFAM 业务范围内：从验证后的独立 Mesh 对象导出零件 GLB，生成 `parts.json`，记录零件文件 SHA-256、材质与耗材映射。**现有材料映射依赖明确配置，不自动完成纹理量化或语义分色**；装配状态仍标记为待人工审核。

### 3.3 Slicing & Validation

**目标**：把制造结果转换为 Bambu Studio 工程，使用实际切片数据进行基础检查，并形成可复核的交付记录。

- `package`：人工创建并核对 Bambu `model.3mf`，新版制造证据路线同时要求 [`package-receipt.json`](package-receipt.md)，将上游散件与对象、盘、变换及配置耗材槽的核对结果绑定。
- `slice`：Bambu Studio Adapter 生成 `sliced.3mf`。
- `slice-audit`：独立读取 3MF 中的 G-code，按每盘实际正向挤出与 Z 高度统计打印层，输出 `slice-validation.json`。
- `review`：人工检查切片预览、颜色材料、支撑策略和预期成品，并留存 `review.md`。

重要约束：每次最终校验都重新读取**当前 Run 的切片 3MF**，复算审计结果并与当前零件清单及冻结策略核对；不能用旧报告验证新文件。此机制证明数据一致性和部分刀路性质，**不证明 AMS 专有指令的完整材料映射、支撑可拆性或实际打印成功**。

## 4. Pipeline v3 与阶段契约

推荐的 v3 制造模板是 `workflows/pipelines/operators.v3.json`，在 `fdm init` 后显式复制到项目的 `pipeline.json` 即可启用。没有项目 Pipeline 时，`recolor` 默认为 v3；`reconstruction`、`parametric`、`hybrid` 仍默认使用各自的 v2 模板。Pipeline v3 是有向无环依赖图（DAG）；阶段按 `depends_on` 的拓扑次序执行，不依赖 JSON 书写顺序。

| Stage | Adapter / 模式 | 前置产物 | 声明输出 | 执行门禁 |
| --- | --- | --- | --- | --- |
| `generate` | `manual` 或 `comfy` | 参考图、Workflow / GLB | `source.glb` | 人工确认或注册输出契约 |
| `analyze` | `dfam` | `source-mesh` | `analysis.json` | 源模型与分析格式 |
| `plan` | `dfam` | 源 GLB、分析报告 | `manufacturing-plan.json` | 白名单操作与策略 |
| `manufacture` | `dfam` | 源模型、分析与方案 | `model.glb`、`execution.json` | 源哈希、算子前置条件 |
| `verify` | `dfam` | 制造模型、执行记录、原分析 | `verification.json`、`scan.json` | 修改有效及几何复检 |
| `parts` | `parts` | 通过复检的制造模型 | `parts.json`、零件 GLB | 完整材料映射、文件哈希；可选自动纹理分色 |
| `package` | `manual` | 模型、零件及验证证据 | `model.3mf` | 人工 Bambu 工程审核 |
| `slice` | `bambu` | Bambu 3MF | `sliced.3mf` | 切片结构检查 |
| `slice-audit` | `slice-audit` | `sliced.3mf`、`parts.json` | `slice-validation.json` | 实际刀路证据 |
| `review` | `manual` | 切片工程及审计报告 | `review.md` | 最终人工确认 |

### 4.1 Typed Artifact 约定

`inputs` 使用上游阶段 ID 与 `role` 定位产物；`outputs` 声明路径、角色、格式和单位。Run 在阶段完成时保存实际产物记录及 SHA-256，并在后续读取和验证时检查来源。

以下契约直接对应现有模板中的模型生成/分析接口（节选）：

```json
{
  "generate": {
    "kind": "manual",
    "outputs": [
      {"path": "source.glb", "role": "source-mesh", "format": "glb", "units": "unitless"}
    ]
  },
  "analyze": {
    "kind": "dfam",
    "operation": "analyze",
    "depends_on": ["generate"],
    "inputs": [{"from_stage": "generate", "role": "source-mesh"}],
    "outputs": [
      {"path": "analysis.json", "role": "geometry-report", "format": "json", "units": "unitless"}
    ]
  }
}
```

`format=glb` 不代表已经有合适的实际尺寸。模型的单位与制造目标必须经 Profile/缩放规则解释，并在 Bambu 侧重新核对；不能把视觉模型的单位约定与物理毫米混为一谈。

### 4.2 Run 生命周期与人工审批

一个模型对应一个 Project；每次尝试生成独立 Run。`fdm new-run` 保存 `design.snapshot.json`、`pipeline.snapshot.json` 和阶段初始状态；注册式 ComfyUI Workflow 还会在相应阶段保存可复核的工作流输入。运行时检查快照哈希，避免执行过程中隐式修改既定流程。

CLI 和 Web 在同一工作空间写入锁内冻结 Pipeline 与参考素材。先在 `runs/.staging/` 完成快照和 Manifest，再在同一文件系统内重命名发表；列表不会读到半成品。Manifest 完成后，Session/历史更新失败不回滚 Run，Session 可从已提交的目录重新发现 Run。Web 轮询使用状态摘要，不替代 CLI 的 `validate` / `release` 深检。

阶段导入和失败输出归档同样先准备整目录，再记录可重放的提交意图，最后切换目录和 Manifest。中断时由后续写操作在锁内恢复。对于未确认外部任务，不会因本地状态恢复而自动重投任务。

| 状态 | 含义 | 下一步处理 |
| --- | --- | --- |
| `pending` | 依赖满足前尚未执行 | `fdm run` / `fdm resume` 按 DAG 调度 |
| `running` | 阶段执行中或外部任务待确认 | 根据引擎实际运行状态恢复；避免重复提交 |
| `awaiting_review` | 人工阶段等待产物与审批 | `fdm import`、`fdm approve` |
| `done` | 自动阶段完成并记录产物 | 进入依赖阶段；仍需最终 Release 校验 |
| `approved` | 显式人工确认完成 | 保存审批人、说明和审批时间 |
| `failed` | 执行或验证失败 | 排查日志，按允许方式重试/导入或创建新 Run |

`failed` 不能直接调用 `approve` 转为完成。对可恢复的失败阶段进行人工导入时，会标记人工覆盖，并继续通过对应的产物检查。**slice-audit 必须独立执行，不能通过手工导入报告代替**。

`fdm next` 只读 Run 状态，返回可执行、需人工处理或需排障的建议。它不会代替 `run`、`approve`、`validate` 或 `release`。

## 5. 项目与证据存储

下图展示默认布局。初始化工作空间时不建立项目目录。用户可在 Web 创建项目时为该项目指定独立目录，文件直接写入该目录。CLI 和 Web 通过 `core/locations.py` 读取本机 `~/.fdm/workbench.json` 中的关联，并继续识别旧版共用目录。项目 ID 仍为 `系列/项目`，工作流、设备配置和写锁始终属于工作空间。Web 请求和后台任务各自绑定工作空间，避免更改整个进程的当前目录。切换时会更新请求令牌，旧页面必须刷新后才能继续提交。

```text
workspace/
├── config.local.json
├── workflows/                           # Pipeline / ComfyUI 工作流
├── profiles/
└── projects/<series>/<model>/
    ├── design.json
    ├── AGENTS.md
    ├── references/original/
    ├── references/views/
    ├── pipeline.json
    ├── runs/<RUN_ID>/
    │   ├── manifest.json                # 阶段状态、产物及 SHA-256
    │   ├── design.snapshot.json
    │   ├── pipeline.snapshot.json
    │   ├── generate/
    │   ├── analyze/
    │   ├── plan/
    │   ├── manufacture/
    │   ├── verify/
    │   ├── parts/
    │   ├── package/
    │   ├── slice/
    │   ├── slice-audit/
    │   └── review/
    └── releases/<version>/
```

原始参考图与历史 Run 不应在生产流程中被覆盖。不同参数、模型权重或制造方案的实验以新 Run 区分；`fdm compare` 用于对比版本化产物与执行状态，不提供视觉相似度评分。

## 6. 质量门禁与验收范围

验证分三层，每层都不能替代下一层：

| 层次 | 当前可提供的证据 | 不能得出的结论 |
| --- | --- | --- |
| **Artifact / Pipeline** | 格式、文件哈希、角色、依赖、快照与来源 | 模型视觉正确或制造可行 |
| **DFAM / Slice** | 受限几何复检、材质映射完整性、当前 3MF 的逐盘刀路证据 | 任意复杂模型一定能打印，颜色/支撑一定正确 |
| **真实工作站与实物** | Windows ComfyUI、Blender、Bambu Studio 的实际结果及人工复核 | 在未执行前不能宣称已经完成 |

当前 CI 覆盖 Python 跨平台测试和受控 Blender 4.3.2 等版本的 GLB 回归；这些测试不足以证明复杂 AI 模型、真实多色纹理或 P3C 的打印效果。正式发布验收需要执行真实模型和真实切片的验证路径，并保存相关输入、GLB、3MF、日志和检查结论。

有关切片审计证据关联、允许的几何算子及已知限制，分别参见 [质量与发布](quality-gates.md)、[DFAM 算子](dfam-operators-v0.8.md) 与 [运维日志](maintenance.md)。

## 7. 扩展约束

增加引擎或制造算子时，需要维持以下设计约束：

1. **工具替换**：通过 Adapter 接入新 ComfyUI Workflow 或切片器，不修改业务层的阶段角色定义。
2. **几何操作**：新增算子必须定义适用范围、前置条件、参数约束、源模型保留策略和后验检查。不可把未经验证的 AI 生成脚本直接当成自动制造能力。
3. **质量检查**：报告必须与当前 Run 的实际产物、输入和策略对应；不允许仅凭人工填写的布尔结果通过发布。
4. **回归测试**：覆盖成功样件、拒绝不安全输入的反例、真实引擎版本兼容性。复杂模型的失败必须可定位到生成、制造或切片环节。

---

[返回 README](../README.md) · [Windows Quickstart](quickstart.md) · [Workflow Registry](workflow-registry.md) · [质量门禁](quality-gates.md)

## 增量执行与配色分支

- core/changes.py 按冻结流程的 depends_on、inputs 计算目标及其祖先、变化阶段及其后代。fdm impact 的 outside_graph_impact 只描述声明的图，不授权复用外部命令的隐式输入。旧 v2 按原有顺序解释。
- run 和 resume 的 --target 只执行目标所需的子图。--until 保留原来的拓扑前缀语义。目标模式遇到其他分支运行中、失败或提交不确定时暂停。目标模式下 --retry 只重试冻结配置，如需更新请先显式 refresh-pipeline。最终 review 仍依赖所有分支。
- 原地修复归档受影响的子图，保留其他分支的冻结配置。流程接线、Adapter 种类或输入输出结构变化时需新建 Run。
- [配色分支](recolor.md) 沿用 Run 的原子发表与幂等机制。更广泛的版本、对话与建模路线见[演进设计提案](agent-harness-design.md)。

### P0b 设计快照

core/versions.py 使用 manifest.json 的 SHA-256 标识一份设计快照。在工作空间写锁内核对预检摘要，将冻结证据和已完成阶段的产物复制到项目 versions/ 下的隐藏暂存目录，复核副本后原子重命名。versions/ 与 runs/、releases/ 相互独立。列表不展示暂存目录，重试不覆盖已保存文件。相同模型在不同 Run 中可能拥有不同清单摘要。

恢复时在锁内检查选中版本的修订号，校验副本后原子更新 session/session.json。历史事件是附加记录，读取状态以持久化指针为准。标准上色分支的 change_set 记录父 Run、基线、请求 ID、源工程摘要、保护范围及下游任务。沿用旧 Run schema，缺少选中版本的旧项目默认未选择，修订号从 0 开始。详见[使用说明](session.md)。

### P0c 项目对话

业务意图与执行路线分开。文字项目通过可选 text_kind 标记，艺术项目复用人工导入 GLB 的 operators 流程，工程项目可通过标准变径转接头模板建模。旧项目通过 route 识别。core/dialogue.py 供 CLI 和 Web 复用，锁内核对上下文和请求 ID 后原子替换对话文件。使用单个 JSON 文档简化本机短对话一致性，长对话全量读写和摘要计算仍有成本。

Web 写接口只接受用户消息。外部 Agent 通过 CLI 读取项目状态并回复，建议可引用冻结阶段和依赖影响。回复不会进入执行器或审批接口。明确区分对话内容、工作计划、人工审核与发布证据。

### 本地推理与单步确认

core/assistant.py 只允许结构化的 answer、clarify 和满足条件的 recolor。模型运行时不持有工作空间写锁。入库前检查配置与对话基线，执行前在写锁内复核最新建议、消息 ID、项目、活动 Run、快照修订号、清单摘要和标准模板。审批状态由服务端重新读取。常规执行器继续核对依赖字节、产物契约与阶段门禁。

确认端点不接收工具参数或命令。仅标准 recolor 中已审核的 source 和 color-plan 都满足条件时，才允许本次确认执行单个 recolor 阶段。阶段记录 confirmed_proposal，后台任务不继续切片。外部 Agent 的同类提案也受相同约束。重试仍需原有故障恢复通道。

### 命名区域改色

`regions.py` 用源 3MF 摘要绑定面序，按共享顶点索引构成的边扩选同槽区域。Web 预览按三角面展开独立顶点，点击面序只适用于该份源文件。导入和执行均解析区域方案，先复制原始耗材槽序列，再覆盖所选面。写出后回读整个槽序列，同时核对几何和其余包成员。切片复核和发布检查从已审核的源工程和方案重算预期结果，逐面比对并检查报告。

`fork-recolor --painted` 校验父版本的源工程、方案和上色结果后冻结新源工程。变更记录保留父产物路径及方案摘要。命名选区只是可选的编辑提示，读取时核对父方案，子版本执行只依赖自身冻结输入和新审批。对话预填只更新浏览器草稿。详见[局部改色](recolor.md#局部改色)。

### 参数化设计归档

`core/cad.py` 解析受限的毫米尺寸描述，预览不修改项目。创建版本时在写锁内重新读取父设计快照并核对参数，独立冻结 `design.snapshot.json`。仅工程类文字项目选择 `reducer.v3.json`。旧的 parametric 路线保留原有管线。

`adapters/cad` 仅调用包内 CadQuery 代码。原始对话和外部生成的脚本均不参与代码执行。cad 和 measure 必须分别执行，禁止手工替换结果。后者通过 `validators/dimensions.py` 独立回读两个导出文件。最终验收与证据包复验会重算测量报告并核对冻结设计和产物摘要。详见[操作说明与测量边界](cad.md)。

### 参考图候选与采用

`adapters/silhouette.py` 支持正面轮廓拉伸和多视图轮廓求交。适配器可在 v3 generate 阶段执行，也可在独立候选暂存目录执行。`core/candidates.py` 负责冻结所选图片和设计、校验已有 Run 或外部模型、按清单摘要原子保存。候选生成不移动活动 Run 指针。Agent 上下文包含候选来源、评估摘要及当前版本的选择记录。

`validators/appearance.py` 计算各方向轮廓 IoU 和差异图。局部修改仅支持本地生成的无材质网格。平滑四次后拒绝翻面或退化，导出并回读 GLB 后逐字节核对索引与受保护三角形的顶点坐标。轮廓分数和局部检查不能替代 DFAM。

显式采用候选时使用标准 operators.v3 流程，保留项目原有生成配置。重试与几何修复使用选中版本冻结的流程，避免切回另一引擎。原始模型、设计、参考图和候选清单在[冻结证据检查](candidates.md)中核对。若发生后续修复，首次修复记录保留原始模型摘要。


## 独立装配设计版本

[拆件与打印优化](assembly.md) 使用 assembly.v3.json 的 split → orient → review。core/assembly.py 校验父版本的类型化 GLB，冻结输入副本、来源摘要、方案和机型与耗材配置。新版本沿用 reconstruction 路由，独立记录父版本，不继承审批。重试使用本版本冻结的图。

adapters/assembly.py 调用 parts/assembly.py 做壳体提取、切割、配孔和导出后干涉检查，调用 parts/orientation.py 计算逐件放置矩阵与支撑估算。两个计算阶段禁止人工导入替换。validators/gate.py 在归档前复核放置、间隙和产物摘要。slicing/estimate.py 仅由 CLI 显式运行，使用隔离临时目录比较本机切片结果，不向制造流程写入回执。

## 第二轮可靠性优化 P5a

### 人工确认与依赖检查

网页检测到修复文件时，预览使用文件 SHA-256。确认请求同时声明该摘要和 Run 清单摘要。core/geometry_repair.py 的 confirm_repair 在工作空间写锁内重新读取候选和基线，核对暂存副本后调用标准审批逻辑。任一摘要不匹配时拒绝加载和续跑。直接上传 GLB 的兼容接口由请求本身提供文件内容。命令行修复仍停在待确认状态。

core/delivery_policy.py 的 check_completion 统一检查人工阶段的 approved 状态、确认人和说明，并检查需要独立完成的阶段。执行器复用产物、依赖检查、改色派生、装配来源、设计快照和发布校验都使用此规则。摘要轮询仍以清单状态为主，完整校验在实际操作时执行。

### 同一 Run 内的多阶段更新

core/run_update.py 处理原地修复与流程刷新。已有的单阶段导入和重试仍使用 core/stage_transactions.py。两类事务互斥。

1. 写锁内在 Run 隐藏目录准备新流程、工作流副本以及本次需要替换的阶段目录。准备失败时，原有文件保持原位。
2. 准备好新旧文件摘要、原清单摘要、目标清单和归档位置后，将暂存目录重命名为 .run-update。这是继续提交的决定点。
3. 将旧目录移至 repair-history 或 pipeline-history 的对应轮次，再将暂存内容移入原位，核验后保存清单。若清单已经写入，仅核对内容并收尾。
4. 下次 read_run 检测到 .run-update 时，先取得工作空间写锁，继续未完成的切换，再执行常规快照检查。内容被修改则停止并保留现场。恢复本身不会审批、启动外部引擎或提交打印。

这些保证针对本地文件系统上的进程中断，依赖同卷重命名和写锁。突然断电、硬盘损坏以及升级前已经损坏且没有日志的 Run 不在本次恢复保证范围内。强制终止进程后若遗留 runtime/fdm.lock，仍须先确认写入者与外部任务已停止，再按维护流程处理。不要手工清除 .run-update。

## 第二轮多色切片验证 P6

标准改色模板在冻结的审计配置中声明材料策略。执行器先依据源工程与已确认方案重新计算面色，再检查切片刀路。`slicing/recolor.py` 将上色工程、切片包内网格、对象用料元数据和 G-code 头关联到同一盘，复用组装交接模块中的机型与槽位解析。Web 在切片审计与人工验收阶段读取已记录的报告，最终校验和离线复验从文件重新计算。旧模板仍可分支和确认单步改色，未启用材料策略的历史结果保留原有含义。详见[单盘多色切片复核](recolor.md#单盘多色切片复核)。

## 第二轮运行诊断 P7

继续使用单个工作空间写锁。运行时记录持锁时间和冲突，执行器记录阶段失败及恢复类型，适配器分发层用单调时钟统计执行或续接耗时。外部子进程沿用原有进程日志。以上事件由同一诊断会话写入本地 JSONL，未引入新的数据库或后台服务。

`core/metrics.py` 按需从工作空间日志汇总数据，单独处理损坏或缺少计时的旧记录。诊断数据不参与审批、交付等级或离线复验。是否拆分项目写锁与引擎并发控制，需结合多个项目的冲突和持锁记录判断。详见[运行诊断](maintenance.md#运行诊断)。

## P8 装配试打记录

`core/assembly.py` 提供试打表和偏差报告入口。`slicing/estimate.py` 复用装配复验逻辑，估算结果增加装配清单与打印方案摘要。`slicing/trial.py` 根据每件实际打印的方向选择估算基准，比较耗材、时间、材料成本和销孔配合尺寸。生成表格和计算偏差时均复核现有 Run，无需再次启动切片器。

试打数据保存在 Run 之外。估算和实测表的摘要用于发现错用版本或后续变更，不能证明真实打印已完成。报告不进入发布证据，也不改变 `structural_archive` 等级。操作方法见[试打记录与偏差分析](assembly.md#试打记录与偏差分析)。

## P9 装配试打工作台

工作台通过本地 `POST /api/assembly-trial` 提交项目、Run、估算文件文本及可选实测表文本。接口沿用工作台的来源和令牌检查，请求上限 2 MiB。前端保留估算文件的 UTF-8 字节序标记和换行。CLI 和 Web 共用 `slicing/trial.py` 中的 `trial_bytes`，每次计算前复验装配产物，服务端不接受用户指定的估算文件路径。

表单在弹窗内维护。计算期间更换文件、修改输入或关闭窗口会使旧响应失效。实测表下载内容与送交计算的字节一致。人工记录和报告由用户下载保管，不进入 Run 清单、快照或发布门禁。
