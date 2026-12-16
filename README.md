# FDM CLI

**面向多色 FDM 3D 打印的本地 AI 工作台**。通过统一的命令行接口管理模型项目、编排 ComfyUI / Blender / Bambu Studio、保存生成历史、执行质量检查并发布可审核的打印工程。

> 当前开发版本：v0.6.0（Pipeline v3、类型化产物与质量门禁）。保持 v0.2–v0.4 的 Pipeline v2 / 既有 Run 兼容。v3 设计与配置见 [Pipeline v3 文档](docs/pipeline-v3.md)；它仍是编排底座，不是已完成的自动 DFAM 制造引擎。

## v0.5 架构增量

- Pipeline v3 支持显式 `depends_on`、DAG 调度和人工 review，现有 v2 Pipeline 保持不变。
- 产物角色、格式、单位、内容哈希通过 `typed_artifacts` 记录，执行/审批/发布时复核。
- Quality Gate 提供结构、最小文件字节数和 JSON 证据字段条件的可扩展接口；通过这些检查不代表几何可打印。
- 初始制造配方在 `workflows/pipelines/manufacturing.v3.json`，可复制到项目 `pipeline.json`。默认新项目仍采用 v2，避免静默迁移。

## v0.6 DFAM 最小闭环

新增确定性的 DFAM Analyzer、Planner、Blender Executor 和 Validator。
在 `workflows/pipelines/dfam.v3.json` 中提供可配置的生产模板。
**只自动执行安全的网格清理和拓扑复检**，不假定颜色精度、尺寸
或复杂零件可制造性已得到验证。详见 [DFAM v0.6 文档](docs/dfam-v0.6.md)。

## 1. 设计目标

- 自然语言、参考图或尺寸规格驱动模型设计；支持角色手办、复杂组合件和功能件。
- 统一工作空间，多个独立模型项目，保留每次实验和已审核版本。
- 本地优先，不绑定某款 GPU、AI 模型或安装盘符。
- 确定性程序执行稳定流程，Agent 负责理解需求、选择策略、处理异常；人工审核不可省略。
- 保留原始高质量纹理与几何模型；面向打印的网格、色区和拆件均作为派生产物。
- 不自动向打印机下发任务，不伪造审核记录。

## 2. 系统架构

```mermaid
flowchart TD
    U["用户：描述 / 图片 / 尺寸"] --> A["Agent：Codex / Grok CLI"]
    A -->|"AGENTS.md + Skill + CLI"| CLI["fdm"]
    subgraph FDM["FDM Runtime"]
      CLI --> PM["Project / Run Manager"]
      CLI --> PE["Pipeline Engine"]
      PE --> Q["Quality Gate"]
      PE --> AD["Adapter Interface"]
      PM --> WS["Workspace / Manifest / Artifact"]
      Q --> WS
    end
    AD -->|"HTTP API"| C["ComfyUI"]
    AD -->|"Headless Python"| B["Blender"]
    AD -->|"CLI"| S["Bambu Studio"]
    AD -->|"subprocess"| X["Custom scripts"]
    AD -->|"import / approve"| M["人工或 Agent 旁路"]
    C --> WS
    B --> WS
    S --> WS
    X --> WS
    M --> WS
    WS --> R["已审核 Release"]
    R --> H["用户在 Studio 核对并发送打印"]
```

| 组件 | 职责 | 输入 | 输出 |
|---|---|---|---|
| Agent | 需求规格化、路线选择、处理异常 | 描述、参考资料 | design.json、Pipeline 配置 |
| Project Manager | 管理项目和运行版本 | 项目标识、设计规格 | 独立运行目录 |
| Pipeline Engine | 串行调度、阶段状态、恢复 | Pipeline、运行快照 | Manifest、阶段产物 |
| ComfyUI | 图像/三维生成 | 参考图、API Workflow | PNG、GLB 等 |
| Blender | 网格检测、转换或扩展处理 | GLB/STL/OBJ | GLB、检测报告 |
| Bambu Studio | 打印工程配置及切片 | 配置好的原生 3MF | 切片工程 |
| Quality Gate | 结构、哈希、审核检查 | 阶段产物 | validation.json |
| Release Manager | 归档审核通过的产物 | 完成的 Run | 不覆盖的版本目录 |

### 生产路线

| Route | 适用场景 | 示例 |
|---|---|---|
| reconstruction | 图生 3D、有机曲面 | 熊猫、动物角色 |
| hybrid | AI 重建 + 精修/独立部件 | 奥特曼、萌可 |
| parametric | 精确尺寸、参数化建模 | 支架、转接头 |

