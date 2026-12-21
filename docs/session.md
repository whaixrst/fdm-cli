# Project Session：项目级持久会话

FDM CLI 以 **Project 为会话范围**，记录一个模型的多次制造尝试。会话与 Run 不是同一概念：

- **Session**：一个项目的工作上下文，包含当前选中的 Run、历史 Run、备注和阶段变更记录。
- **Run**：一次具体的生产尝试，保存 Pipeline、设计快照、阶段状态、产物哈希与日志。失败后可以在同一 Run 恢复；修改参考图、方案或配置则新建 Run。
- **Agent 的聊天记录**：仍由 Codex、Grok、Trae 等客户端管理。FDM CLI 当前不会自动读取或恢复它们的聊天记录。可以通过 `fdm session PROJECT --context` 将工程状态提供给新 Agent 会话。

## 常见命令

```powershell
# 进入已初始化的工作空间
cd D:\FDM-Workspace

# 创建项目时自动建立该模型的会话
fdm new huahua --series panda

# 查看完整阶段进度，以及当前所在位置
fdm session panda/huahua

# 当前会话中新建一次 Run（初次启动或开始新一轮实验）
fdm session panda/huahua --new-run

# 继续当前 Run，从已保存的状态恢复
fdm session panda/huahua --resume

# 只继续到指定阶段
fdm session panda/huahua --resume --until plan

# 保存决定或下一次建模需要注意的事项
fdm session panda/huahua --note "保留原始四视图；不要改动花花耳朵比例"

# 给新开的 Codex / Grok / Trae 会话提供模型、进度和待办
fdm session panda/huahua --context

# Agent/脚本可解析的会话状态
fdm session panda/huahua --json

# 查看 Run 历史后，切换回某次旧实验
fdm session panda/huahua --use <RUN_ID>
```

旧 Project 不需要重新初始化；首次调用 `fdm session` 会从原有 `runs/` 恢复已存在的 Run，并创建项目会话记录。

CLI、Web 新建 Run 与 Web 上传参考图使用同一工作空间写锁。快照未完成的 Run 不会出现在列表。遇到忙锁请等正在运行的操作结束；硬退出若留下锁和 `runs/.staging/` 下的目录，先确认 CLI、Web 写入和外部引擎已结束，再按锁错误提示人工清理。硬退出后的 staging 文件不会参与恢复或发布，勿将其移入正式 Run 目录。

Web 会用同一个请求 ID 重试未确认的新建操作；脚本也可显式传 `fdm new-run PROJECT --request-id <32位小写十六进制ID>`。只在重试同一次创建时复用该 ID；新尝试用新 ID。锁只覆盖 CLI/Web 管理的写入，直接编辑配置或复制图片应等当前写操作结束。

## 终端的阶段进度

`fdm session` 和 `fdm run / resume` 都显示**该 Pipeline 的全部 Stage**，不是只输出当前正在执行的 Stage。输出中 `>>` 标记当前阶段，状态分为：

| 状态 | 含义 |
| --- | --- |
| PENDING | 还未开始 |
| RUNNING | 正在运行外部引擎 |
| DONE | 该阶段已完成，但不等于最终打印质量合格 |
| REVIEW | 需要人工导入/确认 |
| MANUAL REQUIRED | DFAM 方案没有可安全执行的自动算子 |
| FAILED | 阶段执行失败；不要未经检查直接重试 |
| APPROVED | 该人工关卡已完成显式审批 |
| SKIPPED | Pipeline 允许的跳过操作 |

`fdm session --resume` 使用当前选中的 Run；遇到人工关卡会停止，**不会替你执行 `fdm approve`**。失败阶段是否可重试取决于适配器，必须先确认外部进程已经退出，必要时使用 `--retry`。

若项目 `pipeline.json` 已更新某个失败/待执行阶段的选项（例如修正 `parts.material_map`、`filaments` 或加入 `auto_material_assignment`），`fdm refresh-pipeline PROJECT --run RUN` 会在当前 Run 原地刷新冻结快照并归档旧快照到 `pipeline-history/attempt-NNN/`，不新建 Run；`--retry` 与 Web 的失败阶段重试也会在需要时自动执行同样的刷新，但不会采纳已完成/已批准阶段的项目配置漂移，也不会重试未确认停止的外部进程。

