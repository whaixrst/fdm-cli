# FDM Workbench · 本地网页工作台

适用范围：本地 FDM Workbench。本工作台是 FDM CLI 的**本地表现层**，与 CLI 共用 Project、Session、Run 和 Artifact，不另建制造引擎或执行状态机。

## 启动

安装后在任意目录执行：

```powershell
fdm web
```

默认打开 **http://127.0.0.1:8765/**。也可以使用 `fdm web --port 8766` 或 `fdm web --no-open`。按 Ctrl+C 关闭服务。

网页仅运行在本机，使用 Python 标准库，不需要 Docker、Node.js 或第三方 CDN；交互式 3D 查看器使用随包分发的离线 three.js 打包文件。不能仅双击 `index.html`：浏览器的 `file://` 模式无法安全地读取工程目录及接收图片上传，因此需要轻量级 Loopback HTTP 服务。

## 目录设置

首次打开时填写本机绝对路径。工作空间保存工作流、设备配置和运行日志，建议使用用户主目录下的 `FDM-Workspace`。新目录或空目录会自动初始化。打开已有工作空间时保留原有配置。

项目根目录保存 `系列/项目/design.json`、素材和 Run。留空沿用该工作空间的设置，首次默认使用工作空间下的 `projects`。也可以指定工作空间外的独立目录，例如 `D:\FDM-Projects`。要恢复默认布局，填入工作空间下 `projects` 的完整路径。切换不会迁移或删除任何项目。只打开可信的本机工作空间和项目。

目录设置保存在用户主目录的 `.fdm/workbench.json`。在工作空间或已关联的项目目录内启动时优先使用所在工作空间，其他位置启动时恢复上次保存的选择。普通 CLI 项目命令仍需在相应的工作空间或项目目录内执行。切换前请等待后台任务结束，切换后刷新其他已打开的标签页。

## 从首页开始制作

