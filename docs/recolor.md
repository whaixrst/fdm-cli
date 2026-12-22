# 已有 3MF 上色与局部改色（Recolor v1）

本流程用于已有高质量几何模型。输入 Bambu Studio 工程，按参考图上色或编辑已有整面涂装，
输出原始几何不变、带原生 paint_color 涂装的工程 3MF。当前为待实机验证的第一版，
不宣称任意照片可一键上色。

## 适用范围

- 单一网格、单一 build item、未切片的 Bambu Studio 工程；非任意标准 3MF。
- 在 Studio 中先配置实际要使用的 2–8 个耗材槽，再保存 source.3mf。
  不自动替换打印机、耗材、支撑或机器 G-code 配置。第三方工程先人工检查配置。
- 按图上色时，参考图必须为与模型局部坐标一致的正交 RGBA PNG（透明背景），支持六个方向。
  真实照片与模型造型、姿态或透视差异较大时需要先完成对齐。
- v1 使用可见面光栅投影、显式参考 RGB 到耗材槽映射，尚未接入 Hunyuan3D-Paint、
  自动语义分割、自动相机配准或局部子三角面涂装。
- 原始大三角面跨越多种颜色时不能精确表现边界；细碎面或遮挡面可能无有效像素。
  默认不为这些面猜色。只有用户明确在计划中提供 unresolved_slot 才允许统一填充。
- 3MF 内已有的缩略图可能仍显示旧颜色；以 Studio 重开后的模型及切片预览为准。
  源工程许可限制仍适用，重新分享前核对许可。

## 局部改色

适用于每个三角面都有可识别的整面涂装、耗材槽已配置好的工程。缺色、未知编码和子三角面涂装会阻止局部改色。按图上色会重新分配所有面，保留旧色时请选局部改色。

1. 安装下方上色依赖。Web 选择「已有模型编辑」，无需上传参考图。新建版本，导入源工程并人工确认。也可以从已完成上色的模型预览点击「基于上色结果继续改色」。CLI 在下方配色分支命令中加 `--painted`，以复核后的父版本 `recolor/model.3mf` 作为新源工程。
2. 在「配置颜色」中拖动旋转，单击选择或取消三角面。勾选「扩选相连同色面」可选中通过共边相连、耗材槽相同的区域。仅共顶点或空间上分离的区域不会一起选中。橙色表示选区。输入名称，例如「正面」，核对选面数和目标槽。
3. 也可在当前版本项目对话中输入「把正面改为槽 2」，点击「预填」应用到同名选区。若使用上色结果创建分支，可复用直接父版本中同名的已审核区域。父方案被移走或发生变化时需重新选择。只读取当前版本最后一条消息，要求为用户发出的上述格式。此功能无需模型，不自动识别器官或部件。
4. 点击「导入局部改色方案」，在预览中核对位置和颜色后再人工确认。单独运行 `fdm run PROJECT --run RUN --target recolor` 后检查 `recolor/color-report.json` 的实际改色面数、受保护面数和各区域原槽分布。切片及验收仍需另外执行。

Web 每次生成一个命名区域。手写 `color-plan.json` 可包含多个互不重叠的区域，沿用下方导入和审批命令。将示例摘要替换为源 3MF 的小写 SHA-256，面编号按源网格 triangle 顺序从 0 开始，耗材槽从 1 开始。

```json
{
  "schema": "fdm.recolor.regions.v1",
  "source_sha256": "<源工程 SHA-256>",
  "regions": [{"name": "正面", "faces": [0, 1], "slot": 2}]
}
```

每个区域必须实际改变至少一个面，须保留至少一个未选面，输出至少使用两个耗材槽。选区边界受原三角面限制。网页预览只展示局部网格坐标和配置色，须在 Bambu Studio 中重开核对。

## Windows 操作（按图上色）

在源码目录安装（已有 workspace 不需要删除或覆盖）：