三条路线共用阶段接口；当前默认模板较保守，实际生成算法和工作流需按项目绑定。

## 3. 环境要求

| 环境 | 建议 |
|---|---|
| Python | 3.10+，推荐 3.12 |
| Windows | Windows 11，主要生产环境 |
| macOS | 可用于工具开发和工程管理；外部软件适配需联调 |
| GPU | 示例本地配置 RTX 4080 SUPER 16GB；并非 CLI 最低要求 |
| 内存 | 大型重建按模型需要配置；示例 80GB |
| ComfyUI | 独立安装、兼容 API、所需模型及自定义节点已配置 |
| Blender | 独立安装，建议较新 4.x/5.x，具体 API 版本需验证 |
| Bambu Studio | 独立安装，具有实际打印机配置和兼容 CLI |

FDM 运行时代码仅依赖 Python 标准库；构建使用 setuptools。不要将 FDM 安装到 ComfyUI 虚拟环境中。CLI 不负责安装 CUDA、下载权重、启动云实例或替换已安装软件。

## 4. 安装与升级

以下命令可用于安装当前源码；安装后执行 fdm --version 和 fdm --help 验证命令入口。

### 4.1 Windows PowerShell

```powershell
py -0p
py -3.12 -m pip install --user pipx
py -3.12 -m pipx ensurepath
```

重新打开 PowerShell：

```powershell
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
pipx install --python 3.12 .
fdm --version
fdm --help
```

不使用 pipx 时，可在源码目录运行：

```powershell
py -3.12 -m pip install --user .
py -3.12 -m fdm.cli --help
```

其中 -3.12 选择 Python 3.12；-m pip 使用该解释器运行 pip；点号表示当前源码目录。

### 4.2 macOS

```bash
brew install python@3.12 pipx
pipx ensurepath
```

重新打开终端：

```bash
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
pipx install --python python3.12 .
fdm --version
```

Homebrew 的 Python 可能受 PEP 668 管理，优先使用 pipx 或独立 venv，不建议破坏系统环境。

### 4.3 直接从 GitHub 安装 / 升级

```bash
pipx install git+https://github.com/whaixrst/fdm-cli.git
pipx upgrade fdm-workbench
```

对于本地 clone 安装，先 git pull，再在源码目录执行 pipx install --force .；开发时使用 pipx install --editable .。Python 分发包名为 fdm-workbench，模块名与命令名为 fdm。若仓库后来改为私有，需要本地 Git 认证。

## 5. 创建工作空间

工具源码与模型资产分离。在任意自己选择的空目录执行：

```powershell
mkdir D:\AI-3D
cd D:\AI-3D
fdm init
Copy-Item config.local.example.json config.local.json
```

macOS 可使用 mkdir -p ~/AI-3D、cd ~/AI-3D、fdm init 及 cp config.local.example.json config.local.json。

路径只是示例。也可以执行 fdm init <目标目录>。重复初始化不会覆盖已存在的项目或文件；旧 PrintForge 工作空间可保留，但旧 run 不可直接作为 v2 运行使用，旧 AGENTS.md/Skill 需要手动更新。

### 5.1 工作空间布局

```text
AI-3D/
├── AGENTS.md
├── workspace.json
├── config.local.example.json
├── config.local.json
├── .gitignore
├── projects/
│   ├── panda/
│   │   ├── huahua-portrait/
│   │   └── huahua-lotus/
│   ├── ultraman/
│   │   └── ace/
│   └── teenieping/
│       └── heart/
├── workflows/
│   ├── comfyui/
│   └── pipelines/
│       ├── reconstruction.v2.json
│       ├── hybrid.v2.json
│       └── parametric.v2.json
├── scripts/
│   ├── blender/
│   └── validators/
├── profiles/
│   ├── printers/
│   └── filaments/
├── skills/fdm/SKILL.md
├── docs/
└── runtime/
    ├── logs/
    └── cache/
```

ComfyUI、权重、Blender、Bambu Studio 保持独立安装，不复制到每个项目。工作空间 Git 可管理设计规范、公共工作流和脚本；默认排除本机配置、原图、运行产物、已发布模型和缓存。大文件另行备份，公开仓库不要提交个人照片、版权不明模型、令牌或内部路径。

### 5.2 本机配置

编辑 config.local.json：

```json
{
  "comfyui_url": "http://127.0.0.1:8188",
  "comfyui_dir": "",
  "blender_exe": "",
  "bambu_studio_exe": ""
}
```

