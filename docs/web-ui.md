# FDM Workbench · 本地网页工作台

适用版本：v1.3.0（PR #23）。本工作台是 FDM CLI 的**本地表现层**，与 CLI 共用 Project、Session、Run 和 Artifact，不另建制造引擎或执行状态机。

## 启动

在已经初始化的 FDM 工作空间内执行：

```powershell
cd D:\FDM-Workspace
fdm web
```

默认打开 **http://127.0.0.1:8765/**。也可以使用 `fdm web --port 8766` 或 `fdm web --no-open`。按 Ctrl+C 关闭服务。

网页仅运行在本机，使用 Python 标准库，不需要 Docker、Node.js 或第三方 CDN。不能仅双击 `index.html`：浏览器的 `file://` 模式无法安全地读取工程目录及接收图片上传，因此需要轻量级 Loopback HTTP 服务。

## 操作界面与数据来源

| 页面区域 | 功能 | 真实数据 |
| --- | --- | --- |
| 项目侧边栏 | 选择花花、艾斯、萌可等模型 | `projects/*/*/design.json` |
| Run 工具栏 | 查看当前 Run，切换历史 Run，显式新建 Run | `session/session.json`、`runs/` |
| 全流程进度 | 完整 Stage 清单、当前阶段、状态和完成比例 | 当前 Run 的 `pipeline.snapshot.json` 与 `manifest.json` |
| 阶段详情 | 产物文件、分析概要、制造方案、阻断原因、报告文本 | Run 的已登记 Artifact、`analysis.json`、`manufacturing-plan.json` |
| 图片输入 | 上传、查看 FRONT / LEFT / BACK / RIGHT | `references/original/*.png` |
| 最近日志 | 读取已保存的执行事件 | `runs/<RUN_ID>/logs/cli-*.jsonl` |

所有 Stage 来自真实 Pipeline。v3 工程通常展示 10 个 Stage，旧 v2 工程仍展示它自己的 8 个阶段。

### 阶段结果

| Stage | 页面内容 |
| --- | --- |
| generate | 四视图预览、`source.glb`、生成错误 |
| analyze | `analysis.json`、模型拓扑/连通体/边界边等 |
| plan | `manufacturing-plan.json`、`decision`、`blockers` 和操作方案 |
| manufacture | `model.glb`、操作记录 |
| verify | `verification.json`、`scan.json` |
| parts | `parts.json`、零件 GLB、材料映射 |
| package | Bambu `model.3mf`、人工导入状态 |
| slice | `sliced.3mf` |
| slice-audit | `slice-validation.json`、刀路数据 |
| review | `review.md` 与人工审批状态 |

当前支持 JSON、Markdown 和文本报告的内嵌预览；GLB/3MF 提供下载。**浏览器内的三维交互与 Bambu 切片画面不是本次已经实现的功能**，应使用 Blender 或 Bambu Studio 打开真实模型。

## 四视图上传和 Run 输入快照

1. 从项目列表选择模型，打开 Generate 阶段。
2. 逐张上传正面、左侧、背面、右侧 PNG 文件。
3. 核对图片尺寸；四张图应使用相同的像素尺寸和姿态。
4. 如需 ComfyUI 自动生成，先在项目 `pipeline.json` 中指定已经注册的 Workflow、四个输入绑定与真实输出节点 ID。
5. 点击 **新建 Run**。图片才会由原有 CLI Snapshot 流程复制至该 Run 的 `inputs/original/`。

```text
projects/panda/huahua/
├── references/original/front.png
├── references/original/left.png
├── references/original/back.png
├── references/original/right.png
├── assets/reference-history/            # 被替换图片的历史版本
└── runs/<RUN_ID>/inputs/original/       # 创建 Run 后固定的输入副本
```

仅接受 PNG；单张最大 32 MiB，宽高各 64–8192 像素，上传时校验 PNG 分块与 CRC。替换图片不会修改已有 Run；旧图片归档在 `assets/reference-history/`，不会被额外复制进后续 Run 的图片输入。

页面对分辨率不一致作出提示；ComfyUI Pipeline 新建 Run 时要求四张 PNG 已齐全且尺寸相同。网页不会自动配置 Pixal3D，也不会自行推断节点 ID。

## 执行、日志和人工审核

网页初版负责输入、查看状态、浏览结果与新建/选择 Run；引擎执行继续使用现有 CLI：

```powershell
# 在同一工作空间内打开另一个 PowerShell 终端
fdm session panda/huahua --context
fdm session panda/huahua --resume --until plan
```

网页在打开期间约每 7 秒读取一次 Manifest 状态。它不会调用 `approve`、`release`，不会绕过 `manual_required`。如果当前步骤等待人工审核，请依据现有 CLI 审核流程处理。

## API 与本地安全约束

```text
Browser → http://127.0.0.1:8765 → FDM Web Adapter
                                  ├─ GET  projects / session / references
                                  ├─ GET  artifacts / reports / recent logs
                                  ├─ POST upload one PNG reference
                                  ├─ POST create new Run
                                  └─ POST select existing Run
                                             ↓
                       FDM Core (Project / Session / Run / Artifact)
                                             ↓
                               Workspace files
```

- 仅绑定 127.0.0.1，检查 Host、Origin 与修改请求的随机 CSRF token。
- 使用既有项目路径、安全文件函数，阻止穿越、符号链接和非登记产物访问。
- 只有当前 Run Manifest 已登记且哈希完整的 Artifact 能被下载或预览。
- 没有远程请求或外部脚本依赖；不会自动上传数据到大模型服务。
- 不承诺当前 CLI 已自动解决复杂语义拆件、纹理分色、支撑拆除或物理打印质量。

未来可在同一表现层增加离线 GLB 3D 查看、3MF 刀路可视化，以及通过安全任务队列控制 Stage 执行，但它们不属于本版已实现能力。

[返回 README](../README.md) · [命令行使用指南](quickstart.md) · [项目会话](session.md) · [技术架构](architecture.md)
