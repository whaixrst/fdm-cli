# 参考图建模与候选比较

在仓库根目录安装 `python -m pip install ".[reference]"`。所有本地轮廓操作都在 CPU 上执行。ComfyUI 仍使用已注册的工作流和已有的任务恢复机制。手工导入 GLB 的原流程可以照常使用。

## 从哪种输入开始

| 输入 | 操作 | 可以判断什么 |
|---|---|---|
| 一张正面透明 PNG | 正面轮廓拉伸，自定厚度占整幅宽度的比例 | 正面外形和指定厚度 |
| 正面或背面，另加至少一张左侧或右侧图 | 多视图轮廓求交 | 多个正交投影共同允许的体积 |
| 已运行的 ComfyUI 或手工导入版本 | 收录当前版本已完成的 GLB | 将同一版本冻结的参考图与模型投影比对 |
| 外部静态 GLB | CLI 使用 `external` | 保留原始文件，另存轮廓比较结果 |

本地轮廓建模只读取透明通道。准备同尺寸、边长 64–2048 像素的正方形 PNG，姿态、比例、主体高度和旋转中心需要对齐。方向按相机观察位置命名，正面相机在 +Z，左侧相机在 −X，Y 向上。透明通道缩放到 96 × 96 后以 128 为前景阈值，至少需要 16 个前景像素和一个背景像素。完全不透明的照片需先准备透明主体。

本地网格从 96³ 体素提取等值面。它适合检查草模轮廓，无法从轮廓还原背面细节、不可见的凹陷、材质和颜色。厚度按整数体素取整，实际打印尺寸在制造流程中另行设置。

## 网页操作

1. 选择「参考图建模」并创建项目。在「准备素材」点「从参考图生成」，上传正面和可选的侧面等参考图。在「生成与比较候选模型」勾选本次使用的视图。此时不需要新建版本。
2. 先用「正面轮廓拉伸」生成候选，侧面等其他勾选的视图只用于评估。再切换到「多视图轮廓求交」，使用同一组图片生成第二个候选。也可以从已完成或已审核的 generate 阶段收录已有模型。
3. 选择至多两个候选，同时旋转查看轮廓和结构。每张差异图的深灰为重合区域，红色为缺失，青色为多出。各方向 IoU 等于投影和参考图前景的交集像素数除以并集像素数。用来生成候选的视图同时参与评估时，分数只能说明输入轮廓的一致性。
4. 对本地轮廓候选，输入模型顶部占总高的百分比（5–75），点击「平滑并另存」。跨越分界面的三角形也在保护范围内。对比原模型和新候选，原始版本保持不变。
5. 点击「采用此候选」，确认用冻结的参考图、设计和 GLB 创建一个独立的标准 operators.v3 版本。该版本停在模型人工审核，确认后再做几何分析与制造检查。当前项目的生成引擎及旧版本不变。

外部和已有 Run 的 GLB 按最长轴缩放并居中，投影与原画幅可能不同。候选评估支持不超过 64 MiB、30 万三角面的内嵌资源静态 GLB，外部引用、动画、骨骼、形变及必需扩展不支持。不会重新导出这些文件或对它们执行局部平滑。该限制只适用于候选功能。参考图摘要或投影方式不同的分数不宜直接比较。界面不会按最高分自动采用模型。

## CLI 示例

在工作空间根目录创建 `fdm new bottle`，将透明图放入 `projects/misc/bottle/references/original/front.png` 和 `left.png`。以下为 PowerShell 示例。

```powershell
$p = "misc/bottle"
$single = fdm candidate $p extrude --views front left --depth 0.25 | ConvertFrom-Json
$multi = fdm candidate $p hull --views front left | ConvertFrom-Json
$edit = fdm candidate $p smooth $multi.id --top 25 | ConvertFrom-Json
fdm candidate $p list
$run = fdm candidate $p select $edit.id --request-id ([guid]::NewGuid().ToString("N")) | ConvertFrom-Json
fdm report $p --run $run.run_id
```

收录其他来源时可以执行以下命令。

```powershell
fdm candidate $p external path/to/model.glb --views front left
fdm candidate $p run --run RUN_ID --views front
```

`run` 使用该 Run 已冻结的 `inputs/original/<方向>.png`。外部 GLB 使用项目待用图。未明确选择的方向不参与评估。项目内的 `assets/candidates/<摘要>/` 保存模型、所选原图、差异图、设计和来源记录。候选 ID 是 `candidate.json` 的完整 SHA-256。采用时会核验全部文件，选用请求可使用原请求 ID 重试。完整证据归档包含该版本的参考图、来源记录和选中的 GLB，其他候选仍保存在项目内。

## 可选的自动工作流

在自定义 v3 流程中保留标准 generate 的 outputs 和 depends_on，设 `kind` 为 `silhouette`、`operation` 为 `hull`、`views` 为 `["front","left"]`。单图使用 `operation` 为 `extrude`、`views` 为 `["front"]`，另设 `depth` 为 0.25。新建版本时冻结输入，使用 `fdm run PROJECT --run RUN_ID --target generate` 可以只运行建模。该方式直接生成阶段产物，不会自动加入候选库。

## 自动复测与重建

在 Web 的「生成与比较候选模型」中选择「自动复测与重建」，勾选正面及至少一个侧面。输入初稿厚度和每面最低轮廓重合率，预览后确认。任一方向不达标时，工作台会尝试一次多视图求交。两次都不合格时保留诊断，原版本不变。达到阈值后请查看差异图，再决定是否采用候选。

外部 Agent 可在参考图项目提交计划。以下参数要求两张对齐的正方形透明 PNG，文件名为 front.png 和 left.png。将示例存为 visual.json。

```json
{"views":["front","left"],"depth":0.14,"min_iou":0.90,"palette":["#FFFFFF","#000000"]}
```

```sh
fdm harness misc/example --plan visual.json
```

回到 Web 点击「读取 Agent 方案」核对后执行。可省略 palette 只做几何，或提供 2～8 个不同颜色。配色只取可用方向的投影，无法映射的面使用首色。采用后可以在三维视窗中圈选并点色块，预览变化后新建版本。预览色仍需独立转换和核对打印工程。

有配色要求时，Agent 可以在计划里增加 regions 数组。例如下面的字段要求正面顶部参考图中属于第 1 色的前景像素至少 80% 在模型上保持该色。

```json
{"regions":[{"name":"顶部","view":"front","box":[39,15,56,28],"slot":1,"minimum":0.8}]}
```

最多 24 个区域。坐标按 96 × 96 画幅，从左上角开始，右、下边界不含。色号从 1 开始，按色板顺序编号。框内没有该色或覆盖不足会触发复测，第二轮仍失败时不产生候选。局部改色也须保留这些区域要求。缺少参考的方向仍需人工检查。

需要双孔安装底座时，使用下列计划替换配色计划。frame 为参考图整幅边长，width、depth、height 为底座尺寸，pitch 为中心孔距，diameter 为孔径，单位均为毫米。此路径需要 assembly 依赖。两孔须避开外观投影。底座与面色暂不支持在同一计划中组合。

```json
{"views":["front","left"],"depth":0.14,"min_iou":0.90,"base":{"width":92,"depth":57,"height":5,"pitch":78,"diameter":4,"frame":100}}
```
