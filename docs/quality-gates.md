# 质量证据与发布门禁

这份文档说明当前质量门禁能证明什么、不能证明什么。

## 1. 同一份产物，必须对应同一份审计证据

错误模式：旧 `slice-validation.json` 的 `basic_toolpath_ok=true` 与新的 `sliced.3mf` 被一起人工审核。文件各自哈希正确并不证明两者相关联。

**发布策略**：每次 `fdm validate` 或 `fdm release` 都重新读取当前 Run 的 `sliced.3mf`，按冻结的 `slice-audit` Stage 策略统计刀路，并将完整计算结果与当前 `slice-validation.json` 比较。报表的 3MF SHA、零件清单 SHA、策略及逐盘 G-code 摘要须一致。不允许通过 `fdm import` 手工代替独立执行的 `slice-audit` 报告。

`validate`、完整的 `next` 和 `release` 共用发布前检查。冻结 Workflow/API 文件、参考图或快照缺失/被替换会阻止交付；网页状态摘要不会做这轮深检。

**切片输入来源**：v3 `bambu` 阶段只能读取唯一声明的 `bambu-project` 3MF，输出也以 `sliced-project` 产物契约为准。旧模板里的 `input` / `output` 可以保留，但不得与契约冲突。校验和发布会复核切片执行回执中的输入、输出 SHA-256。此前完成但缺少回执的 v3 Bambu 阶段需新建 Run、重新切片和审核；旧 Run 不修改。v2 的路径配置保持不变。外部人工切片应明确使用 `manual` 阶段，不会被认作本 Run 的 Bambu 执行；Recolor 仍要求本 Run 实际执行 Bambu。

若历史审计报告不符合当前口径，不能直接用于新版本 Release；请创建新 Run 并重新审计和审核。

## 2. 切片数据的判断标准

- 按每个嵌入 G-code 文件（通常对应一盘）分别统计**实际正向 E 增量 + XY 移动 + 明确 Z 高度**的沉积层。
- 支持 G1/G01、G2/G3、M82 绝对挤出、M83 相对挤出及 G92 复位。
- Z-hop、纯 Z 调整、回抽、喷嘴预充、注释中的层标记**不能**增加真实打印层数。
- 多盘项目要求**每盘独立**通过最小层数与正向挤出门槛；不能用两盘各一层凑成两层。
- 已在 Bambu Studio `02.09.02.62` 的 A1 / N1 样件验证：识别机器启动块的 `T1000` 与结束块的 `T255`，单独记录，不统计为材料工具号；这些机器块内的挤出不计为打印层。P3C 样件仅确认过结束块的 `T255`，不为它增加启动块例外。未知机型的越界指令、未知/越界工具号或位置不匹配不放行；没有改变最小层数要求。
- 仍不读取完整 Bambu AMS 专有指令语义，不能证明材料/颜色对应关系、支撑可拆除性或物理强度。

## 3. DFAM 拆件验证

`split_disconnected` 的后验复检除了对象数、面数、组件数，还必须确保**每个导出对象**只有一个有效组件、有实际面、无边界/非流形边，且全局无退化面。否则，即使对象数与原始面数都正确，也阻断当前制造计划的 `operation_effective`。

这仍不是对所有自交、尺寸公差和装配干涉的完整检查，不能代替 Bambu 的真实预览与打印样件。

## 4. Blender 兼容性

本次已在 **GitHub Ubuntu / 官方 Blender 4.3.2** 的相同样件上复现两个问题：薄片 Solidify 后 GLB 重导入出现开边，以及两个封闭组件被解释为多个开放面片。原因与 glTF 面法线、UV 接缝及 float32 坐标精度有关。对单个 Mesh 内的重合接缝顶点使用极小的相对容差归并（模型尺度的 1e-6），保持 **闭合门禁不变** 后，4.3.2 回归通过。该容差不是通用网格修复算法，仍需对带真实纹理、点域颜色、精细近邻结构的 GLB 额外验证；Windows 和物理打印未因此获得认证。

## 5. Release 交付包与证据包

**验证等级**与**打包范围**分别记录：

- `structural_archive`：兼容 v2 和未声明等级的历史 v3 Pipeline。通过其声明的结构和证据检查并完成审核，不代表通过统一的制造交接或刀路验收。
- `manufacturing_evidence`：新版推荐 GLB / ComfyUI / Recolor 模板明确声明。必须有独立的 Bambu 执行、相同工程的刀路审计与人工 Review；GLB 路线还必须有独立 DFAM / Parts 及[可核对的组装记录](package-receipt.md)，Recolor 则校验保形上色证据。不允许从低等级归档自动升级，也不会设置 `physical_print_verified=true`。

`validation_grade` 写入 `validate` 的结果和 `release.json`；`evidence` 包可离线重算，不能只修改标签声明更高等级。`delivery/evidence` 描述是否附冻结输入，不代表质量等级：

- `fdm release PROJECT --run RUN_ID --version v1.0` 默认发布 **delivery** 包。不复制 `inputs/` 和 `workflow-sources/` 中的冻结文件；`release.json` 列明省略的引用，并标记不可独立复核。包仍包含阶段产物和快照，可能含有从素材生成的数据；分享前仍需检查内容。
- 另加 `--include-evidence` 显式发布 **evidence** 包：会复制 Manifest 登记的冻结输入及 Pipeline 引用的 Workflow 快照，并在发布前从临时打包目录重验。它可能包含私有图片、工作流及绑定参数，请仅提供给获准的接收者。
- `fdm verify-release PATH` 可在没有原 Workspace 的目录对 evidence 包重验哈希、冻结文件及阶段/审计证据；不会修改包。它不是数字签名、不重跑外部引擎，也不证明实物合格。

### 逐盘结构检查与沉积层数

结构检查和独立审计共用 slicing/motion.py。每盘至少要有一次 G1、G2 或 G3 的 XY 移动伴随正向 E 增量。仅注释、回抽、原地挤出和零增量不满足条件。结构检查允许缺少 Z，独立审计只统计已知 Z 的沉积层，并额外检查工具上限和最低层数。旧归档可读取，重新校验时不符合新条件的产物需要重新切片。运动解析是保守筛查，不能证明实际耗材映射或打印成功。
