# P1：独立零件与明确耗材映射

本阶段导出零件级 GLB 和 `parts.json`；**不等于自动装配、连接件设计或打印认证**。

新建 Run 前，可从 `operators.v3.json` 选择 P1 模板，在 `parts` 阶段修改 `material_map` 与 `filaments`：前者是 **Blender 源材料名 → 耗材 ID**，后者声明耗材的材料类型与参考颜色。示例 `Test_Color` / `pla-red` 只是测试值，不适用于真实角色模型。

制造模型先经过 DFAM Verify。默认模式下 P1 使用真实 Blender 导出每个独立 Mesh 对象为 `parts/part-001.glb` 等文件，生成 `parts.json`，记录对象、零件、材质绑定、SHA256，以及未验证的装配状态。必须完全映射所有可见材质才能通过质量门禁；源模型是单材质贴图时，默认模式不会猜测颜色。

## 自动纹理分色（`auto_material_assignment`，可选）

对于单个贴图网格、但设计需要使用多种耗材颜色的模型，可在 `parts` 阶段显式配置 `auto_material_assignment`，由 Blender Worker 自动把贴图颜色区域拆成单耗材颜色的闭合壳体：

```json
"material_map": {
  "auto:white": "pla-white",
  "auto:black": "pla-black",
  "auto:pink": "pla-pink"
},
"filaments": {
  "pla-white": {"material": "PLA", "color_hex": "#EDE8DC"},
  "pla-black": {"material": "PLA", "color_hex": "#1F1F1F"},
  "pla-pink": {"material": "PLA", "color_hex": "#E59BB4"}
},
"auto_material_assignment": {
  "mode": "texture_color_v1",
  "classes": [
    {"id": "white", "material": "auto:white"},
    {"id": "black", "material": "auto:black"},
    {"id": "pink", "material": "auto:pink"}
  ],
  "rules": [
    {"class": "pink", "hue_ranges": [[285, 360], [0, 22]], "min_saturation": 0.16, "min_value": 0.28},
    {"class": "pink", "hue_ranges": [[25, 70]], "min_saturation": 0.32, "min_value": 0.35,
     "note": "yellow center folds into pink"},
    {"class": "white", "hue_ranges": [[70, 175]], "min_saturation": 0.14, "min_value": 0.2,
     "note": "green stem folds into white"},
    {"class": "black", "max_value": 0.24},
    {"class": "white", "default": true}
  ],
  "solidify_wall_mm": 1.6,
  "cleanup_voxel_mm": 0.3,
  "target_max_dimension_mm": 100,
  "sample_points": 4,
  "label_smoothing_passes": 2,
  "min_island_faces": 500
}
```

规则按顺序**首次匹配**：色彩判定基于 sRGB 值/饱和度/色相区间；`default` 必须唯一且位于最后。Worker 对每个三角形在 UV 质心与三个偏向角点处采样 baseColor 贴图并多数投票，随后按网格邻接做多数平滑、合并小于 `min_island_faces` 的孤立色块，再把每个颜色区域向内 Solidify `solidify_wall_mm`（由 `target_max_dimension_mm` 换算源单位），可选以 `cleanup_voxel_mm` 体素重网格清理，最终检查每个零件为闭合、外向、无非流形边的单色实体。每个零件只含一个材质槽，映射到一个耗材 ID，输出为 `parts/part-001.glb` 等和 `parts.json`。

`parts.json` 的 `auto_material_assignment` 记录分类规则、每类面数、拓扑计数和方法；`semantic_color_verified` 与 `assembly_verified` 始终保持 `false`。自动分色只提供可复核的初始零件，不保证：
- 所有语义颜色/阴影都没有被阈值误分（贴图烘焙阴影、毛色过渡可能造成粗糙或锯齿边界）；
- 各颜色壳体装配后的缝隙、强度、支撑可拆除性和实机打印效果；
- 现有 `package-receipt` v1 仍要求每个放置对象对应单个零件/单个耗材槽，多零件多色工程由人工在 Bambu Studio 中组装与核对。

`package` 仍是人工关卡；必须导入真实 Bambu 工程与核对后的 `package-receipt.json`，之后才能 `slice`、`slice-audit` 与最终 `review`。下一步 P3 再使用已注册的 ComfyUI Workflow 将 Generate 由人工导入替换为自动生成。
