# 通用 DFAM 制造风险检测与策略规划（v0.7）

> v0.7 将制造检测从“只看网格拓扑”扩展到“在明确尺寸与成型方向下，生成通用制造风险证据”；**不把这些筛查结果称为可打印认证**。

## 作用范围

```text
source.glb + Profile (target size / wall / feature / orientation)
              |
    Blender Manufacturability Scan
              |
  analysis.json (shell bounds / sampled wall proxy / overhang)
              |
  Rule-based Strategy Planner
              |
  manufacturing-plan.json
       |                |
  safe cleanup        manual_required
       |                |
  Independent Check    人工或新 Run 重建
       |
  Bambu Studio slice + human review
```

- `Analyze`：在目标外形最大尺寸 `target_max_dimension_mm` 的假设下，将 GLB 的 Blender 世界坐标映射为毫米**用于测量**，不暗中缩放原始文件。逐连通组件记录尺寸、面数、开口边和非流形边。
- `Overhang`：以 +Z 为候选打印方向，采样统计向下表面面积比例。近似排除与打印底板接触的底面；这**不是**可拆支撑的真实计算。
- `Feature`：使用独立壳的世界轴向包围盒最小尺寸找出“薄特征候选”，**不能代替真实壁厚测量**。
- `Wall`：在 Blender 的 BVH 中对采样面做向内射线，记录可能存在的相向表面距离；采样不足或缺乏命中时无法证明没有薄壁。
- `Planner`：给出问题类别和候选策略，例如局部加厚、重新定向、受控拆件、局部重建或分类保留合法装配件。上述操作**目前仅是候选方案，不是已实现的自动执行算子**。
- `Verify`：重新扫描制造输出，额外提供 `manufacturing_screening_ok`；新模板同时检查基础拓扑和制造风险筛查，没有证据时会阻断。

## 运行

新建项目后，在 `new-run` 之前将 `workflows/pipelines/manufacturability.v3.json` 复制成项目的 `pipeline.json`：

```powershell
fdm new model --series demo
Copy-Item workflows/pipelines/manufacturability.v3.json projects/demo/model/pipeline.json
fdm new-run demo/model
```

随后按 [README](../README.md) 的步骤导入实际 `source.glb`，审查后运行 `fdm resume ... --until verify`。切片、真实耗材映射、装配检查及发布仍须使用后续阶段和人工审核。

**调整参数时先创建新 Run。** 例如目标打印尺寸 160mm，不应在既有 Run 的快照中直接修改 100mm 参数。

```json
{
  "target_max_dimension_mm": 100.0,
  "min_feature_mm": 1.0,
  "min_wall_mm": 1.2,
  "max_overhang_angle_deg": 45.0,
  "max_downward_area_ratio": 0.15,
  "sample_faces": 256
}
```

以上是示例策略阈值，不是特定打印机的官方极限；需依据喷嘴、材料、层高、比例与实际打印方向校准。

## 回归模型与可制造性边界

通用性以**单体雕像、薄片/叶片、细长悬臂、明确多零件装配、纹理复杂有机体、多色外观模型、功能公差连接件**等不同几何类别验证；不按角色名称编写分支。

当前 v0.7 不实现：精确最小壁厚、自交定位、自动支撑生成、结构强度评估、自动语义拆件与连接器、局部加厚或参数化重建、颜色重投影、Bambu 多色工程自动生成。

若源模型包含多组件，`max_components: null` 表示**不因数量直接判为拓扑缺陷**；仍会生成 `multiple_shells` 风险，要求判断哪些是有意设计的独立零件。对于薄特征、疑似薄壁和支撑风险，同样**优先标记和建议策略，而不是破坏原始模型**。

## 实际测试

CI 通过只能证明纯 Python 风险分类、阶段契约、工具调度和既有回归逻辑；完整的 Blender BVH 测量、GLB 材质保真和 Bambu 打印效果必须在真实工作站通过可视化与切片验证，不能把单元测试当成实机验收。
