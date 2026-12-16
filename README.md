# FDM CLI

从参考图到 3D 打印，一个模型通常要经过生成、修改、拆件、分色、切片等好几步。FDM CLI 把这些工作放进同一个项目里，调用 ComfyUI、Blender 和 Bambu Studio，并保存每次尝试的模型、参数和日志。

例如，你想把一张熊猫花花的图片做成多色摆件。ComfyUI 可能已经生成了看着不错的 GLB，但模型上有太薄的叶片、悬空的零件，或者颜色没法直接映射到几卷耗材。FDM CLI 用来组织后面的检查和处理。**当前版本只能自动处理一部分明确的几何问题**，碰到没有把握的情况会停下来，让你决定怎么改。

<p align="center">
  <img src="docs/assets/workflow-overview.svg" width="100%" alt="参考图片经过 ComfyUI 模型生成、Blender 制造处理和 Bambu Studio 切片检查；FDM CLI 在下方管理项目、日志和审核。">
</p>

<p align="center">
  <a href="docs/quickstart.md">Windows 使用指南</a> ·
  <a href="docs/architecture.md">架构与模块说明</a> ·
  <a href="docs/examples/huahua/README.md">花花案例</a> ·
  <a href="docs/maintenance.md">故障排查</a>
</p>

> **v1.1.1 · 正在做真实环境联调。** Python、GitHub CI 和受控 Blender 样件已有测试；还没有在完整的 ComfyUI → Blender → Bambu Studio → P3C 工作站链路上完成验收。它不会直接向打印机发起打印。

## 先跑起来

建议第一次先用**已有的 GLB 文件**测试。这样可以先检查 Blender 和 DFAM 是否工作正常，不必同时解决 AI 生模的问题。

需要 Python 3.10+，Windows 示例使用 PowerShell：

```powershell
git clone https://github.com/whaixrst/fdm-cli.git
cd fdm-cli
py -3.12 -m pip install --user .

# 创建独立工作空间
mkdir D:\FDM-Workspace
cd D:\FDM-Workspace
fdm init
Copy-Item config.local.example.json config.local.json
```

打开 `config.local.json`，填入本机 Blender 和 Bambu Studio 的实际路径。接着运行：

```powershell
fdm doctor
fdm smoke --blender

fdm new panda --series examples
Copy-Item workflows/pipelines/operators.v3.json projects/examples/panda/pipeline.json
fdm new-run examples/panda

$RUN_ID = (Get-ChildItem "projects/examples/panda/runs" -Directory |
  Sort-Object Name -Descending | Select-Object -First 1).Name

fdm run examples/panda --run $RUN_ID --until generate
fdm import examples/panda --run $RUN_ID generate "D:/models/source.glb"
fdm approve examples/panda --run $RUN_ID generate --by owner --note "已检查源模型"
fdm resume examples/panda --run $RUN_ID --until plan --verbose
```

命令中的 `D:/models/source.glb` 要换成你手上的真实 GLB。此时查看 `analyze/analysis.json` 和 `plan/manufacturing-plan.json`，就能知道 Blender 分析出了什么、是否有可以安全执行的制造操作。

如果计划显示 `manual_required`，这是正常的停止结果，说明当前的算子不适合这个模型。不要为了让流程变绿就跳过检查。

想继续到零件导出、Bambu 3MF 和切片审计，见 **[完整 Quickstart](docs/quickstart.md)**。那里也解释了哪些步骤需要自己导入文件、哪些步骤可以交给 CLI 执行。

## 现在做到哪一步了

| 部分 | 已经能做 | 接下来要补 |
| --- | --- | --- |
| **模型生成** | 调用注册的 ComfyUI API 工作流，或者导入现成 GLB | 在真实 Pixal3D 四视图工作流上验证还原质量 |
| **制造处理（DFAM）** | 检查网格；对受限薄片加厚，拆分符合条件的独立几何；修改后复检 | 复杂局部结构、智能拆件和装配连接件 |
| **颜色与零件** | 导出已有独立 Mesh，记录材料到耗材的明确对应关系 | 从纹理自动划分多色区域、验证颜色保真 |
| **切片与审核** | 调用 Bambu Studio；检查 3MF 中的实际 G-code；审核结果与当前文件绑定 | 自动打包、支撑可拆性判断、实物打印验收 |
| **CLI / Agent** | 管理 Project、Run、日志、快照、文件哈希和人工审核；`fdm next` 给出下一步 | 按反馈自动规划多轮改造 |