填写真实路径。Windows JSON 路径中可使用正斜杠（如 D:/Tools/Blender/blender.exe）或正确转义的反斜杠。macOS 可定位 .app/Contents/MacOS 下的实际可执行文件，不要填写 .app 目录本身。先独立启动 ComfyUI 服务，然后运行：

```text
fdm doctor
```

doctor 检查软件路径、Python、ComfyUI /system_stats、nvidia-smi（如果存在）；诊断通过不意味着节点、模型、切片或打印已通过验证。

## 6. 项目与版本管理

```powershell
fdm new huahua-portrait --series panda --title "花花头像"
fdm new huahua-lotus --series panda
fdm new ace --series ultraman --route hybrid
fdm new heart --series teenieping
fdm new e1-adapter --series functional --route parametric
fdm status
```

Project ID 采用 SERIES/SLUG，小写字母、数字及连字符；避开 Windows 保留设备名。显示标题可用中文。

```text
projects/panda/huahua-portrait/
├── AGENTS.md
├── design.json
├── pipeline.json           # 可选：覆盖同路线模板
├── references/
│   ├── original/
│   └── views/
├── assets/approved/
├── runs/
├── releases/
└── notes/
```

- Project：一个独立设计，如花花头像。
- Run：一次实验，保存设计、Pipeline、参考图和 ComfyUI Workflow 快照。
- Release：通过最终人工审核的固定版本，例如 v1.0。已完成阶段和旧发布不允许直接覆盖。

design.json 示例（字段值是示意，需依据真实设计修改）：

```json
{
  "schema": "fdm.design.v1",
  "id": "panda/huahua-portrait",
  "title": "花花头像",
  "route": "reconstruction",
  "revision": 1,
  "target_height_mm": 100,
  "nozzle_mm": 0.4,
  "palette": ["black", "white"],
  "max_material_channels": 2,
  "acceptance": {
    "likeness": "human review",
    "geometry": "closed printable solids",
    "palette": "human review + slicer preview",
    "slice": "human review"
  },
  "constraints": ["保持五官和头身比例", "保留毛发质感"]
}
```

规格字段目前主要用于记录约束，不能自动保证实际尺寸、颜色数量或打印质量；应由生产模块和人工审核执行这些要求。

## 7. Pipeline 与产物契约

```mermaid
flowchart LR
    V["01 Views"] --> G["02 Geometry"]
    G --> M["03 Mesh"]
    M --> P["04 Palette"]
    P --> T["05 Parts"]
    T --> K["06 Package"]
    K --> S["07 Slice"]
    S --> R["08 Review"]
    R --> L["Release"]
```

| 阶段 | 输入 | 产物示例 | reconstruction 默认 |
|---|---|---|---|
| views | 原图 | front/left/back/right.png | manual |
| geometry | 多视图或建模需求 | 原始 GLB | manual |
| mesh | 原始网格 | mesh.glb、mesh-report.json | manual |
| palette | 网格、色区、耗材 | 分色模型、映射记录 | manual |
| parts | 分色模型、装配规格 | 各零件模型 | skip |
| package | 模型和实际打印配置 | model.3mf | manual |
| slice | Bambu 原生工程 | sliced.3mf | bambu |
| review | 外观、切片与配置证据 | 审核材料 | manual |

参数化路线默认跳过 views 和 palette；彩色参数化模型应覆盖模板。复杂拆件模型必须显式启用 parts。必需阶段 geometry、package、slice、review 不允许跳过，review 必须人工执行。

创建自定义 Pipeline：复制 workspace 的对应路线模板到项目 pipeline.json，保留 schema、route 和完整 stages。项目级配置优先于全局模板。修改后创建新 run，不编辑历史快照。

```text
runs/<run-id>/
├── manifest.json
├── design.snapshot.json
├── pipeline.snapshot.json
├── inputs/
├── workflow-sources/
├── 01_views/
├── 02_geometry/
├── 03_mesh/
├── 04_palette/
├── 05_parts/
├── 06_package/
├── 07_slice/
├── 08_review/
├── logs/                  # 外部命令执行时生成
├── attempts/              # 失败重试时生成
└── validation.json        # 执行 validate 后生成
```

各阶段产物通过文件路径传递，不依赖 GUI 当前状态。支持占位符 {workspace}、{project}、{run}、{run_id}、{stage}、{inputs}。输出名称必须与下游配置匹配，不使用“目录中最新的文件”作为默认输入。

## 8. 软件接入

### 8.1 ComfyUI

