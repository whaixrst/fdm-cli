# P0：可执行几何算子（v0.8，实验性）

此版本将 `analyze → plan → manufacture → verify` 从“记录风险但不改变模型”
推进为**可执行、受约束、可复检的几何操作**。它不是任意复杂模型的自动修复器。

## 为什么做这两种操作

| Operator | 输入条件 | 执行 | 明确限制 |
|---|---|---|---|
| `solidify_open_sheet` | 单一 Mesh、单连通面片、存在边界、无非流形分叉、薄片包围盒、+Z 朝向支撑风险较低 | Blender Solidify，指定毫米厚度，补边生成封闭网格 | 只处理独立开放薄片，不自动加厚雕像局部、翅膀根部、眼睛或复杂装饰 |
| `split_disconnected` | 单一 Mesh 内至少两块不相连的**封闭**网格；用户明确声明它们是有意设计的多件 | Blender Separate by Loose Parts，不删除原面 | 分件不等于具备装配接口，须后续确认每个零件的用途与打印方向 |

默认 Pipeline 只显式开启独立薄片加厚；`split_disconnected` 必须设置
`allow_split_disconnected=true` **且**
`acknowledge_multibody=true` 才允许由规则 Planner 选用。
绝不按照“连通组件数量多”自动删除零件。

## 操作方式

在现有 v0.7 工作空间新建模型工程，在 `new-run` 之前选择模板：

```powershell
fdm new model --series operator-test
Copy-Item workflows/pipelines/operators.v3.json projects/operator-test/model/pipeline.json
fdm new-run operator-test/model
```

按 [Quickstart](quickstart.md) 将真实 GLB 副本作为 `source.glb` 导入并审核，再执行到 `verify`。
**先用受控的薄片或分件样件测试，不要第一轮就用于高精度有机角色模型。**

结果：
- `analyze/analysis.json`：网格/尺寸/拓扑证据；
- `plan/manufacturing-plan.json`：v2 计划、对象名、前置条件、厚度和来源哈希；
- `manufacture/model.glb`：Blender 实际修改的模型，或 `no_change` 下校验过的原始 GLB 字节副本；
- `manufacture/execution.json`：修改前后数据、材质与 UV 属性数量；
- `verify/verification.json`：操作是否有效、异常项目和未检查的方面。

如果源几何不符合严格前提，Planner 返回 `manual_required`。
不允许通过删除检测证据或绕过 Gate 强制 Release。

新版模板显式启用 `allow_no_change`。此分支要求同一 Profile 下的单一闭合无退化网格、未截断的单壳记录、有可用规模/悬垂采样，以及有覆盖要求且无已知薄壁风险的厚度采样。保持源文件 SHA-256，再用 Blender 独立重扫并重新通过保守筛查，才给 `ready_for_parts=true`。它不记为「改造有效」 (`operation_effective`)，也不证明实际壁厚、自交或可打印性。既有 Pipeline 未启用此选项时行为不变。

## 安全约束

- 不直接运行 Agent 生成的 Python，方案只能使用严格白名单算子。
- 阶段契约记录对象/面数/连通壳/边界边/非流形边和输入 SHA256。
- Blender 二次验证输入对象拓扑；几何执行后重新导出 GLB，再独立扫描产物。
- 薄片采用当前 Profile 的 `target_max_dimension_mm` 换算厚度；**默认不自动缩放 GLB 的世界单位**。
- 统计材料槽与 UV 层保留情况，但**不证明纹理色彩、重要五官、装配或支持可拆性无损**。
- 必须继续经过真实 Bambu Studio 切片与最终人工外观审核。

## 实际验收

该 PR 的单元测试检验计划 Schema、拒绝非法参数、上游哈希和 Gate，另外增加
Blender Headless 样件测试（当执行环境有 Blender 可执行文件时运行）。
没有真实 Blender 的环境只能验证流程控制，不应宣称实际几何质量已经验收。

下一阶段应扩展定位到**局部区域而非整个对象**的算子、保真度测试、真实颜色/材质映射；
不以任何角色或某种花为专门的业务逻辑。
