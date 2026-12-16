# P2：基于实际 G-code 的切片证据

`slice_audit` 阶段依赖**真正的 Bambu Studio 切片**，读取导出的 sliced 3MF 内的 G-code，而不是只验证文件扩展名。

生成 `slice-validation.json`，记录 3MF 和 Parts Manifest 哈希、G-code 文件内容哈希、运动指令、带 E 参数的挤出指令、层标记与 T 工具号；最小刀路门禁要求存在挤出指令及足够层数据。对过大或异常的 ZIP/G-code 拒绝处理。

**当前不能验证：** 实际材料消耗、AMS 特定 M620 语义、多色语义映射、支撑可拆除性、薄壁结构强度以及物理打印。没有工具号不意味着材料映射已经验证；`printability_verified` 始终为 `false`。仍须在真实 Bambu Studio 查看支撑、时间、颜色、耗材和模型外观，完成最终人工审核。

CI 采用结构有效的测试 3MF；实机切片需在拥有 Bambu Studio 的设备上验证。