将 ComfyUI 当作独立推理服务。先在 UI 中验证 Pixal3D/Hunyuan3D 工作流，保存 UI JSON 和 API 格式 JSON；只有 API 格式可用于 /prompt。建议在 workflows/comfyui 下按模型分类维护两份 JSON、依赖版本和节点绑定说明。

```mermaid
sequenceDiagram
    participant F as FDM
    participant C as ComfyUI Server
    F->>C: POST /upload/image
    F->>C: POST /prompt
    C-->>F: prompt_id
    loop 查询任务
        F->>C: GET /history/{prompt_id}
        C-->>F: status / outputs
    end
    F->>C: GET /view
    C-->>F: 产物文件
```

项目 pipeline.json 的 stages.02_geometry 配置示例：

```json
{
  "kind": "comfy",
  "workflow": "workflows/comfyui/pixal.api.json",
  "uploads": {
    "12.inputs.image": "{run}/01_views/front.png"
  },
  "patches": {},
  "output_nodes": ["99"],
  "timeout": 1800
}
```

12、99 是示例 ID，不是已验证的 Pixal3D 节点。实际工作流使用四个独立 LoadImage 节点时绑定四个输入；拼图输入则绑定已审核的拼图。patches 支持实际节点字段，如 seed、checkpoint、filename_prefix。通过 history 的输出信息和 /view 获取产物，命名为 节点ID-原文件名；存在同名冲突时追加稳定摘要。

自定义导出节点若无法通过 /view 下载模型，配置 local_outputs 指向本机共享的精确文件路径，要求路径中有独立的 {run_id} 目录组件，或文件名 stem 与 {run_id} 完全一致；同时令保存节点产生相同文件名。若只使用本地输出，可设置 output_nodes 为 []。禁止用最新文件猜测输出。

任务提交后记录 prompt_id。已知 ID 的恢复会查询原任务，避免重复提交。若提交结果未知或历史丢失，应先检查队列，再创建新 run。服务应位于本机或可信私网；目前不提供额外 HTTP 认证、AutoDL 实例控制或远端文件同步。

### 8.2 Blender

Blender 有两个角色：后台处理引擎，以及供 Agent 交互式精修的建模工具。

```json
{
  "kind": "blender",
  "input": "{run}/02_geometry/99-result.glb",
  "output": "mesh.glb",
  "timeout": 600
}
```

将以上配置用于 stages.03_mesh，并把输入文件名换成真实产物名。CLI 使用 Blender 的后台 Python 方式运行内置 blender_worker.py。它支持 GLB/STL/OBJ 导入，检测网格、非流形边、边界边、尺寸和材质，在非流形时阻断，再导出 GLB。当前不实现智能修复、自交检测、重拓扑或纹理质量保证。

复杂建模可以在 Blender GUI 中使用 MCP / Agent，产物通过 fdm import 接入；FDM 不内置 MCP Client。若已有脚本，可用 command Adapter 调用 Blender Python 或其他程序。

### 8.3 Bambu Studio

先在 Studio 中建立实际打印工程，确认打印机、喷嘴、打印板、耗材及色区、支撑、摆放等设置，并保存原生 model.3mf。通用几何 3MF 不等于包含 Bambu 打印配置的工程。

```json
{
  "kind": "bambu",
  "input": "{run}/06_package/model.3mf",
  "output": "sliced.3mf",
  "timeout": 1800
}
```

默认 stages.07_slice 使用该 Adapter，调用 Bambu CLI 的 --slice 0 --export-3mf。不同版本的参数及 P3C 实际切片行为须本机确认。如果 CLI 不兼容，使用 Studio GUI 真正完成切片后导入 slice 阶段并审核，不要伪造 G-code。

多色生产需要明确色材映射、打印头和可用通道，不能将连续纹理的任意 RGB 值直接视为真实打印颜色。profiles/printers/p3c.example.json 与 profiles/filaments/inventory.example.json 是记录模板，尚非自动生成 P3C 多色配置的引擎。

### 8.4 自定义 Adapter

| kind | 用途 |
|---|---|
| comfy | 调用 ComfyUI API |
| blender | 内置后台检测与转换 |
| bambu | 调用 Bambu Studio CLI |
| command | 扩展图像生成、参数化建模、分色、拆件等 |
| manual | 人工/Agent 生成产物并导入、审核 |
| skip | 不适用且允许跳过的阶段 |

command 使用 argv 参数数组和独立子进程，不经 shell；工作目录为当前阶段。示例（脚本需自行实现）：

```json
{
  "kind": "command",
  "argv": ["python", "{workspace}/scripts/custom_generator.py", "--out", "{stage}/model.glb"],
  "timeout": 600
}
```

