# FDM Workbench · 本地网页工作台

适用范围：本地 FDM Workbench。本工作台是 FDM CLI 的**本地表现层**，与 CLI 共用 Project、Session、Run 和 Artifact，不另建制造引擎或执行状态机。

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
| 参考素材 | 上传项目待用图片、只读预览当前 Run 的冻结图片 | 项目 `references/`、Run `inputs/` 与 Manifest |
| 最近日志 | 读取已保存的执行事件 | `runs/<RUN_ID>/logs/cli-*.jsonl` |

所有 Stage 来自真实 Pipeline。v3 工程通常展示 10 个 Stage，旧 v2 工程仍展示它自己的 8 个阶段。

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

当前支持 JSON、Markdown 和文本报告的内嵌预览；GLB/3MF 提供下载。**浏览器内的三维交互与 Bambu 切片画面不是本次已经实现的功能**，应使用 Blender 或 Bambu Studio 打开真实模型。

## 项目待用素材与 Run 冻结素材

- **项目待用参考图**可以编辑，下次新建 Run 时才会冻结。替换旧图会归档到 `assets/reference-history/`，不改写任何既有 Run。Web 上传支持 PNG（单张最多 32 MiB，边长 64–8192，校验分块与 CRC）；其他格式可按 Workflow 合同从本地复制到 `references/`。
- **当前 Run 的冻结参考图**为只读，切换历史 Run 后显示该 Run 的 Manifest 登记图片，不回退到项目当前素材。打开图片时检查文件哈希。
- **ComfyUI** 的必填素材由已解析的 Pipeline/Workflow 绑定决定，包括自定义名称和路径。单张拼图工作流只要求其声明的那一张。显式开启 `equal_size_refs` 的 ComfyUI 阶段（例如随附四视图模板）要求已绑定的冻结图是同尺寸 PNG。前置阶段产物在执行时验证，不要求提前上传。Web 不会配置 Pixal3D 或推断节点 ID。
- **Recolor** 使用 `references/views/` 下独立的素材槽（正、背、左、右、顶、底），Web 上传要求 RGBA PNG、每边最多 2048 像素。实际使用的 1–6 张图，以及配准框、耗材槽、未决面规则，由 `color-plan.json` 明确指定并人工审核，Web 不猜测颜色或自动审批。

CLI 与 Web 用同一入口冻结输入。新建与上传相撞返回忙锁，等写操作完成后重试；同一个创建请求的重试不会多建 Run。

## 执行、日志和人工审核

网页初版负责输入、查看状态、浏览结果与新建/选择 Run；引擎执行继续使用现有 CLI：

```powershell
# 在同一工作空间内打开另一个 PowerShell 终端
fdm session panda/huahua --context
fdm session panda/huahua --resume --until plan
```

网页在打开期间约每 7 秒读取一次 Manifest 摘要。阶段大文件不在每次轮询时重新计算哈希，预览或下载时才核对；最终刀路、上色和发布证据仍由 `fdm validate` / `fdm release` 检查。它不会调用 `approve`、`release`，不会绕过 `manual_required`。如果当前步骤等待人工审核，请依据现有 CLI 审核流程处理。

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
- Run 预览/下载只读请求中指定的 Run：产物与冻结参考均须经 Manifest 登记并核对哈希。
- 没有远程请求或外部脚本依赖；不会自动上传数据到大模型服务。
- 不承诺当前 CLI 已自动解决复杂语义拆件、纹理分色、支撑拆除或物理打印质量。

未来可在同一表现层增加离线 GLB 3D 查看、3MF 刀路可视化，以及通过安全任务队列控制 Stage 执行，但它们不属于本版已实现能力。

[返回 README](../README.md) · [命令行使用指南](quickstart.md) · [项目会话](session.md) · [技术架构](architecture.md)