~~~powershell
py -3.12 -m pip install --user ".[recolor]"
cd D:\FDM-Workspace
fdm init
fdm new ace --series ultraman --route recolor
~~~

把对齐后的 front.png、back.png、left.png、right.png 等复制到
projects/ultraman/ace/references/views/，然后创建 Run（参考图随 Run 快照冻结）。也可以在 Web 的「项目待用参考图」中上传六个方向的 RGBA PNG；网页可在「配置颜色」步骤填写投影框、参考色、耗材槽和未决面策略，生成并导入方案。配准仍需人工完成。

~~~powershell
fdm new-run ultraman/ace
$RUN = (Get-ChildItem projects/ultraman/ace/runs -Directory |
  Sort-Object Name -Descending | Select-Object -First 1).Name
fdm run ultraman/ace --run $RUN --until source
fdm import ultraman/ace --run $RUN source D:/models/source.3mf
fdm approve ultraman/ace --run $RUN source --by owner --note "确认原模型和项目耗材"
fdm resume ultraman/ace --run $RUN --until color-plan
~~~

准备 color-plan.json。以下只演示格式，像素坐标和颜色必须匹配实际照片及工程：

~~~json
{
  "schema": "fdm.recolor.views.v1",
  "palette": {
    "1": "#BFC1C3",
    "2": "#C52331"
  },
  "views": [
    {"direction": "front", "image": "views/front.png", "box": [20, 10, 492, 502]},
    {"direction": "back", "image": "views/back.png", "box": [20, 10, 492, 502]},
    {"direction": "left", "image": "views/left.png", "box": [80, 10, 432, 502]},
    {"direction": "right", "image": "views/right.png", "box": [80, 10, 432, 502]}
  ],
  "max_rgb_distance": 80,
  "min_vote_fraction": 0.6
}
~~~

- palette 的 key 是工程中从 1 开始的耗材槽编号，value 是参考图中的目标 RGB，
  可以与实际耗材的显示 RGB 不同，避免把阴影等当作新耗材。
- box 是该视图中原模型投影外接矩形的像素边界（左、上、右、下），不是固定尺寸。
- 模型局部轴约定 Z 向上，front 相机在 -Y、back 在 +Y、left 在 -X、right 在 +X。
  top 在 +Z（图像上方 +Y），bottom 在 -Z（图像上方 -Y）。
  源工程实例旋转与局部轴不一致时，必须以局部网格的方向配准。
- 如经检查确实希望所有未决面用槽 1，可显式增加 "unresolved_slot": 1。
  这不是自动识别结果；报告仍记录未决面和未观察到的面数。

~~~powershell
fdm import ultraman/ace --run $RUN color-plan D:/models/color-plan.json
fdm approve ultraman/ace --run $RUN color-plan --by owner --note "已确认视图与耗材映射"
fdm resume ultraman/ace --run $RUN --until recolor --verbose
fdm report ultraman/ace --run $RUN
~~~

检查 Run 下 recolor/model.3mf 和 recolor/color-report.json。
如果未决面阻断，检查同目录 coverage.json；调整输入或计划并新建 Run。
不要直接修改历史 Run 或代替人工审批。用 Studio 打开候选 3MF，
检查几何、颜色边界及耗材配置，确认后再运行真实切片：

~~~powershell
fdm resume ultraman/ace --run $RUN
~~~

默认进入 slice、slice-audit 和最终 review。真实切片需配置 bambu_studio_exe，
完成后提供 review.md，明确颜色、支撑、实际耗材和未决面检查结论，
手工导入并审批 review，再执行 fdm validate。未经实物测试不能宣称成品合格。

## 阶段契约

source → color-plan → recolor → slice → slice-audit → review