Pipeline 属于受信任的执行配置，不运行未知来源脚本或工作流。当前串行锁只约束同一工作空间中的 CLI，不控制外部 GUI、其它工作空间或其他 GPU 进程。

## 9. 完整命令参考

| 命令 | 作用 |
|---|---|
| fdm init [path] | 初始化指定目录（默认当前目录） |
| fdm new NAME --series SERIES | 创建项目，可选 --title、--route |
| fdm doctor | 检查本地环境 |
| fdm status [PROJECT] | 列出项目与最近 Run 状态 |
| fdm plan PROJECT | 输出设计规格和解析后的 Pipeline |
| fdm new-run PROJECT | 创建 Run，可选 --route |
| fdm run PROJECT --run ID | 执行尚未完成的阶段，可选 --until、--retry、--verbose |
| fdm resume PROJECT --run ID | 恢复，可选 --retry、--until |
| fdm import PROJECT --run ID STAGE FILE... | 导入人工或外部产物 |
| fdm approve PROJECT --run ID STAGE --by NAME --note TEXT | 仅审核已经显式导入且哈希不变的 awaiting_review 阶段 |
| fdm slice PROJECT --run ID | 执行至切片阶段，可选 --retry、--verbose |
| fdm validate PROJECT --run ID | 校验阶段、结构、哈希及审核 |
| fdm compare PROJECT --run ID --other OTHER_ID | 比较两个运行 |
| fdm release PROJECT --run ID --version v1.0 | 发布固定版本 |

所有命令支持 --help 查询实际参数。STAGE 可使用 views、geometry、mesh、palette、parts、package、slice、review 或对应带序号的目录名。

### 9.1 从参考图开始的完整示例

在项目中整理 references/original 和 references/views，配置好 design.json 和可选 pipeline.json，再执行：

```powershell
fdm plan panda/huahua-portrait
fdm new-run panda/huahua-portrait
fdm status panda/huahua-portrait
$rid = "替换为实际 Run ID"
fdm run panda/huahua-portrait --run $rid
fdm import panda/huahua-portrait --run $rid views ./front.png ./left.png ./back.png ./right.png
fdm approve panda/huahua-portrait --run $rid views --by owner --note "已检查四视图"
fdm resume panda/huahua-portrait --run $rid --until geometry
```

macOS shell 使用 rid="实际 Run ID"，后续使用 "$rid"。参考图路径需替换为真实文件。若 geometry 未配置 comfy，则继续等待人工导入真实 GLB；mesh、palette 等人工阶段以相同方式逐步导入、检查、批准。自动阶段也需检查外观和质量，不可仅凭运行成功判定模型合格。

完成前置阶段并审核 model.3mf 后：

```powershell
fdm slice panda/huahua-portrait --run $rid
fdm import panda/huahua-portrait --run $rid review ./review.md
fdm approve panda/huahua-portrait --run $rid review --by owner --note "已核对外观、色区、喷嘴、支撑与切片"
fdm validate panda/huahua-portrait --run $rid
fdm release panda/huahua-portrait --run $rid --version v1.0
```

review.md 应为真实审核记录，附实际截图或其他证据；以上审批示例必须由真实审核人确认后执行。release 不会发送打印任务。

### 9.2 状态、失败与恢复

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: 自动阶段
    pending --> awaiting_review: 人工阶段
    pending --> skipped: 可选阶段
    running --> done
    running --> failed
    failed --> running: resume / retry
    awaiting_review --> approved: 人工确认