- **图片建模**可直接导入 GLB，也可在「生成与比较候选模型」中[生成单图和多视图草模](candidates.md)，核对差异后再创建版本。选择 ComfyUI 四视图模式前，请注册与内置模板匹配的 `pixal3d@1.0.0`（输出节点 372）。已有自定义工作空间配置可选择「使用工作空间流程」。
- **[局部改色](recolor.md#局部改色)**可跳过参考图。导入完整整面涂装的 3MF，选择并命名区域，在对话中输入「把正面改为槽 2」或直接选槽。导入方案后预览实际配色，再人工确认。
- **按图上色**请先安装上色依赖。上传对齐的透明参考图，点击「新建版本」，导入未切片的单网格 3MF，确认工程后再配置参考色、耗材槽、各视图投影框及未确定面的处理策略。网页生成方案后仍须人工确认。上色工程预览按整面涂装读取耗材色，仅展示网格局部坐标，不代表切片或实物颜色。
- 项目名称支持中文。目录名留空时自动生成。新建项目不启动任务，创建版本时才会固定参考图和流程。
- 建模主界面展示准备素材、生成模型、优化模型、配色与组装、切片验收。上色展示导入模型、配置颜色、模型上色、切片验收。展开执行明细可查看单个步骤。默认跟随当前操作，查看其他步骤时点击「返回当前步骤」恢复跟随。
- 旧项目保留原快照和执行能力。未声明输出文件的旧版人工步骤仍需使用命令行处理。

## 指着模型提出修改

支持的版本会在项目顶部显示三维模型和项目对话。选择特征或点选三角面，也可以用画笔、套索圈选可见面，旋转后继续添加。使用「减选」「撤销」或「清空」调整范围。按「定位」聚焦选区，消息中的「回看」可打开原版本的选区。测距为预览三角网格上两点的直线距离，外部网格保留模型单位。

| 版本 | 可以试着说 | 应用后的结果 |
| --- | --- | --- |
| 标准圆形变径转接头 | 点 B 端内壁后说「直径增加0.3毫米」 | 按当前参数生成新版本，检查 STEP 和 STL。壁厚不变，外径和过渡段联动 |
| 标准改色流程中已审核的单网格整面涂装 3MF | 圈选后说「这里改成蓝色」，也可点已有耗材色块 | 人工核对源与配色方案并签名确认后，新建分支上色，复核未选区域，停止在切片前 |
| 手动导入的静态单网格 GLB，可带内嵌贴图 | 套索圈选后说「这里平滑一点」或「这里沿法线外移1%」 | 仅移动选区内部顶点，回读并核对保护面，新版本等待人工复核 |

转接头主视窗按冻结尺寸绘制交互模型，实际导出文件仍从阶段详情查看。网格需要 reference 依赖，改色需要 recolor 依赖，工程建模需要 cad 依赖。网格与改色视窗最多支持 30 万面。未涂装、细分面色和有材质网格不适用对应局部编辑。平滑需沿用同一手动建模流程、项目设计和参考素材。

发送带选区的消息后，工作台尝试按本地规则生成预览。可按「原版」「候选」「差异」在同一视角核对，再决定是否新建版本。已完成编辑的子版本可用「对比上版」回看变化。版本或最新需求变化时，请重新选择。高级操作、导出文件与原阶段审批仍在下方。上述操作不会发布或下发打印。

配置本地模型后，可手动请求模型分析需求。模型只接收文字、当前参数与选区摘要，不接收网格文件。它可以建议一条受支持的修改，通过「预览建议」查看。模型回复不授权执行。未配置模型也可直接使用表中的受限指令。

## 操作界面与数据来源

| 页面区域 | 功能 | 真实数据 |
| --- | --- | --- |
| 项目侧边栏 | 选择花花、艾斯、萌可等模型 | `projects/*/*/design.json` |
| Run 工具栏 | 查看当前 Run，切换历史 Run，显式新建版本 | `session/session.json`、`runs/` |
| 全流程进度 | 完整 Stage 清单、当前阶段、状态和完成比例 | 当前 Run 的 `pipeline.snapshot.json` 与 `manifest.json` |
| 阶段详情 | 产物文件、页面内交互式 3D 预览与四视图回退、分析概要与制造筛查指标、制造方案与证据、阻断原因、报告文本；人工阶段导入、待确认阶段确认、失败重试、最终校验与发布 | Run 的已登记 Artifact、`analysis.json`、`manufacturing-plan.json`、Run Manifest 与 Pipeline 快照、`runtime/previews/` 缓存 |
| 参考素材 | 上传项目待用图片、只读预览当前 Run 的冻结图片 | 项目 `references/`、Run `inputs/` 与 Manifest |
| 最近日志 | 读取已保存的执行事件 | `runs/<RUN_ID>/logs/cli-*.jsonl` |

执行明细来自当前快照。默认新版建模包含 10 步，旧版 8 步，上色 6 步。新版建模的素材准备对应版本输入快照。

### 阶段结果

| Stage | 页面内容 |
| --- | --- |
| generate | `source.glb`、生成错误；图片在独立参考素材面板 |
| source / color-plan / recolor | Recolor 源工程、人工配准和耗材方案、上色产物 |
| analyze | `analysis.json`、模型拓扑/连通体/边界边等 |
| plan | `manufacturing-plan.json`、`decision`、`blockers` 和操作方案 |
| manufacture | `model.glb`、操作记录 |
| verify | `verification.json`、`scan.json` |
| parts | `parts.json`、零件 GLB、材料映射 |
| package | Bambu `model.3mf`、人工导入状态 |
| slice | `sliced.3mf` |
| slice-audit | `slice-validation.json`、刀路数据 |
| review | `review.md` 与人工审批状态 |

当前支持 JSON、Markdown 和文本报告的内嵌预览。已登记的 GLB 产物在阶段详情中直接显示**页面内交互式 3D 查看器**：

- 查看器由本地静态资源 `/vendor/fdm-three.js`（three.js 0.187.0，MIT，含 GLTFLoader / OrbitControls / RoomEnvironment 的离线打包文件，许可证见 `static/vendor/THREE-LICENSE.txt`）和 `/viewer.js` 组成，通过页面内 WebGL 渲染，渲染时不会访问 CDN 或外部网络，也不写回 Run 快照或登记为 Run 产物。
- 使用适中强度的 PBR 环境光/主光、ACES 色调映射和 sRGB 输出（避免深灰毛色被过曝成白色）；支持拖动旋转、滚轮缩放、右键平移、正面/左侧/背面/右侧/复位视角、线框、全屏和保存截图，并显示加载进度、字节数、面数与模型图例。
- 模型通过只读 GET `/api/model?project=...&run=...&path=...` 读取已登记且哈希校验通过的 GLB（上限 512 MiB）；修复候选通过 `/api/repair-model` 读取项目 `assets/repaired/source.glb`（同样限制大小）。
- `parts` 阶段及包含 Parts 输入的 `package` 阶段会把 `parts/parts/part-*.glb` 按原始坐标组合为一个场景，并按 `parts.json` 的耗材映射显示颜色图例与单件显隐开关，便于检查分色壳体的接缝和缺口。
- 切换阶段或 Run 会释放旧 WebGL 上下文；页面 7 秒轮询只重新挂载同一个查看器节点，不重复下载或解析模型。模型在阶段详情中首次打开时加载，超过大小限制、WebGL 不可用、脚本加载失败或解析失败时，自动回退到服务端静态四视图与错误原因。
- 回退四视图仍由配置的本地 Blender（Headless Workbench）离线渲染正/左/背/右四个视角，按产物 SHA-256 缓存在工作空间 `runtime/previews/`；已调整为 960×960、中性背景、阴影/腔体/高光与 Standard 色彩变换，首次渲染需要数秒。3MF 产物读取归档内嵌的预览图（优先 `plate` 图）显示；没有内嵌图或未配置 Blender 时显示「预览不可用」。Bambu 切片画面仍不属于 Web 能力，应使用 Bambu Studio 打开真实工程。

## 项目待用素材与 Run 冻结素材

- **项目待用参考图**可以编辑，下次新建版本 时才会冻结。替换旧图会归档到 `assets/reference-history/`，不改写任何既有 Run。Web 上传支持 PNG（单张最多 32 MiB，边长 64–8192，校验分块与 CRC）；其他格式可按 Workflow 合同从本地复制到 `references/`。
- **当前 Run 的冻结参考图**为只读，切换历史 Run 后显示该 Run 的 Manifest 登记图片，不回退到项目当前素材。打开图片时检查文件哈希。
- **ComfyUI** 的必填素材由已解析的 Pipeline/Workflow 绑定决定，包括自定义名称和路径。单张拼图工作流只要求其声明的那一张。显式开启 `equal_size_refs` 的 ComfyUI 阶段（例如随附四视图模板）要求已绑定的冻结图是同尺寸 PNG。前置阶段产物在执行时验证，不要求提前上传。Web 不会配置 Pixal3D 或推断节点 ID。
- **Recolor** 使用 `references/views/` 下独立的素材槽（正、背、左、右、顶、底），Web 上传要求 RGBA PNG、每边最多 2048 像素。实际使用的 1–6 张图，以及配准框、耗材槽、未决面规则，由 `color-plan.json` 明确指定并人工审核，Web 不猜测颜色或自动审批。

CLI 与 Web 用同一入口冻结输入。新建与上传相撞返回忙锁，等写操作完成后重试；同一个创建请求的重试不会多建 Run。

## 阶段关卡、执行与人工审核

阶段关卡已接入页面，所有写入都调用与 CLI 相同的 core 入口和工作空间锁，并继续受 CSRF token、Host/Origin 检查和产物哈希校验约束：

- **人工导入**：`kind=manual` 的阶段（如 `package` 的 `model.3mf`、`review` 的 `review.md`，以及手工 `generate` 的 `source.glb`）在待处理、失败，或自动执行停在 `awaiting_review` 但尚无产物时显示导入表单。单文件导入源模型或拓竹工程时页面会按约定重命名，其他文件名须与快照声明一致；导入后阶段停在 `awaiting_review`，不会自动批准。
- **人工确认**：`awaiting_review` 阶段在产物渲染预览下方显示单个「人工确认通过」按钮，不需要填写审核人或审批意见；页面可选「确认后自动继续执行后续自动阶段」，由服务端在审批成功后直接启动下一自动阶段的后台任务（不再依赖浏览器保持打开）。点击确认后由 core 记录审批人（`web`）、备注（`网页人工确认`）、时间与哈希校验结果；错误阶段、非 `awaiting_review` 状态或过长文本仍会被拒绝，CLI 的 `fdm approve` 继续要求 `--by` / `--note`。
- **人工验收记录**：输出为单个 `.md`/`.txt` 的人工阶段（如 `review` 的 `review.md`）不再要求先上传文件：页面显示上游切片预览与可选验收记录文本框，点击「人工确认通过」时由服务端生成 `review.md`（包含 Run、阶段、确认方式与可选记录）并走同一导入与确认门禁；也可继续沿用 CLI/上传方式提供文件。
- **制造方案证据与修复模型**：`analyze`/`plan` 阶段显示壁厚采样最小值、向下悬垂面积比、尺寸及对应 Profile 门槛，未达标项标红；`plan` 为 `manual_required` 时由流程自动检测项目内修复候选并在页面内以交互式 3D 预览/四视图展示，人工只需点击「确认加载修复模型到当前 Run」（不提供文件选择框，不新建版本）。
- **失败重试**：自动阶段 `failed` 或中断 `running` 时，选中该阶段可勾选「已确认外部引擎/进程已经停止」并点击重试；服务端校验后以 `--retry` 语义归档未完成产物并重跑。ComfyUI 提交状态不确定或带 `prompt_id` 的阶段会被拒绝，避免重复提交。
- **最终校验与发布**：全部阶段完成后，页面可「运行最终校验」（写入 `validation.json` 并显示等级/问题），校验通过后可填写版本号、选择是否包含离线证据包并「发布版本」（生成不可覆盖的 Release 目录）。
- **自动开始与续跑**：点击「新建版本」时页面会请求服务端在创建后立即开始执行待处理自动阶段；审批勾选自动继续时也由服务端启动任务。
- **继续执行**：当下一步是 `execute_pending_stage` 时显示「继续执行」。任务在服务端后台线程中运行 `execute`，前端轮询 `/api/job` 显示进度输出；执行会在下一个人工确认/导入阶段或制造方案关卡停止。执行期间工作空间写锁阻止其他写入，页面也会刷新显示执行中状态；空跑或失败会记录在任务结果和 Run 日志中。审批通过后的自动继续与新建版本 的自动开始也使用同一后台执行入口，由 `/api/approve` 的 `continue` 和 `/api/new-run` 的 `start` 触发。
- **制造方案阻断与原地修复迭代**：方案为 `manual_required` 时仍不会自动制造；页面显示「AI 修复进度」：读取 `assets/repair-harness/*/evaluation.json`，展示已自动评估候选数、通过数、最近候选与最近通过候选的壁厚/悬垂指标和状态。页面自动检测项目里的修复候选 `assets/repaired/source.glb`（兼容 `assets/repaired/` 或 `assets/manual-repair/` 中唯一的 GLB），通过 `/api/repair-model` 提供页面内 3D 预览、`/api/repair-preview` 提供四视图回退，**不提供文件选择框**。人工只需查看预览后点击「确认加载修复模型到当前 Run」；服务端在当前 Run 内归档上一轮源模型、分析与制造方案到 `repair-history/attempt-NNN/`，把项目当前 `pipeline.json` 重新冻结为本次迭代的 Pipeline 快照（旧快照一并归档，使升级后的门禁如 `allow_no_change` 生效），替换源模型，记录 `repair_history`，通过正常审批门禁记录「网页人工确认加载修复模型」，然后自动重跑 analyze/plan 并继续后续自动阶段直到下一关卡（若 plan 仍为 `manual_required` 则等待下一候选）。不会新建版本；同一 Run 内可连续迭代。对于计划已为 `no_change` 且已有下游完成阶段的 Run，若检测到与当前源模型不同的新候选，01 阶段显示前往提示、03 阶段同样显示 3D 候选预览与确认按钮；人工确认后归档当前源模型与全部下游阶段（`repair-history`）并原地重跑 analyze/plan/后续自动阶段，未确认前不会修改当前 Run。
- **失败阶段**：自动阶段失败后不会自动重试；页面显示错误、日志入口与需显式确认外部进程已停止的重试按钮。`fdm validate` / `fdm release` 的同等操作已在页面提供，网页仍不会自动批准、自动重试或自动发布。

制造方案为 `manual_required` 且项目里已有修复后的 GLB 时，页面会自动识别该候选并请求确认（不再直接创建新 Run）。CLI 的 `fdm repair` 会把候选载入当前 Run 并停在待确认，仍需 `fdm approve`：

```powershell
# 在同一工作空间内打开另一个 PowerShell 终端
fdm session panda/huahua --context
fdm repair panda/huahua --run <运行ID>
fdm approve panda/huahua --run <新运行ID> generate --by NAME --note "确认修复后的源模型"
fdm session panda/huahua --resume --until plan
```

`fdm repair` 不带文件路径时，和页面识别的是同一份修复 GLB（优先 `assets/repaired/source.glb`，否则 `assets/repaired/` 或 `assets/manual-repair/` 中唯一的 GLB）。它把候选载入**当前 Run** 的源阶段：把旧源模型和下游产物归档到 Run 的 `repair-history/attempt-NNN/`，重置 analyze/plan 等下游阶段为 pending，并在 manifest 的 `repair_history` 记录前后源哈希与归档路径。命令本身不调用 `approve`，也不恢复制造；源模型等待人工确认（CLI 用 `fdm approve`，网页确认按钮则在同一请求里记录审批并自动续跑）。若候选与当前 Run 或其修复历史/前驱链中已记录的源模型哈希相同会被拒绝，避免无效重复迭代。

网页在打开期间约每 7 秒读取一次 Manifest 摘要，焦点位于阶段输入控件或弹窗打开时暂停自动刷新。阶段大文件不在每次轮询时重新计算哈希，预览或下载时才核对；最终刀路、上色和发布证据仍由 `fdm validate` / `fdm release` 检查。普通审核需点击「人工确认通过」。原地修复时，确认加载也会批准刚预览的源模型并继续执行。发布需要另行触发。

## API 与本地安全约束

```text
Browser → http://127.0.0.1:8765 → FDM Web Adapter
                                  ├─ GET  projects / session / references
                                  ├─ GET  artifacts / reports / recent logs
                                  ├─ GET  recorded GLB bytes for the 3D viewer (/api/model, /api/repair-model)
                                  ├─ GET  static viewer assets (/viewer.js, /vendor/fdm-three.js)
                                  ├─ GET  fallback rendered previews (Blender four views / 3MF image)
                                  ├─ GET  execution job status
                                  ├─ POST run final validation / publish release
                                  ├─ POST upload one PNG reference
                                  ├─ POST create new Run
                                  ├─ POST select existing Run
                                  ├─ GET  repair candidate previews
                                  ├─ POST confirm loading the auto-detected repaired GLB into the current Run
                                  ├─ POST import declared files for a manual stage
                                  ├─ POST record explicit human approval (single confirm button; optional review note and server-side continue)
                                  └─ POST start background execution up to the next gate
                                             ↓
                       FDM Core (Project / Session / Run / Artifact)
                                             ↓
                               Workspace files
```

- 仅绑定 127.0.0.1，检查 Host、Origin 与修改请求的随机 CSRF token。
- 使用既有项目路径、安全文件函数，阻止穿越、符号链接和非登记产物访问。
- Run 预览/下载只读请求中指定的 Run：产物与冻结参考均须经 Manifest 登记并核对哈希。
- 没有远程请求或外部脚本依赖；不会自动上传数据到大模型服务。
- 不承诺当前 CLI 已自动解决复杂语义拆件、纹理分色、支撑拆除或物理打印质量。

未来可在同一表现层增加离线 GLB 3D 查看、3MF 刀路可视化、更细粒度的后台任务取消与重试、以及终审后的校验/发布表单，但它们不属于本版已实现能力。

[返回 README](../README.md) · [命令行使用指南](quickstart.md) · [项目会话](session.md) · [技术架构](architecture.md)

## 业务入口与项目对话

首页区分参考图建模、已有模型编辑和文字描述建模。编辑当前限定为未切片单网格 Bambu 3MF 上色。文字入口由用户选择艺术或工程类型。工程项目可[核对尺寸和生成圆形变径转接头](cad.md)。修改时可从当前对话填入最近需求，再确认参数并创建新版本。

宽屏项目页右侧为对话区，窄屏显示在制作区下方。「记录需求」只保存本地消息，外部 Agent 回复后随页面刷新出现。建议会标注未执行及相关步骤。切换项目、工作版本或恢复设计时应核对消息对应的版本。命令与示例见[项目对话与外部 Agent](session.md#项目对话与外部-agent)。

## 请求本机模型建议

配置 [Ollama 本地模型](session.md#可选的本地模型回复) 后，待答消息下方显示模型名称和请求按钮。确认后仅请求一条回复。审核配色方案时「自动继续」默认关闭，便于在执行前核对建议。只想按已有流程直接运行时仍可勾选自动继续。


### 确认修复模型时遇到内容变化

自动检测的候选可能由另一个任务更新。网页提交时会带上预览文件和版本清单的摘要。出现「修复候选或版本已变化」提示时，刷新后重新查看模型和当前阶段。旧页面只发送空 JSON 的确认请求将被拒绝，升级后请重新加载页面。

若更新过程中发生中断，重新打开项目时系统会尝试完成已经登记的文件切换。若此时源模型显示待确认，请重新查看模型后再决定是否批准。恢复不会重放上次网页点击。

## 装配试打与偏差分析

在装配版本的「设计复核」中打开「试打记录与偏差分析」。先用 [装配 CLI](assembly.md#试打记录与偏差分析) 为该版本生成 estimates.json。工作台只读取你选择的文件，无需把预设路径或引擎命令交给浏览器。

1. 选择估算文件（UTF-8 JSON，最多 512 KiB）。核对版本、机型、工艺和材料差异。可以下载空白试打表留作现场记录。
2. 逐件选择实际打印方向，输入总耗材克重和秒数。有销孔时填写四项尺寸，单位为毫米。填入实际配合情况和记录人。
3. 点击「计算偏差」。表中偏差等于实测减预估或设计值。材料费沿用装配方案中的单价，不包含工时和设备成本。负间隙会按原值显示。
4. 下载实测表和偏差报告，连同原估算文件保存。修改表单后需重新计算。关闭弹窗或重新选择文件会清空当前输入，工作台不会将表单写入 Run。

原始估算文件参与摘要校验，另存时改变空格或换行也会改变摘要。浏览器下载的 measured.json 可以直接交给 CLI 的 `--measurements` 复算。试打记录不产生审批或打印授权。

## 桌面收纳盒的授权建模

安装 `fdm-workbench[cad,reference]` 后，在文字描述建模中选择「参数化设计 · 桌面收纳盒」。例如输入「做一个两个隔层的桌面收纳盒，外部宽度180毫米」。目前支持 1 到 8 个并排等宽的敞口分格。两个隔层按两格、一块中间隔板理解。

1. 填写实际可用的打印宽、深、高，预先扣除边距。默认外深 100、外高 60、壁厚与底厚 2 毫米。在「指定模型尺寸和分格」中可以覆盖文字提取值。
2. 选择本地规则规划，或使用已配置的本地 Ollama 生成受限实体程序。外部 Agent 可在同一项目中通过 CLI 提交程序，再点「读取 Agent 计划」。逐项核对打印空间、模型尺寸、格数、计划来源与执行范围。对话改变后需要重新规划。
3. 点击「确认并执行到模型审核」。首次复测发现几何问题时可以按原参数重建。默认共两轮。点击「查看本版证据」可复核文件并下载 STEP、STL、GLB 和记录。STEP 与 STL 按毫米、Z 轴向上导出，GLB 使用 Y 轴向上。
4. 在模型视窗验收，后续继续原有人工审核和制造流程。尺寸校验只覆盖指定方向的打印空间，不包含热床禁区、支撑、材料变形、实际切片或实物试打。

### 外部 Agent 交接

在工作空间执行以下命令。最后一条只生成计划，不会创建模型版本。示例打印空间需要改成实际值。

```sh
fdm capability list
fdm capability describe solid.build
fdm capability check solid.measure
fdm capability workflows
fdm new desk --text-kind organizer --brief '两个隔层，宽180毫米'
fdm agent misc/desk context
echo '{"bed":[220,220,250],"program":[["box",0,0,0,180,100,60],["cut",2,2,2,87,96,60],["cut",91,2,2,87,96,60]]}' > params.json
fdm harness misc/desk --plan params.json > plan.json
```

程序每条指令依次写操作、起点 x/y/z、尺寸宽/深/高。首条必须为 box，后续可用 cut 或 add，最多 16 条。省略 program 使用规则规划。参数文件还可指定 width、depth、height、wall、cells 和 attempts。操作人也可以核对后使用 `fdm harness misc/desk --confirm plan.json` 明确授权，使用 `fdm harness misc/desk --inspect RUN` 复核已发布的设计版本。

## 非圆行星齿轮的运动复核

安装 `fdm-workbench[assembly]` 后，进入「文字描述建模 → 参数化设计 · 非圆行星齿轮」。示例需求为「非圆行星齿轮玩具，直径 110 mm，蓝黄双色，一体打印」。填写扣除边距后的可用打印空间，核对尺寸、齿数、间隙、装配方式和配色。

1. 选择装配方式。自由零件包含三颗行星轮、一个太阳轮和一个内齿圈，零件可以分离。需求包含「一体打印」或「保持架」时默认增加一个保持架，含四根轴、外圈止挡和上方三条连接臂。可手动改选。
2. 点击「生成计划」，也可读取外部 Agent 提交的参数。外径支持 90–180 mm，厚度 4–15 mm，带保持架时总厚度至少 6 mm，间隙 0.2–0.5 mm，行星轮支持 12、15、18 齿。默认总厚度 8 mm，最小间隙 0.3 mm，行星轮 15 齿。确认后允许在预算内重算包络偏移。
3. 复测器从导出的 3MF 提取截面，固定各轮中心，每 0.5° 采样一次。三颗行星轮分别与太阳轮、内齿圈比较，共 4320 个配对姿态。检查干涉、最小间隙和齿面接近程度，接近范围上界为目标间隙加 0.24 mm。拖动滑杆可查看指定轨迹。带保持架时还会检查五个活动件与保持架的初始间隙，以及轴向分别移动 ±1.4 mm 后是否碰到止挡。
4. 用尽修正次数仍未通过时，不创建版本。若仅有运动、间隙或接近程度异常，可点「按复测结果重新规划」，沿用目标和验收标准。可选已配置的本地模型建议新偏移量，也可以由外部 Agent 读取报告并提出修订。新计划仍需单独确认。

## 在模型上指导改色并交接给 Bambu Studio

在三维视窗点选模型或按零件名称选择，发送修改要求。在「零件颜色」中核对目标色，点「预览零件改色计划」。颜色以色值控件或 Agent 提案为准。改色作用于所选整个零件，最多四种颜色。确认后重新生成、比较新旧 STL 文件摘要并复测，旧版和审核记录不变。

「查看本版证据」提供基础材料色 3MF、单色 STL、预览 GLB 和复测记录。基础材料色 3MF 不含打印机配置或切片。需要耗材槽映射时，按以下步骤操作。

1. 在 Bambu Studio 将本版 body.stl 作为单一网格导入，仅保留一个实例，保持原始比例和打印方向。为每种设计色配置唯一且同色的耗材槽，共 2–8 槽。保存未涂色、未切片的空白工程。
2. 展开「将零件颜色转入拓竹工程」，选择该文件，生成涂色工程副本。工具按三角面核对几何与顺序，拒绝重排或改动的网格。副本保留空白工程的设置，不会自动切片或打印。
3. 在切片器核对实际设备、耗材和换色，检查连接臂桥接和活动间隙，避免支撑粘连。离散采样与轴向止挡检查无法证明连续传动、承载能力、实物保持或一体打印成功。没有实物结果时，记录中的 physical_test 保持为空。

外部 Agent 可在工作空间提交计划。打印范围仅供演示，需按实际机器修改。

```sh
fdm new planet --text-kind planetary --brief '蓝黄双色非圆行星齿轮，外径110毫米，一体打印'
fdm agent misc/planet context
fdm capability describe gear.motion
echo '{"bed":[220,220,250],"carrier":true,"gap":0.3,"program":{"teeth":15,"offset":0.37}}' > gear-params.json
fdm harness misc/planet --plan gear-params.json > gear-plan.json
```

若有失败报告，可将参数文件改为 `{"revision_of":"报告摘要","program":{"teeth":15,"offset":0.39}}`。报告摘要来自上下文的 design_failure.diagnosis_id。最新消息含有效零件选区时，可用 `{"paint_selection":"#E46446"}` 提交改色计划。已有版本可执行 `fdm harness misc/planet --inspect RUN --paint-blank blank.3mf --output new.3mf`，将 RUN 替换为版本号，输出路径必须是项目外的新文件。

## 制造交付中心

在项目顶部选择版本，点击「制造交付中心」。工作台重新读取本版产物并核对摘要，列出验收状态、待办、风险和下载链接。报告可下载为 JSON。切换版本后重新打开，避免沿用旧结果。

- **待审核**时可以下载模型检查。**结构归档通过**只表示归档契约已满足。**制造证据通过**需要原流程的完整制造证据和人工终审。诊断切片、外部文件和试打备注都不能让项目跳过审核。
- **打印准备**对有毫米 STL 的设计样件和变径件使用 assembly 依赖。六个方向按接触面积、空间和支撑体积估计筛选，装配保留原方向。对向距离只采样最多 256 个面，尖角可能产生较小值，不能据此断言真实最薄壁厚。拆件项目在方向阶段完成后显示包围盒排盘建议，默认间距 5 mm。点击「下载第 1 盘 3MF」可按盘导出已摆放的独立零件。CLI 用 `fdm delivery PROJECT --run RUN --plate BASELINE 1 plate-01.3mf`，盘号从 1 开始，目标必须是项目外的新文件。导出不带设备参数、耗材或刀路。还需复核支撑、裙边、禁区和擦料塔。
- **单色诊断**需要在工作空间的 config.local.json 配置 bambu_studio_exe，并将可信、继承已展开的 Bambu 预设放入 profiles/delivery 下的 machine.json、process.json 和 filament.json。核对后点击「确认运行单色诊断切片」。工具只处理临时 STL 副本，最多运行 180 秒，检查基础沉积、设备和材料，保留诊断摘要。耗时和重量均为估算。缺少预设时，设计样件仅用已确认空间和 0.4 mm 示例喷嘴初筛。
- **核对外部多色切片**适用于本版涂色齿轮工程导出的单盘 3MF，限制 32 MiB。逐面核对几何、颜色和耗材标签，检查刀路并展示分槽用量。外部核对仅保留在本次页面和下载的报告中。原流程已有切片的项目直接读取本版切片统计。
- **记录本版试打反馈**时填写实际机型、耗材、喷嘴、层高和观察，按需补充重量、时间及间隙。工作台将记录发到当前项目对话。实测设置和预设不同时先核对工艺。齿轮偏紧或偏松时可预览调整 0.05 mm 的试验计划，范围限制为 0.2–0.5 mm。只在确认后生成新版本并复测。单次观察不会修改全局配置。

命令行使用同一个交付中心。先用第一条命令读取本版的 baseline 和 context_id。后续三条为独立操作，其中 --diagnose 表示确认运行本地试算。

```sh
fdm delivery misc/planet --run RUN
fdm delivery misc/planet --run RUN --diagnose BASELINE
fdm delivery misc/planet --run RUN --compare-slice BASELINE sliced.3mf
fdm delivery misc/planet --run RUN --feedback observation.json
```

反馈文件需填写 request_id（32 位小写十六进制）、context_id、baseline、printer、material、nozzle、layer、fit 和 note。fit 可选 tight、loose、fits 或 other。可选数字字段有 grams、time_min 和 gap_mm。用 `fdm agent misc/planet context` 读取本版反馈。可将 `{"trial_id":"最新反馈的消息编号"}` 作为参数文件交给 `fdm harness misc/planet --plan` 生成间隙调整提案。

## 通用机械装配

在文字建模中选择「参数化设计 · 通用机械装配」。说明零件、安装孔、运动范围和间隙要求。外部 Agent 按[机械计划协议](dev/flows/mechanical.md)提交计划后，点击「读取 Agent 计划」，核对零件范围、打印空间、孔轴探针和转动条件，再确认建模。没有外部提案时，工作台不会自行生成机械设计。

失败时保留原版本，由 Agent 读取诊断并提出修订。通过后在模型审核处查看复测结果，可下载 STEP、STL、GLB 和记录。转动检查只覆盖指定角度采样，正式交付仍需制造检查与实物验证。

## 在模型上改色和修改平板

- 在[自动重建候选](candidates.md)中采用已配色模型后，点选或圈选面，选择色块或输入「这里改成黑色」。可切换原版、候选和差异。确认后保留原版本。
- 曲面内移或外移的百分比以模型最长边计算，上限 10%，需要闭合实体。平滑和偏移保留 UV 与贴图资源，局部差异预览只展示几何，请在新版核对贴图效果。暂不支持带节点变换、切线或扩展的网格。
- 对手动导入、无材质、沿 Y 轴直拉伸的等厚板件（包括圆板），孔边须离实际轮廓至少 1 mm，选中完整的 Y 轴正向顶面，例如输入「每单位1毫米，顶部加厚1毫米，开两个直径4毫米的通孔，孔距60毫米」。孔沿 X 方向居中排列。仅在模型单位确为毫米、修改后最长边与项目打印设置一致时使用。需安装 assembly 依赖。开孔会改变面数，请切换原版和候选检查孔口与厚度，再决定是否新建版本。
