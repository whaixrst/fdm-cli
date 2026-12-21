# fdm-cli 从制造工作流到对话式建模工作台

评审基线为 main 的 b2c73c2，安装版本 1.3.0。本文是设计提案。除“现状”和“实测”外，接口、目录及验收条件均为建议，尚未上线。路径默认相对 src/fdm/。

> 实施更新：下文现状与实测描述基线提交。工作区已实现逐盘运动检查、impact、--target 和标准配色分支。操作细节见[当前架构说明](architecture.md)及[配色指南](recolor.md)。P0b 已支持 v2/v3 设计快照、独立恢复和标准配色分支的变更记录，见[快照指南](session.md)。P0c 已开放三类入口和本地项目对话，支持外部 Agent 读写建议。可手动请求本机 Ollama 回复，显式确认后只执行已审核的单步上色。P1 已支持[命名区域改色](recolor.md#局部改色)。P2 首个模板支持[圆形变径转接头](cad.md)，可重建、复测和修改参数。P3 首轮支持[轮廓建模、候选比较与顶部平滑](candidates.md)。花花的真实生成和实物验收仍待验证。

## 一、架构判断

**优先让用户能在同一个模型上连续改两次，并能安全撤销第二次。** 选用已对齐参考图和单网格 Bambu 工程，把“换一组配色，保持几何”做通。此场景已有真实读写器和可独立复核的结果，能同时检验上下文、版本、依赖、人工确认和交付。先不依赖语义识别。把“只改眼睛”单独列为下一项验收，避免以全局换色冒充局部修改。

### 现状组件及调用关系

```mermaid
flowchart LR
  CLI[cli.py / core.commands] --> P[project / session]
  UI[Web 静态页面] --> W[web.server]
  W --> P
  W --> X[core.execution]
  CLI --> X
  P --> V[pipeline / v3]
  P --> R[(项目目录与 Run 快照)]
  X --> V
  X --> T[stage_transactions / artifact]
  T --> R
  X --> A[adapters.registry]
  A --> E[ComfyUI / Blender / Bambu / command]
  A --> D[DFAM / parts / recolor / slice-audit]
  X --> Q[结构检查与阶段质量规则]
  R --> H[run_view / agent_handoff]
  H --> W
  H --> CLI
  R --> G[validators.gate 与证据复核]
  G --> L[core.release]
```

| 领域 | 已有实现及代码依据 | 对下一步的约束 |
|---|---|---|
| 业务入口 | web/server.py 的 create_web_project 接受 reconstruction 和 recolor。web/static/workflow.js 的 workflowGroups 已有中文分组。CLI 另有 parametric、hybrid | 业务入口与内部 route 分开。现有上色属于已有模型编辑的子集。parametric.v2 中几何和网格仍为人工阶段 |
| 项目与会话 | core/project.py 的 create_run 用 .staging、快照、重命名和 request_id 创建 Run。core/session.py 支持历史、备注、切换、恢复和 JSON | --use 切换活动 Run，无法还原同一 Run 内任意一次修改。history.jsonl 可容忍尾部中断，不能单独承担关键决策持久化 |
| 计划与执行 | core/v3.py 的 stage_order、require_dependencies 支持依赖图、跨级角色及哈希检查，所有节点通向人工 review。core/execution.py 的 execute 顺序执行拓扑前缀，首个人工关卡会返回 | --until B 可能被无关的 A 阻塞。保留旧行为，另加按目标求祖先的执行选择器。不要重写 DAG |
| 重试与替换 | core/pipeline_refresh.py 的 _changed_stages 限制配置刷新。core/geometry_repair.py 的 submit_repaired_source 原地归档，按拓扑顺序后缀重置 | 拓扑后缀可能包含独立分支。修复路径逐目录归档，需单独验证中断恢复，不能直接推广到任意编辑 |
| 并发与进程 | execute 持有工作空间锁跨越外部调用。core/process.py 的 log_command 有超时、非零退出检查、日志轮转。agent_handoff 会识别不确定提交 | 慢任务会占用其他项目写入口。先保留串行保证，记录锁等待及占用，再做分项目并发。进程超时不能证明远端任务已停止 |
| Agent | core/agent_handoff.py 的 action_for_run、session --json、report --json、next 提供上下文和下一步 | 缺少带基线、修改范围、影响清单和幂等约束的写接口。外部客户端聊天不会自动成为项目记录 |
| 工具 | adapters/registry.py 注册八种执行 kind。manual 和 skip 由执行器处理 | 注册不保证安装、模型权重、许可或输入兼容。无专用 CAD、通用语义定位、装配设计 Adapter |
| 上色 | recolor.py 的 _load 限未切片、单 mesh、单 build item、2–8 个配置槽。project_views 按可见性和 RGB 距离投票。compile_paint 重写全部面的 paint_color，verify_paint 比对剔除该属性后的模型及其余成员 | 已有几何保护。缺少语义区域与非目标面原色保护。槽数是当前算法约束，不能据此推断 P3C 物理能力 |
| 质量与交付 | validators/geometry.py 拒绝空或退化 STL/3MF。execution.approve 仅允许 awaiting_review 且已导入、依赖满足、审核信息齐全。core/delivery_policy.py 和 validators/gate.py 区分结构归档与制造证据 | GLB 头及 meshes 检查、OBJ 行计数都不足以证明可制造。制造级非上色路线绑定 DFAM、Parts 与手工打包回执，新 CAD 路线需单独定义证据链 |

### 实测发现与风险排序

1. **交付语义优先。** 在安装包内对同一段字节分别调用 validators.geometry.has_extrusion 和 slicing.audit._plate。仅注释返回 False 和 0。单独的 G1 E-1、G1 X3 E0、G1 E1 均返回 True 和 0 次正向沉积移动。结构检查只识别 E 参数，独立审计还处理挤出模式、位移及层数。该差异不能推导出制造级发布已被绕过。建议抽出共享的运动解析器，按盘检查，保留更严格的制造层数要求。旧结构归档可读，标明缺少有效沉积证据。覆盖 M82/M83、G92、回抽、原地挤出、圆弧和仅一盘无效。
2. **多色证据存在明确边界。** adapters/recolor.py 的 _audit 会从冻结参考图重算面色，并明确写入 material_mapping_verified_from_toolpath=False。basic_toolpath_ok 只说明基础刀路检查结果。工作台应分列面色一致性、实际槽位确认、刀路结果、实机验证。无法推断槽位时保留未知，并要求真实工程复核。
3. **版本身份不能只用 Run ID。** 原地 repair 和 refresh 会改变同一 Run 的内容。用户在旧预览上提交修改时，即使 Run ID 一致也可能选错模型。所有新写请求绑定内容摘要，并在锁内复查。
4. **计划输入有隐式依赖。** V3 的 inputs 是好起点，但外部命令、工作空间配置、引用图和工具版本还可能影响结果。未声明完整读集的任务默认禁止跨版本复用。

## 二、目标架构与边界

```mermaid
flowchart TB
  U[三类业务入口 / 项目对话 / CLI] --> API[同一组项目查询与变更命令]
  AI[外部 Agent] --> API
  API --> C[能力探测与变更预检]
  C --> F[版本派生与任务选择]
  F --> X[现有 v3 执行器]
  X --> A[现有 Adapter 与新增专业 Adapter]
  A --> R[(Run 产物与执行记录)]
  R --> Q[独立验证]
  Q --> API
  Q --> H[人工复核与发布策略]
  H --> L[不可覆盖的交付包]
```

Agent 负责解释需求、提出计划和修订建议。Core 决定可用操作、作用范围、状态转换和证据是否充分。工具仅消费已解析的输入。先用版本化 CLI JSON，让 Web 调同一组 Python 函数。只有客户端确实需要工具发现或持续交互时，再把相同契约封装成 MCP。首版不引入模型 SDK、服务端数据库、常驻调度平台或任意脚本执行入口。

### 三类业务如何选择路线

| 用户目标 | 业务阶段 | 路线选择与停止条件 |
|---|---|---|
| 参考图建模 | 准备参考 → 生成候选 → 确认与编辑 → 打印准备 | 根据已探测引擎选择单图、多图或导入 GLB。现成自动模板走已注册四视图工作流。缺视图时允许换路线。候选独立保存，按轮廓、比例、姿态和可打印报告选择。仅在确有缺陷且获准时修复 |
| 已有模型编辑 | 导入检查 → 修改 → 差异确认 → 打印准备 | 先开放已支持的 Bambu 工程上色。其他格式先报告单位、拓扑、材质和可保真范围。多对象、多板、已有复杂面漆无法保留时阻止写回，列明影响，保留原件。STL/OBJ/GLB 需要独立导入与打包验证，STEP 进入 CAD 路线 |
| 文字描述建模 | 明确需求 → 建模 → 验证与修改 → 打印准备 | 艺术类可走概念图、直接建模或人工导入。工程类先确认单位、关键尺寸、公差与配合，再选已验证 CAD 工具。无可用工具时保存需求并显示缺项，禁止静默降级为生成式网格 |

用户可只交付预览、模型或 CAD 源文件。新建模阶段先通过现有结构归档和人工 review 保存设计结果。需要打印时派生制造 Run，明确引用经确认的模型。禁止通过 skip 省掉制造证据。业务类型是项目元数据，执行路线属于具体 Run，避免将三类入口硬编码成三套执行器。

### 领域模型和落盘

```mermaid
classDiagram
  Project "1" *-- "1" Session
  Session "1" o-- "*" ChangeSet
  Project "1" *-- "*" Run
  Run "1" *-- "*" Task
  Task "1" *-- "*" Execution
  Execution "1" --> "*" Artifact
  Artifact "*" -- "*" ValidationReport
  Project "1" *-- "*" Version
  Version "1" --> "*" Artifact
  ChangeSet "*" --> "1" Version : base
  ChangeSet "1" --> "0..1" Run : candidate
```

| 对象 | 持久化策略 |
|---|---|
| Project / Session | 继续使用 design.json、session/session.json、history.jsonl。新增 session/messages.jsonl，记录用户原文、Agent 回复、引用版本、变更 ID 和确认决定。只保存项目相关对话，不收集外部客户端全部记录 |
| Task / Execution | Task 复用阶段定义。每次尝试增加 attempt_id、输入摘要、工具版本、起止时间、退出码、日志位置和外部任务引用。任务失败保留失败证据 |
| Artifact / ValidationReport | 延续 typed_artifacts。报告绑定被检文件摘要、检查器版本、策略和 Profile 摘要。保留原始测量值、单位、阈值及适用范围 |
| Version | 版本是不可变清单，包含父版本、来源 Run、设计与流程快照、选中产物及其哈希、报告、需求和变更引用。首版将必要文件复制到 versions/<id>/，校验后原子发表。禁止用指向可变 Run 的路径或可写硬链接冒充快照 |
| ChangeSet | changes/<id>.json 存基线、目标、保护条件、影响清单、请求摘要及候选 Run。对话仅引用该记录。已发表的 Run 内也保存变更 ID，崩溃时据此重建关联 |

活动 Run 表示正在做的实验，选中版本表示用户接受的设计，Release 表示已交付快照。切换实验不修改已接受设计。退回旧版本先复核快照，再切换选中指针并追加历史。继续编辑从该版本派生，旧的发布包继续存在。当前设备或耗材变化时旧切片只供追溯。

### 建议新增接口

| 模块与入口 | 输入和确定行为 |
|---|---|
| core/capabilities.py · probe | 按操作列出接受格式、限制、依赖与版本、许可核对状态、实测样例和不可用原因。区分已注册、环境可用、样例通过、目标设备通过 |
| core/changes.py · preview_change | 只读。解析基线、操作白名单、目标和保护条件，返回 reuse、rerun、blocked、requires_human 及逐项原因。缺目标、存在歧义或能力未验证时明确阻断 |
| core/versions.py · fork_run | 锁内复查基线和计划摘要，使用 create_run 的暂存发布机制，但从冻结版本取输入，禁止默读最新 design.json 替换旧基线。相同请求 ID 和内容返回同一结果，内容不同报冲突 |
| core/execution.py · execute_targets | 新模式仅选择目标及未满足的祖先，保持现有依赖、关卡与审计。提取单阶段执行函数供旧命令复用。外部提交结果未知时只查原任务。保留 --until 语义 |
| core/versions.py · accept / restore | 显式人工确认候选或切回已存在版本。审批、发布、实际打印分别处理。外部 Agent 只能提交计划和允许的执行请求 |
| core/commands.py、web/server.py | 注册相同查询和修改操作。新 JSON 响应包含 schema、request_id、base_version、run_id、状态、原因、产物和下一步。保留原 CLI 人类可读输出 |

示例为未来协议。目标来自用户已经确认的面集。若当前仅能全局投影，预检必须拒绝执行局部换色。

```json
{
  "schema": "fdm.change.v1",
  "request_id": "edit-0042",
  "base_version": "v7",
  "operation": "paint_region",
  "target": {"region_id": "eyes", "slot": 3},
  "preserve": ["geometry", "topology", "outside_paint", "project_settings"]
}
```

```mermaid
sequenceDiagram
  actor User as 用户
  participant Agent as 对话或 CLI
  participant Core as 项目核心
  participant Tool as 上色工具
  participant QA as 独立检查
  User->>Agent: 仅把眼睛改成黄色
  Agent->>Core: 引用 v7 和目标面集预检
  alt 面集未确认或耗材缺失
    Core-->>User: 展示待确认范围或缺失槽位，停止执行
  else 范围明确且能力可用
    Core-->>User: 预览修改范围与失效结果
    User->>Core: 确认范围
    Core->>Core: 复核基线，派生候选 Run
    Core->>Tool: 只写目标面集
    Tool->>QA: 原工程、候选工程和目标面集
    QA-->>Core: 几何、非目标面、配置差异
    Core-->>User: 展示差异和阻断原因
    User->>Core: 接受合格候选或保留 v7
  end
```

### 状态、依赖与恢复

下图描述新增变更单，旧 Stage 枚举保持原样。用户接受设计后仍需走独立的制造验证和最终审核。

```mermaid
stateDiagram-v2
  [*] --> Proposed
  Proposed --> Blocked : 范围不清或能力缺失
  Blocked --> Proposed : 补充输入
  Proposed --> Ready : 预检通过
  Ready --> Running : 基线一致
  Ready --> Blocked : 基线已变
  Running --> Uncertain : 外部回执未知
  Uncertain --> Running : 找回同一任务
  Running --> Failed : 执行或验证失败
  Failed --> Ready : 排障后重新预检
  Running --> Reviewing : 差异检查通过
  Reviewing --> Accepted : 用户确认
  Reviewing --> Rejected : 拒绝候选
  Accepted --> [*]
  Rejected --> [*]
```

1. 以 depends_on 构建控制依赖，以 inputs 和额外声明的引用图、参数、工具、Profile 构建数据依赖。从目标反查祖先决定执行范围，从变更正向遍历消费者决定失效范围。先保守处理缺失读集。控制依赖仍必须满足。
2. 复用键包含操作与配置、实际消费的输入哈希、工具版本、策略版本和相关 Profile。初期只复用已核验的原始输入及白名单只读分析。复制后重验字节和类型。人工输入按现有 import 重新确认，不能复制 approved 或伪造 done。制造策略要求独立执行的阶段继续执行。
3. 纯换色若要复用几何报告，必须先有独立的几何指纹，覆盖坐标、拓扑、单位、对象变换和实例关系。整包哈希变化时不能直接沿用整包报告。当前 recolor 路线没有独立 DFAM 阶段，不应展示虚构的复用收益。
4. 事务边界沿用 workspace 锁和 stage_transactions。先保证编辑和切换版本串行。测试双客户端同时提交、崩溃后重放、基线已变化、锁内二次检查。未来拆锁时先落盘执行占用标识，再在锁外运行工具，按 attempt_id 核对回写，另行限制 GPU 和切片进程并发。

| 修改 | 可保留 | 必须重算或重审 |
|---|---|---|
| 仅改配色 | 源工程和未变参考资料 | 颜色计划、面漆、几何不变性、耗材、切片、审计、最终审核 |
| 仅改眼睛 | 已绑定几何指纹的面集、其他区域原色 | 目标面及越界检查，随后同上。无可靠面集时暂停 |
| 转接头孔径改变 | 原始需求和不相关外观资料 | 参数模型、实际孔径、壁厚、配合、导出、切片及审核 |
| 仅改支撑 | 源几何和不受设置影响的面色 | 工程配置、相关回执、切片、审计、时间及成本 |
| 人工替换 GLB | 原版本和独立参考资料 | 导入检查、所有依赖该几何的报告及下游产物，旧面号绑定失效 |

## 三、专业能力和质量门槛

- **上色**。区分纹理、顶点色、面色、语义面集和耗材槽。先拆开区域识别和槽位分配。保留投票结果、冲突图、未覆盖面积和人工修订。第一版支持人工圈选确认，随后评估自动分割。现有 _audit 从参考图重算面色，新增局部编辑必须引入版本化规则，独立重放“基线面色 + 已确认面集 + 覆盖表”，不能取消重算。遇到不支持的原生面漆编码先拒绝。细分另设显式操作，输出双向表面偏差、边界、体积与拓扑差异。
- **工程建模**。以空气净化器转接头比较 CadQuery、OpenSCAD、FreeCAD 的实际安装、许可、无界面重建、源文件保存、STEP 交换及尺寸复测。先选一个实测满足需求的后端。参数需明确内外径、插入深度、壁厚、单位、公差和配合对象。独立回读实体及导出网格，不能复述输入参数当实测。先交付设计归档，制造级增加 CAD 来源、尺寸报告、工程绑定、切片与审核策略后再开放。
- **参考图与局部几何**。按任务探测可用工作流、权重、资源和许可。原始引用和生成视图分开记录。多候选比较同一相机下的轮廓、关键点、比例及背面不确定区域。AI 只给视觉意见。局部修改绑定坐标系和保护区，验证非目标区表面偏差，无法定位时要求标注。禁止自动整模重建。
- **拆件与装配**。先验证独立壳体、分件坐标、插销与孔的配对和装配干涉。语义拆件单独评估。输出装配图、分件清单、间隙测量和试配记录。现有 Parts 导出不能证明装配可行。
- **打印配置**。沿用 profiles/printers 和 profiles/filaments。p3c.example.json 中 physical_tool_count 为空、profile_verified 为 false。冻结真实喷嘴、成型空间、打印头、槽位、耗材和切片配置。设备能力未核对时只展示设计结果和待核对项。成本区分模型、支撑、冲刷耗材和时间，记录切片器来源，缺失值显示未知。

所有报告显式标注通过、失败、未检查或不适用。必检项未检查时阻断对应交付。确定性检查包括有效三角面、非流形、退化、自交、碎片、壁厚、尺寸、干涉和刀路。近似筛查需披露采样与误差。视觉意见和人工验收独立展示，不得覆盖确定性失败。

### Web 工作台

保留现有中文分组和真实预览。首页按三类意图创建项目并展示历史。项目顶部同时显示已接受版本、当前候选和交付状态。左侧展示业务阶段及输入输出，中间对照原件、候选、面色和差异，右侧显示对话、范围、阻断原因和下一步。技术日志按需展开。预览图、真实可交互模型、切片器截图分别标识。上传替换、人工处理后回导、历史恢复统一经过变更预检。无执行百分比时展示已完成任务和当前动作。

## 四、实施顺序和验收

| 批次 | 修改位置与可验收成果 |
|---|---|
| P0a 校验与只读预检 | validators/geometry.py、slicing/audit.py、core/v3.py、新增 core/changes.py。增加反例和分叉图测试。验证 A、B 独立且汇入 review 时，修改 B 不使 A 失效，预检不写项目 |
| P0b 可撤销配色 | core/project.py、session.py、execution.py、新增 versions.py、commands.py、web/server.py。完成两次换色、一次回退、进程重启、同请求重放和双客户端冲突。用 Adapter 调用记录证明未调用建模引擎 |
| P0c 统一入口 | web/static/index.html、workflow.js、app.js、core/agent_handoff.py。三入口可保存需求，显示真实可用操作。未配置 CAD 时明确暂停。外部 Agent 与 Web 看到同一版本和计划 |
| P1 已有模型编辑 | recolor.py、adapters/recolor.py、web/paint_preview.py。先验证非目标面原色、再扩大输入范围。真实 Bambu 重开及切片是独立验收 |
| P2 参数化建模 | 新增 adapters/cad/、尺寸检查器、v3 模板，按需扩展 delivery_policy 和 gate。交付可重建源文件、两次尺寸实测及失败反例 |
| P3 参考图与 P4 装配 | 扩展 workflow 注册、候选选择、保护区验证、parts 和 slicing。分别以花花还原、莲花试配及成本对比验收 |

**兼容策略**。保留 v2、v3、现有 Run schema、旧 CLI 和 engine.py 导出。缺少扩展记录时以只读旧项目打开，用户首次编辑时显式生成基线快照。已丢失或无法验证的历史产物不得补造。旧修复功能保留，新增版本通过独立目录隔离。新操作使用明确的新契约，旧执行器遇到不支持的能力时拒绝。关闭新入口后原项目仍可读取。每批同步 README、AGENTS、架构和使用说明，仅公布已验收能力。

### 十项验收清单

| 场景 | 通过标准 | 本次证据 |
|---|---|---|
| 熊猫花花 | 冻结参考、候选多角度对比、人工外观确认、多色工程及切片 | 真实生成未执行 |
| 艾斯奥特曼上色 | 原件不变、目标面正确、非目标面无变化、工程复开 | 仅合成上色测试，真模未执行 |
| 空气净化器转接头 | 两组参数重建，关键尺寸独立实测在约定公差内 | 未执行 |
| 花花抱莲花 | 拆件可装配、无意外干涉、各件独立切片和试配 | 未执行 |
| 项目恢复 | 重启后版本、对话、待处理任务与日志一致 | 有 Session 测试，完整对话待实现 |
| 局部修改 | 记录实际工具调用集合，保护区差异符合约束 | 增量闭环未执行 |
| 失败恢复 | 归档失败输出、保留日志、不重复提交未知任务 | 有事务和恢复测试，真实外部中断待验 |
| 人工旁路 | 保留来源、重验输入、失效正确，不能替代独立审计 | 有导入及审批测试，跨版本待验 |
| 版本回退 | 恢复旧模型、参数、配置及报告摘要，不覆盖新版本 | 有 Run 切换，通用版本回退待实现 |
| 多色 3MF | 记录 Bambu 版本、对象、板、面色、槽位、切片预览及逐盘结果 | 未执行真实 Bambu 或 P3C 验收 |

## 五、本次验证记录

在临时 Python 3.12 环境安装本地包及 recolor 可选依赖。fdm --version 返回 1.3.0，fdm --help 正常。python -m unittest discover -s tests -v 共 180 项，175 通过，5 项真实 Blender 测试因环境缺失跳过。node --test tests/workflow.test.cjs 三项通过。首次仅以相对 PYTHONPATH 指向源码，切换工作目录的子进程无法导入 fdm，安装后全量复跑解决。以上是现有代码基线，未验证拟议功能、真实 GPU 工作流、外部 Agent 客户端、Bambu Studio 或实体打印。