```

人工阶段停止时 CLI 可能以退出码 0 返回，Manifest 的 blocked / awaiting_review 才表示等待，不是流程成功。检查 fdm status 和 manifest.json。非 Comfy 阶段失败：确认相关外部进程已经停止，然后执行 resume --retry；旧产物归档至 attempts。异常退出可能残留 runtime/fdm.lock，确认所有相关任务结束才可移除。已完成阶段不能覆盖，修改设计或工作流应创建新 run。

## 10. Agent 协作与质量规范

全局 AGENTS.md 管理工程规则；项目 AGENTS.md 管理角色约束；skills/fdm/SKILL.md 描述执行方法。不同 Agent 的 Skill 安装/发现路径不同，应按对应客户端配置，不假定自动识别工作空间 Skill。

Agent 标准流程：读规则和 design.json → doctor/plan → 新建 run → 执行/分析错误 → 必要时导入人工产物 → 请求真实用户审核 → validate/release。禁止擅自降精度、改变造型、伪造节点 ID 或替用户审批。

审核需分别考察：

| 维度 | 检查内容 |
|---|---|
| 外观 | 轮廓、比例、五官、参考图一致性 |
| 几何 | 封闭体、非流形、自交、悬浮体、尺寸与薄壁 |
| 色彩 | 语义色区、实物耗材、颜色边界、喷嘴可解析性 |
| 装配 | 独立部件、接合公差、支撑和装配顺序 |
| 切片 | 实际机型、耗材、打印头、刀路、支撑与预览 |

当前 validate 是结构、哈希和阶段审核检查，不是以上全部算法的实现。compare 比较设计/Pipeline 哈希、产物哈希、大小和状态，并非视觉相似度评分。

## 11. 开发与测试

源码布局（v0.4.0；模板、日志及 Registry 见文末）：

```text
fdm-cli/
├── AGENTS.md
├── README.md
├── CHANGELOG.md
├── pyproject.toml
├── docs/architecture.md
├── src/fdm/
│   ├── cli.py
│   ├── engine.py          # v0.2 兼容导出层
│   ├── blender_worker.py  # 兼容入口
│   ├── core/              # workspace, project, pipeline, runtime, execution, artifact, release
│   ├── adapters/          # base, registry, command, comfyui, blender, bambu
│   └── validators/        # structure, gate
├── tests/
│   ├── test_engine.py
│   └── test_architecture.py
└── .github/workflows/ci.yml
```

建议在独立虚拟环境中开发：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
fdm --help
```

Windows PowerShell 使用 py -3.12 -m venv .venv 及 .\.venv\Scripts\Activate.ps1；也可直接调用虚拟环境中的 python.exe。

v0.3.0 在 Linux Python 3.13 沙盒成功安装并通过 9 项单元测试，以及 14 个 CLI 命令、33 次命令执行检查的独立集成审计。用 v0.2 创建的 Run 在 v0.3 成功恢复，无需迁移。ComfyUI 使用模拟 HTTP 服务，Blender/Bambu Studio 使用测试替身；真实 GLB 网格经独立几何库检查。GitHub Actions 已配置，运行结果以仓库 Actions 页面为准。真实 Pixal3D 推理和 P3C 切片仍未实机验收。

## 12. 已知限制与 Roadmap

| 模块 | v0.4.0 状态 / 后续目标 |
|---|---|
| CLI / Project / Run | 已实现，原始包基础测试通过 |
| ComfyUI Adapter | 已实现协议调用，待真实 Workflow 联调 |
| Blender Worker | 检测与 GLB 转换；智能修复待开发 |
| Bambu Adapter | CLI 调用，待实际版本与 P3C 验证 |
| 多视图生成与一致性验证 | 待开发 / 可接入外部算法 |
| 语义分色、多色 3MF 转换 | P0 待开发 |
| 3MF / STL / G-code Validator | 已拒绝退化三角形、空面及无 E 运动指令的 G-code；完整制造验证待完善 |
| 机器可读状态协议 | P1：区分完成、阻塞、失败 |
| ComfyUI Workflow Registry | 已实现版本化注册、契约、绑定与预检；真实工作流待验收 |
| Engine Manager | 服务启停、节点安装及算力调度待开发 |
| 自动拆件、装配与云 GPU 调度 | 待开发 |
| GitHub Actions / Wheel | 已配置跨平台回归工作流；本地 wheel 构建通过，远端结果待验证 |

优先完善真实 ComfyUI → Blender → 多色 3MF → Studio 的端到端验收，而不是增加 CLI 命令数量。现阶段不得将结构检查通过当作已证实可打印，也不得将模拟切片当成真实切片。

## 13. 参考资料

