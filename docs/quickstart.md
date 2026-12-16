# 快速开始（v0.7，Windows / PowerShell）

本页记录当前可运行的工程步骤。**这是一条手动导入源 GLB 的 DFAM 检测流程，不是完整的图片到打印自动化。**

## 安装与初始化

需要 Python 3.10+，建议独立于 ComfyUI 环境安装。

```powershell
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
py -3.12 -m pip install --user .
fdm --version
```

选择自己的工作目录（以下路径只是示例）：

```powershell
mkdir D:\AI-3D
cd D:\AI-3D
fdm init
Copy-Item config.local.example.json config.local.json
```

根据本机情况填写 `config.local.json` 中的 `comfyui_url`、`blender_exe`、`bambu_studio_exe`，然后执行：

```powershell
fdm doctor
fdm smoke --blender
```

## 运行通用 DFAM 分析

```powershell
fdm new model --series demo
Copy-Item workflows/pipelines/manufacturability.v3.json projects/demo/model/pipeline.json
fdm new-run demo/model
```

记录 `new-run` 输出的实际 `RUN_ID`。将实际待检查 GLB 的**副本**命名为 `source.glb`：

```powershell
fdm run demo/model --run <RUN_ID> --until generate
fdm import demo/model --run <RUN_ID> generate "D:/models/source.glb"
fdm approve demo/model --run <RUN_ID> generate --by owner --note "已审核源模型"
fdm resume demo/model --run <RUN_ID> --until verify --verbose
```

结果位于对应 Run 中：

- `analyze/analysis.json`：网格与制造风险筛查。
- `plan/manufacturing-plan.json`：制造问题与候选处理策略。
- `manufacture/model.glb`、`manufacture/execution.json`：**只有允许执行保守清理时才存在**。
- `verify/verification.json`：重新检查的结果。

如果 `plan` 返回 `manual_required`，不可为了完成流水线而越过质量门禁。分析是否需要受控修改、人工旁路或创建新 Run。当前切片前还须人工准备合法的 Bambu 3MF 工程。

完整 CLI 帮助见 `fdm --help`；详细诊断见 [maintenance.md](maintenance.md)。
