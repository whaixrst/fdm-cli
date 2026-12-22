# v0.3.3 运维与实机验收

## 1. 日志轮转和保留

在已有 config.local.json 中合并以下 logging 字段（不要覆盖其他本机路径）：

```json
{
  "logging": {
    "max_bytes": 5242880,
    "retention_days": 30
  }
}
```

默认 JSONL 分段目标 5 MiB，保留 30 天。max_bytes 允许 1024 至 1073741824，retention_days 允许 1 至 3650；必须是整数。单条超长事件不拆分，可能超过分段目标。每次调用使用唯一 invocation ID，连续分段使用 .0001.jsonl、.0002.jsonl。Workspace 与 Run 下各自保留同一调用的事件。外部引擎 stdout/stderr 保留在阶段 .log 中；下一次执行该阶段前按时间戳和随机后缀归档上一份，**不对运行中的原始输出实时按大小切分**。

普通 CLI 调用会清理其访问的日志目录内已过期的封闭日志；不需要常驻后台任务。显式全工作空间清理：

```powershell
fdm logs-prune --dry-run
fdm logs-prune
```

dry-run 只列出将删除的文件，不提前触发自动清理。扫描 Workspace、项目 Run 和 smoke Run 的日志目录；持有工作空间锁。只删除符合 FDM 文件命名规范的过期 JSONL 组与历史外部日志；保留仍活跃的 invocation、最新外部阶段 .log、未知文件、符号链接及所有模型资产。异常退出留下的 .active 标记不会自动删除；人工确认进程已停止后可移除标记，再执行 dry-run。日志目录按需清理，不是硬性全局磁盘配额。系统临时目录中的回退日志需手工管理。

## 2. Ruff

```bash
python -m pip install -e ".[dev]"
ruff check src tests
python -m unittest discover -s tests -v
```

项目明确选用 E4、E7、E9、F，覆盖错误导入、语法及多语句行、未定义变量、未使用导入等常用规则。兼容导出通过 __all__ 声明，不全局忽略 F401。CI 增加独立 lint Job，失败会使工作流失败，不降低已有六组跨平台测试。此配置不是声称全部 Ruff 可选规则均已启用。

## 3. 实机 smoke

先安装 v0.3.3，进入已有 FDM 工作空间，检查 config.local.json 中 ComfyUI 地址、Blender 和 Bambu Studio 可执行路径。先执行：

```powershell
fdm doctor --verbose
```

Blender 实际后台导入一个封闭立方体、检测并导出 GLB：

```powershell
fdm smoke --blender --verbose
```

ComfyUI 使用用户已验证的 API Workflow、输出节点及真实参考图。例如（节点 ID 仅为占位示例，不是 Pixal3D 默认节点）：

```powershell
fdm smoke --comfy-workflow ".\workflows\comfyui\pixal.api.json" --output-node 99 --upload "12.inputs.image=D:/refs/front.png" --timeout 1800 --verbose
```

重复 --output-node / --upload 可绑定多个输出节点或图像。仅支持通过 history/view 获取的几何输出；自定义节点仅写本地文件时，需使用正式 Pipeline 的 local_outputs 机制。smoke 不下载权重、不启动 ComfyUI 服务、不安装节点，用户负责核实 API Workflow。只使用可信工作流；自定义节点可能有副作用。Bambu Studio 使用已配置的本机原生项目：

```powershell
fdm smoke --bambu-project "D:/models/test-project.3mf" --timeout 1800 --verbose
```

可以合并三个选项执行各引擎独立验收，它们不会自动将前一输出作为后一输入，也不会发送打印任务。输出隔离于：

```text
runtime/smoke/<id>/
  manifest.json
  smoke-report.json
  cube.obj
  02_geometry/
  03_mesh/
  07_slice/
  logs/
```

目录和文件按实际选择的引擎创建。报告记录每个 Adapter 的结构检查或错误、整体成功/失败及 printer_submission=false；任一失败时命令返回非零。它仅验收外部软件接口及产物结构，不证明真实角色还原、语义分色、支撑、完整制造质量或实际打印成功。建议先独立验收各引擎，再运行正式模型 Pipeline。若 ComfyUI 提交结果不确定，应查看该 smoke Run manifest 与服务队列，不要盲目重新发起推理。

## 4. 测试边界

v0.3.3 本地 Linux 源码与 Wheel 测试覆盖 32 项（新增日志轮转、保留、dry-run 和 smoke 测试），smoke 测试使用替身。修复了 macOS 上绑定未监听端口可能超时的连接拒绝测试构造；生产代码仍不把超时视为确定未提交。Ruff 与跨平台结果以 GitHub Actions 为准。真实三款外部软件尚未在本机执行。

## 运行诊断

在工作空间内执行以下命令，标准输出为 `fdm.metrics.v1` JSON。

```powershell
fdm metrics
fdm metrics panda/huahua
fdm metrics panda/huahua --run $RUN_ID
```

命令按日志中的项目和 Run ID 精确过滤。未指定项目时查看整个工作空间。它只扫描保留的 `runtime/logs/cli-*.jsonl` 及轮转分段，不重复统计 Run 副本，不加载模型或修改 Run。查询本身会留下 CLI 日志，查询时不自动清理过期日志。

| 字段 | 含义 |
| --- | --- |
| `timings` | 按层次、阶段和名称提供结束事件数、累计毫秒、最长单次毫秒以及记录到的失败和中断次数 |
| `lock_conflicts` | 创建工作空间写锁时发现已有锁的次数。锁立即返回冲突，Web 调度器在进入写锁前拒绝的请求不计入 |
| `recoveries` | `previous_failure` 表示失败后重跑，`interrupted` 表示恢复中断阶段，`existing_prompt` 表示继续已有 ComfyUI 任务。只有进入运行状态才记录，传入重试参数本身不计数 |
| `stage_failures` | 阶段失败的异常类别或阻断原因。失败后没有重试也会记录 |
| `skipped` | 无法读取的日志段、损坏行和缺失计时。无法识别归属的坏行按工作空间计数 |

排查时先看 `lock` 的持有时间，再看其中的 `stage`、`adapter` 与 `process`。例如双色测试件的一次续跑持锁 587 ms，其中切片阶段 337 ms，Bambu 适配器 301 ms，Bambu Studio 子进程 291 ms。这四个数不能相加。阶段还涉及产物校验和清单保存，适配器包含引擎调用前后的处理。ComfyUI 通过网络工作，适配器时间包括排队、轮询与下载，不能直接换算为 GPU 推理时间。

统计仅覆盖已建立诊断会话并写入对应事件的操作。未绑定 Run ID 的事件仅在更宽范围可见。旧日志缺少耗时的事件不按零毫秒计入，旧子进程记录可能显示 `unknown`。进程被强制终止时可能缺少结束事件，日志轮转清理也会缩短可追溯区间。空结果不能证明从未执行。需要逐次追溯时，用原日志中的 `invocation_id` 关联同一次调用。
