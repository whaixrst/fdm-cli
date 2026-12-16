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

Manifest 是阶段状态的事实来源。Session 会保留运行过程，但不会把用户手写备注当成制造审核，也不会因重启 CLI 就丢失模型文件。切换 Run 只改变会话指针，不修改任何历史 Run 的产物。

## 与大模型配合

进入当前 Workspace 启动 Codex、Grok 或 Trae，先让 Agent 阅读 `AGENTS.md`、`skills/fdm/SKILL.md`，执行 `fdm session panda/huahua --context`，确认当前 Run 和人工门禁；随后再选择执行命令。**项目会话是可跨模型客户端传递的工程上下文，不是对外部聊天历史的伪造恢复。**

[返回 README](../README.md) · [Windows Quickstart](quickstart.md) · [架构设计](architecture.md)