- [ComfyUI Server Routes](https://docs.comfy.org/development/comfyui-server/comms_routes)
- [ComfyUI Pixal3D 教程](https://docs.comfy.org/zh/tutorials/3d/pixal3d)
- [Blender Command Line Arguments](https://docs.blender.org/manual/en/latest/advanced/command_line/arguments.html)
- [Bambu Studio Command Line Usage](https://github.com/bambulab/BambuStudio/wiki/Command-Line-Usage)

FDM CLI 是独立编排工具，不是以上软件的官方发行版或插件。第三方软件、模型、耗材及角色素材遵循各自的许可与使用条件。本项目源码采用 [MIT License](LICENSE)；第三方模型、软件和素材的许可不因本项目的许可证而改变。

## 脚手架模板与升级边界（v0.3.1）

模板源统一放在 [src/fdm/resources/templates](src/fdm/resources/templates)，随 Wheel 安装，不再把规则、Skill、Pipeline 作为 Python 字符串维护。

| 模板源 | 生成命令 | 目标文件 |
|---|---|---|
| workspace/AGENTS.md | fdm init | 工作空间根目录/AGENTS.md |
| project/AGENTS.md | fdm new | projects/SERIES/SLUG/AGENTS.md |
| workspace/skills/fdm/SKILL.md | fdm init | skills/fdm/SKILL.md |
| workspace/workflows/pipelines/*.v2.json | fdm init | workflows/pipelines/ |
| project/design.json | fdm new | 项目 design.json（填充 ID、标题、route） |

仓库根目录 AGENTS.md 仅规范 FDM CLI 源码开发。init 只创建缺失文件；已有规则、Skill、配置与运行快照不会自动覆盖或升级。模板版本记录、差异检测及安全合并仍待开发；Agent 专属 Skill 安装/发现配置也需另行适配。

本次在 Linux Python 3.13 构建并安装 Wheel，从源码目录之外运行 12 项单元测试全部通过，确认 15 份模板打包在 Wheel 中。跨平台 CI 结果以 PR 为准。未运行真实三维重建及切片。

## 执行日志与故障诊断（v0.3.2）

FDM 默认对每次实际 CLI 命令调用记录结构化 JSON Lines 日志，每行一个事件。不要求打开 verbose。日志与标准输出分离，方便 Agent 和脚本消费。

### 日志位置

```text
<workspace>/
├── runtime/logs/
│   └── cli-<invocation-id>.jsonl   # 每次 CLI 调用独立记录
└── projects/SERIES/SLUG/runs/<run-id>/
    ├── manifest.json
    ├── prompt.02_geometry.json     # 实际提交的 API workflow（若使用 ComfyUI）
    ├── history.02_geometry.json    # ComfyUI history（若已获取）
    ├── validation.json
    └── logs/
        ├── cli-<invocation-id>.jsonl  # 已绑定到 Run 的调用日志副本
        ├── 02_geometry.log           # 外部 command 进程原始 stdout/stderr
        ├── 03_mesh.log               # Blender 原始输出（调用时才创建）
        └── 07_slice.log              # Bambu Studio 原始输出（调用时才创建）
```

没有可用 Workspace 时，尝试写入系统临时目录中独立的 fdm-logs-* 目录。失败时 CLI 会在 stderr 显示错误及日志路径。参数解析错误和 --help/--version 不进入调用日志生命周期。

### 实时排查

```powershell
fdm doctor --verbose
fdm run panda/huahua-portrait --run <RUN_ID> --verbose
fdm resume panda/huahua-portrait --run <RUN_ID> --retry --verbose
fdm slice panda/huahua-portrait --run <RUN_ID> --retry --verbose
```

将 <RUN_ID> 替换为实际 ID。也可以将 --verbose 放在子命令之前，如 fdm --verbose doctor。该参数在 stderr 显示带时间戳的事件；stdout 保留原有 CLI 输出。外部引擎原始输出持续写入阶段 .log 文件，verbose 不会将其复制到终端。

在另一 PowerShell 窗口查看最新诊断日志（在 Workspace 根目录执行）：

```powershell
$log = Get-ChildItem .\runtime\logs\cli-*.jsonl | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Get-Content $log.FullName -Wait
```

macOS / Linux：

```bash
tail -f "$(ls -t runtime/logs/cli-*.jsonl | head -1)"
```

### 事件契约

每个事件包含 UTC timestamp、level、invocation_id、command、project、run_id、event、elapsed_ms；绑定 Run 前 run_id 可以为空。阶段及外部软件事件增加 stage、adapter、duration_ms、prompt_id、HTTP status、returncode、产物数量/大小等上下文。

| 事件 | 定位的问题 |
|---|---|
| cli.start / cli.finished / cli.failed / cli.interrupted | CLI 生命周期、错误类型、退出码、堆栈位置 |
| lock.acquired / lock.released / run.loaded | 工作空间锁和 Run 快照 |
| stage.inspect / stage.started / stage.reused / stage.skipped | 阶段选择、跳过、历史复用 |
| stage.blocked / stage.imported / stage.approved | 人工等待、导入、审批 |
| stage.archived / stage.failed / stage.completed | 重试归档、失败原因、耗时、产物统计 |
| adapter.dispatch | Adapter 选择与 timeout |
| comfy.http.request / comfy.http.response / comfy.http.failed | HTTP 路由、方法、状态、耗时、响应字节 |
| comfy.workflow.loaded / comfy.submit.started / comfy.submit.accepted | Workflow 哈希、节点数量、任务提交与 prompt ID |
| comfy.submit.not_sent / comfy.submit.uncertain / comfy.resume | 请求确定未发送、提交结果不确定、恢复旧任务 |
| comfy.poll / comfy.execution.completed / comfy.output.saved | 推理进度、产物保存 |
| process.started / process.failed / process.completed | 外部程序、退出码、超时、原始输出文件 |
| validation.finished / release.validation / release.completed | 校验、发布结果 |
| doctor.path / doctor.comfyui / doctor.gpu | 软件路径存在性、ComfyUI 服务、GPU 诊断 |

例如一个外部脚本返回退出码 3 时，先找 process.failed，再查看同一 invocation_id 的 stage.failed 和 cli.failed 以及对应阶段原始 .log。HTTP 提交超时与连接被拒处理不同：连接被拒或 DNS 失败时允许安全重试；提交后状态不确定时禁止重复提交，先检查 ComfyUI 队列。

### 日志安全及限制

结构化日志不主动写入完整 argv、请求体、API workflow、配置或图像字节。异常消息进行有限脱敏，堆栈仅记录文件、行号、函数，不记录局部变量。外部软件的原始 stdout/stderr、manifest 中的历史错误、prompt/history 文件可能仍含本地路径、模型信息、参数或凭据；不要直接上传到公开仓库或无权限的服务。runtime 和 runs 默认被工作空间 .gitignore 排除。日志不进入 Release。v0.3.3 已提供 JSONL 分段、历史阶段日志归档、按保留期清理以及 dry-run；具体策略见 [运维与实机验收](docs/maintenance.md)。

### v0.3.2 安全与正确性变化

- approve 仅接受 awaiting_review 且已有显式 import 的阶段，检查导入清单哈希，拒绝空白审核人、空白备注和直接复制文件绕过审核。失败阶段必须显式导入所选产物，半成品归档到 attempts。旧 Run 中没有导入来源证明的审批可能被 validate/release 拒绝，应重新创建并审核 Run，不修改历史 manifest 伪造来源。
- 3MF 检查每个三角形的索引范围、有限坐标与非零面积；STL 检查完整 facet/vertex 及三角面；切片 3MF 的每份 G-code 至少存在一条带有效 E 参数的 G0/G1 指令。仍然只是最低结构门禁，不证明有效挤出量、完整刀路、闭合网格或真实可打印。
- Release 拒绝产物中的符号链接与 Windows 重解析点，只复制 manifest 声明的文件，并重新核对目标哈希；compare 获取工作空间锁。
- ComfyUI 在明确连接拒绝/DNS 失败时清除 submission_uncertain；响应超时、HTTP 错误等不确定情况保留保护。同名产物加稳定摘要避免覆盖。local_outputs 必须使用精确 Run ID 目录组件或文件名 stem，不再接受任意子串匹配。
- config 与 Pipeline 基本类型和 timeout 校验；slice 增加 --retry；run/resume 均支持 --until 和 --retry。
- Linux 本地源码与独立 Wheel 安装后均通过 26 项测试（12 项既有 + 12 项异常回归 + 2 项日志回归）。真实 Pixal3D、Blender 和 P3C 尚未完成实机测试；跨平台 CI 结果以 Actions 为准。

## v0.3.3 运维与验收

新增 `fdm logs-prune [--dry-run]` 和 `fdm smoke`。默认诊断日志按 5 MiB 分段，保留 30 天；外部程序最新日志保留，重试时归档旧日志。已有工作空间可在 config.local.json 添加 logging 对象，无需重新初始化。Ruff 规范检查已加入 CI，开发环境可通过 `python -m pip install -e ".[dev]"` 安装。

```powershell
fdm logs-prune --dry-run
fdm smoke --blender --verbose
fdm smoke --help
```

具体配置、三款真实软件的 smoke 验收方式、保留策略与安全边界见 [docs/maintenance.md](docs/maintenance.md)。本地 32 项测试通过，外部软件实机测试尚未执行；远端 CI 以 Actions 为准。

## v0.4.0 ComfyUI Workflow Registry

优先使用版本化工作流，而不是为每个项目复制或硬编码节点 ID。新增 `fdm workflow inspect/register/list/show/check/bind`，支持固定版本、API/UI JSON 原件、命名契约、SHA256、节点目录预检及 Run 快照。旧 API JSON 直连方式仍可使用。详见 [Workflow Registry](docs/workflow-registry.md)，包括从真实 Pixal3D API 导出到项目执行的完整步骤。示例 ID 不代表已验证的 Pixal3D 工作流。
