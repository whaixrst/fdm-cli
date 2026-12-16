# P1：独立零件与明确耗材映射

本阶段新增零件级 GLB 和 `parts.json`；**不等于自动语义拆件、自动装配或多色打印工程**。

新建 Run 前，可从 `operators.v3.json` 选择 P1 模板，在 `parts` 阶段修改 `material_map` 与 `filaments`：前者是 **Blender 源材料名 → 耗材 ID**，后者声明耗材的材料类型与参考颜色。示例 `Test_Color` 只是测试材质名，不适用于真实角色模型。

制造模型先经过 DFAM Verify。P1 使用真实 Blender 导出每个独立 Mesh 对象为 `parts/part-001.glb` 等文件，生成 `parts.json`，记录对象、零件、材质绑定、SHA256，以及未验证的装配状态。必须完全映射所有可见材质才能通过质量门禁；**不会把多张贴图颜色量化成少量耗材或自动改变外观**。

下一步 P2 应使用实际 Bambu Studio 切片结果生成可审计验证报告；P3 再使用已注册的 ComfyUI Workflow 将 Generate 由人工导入替换为自动生成。