这里有两个容易混淆的地方。**生成出 GLB 不代表能打印**；**切片审计通过也不代表实物质量合格**。后者还要看颜色、支撑、尺寸和真正的打印结果。

## 系统怎么设计

我们把生产过程分成三个部分，每部分处理一类问题：


| 模块 | 负责什么 | 交给下一步的文件 |
| --- | --- | --- |
| **01 · Model Generation** | 图片转三维模型；可以由 ComfyUI 生成，也可以人工提供 | `source.glb` |
| **02 · DFAM** | 判断结构能否打印，决定是否修改、拆件以及保留哪些材料信息 | `model.glb`、`parts.json` |
| **03 · Slicing & Validation** | 在 Bambu Studio 切片，检查刀路并完成最终人工确认 | `sliced.3mf`、`slice-validation.json` |

**FDM CLI 负责管理流程。** 它知道某一步用了哪张图、哪份模型、哪个参数和软件版本，也负责中断恢复、文件校验和审核。真正生成网格的是 ComfyUI，真正修改网格的是 Blender，切片由 Bambu Studio 完成。后面替换生成模型的方法，不需要把整个 CLI 推倒重写。

<p align="center">
  <a href="docs/architecture.md">
    <img src="docs/assets/system-architecture.svg" width="100%" alt="FDM CLI 软件架构：上层编排与质量门禁；中间是 Model Generation、DFAM 与 Slicing 三个模块；底部保存 Run 快照、产物和审核记录。">
  </a>
</p>

上面是代码的**模块关系**。实际运行时，会再拆成 10 个阶段：

```text
generate → analyze → plan → manufacture → verify
         → parts → package → slice → slice-audit → review
```

`package` 目前需要在 Bambu Studio 中人工创建 3MF；`review` 需要人检查切片预览与成品要求。其他阶段是否可以继续执行，取决于模型和配置，不能默认十步都会顺利完成。

详细的组件职责、输入输出、状态流转和目录设计放在 **[架构文档](docs/architecture.md)**，首页不再塞一张铺满类名的流程图。

## 两种常用做法

**我已经有 GLB 了。** 直接从生成阶段导入，用 Blender 分析网格，再看 `manufacturing-plan.json`。这是目前最容易排查问题的方式，也是推荐的第一轮实机测试路线。

**我只有照片或四视图。** 先把 ComfyUI 的 API Workflow 注册进 CLI，绑定参考图片和 GLB 输出节点。输出进入同样的 DFAM 流程。实际注册方法见 [ComfyUI 接入指南](docs/p3-comfy-agent.md)，使用前要把模板中的示例节点 ID 换成你自己的。

模型工程可以按 `projects/series/model/` 组织。一个模型一个 Project，同一个模型每次生成或修改都新建 Run，因此不会把上一次效果覆盖掉。

## 花花案例

我们一直拿“花花抱莲花”测试这套流程，是因为它同时有几个典型难点：圆润的角色外形、精细五官、薄花瓣、悬空装饰和多色分区。它可以作为以后验证 DFAM 是否真正有用的综合案例。

[**查看花花案例的图片与测试计划**](docs/examples/huahua/README.md)

目前案例页先保留原图、四视图、GLB 和切片截图的位置。**首页的熊猫是流程示意图，不是实际生成或打印成功的模型。** 等拿到可公开放进仓库的参考图片，以及真实 Blender 和 Bambu Studio 输出后，再补前后对比图。

---

**更多文档**　[Windows 快速开始](docs/quickstart.md) · [完整架构](docs/architecture.md) · [DFAM 几何算子](docs/dfam-operators-v0.8.md) · [质量与发布检查](docs/quality-gates.md) · [Workflow Registry](docs/workflow-registry.md) · [开发与测试](docs/maintenance.md) · [变更记录](CHANGELOG.md)
