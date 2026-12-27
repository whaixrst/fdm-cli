# S2 · 参考图重建、面色与安装结构

[操作说明](../../candidates.md) · [交互边界](../domains/web.md) · [机械运动](mechanical.md) · [案例记录](../acceptance.md)

## 从计划到候选

1. 参考图项目使用 `core/harness.py::plan`。分支由项目类型决定，不能通过请求指定任意引擎。外部 Agent 提案和 Web 生成的计划均绑定对话、设计、参考图内容及各视图最低 IoU。用户核对后单独确认。
2. `core/visual_plan.py::execute` 复用设计项目锁。在工作空间锁中核对计划，锁外生成临时副本，提交前再次校验。90 秒为阶段间检查及提交期限，运行中的本地几何计算不会被强制中断。只调用内置轮廓工具，不提交 ComfyUI。正面拉伸有一面未通过即改用多向求交，最多两轮。
3. `validators/appearance.py::compare` 读取生成几何的投影，按 96 × 96 格输出每面交并比、缺失和多余区域的像素数及包围框。坐标原点在左上，右下界不含。每面独立比较，不能用平均值补偿某个方向。差异图只证明轮廓，纹理、遮挡和身份相似度留给外观验收。
4. 未达标或底座复测失败时写入项目 harness/visual-failure.json。读取 `fdm agent PROJECT context` 中的 visual_failure，先核对最新参考和约束，修订后重新确认。成功后按内容摘要发布到候选库。同一上下文重放核对候选及来源，采用候选是独立操作，只创建待审 Run。修改工作参考图不追溯改写旧候选。

## 分区配色与选区指导

`core/visual_color.py::project` 用三角面朝向、面心投影和预设色板计算面色。先写入正面初稿，再读取 GLB，对照多个方向的选色结果修正不一致的面。无正向投影或无不透明采样的面采用首色并计数。`validators/projection.py::frontmost` 按正交射线深度筛选可见面心，并取每个像素中心最近的面。未提供的视图单独列出。面心采样无法还原面内的细小图案。

`validators/projection.py::evaluate` 对照实际 GLB 回读色号和参考像素的最近色，统计前景错色或缺失数及偏差框。计划可显式指定 regions，按各框内参考目标色的命中比例分别验收，缺少目标像素直接失败。首轮失败进入轮廓求交并重新配色，第二轮失败不发布。重涂前通过 `core/visual_color.py::review_revision` 对冻结输入重复验收，失败时需调整选区或重提计划。区域含义由提案给出，工具不自动识别眼睛、耳朵等语义。颜色是 GLB 预览色，不能证明耗材槽映射。

`core/selection.py::resolve` 将配准候选选区投回各参考视图，给出 reference_boxes、grid、visibility 及选中色槽。只声明空间投影。选区提交和确认沿用上下文及模型摘要。`core/visual_color.py::decode` 只接受本工作台的逐面编码，核对全部坐标和面色。局部改色重算预览，保留未选面和原参考图，创建新候选和待审版本。带面色候选不能直接走无材质平滑。

## 混合造型和修改

- `core/mount.py::combine` 用 frame 将参考画幅映射到毫米，沿 Y 轴在外观下部结合底板，沿 X 居中排列两孔。检查外观与底板的交集、孔道和外观保护；重新读取 GLB，复核体积、边界、连通和孔道。冻结合并后的实际最长边。候选上的轮廓得分只对应安装前的外观。
- `core/mount.py::modify` 要求无材质、沿 Y 轴直拉伸的等厚板，孔边与实际内外轮廓至少相隔 1 mm，明确每单位 1 毫米，选择完整顶部。几何差集验证孔道以外的原实体材料未丢失。最终最长边须与冻结打印尺寸一致。面数变化时只能切换原版、候选和上版，避免将不同拓扑按面号比较。保护检查只覆盖约定实体，不能推广到任意纹理或装配。

- 手动导入静态单网格的平滑与沿法线偏移走 `core/mesh_edit.py::replace_geometry`。追加位置及必要的法线数据，保留原二进制资源。回读核对面序、保护面位置、材质、UV 和内嵌图像。拒绝节点变换、切线和扩展。法线偏移检查闭合体、局部翻面和退化，不能排除所有自交。

## 从安装孔选区重排

采用混合候选后，`core/mount.py::hole_faces` 以冻结的孔距、孔径和 X 轴对称中心识别圆柱壁。选区摘要含 hole_sides 和 mount。只选左右任一孔壁或两孔壁后，提交绝对孔距或孔径。两孔始终对称联动。Agent 可以用 `{"mount_selection":"选区摘要 ID"}` 请求设计计划，Web 使用同一路径。

`core/mount.py::revision` 核对当前消息或所绑定的 Agent 建议、版本、GLB 和原候选。计划只替换指定尺寸，沿用原参考图摘要、外形约束和其他底座参数。`core/visual_plan.py::verify` 在执行和发布候选前重新推导计划。执行先复测外形，再合并底座和检查孔道。指定保护面时，`core/mount.py::check_revision` 在原模型坐标系核对表面覆盖。失败不新增候选或 Run。成功后显示连接交集、X 向边距和孔至外观投影的保守间距，后者按外形 X 包围范围计算。用户另外选择候选才可创建待审版本。

## 回归

```sh
python -m unittest discover -s tests -p test_visual_plan.py -v
python -m unittest discover -s tests -k visual_plan_http -k plate_holes -k slide_and_snap -v
node --test tests/workflow.test.cjs
```

用例使用合成透明 PNG 与真实几何库。另在浏览器检查候选选择、点选改色、差异展示、上版对比和版本切换。