若方案是 `manual_required`，`fdm repair 项目 --run 运行ID` 会把项目里已经放好的修复 GLB（默认 `assets/repaired/source.glb`，否则 `assets/repaired/` 或 `assets/manual-repair/` 中唯一的 GLB）载入**当前 Run**。旧源模型和下游阶段产物归档到该 Run 的 `repair-history/attempt-NNN/`，analyze/plan 等下游阶段重置为 pending，manifest 的 `repair_history` 记录前后源哈希与归档路径。`fdm session --resume` 在这个文件存在时做同样的载入。新源模型停在待审核，仍用 `fdm approve` 确认；确认后 `fdm resume` 在当前 Run 内重新执行 analyze/plan。该命令不批准、不恢复制造，也不删除历史归档。若 GLB 与当前 Run、其 `repair_history` 或前驱链上已记录的源模型哈希相同会被拒绝；目录里有多份 GLB 且没有 `source.glb` 时也会拒绝。若 GLB 与当前 Run 或其修复链上任一 Run 已记录的源模型哈希相同，也会被拒绝：未改变几何的文件无法产生新的分析结果，需要先完成新的修复。

## 文件如何存储

```text
projects/panda/huahua/
├── AGENTS.md
├── design.json
├── pipeline.json
├── session/
│   ├── session.json          # 当前 Run 和项目会话信息
│   └── history.jsonl         # 追加式历史：Run、阶段状态变化、人工备注
└── runs/
    ├── <RUN-1>/
    │   ├── manifest.json    # 每阶段完整状态
    │   ├── logs/            # 每次执行的详细诊断日志
    │   └── generate/ ...
    └── <RUN-2>/ ...
```

Manifest 是阶段状态的事实来源。Session 或追加历史写入失败时，已提交的 Run/阶段仍保留，列表可重新发现已提交的 Run；历史可能留有缺口。切换 Run 只改变会话指针；对另一个 Run 显式使用 `--run` 执行不会抢占浏览器或 Session 的选择。笔记不等同于制造审核。

阶段导入若在准备阶段失败，已登记文件不变；若已写入提交意图但还未更新 Manifest，重试原 `import` 或执行 `resume` 会自动重放。处于待审批时，同名同字节的上一批导入可重复请求而不重写；不同字节仍拒绝覆盖。失败阶段已有产物保存于 `attempts/`。如曾被强杀，仍须先确认没有外部任务或工作空间写入再清理残留锁；不要手工移动 `.stage-transactions` 目录来绕过门禁。

## 与大模型配合

进入当前 Workspace 启动 Codex、Grok 或 Trae，先让 Agent 阅读 `AGENTS.md`、`skills/fdm/SKILL.md`，执行 `fdm session panda/huahua --context`，确认当前 Run 和人工门禁；随后再选择执行命令。**项目会话是可跨模型客户端传递的工程上下文，不是对外部聊天历史的伪造恢复。**

[返回 README](../README.md) · [Windows Quickstart](quickstart.md) · [架构设计](architecture.md)

## 设计快照与恢复

工作版本（Run）记录当前执行进度，设计快照固定某一刻的设计、流程、参考资料、已确认输入、已完成产物及其阶段报告。保存后可以继续运行原任务。选择旧快照只更新项目会话中的 selected_version，不移动 active_run，不覆盖现有文件，也不会恢复外部进程、授权发布或发起打印。

**Web 使用**：打开项目的「设计快照」，点击「保存当前快照」。在列表中点「恢复快照」会先校验文件，再显示副本目录。页面下方的制作流程仍属于当前工作版本。选择「从快照重新配色」可从标准上色快照的原始 3MF 和冻结参考图创建新工作版本，需要重新确认源工程、配置配色并验收。其他流程可在显示的目录下取回产物，按原有导入流程继续工作。

**CLI 使用**：以下 PowerShell 示例中的项目、Run 和预检阶段须对应实际工程。每个命令均输出 JSON。

```powershell
$project = "examples/paint"
$run = "<已有 Run ID>"
$base = fdm impact $project --run $run --stage recolor | ConvertFrom-Json
$saved = fdm version $project save --run $run --base-sha256 $base.base_sha256 | ConvertFrom-Json
$list = fdm version $project list | ConvertFrom-Json
fdm version $project verify $saved.version
fdm version $project restore $saved.version --revision $list.revision
$request = [guid]::NewGuid().ToString("N")
fdm version $project fork-recolor $saved.version --request-id $request
```

- 保存必须有已完成或已审核的产物。存在未确认文件、执行失败、运行中、回执未知或未完成的阶段事务时，先处理相应任务。没有产物的后续待办可以保持未完成。
- 保存相同清单返回同一快照。恢复前重新获取列表，若另一客户端已切换选择，请重新核对目标和 revision。派生请求响应丢失时使用相同请求 ID 重试。
- 列表只检查清单摘要。verify、restore 和从快照派生会检查副本文件及其阶段契约。清单摘要不能证明来源真实性。历史切片和审批仅作记录，实际交付仍须走 validate 和 release。
- 每次保存会复制所需文件，请预留磁盘空间。快照不包含未入清单的本机工具配置、日志、失败尝试或外部客户端对话。请勿直接编辑快照目录。
