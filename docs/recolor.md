# 已有单色 3MF 上色（Recolor v1）

本流程用于已有高质量几何模型。输入 Bambu Studio 工程和对齐的彩色参考图，
输出原始几何不变、带原生 paint_color 涂装的工程 3MF。当前为待实机验证的第一版，
不宣称任意照片可一键上色。

## 适用范围

- 单一网格、单一 build item、未切片的 Bambu Studio 工程；非任意标准 3MF。
- 在 Studio 中先配置实际要使用的 2–8 个耗材槽，再保存 source.3mf。
  不自动替换打印机、耗材、支撑或机器 G-code 配置。第三方工程先人工检查配置。
- 参考图必须为与模型局部坐标一致的正交 RGBA PNG（透明背景），支持六个方向。
  真实照片与模型造型、姿态或透视差异较大时需要先完成对齐。
- v1 使用可见面光栅投影、显式参考 RGB 到耗材槽映射，尚未接入 Hunyuan3D-Paint、
  自动语义分割、自动相机配准或局部子三角面涂装。
- 原始大三角面跨越多种颜色时不能精确表现边界；细碎面或遮挡面可能无有效像素。
  默认不为这些面猜色。只有用户明确在计划中提供 unresolved_slot 才允许统一填充。
- 3MF 内已有的缩略图可能仍显示旧颜色；以 Studio 重开后的模型及切片预览为准。
  源工程许可限制仍适用，重新分享前核对许可。

## Windows 操作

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