recolor 写入面级 paint_color；不重建/重网格化、不改变顶点、三角面索引、
组件和配置。slice-audit 重新投影参考图、核对实际涂装和非涂装数据，
绑定当前色彩报告及切片 SHA，并复用逐盘实际挤出刀路审计。
最终 validate/release 重算审计，不能人工导入伪造的涂装或审计产物。
这些检查不证明照片自动配准正确、耗材物理颜色一致、AMS 映射正确或真实打印成功。

实现依据：[Bambu Studio TriangleSelector](https://github.com/bambulab/BambuStudio/blob/master/src/libslic3r/TriangleSelector.cpp)。
原生涂装编码采用整面状态，不进行几何细分。CI 的合成网格测试仅验证编码和投影机制，
Bambu Studio/P3C 的真实多色验收仍待执行。

## 从已有版本重新配色

适用于内置标准 recolor.v3 流程。确认源工程后，可以在 Web 点击「基于此版本重新配色」。新版本复制旧版本冻结的原始 3MF、设计、流程与参考资料，不采用项目待用图片。新版本停在源工程待确认。重新确认原件后，配置并审核新的配色计划。旧面漆、审批、切片和验收结果不会继承。需要更换源工程或参考图时使用「新建版本」。

PowerShell 下可通过同一接口预检并创建分支。先将变量换成已有项目和版本。

```powershell
$project = "examples/paint"
$base = "<已有 Run ID>"
$impact = fdm impact $project --run $base --stage color-plan | ConvertFrom-Json
$impact.affected
$request = [guid]::NewGuid().ToString("N")
$child = fdm fork-recolor $project --run $base --base-sha256 $impact.base_sha256 --request-id $request | ConvertFrom-Json
fdm status $project
```

如果响应丢失，使用原请求 ID 和原摘要重试最后的 fork-recolor 命令。基线发生变化时重新预检。新分支的 manifest.recolor_base 记录父 Run 和摘要。按上文完成 source 和 color-plan 两次人工确认后，可单独运行上色。

```powershell
fdm run $project --run $child.run_id --target recolor
fdm session $project --use $base
```

最后一行切回旧版本，保留新分支。版本选择不会复原同一 Run 内的任意历史操作。发布前仍需实际切片、逐盘审计和人工验收。

## 单盘多色切片复核

新版标准模板在 `slice-audit` 上设置 `"material_policy": "bambu-object-slots-v1"`。已有工作空间保留原模板。要启用这项检查，请在项目的 `pipeline.json` 或工作空间的 `workflows/pipelines/recolor.v3.json` 中给改色审计阶段添加上述配置，然后新建 Run。旧 Run 和从旧快照直接派生的分支沿用冻结策略。旧报告没有 `materials` 字段，无法据此确认对象用料。

运行 `fdm resume PROJECT --run RUN --until slice-audit` 后，检查 `slice-audit/slice-validation.json` 的 `materials` 和工作台的「切片用料核对」。该策略适用于单网格、单盘、完整保留网格及整面涂装的 Bambu 工程。已在 Bambu Studio 02.09.02.62 的 A1 双色试件上验证。

- 比较上色工程和切片工程的顶点、面索引及逐面槽位。重排网格、缺失模型或缺失涂色也会中止复核。
- 对照两份工程的机型、喷嘴直径、打印和耗材预设名称、材料类型及槽位颜色。预设名称相同无法证明所有自定义参数相同。
- 读取 `Metadata/slice_info.config`，按盘号关联 G-code 并核对 Studio 版本。标记用于对象的耗材槽集合必须与涂色面使用的槽集合一致，每槽必须有正的预计克重。仅支撑使用的槽不计入对象槽集合。缺少这些元数据的切片器版本无法通过此策略。
- `fdm validate`、发布和完整证据包的 `fdm verify-release` 会重算并比较报告。离线复验无需安装 Studio。

每槽克重来自切片器估算，可能包括冲刷等消耗。内嵌缩略图可能保留旧颜色。人工验收前请在 Studio 中检查实际预览、逐层走线、耗材和 AMS 映射。此检查无法证明每条走线的真实用料、物理色差或成品质量。
