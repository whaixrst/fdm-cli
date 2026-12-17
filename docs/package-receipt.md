# Bambu 3MF 组装交接记录

新版 `operators.v3.json` 和 `auto-generation.v3.json` 的 `package` 仍是人工关卡。使用已复检并导出的零件创建真正的 Bambu Studio 工程；CLI 不会自动摆盘、替用户判断几何是否一致或代签审核。

1. 用 Studio 导入该 Run 的 `parts/parts/*.glb` 对应几何，设置实际摆盘、方向、尺寸、机器/工艺 Profile 和耗材，保存未切片的 `model.3mf`。在 Studio 检查预览并确认项目使用的是这些 Parts。
2. 运行 `fdm package-receipt PROJECT --run RUN_ID /path/to/model.3mf`，得到 `receipt` 草稿和从 3MF 读取的 `project_objects`。路径带空格时加引号。草稿未批准，Part 与 Studio 对象的对应字段都是空值，不会自动匹配。
3. **仅把输出里的 `receipt` 对象**另存为 `package-receipt.json`。对每个 `parts[]` 条目手工确认匹配的 Studio 对象，从 `project_objects[]` 填入 `object_id`、`object_name`、`plate`、`build_transform` 和 1 开始的 `slot`。在 `assembly_review` 写实际人工比对的几何、方向、毫米尺寸与耗材结论。不要修改草稿提取的 SHA-256、Profile 或耗材槽清单。
4. `fdm import PROJECT --run RUN_ID package model.3mf package-receipt.json`，由实际审核者执行 `fdm approve PROJECT --run RUN_ID package --by NAME --note NOTE` 后继续切片。导入不可覆盖；如材料/方向/工程需要更换，请开新 Run。

**v1 明确限制**：每件一项材料分配（多个等价材质映射到同一耗材 ID 可以），每个对象一份正常体积、一份可打印实例、一处盘位。实际工程的设置槽材料和配置色号要与 Parts 的耗材记录相符；此口径不适合重复实例、modifier、多体积/面级混色的工程。Recolor 的面级涂装走独立证据链，不用这个组装记录。

机器检查的是**文件摘要、对象与盘位、3MF 构建变换、Profile/Studio 保存版本，以及配置的材料槽和色号**。GLB 与人工组装进 3MF 的网格是否等价仍由人工确认；没有自动比较几何或验证实际装入 AMS 的耗材。草稿不等于批准，切片及最终 Review 是后续独立环节。
