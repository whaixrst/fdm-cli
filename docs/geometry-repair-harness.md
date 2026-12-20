# AI 几何修复 Harness

适用对象：`plan` 返回 `manual_required`、需要在流水线之外迭代修复源模型的 AI Agent 或工程师。Harness **不修改历史 Run、不降低 Profile 门槛、不自动批准**。

## 工作流

```powershell
# 1. 读取机器可读修复需求（design.json、Profile 门槛、分析指标、阻断原因、修复链）
fdm repair-brief panda/huahua --run <RUN_ID>

# 2. AI 编写 Blender/Python 修复脚本生成候选 GLB（源 Run 保持不变）
#    例：底面找平、局部加厚、平滑过渡；保留贴图、UV 与材质

# 3. 用官方 DFAM analyze Profile 与 plan_v2 门禁评估候选
fdm repair-eval panda/huahua --run <RUN_ID> candidate.glb --render

# 4. 迭代直到 ready=true，然后提升到项目修复源路径；Workbench 会自动识别候选
fdm repair-eval panda/huahua --run <RUN_ID> candidate.glb --promote
# 在 http://127.0.0.1:8765/ 的 03 制造方案阶段查看候选四视图，点击「确认加载修复模型到当前 Run」
# （CLI 等价流程：fdm repair 会载入当前 Run 并停在待确认，需 fdm approve）
```

`fdm repair-eval` 输出纯 ASCII JSON（便于 Windows 重定向后由 Agent 解析），并保存：

- `projects/.../assets/repair-harness/<sha256>/analysis.json`：官方分析结果；
- `projects/.../assets/repair-harness/<sha256>/evaluation.json`：评估报告，包含：
  - `ready`：是否可提升（闭合单壳、无退化面、官方采样壁厚 ≥ `min_wall_mm`、向下悬垂比 ≤ `max_downward_area_ratio`、`plan_v2` 在新项目 Pipeline 下判定为 `no_change` 或 `execute_reviewed`、贴图字节/UV/材质数量保持）；
  - `plan` 与 `screen_blockers`、`risks`、`summary`、`manufacturability`；
  - `fidelity`：源/候选 GLB 的网格、材质、贴图 SHA-256、UV 属性与尺寸变化率；
  - `previews` / `source_previews`：`--render` 时缓存的四视图渲染路径（`runtime/previews/<sha256>/`）。

## 安全与质量约束

- 候选与当前 Run 或其修复链已记录的源模型哈希相同会被拒绝（防止用未改动的文件反复生成后继 Run）。
- `--promote` 只在 `ready=true` 时把候选复制到项目 `assets/repaired/source.glb`；Workbench 会自动检测到新候选并渲染预览，人工只需点击确认是否加载。加载发生在**当前 Run 内**：旧源模型与分析/方案归档到 `repair-history/attempt-NNN/`，下游阶段重置并自动重跑 analyze/plan（及后续自动阶段直到下一关卡），不新建 Run。
- 评估门槛来自当前项目 `pipeline.json` 的 `analyze.manufacturability` 与 `plan.policy/operator_policy`；不会放宽 `min_wall_mm` 或 `max_downward_area_ratio`。
- 纹理/UV/材质保留作为硬性阻断；尺寸变化超过 10% 会作为警告报告，外观是否可接受仍由人工在渲染预览上确认。
- 官方壁厚/悬垂指标是采样近似（`partial proxy`），不是打印认证；采样通过后仍需人工确认与真实切片审核。

## 花花案例记录（2026-12-19）

基线（Run `20261218T170619144906Z-9cd320f2` 的源模型）：闭合单壳，但采样壁厚最小 0.037 mm（要求 ≥ 1.6 mm）、向下悬垂比 0.167（要求 ≤ 0.15）。

本轮 harness 迭代（候选保留在临时目录，评估报告写入 `assets/repair-harness/<sha256>/evaluation.json`）：

| 候选 | 策略 | 悬垂比 | 采样最小壁厚 | 结论 |
| --- | --- | --- | --- | --- |
| v1 | 底面切平 1.6 mm + 全局顶点法线加厚 | 0.107 | 0.355 mm | 有退化面；花心表面凹凸明显 |
| v2 | 区域遮罩 + 强平滑加厚 | 0.063 | 0.060 mm | 仍有碰撞薄面与退化面 |
| v3/v4/v7 | 更紧花区遮罩 / 均匀膨胀 / 间隙限制均匀膨胀 | 0.06–0.10 | 0.009–0.012 mm | 花瓣间隙拥挤处分层碰撞 |
| v5b | 间隙限制的顶点法线迭代（8 轮） | 0.084 | 0.245 mm | 外观平滑、拓扑干净，采样薄面 17→6 |
| v10b | 面法线向量加厚（12 轮） | 0.057 | 0.284 mm | 采样薄面 17→3，但花心表面较粗糙 |

后续突破（v11，已提升为 `assets/repaired/source.glb`，评估 SHA-256 `6af6eb74…`）：对花瓣区域做 1.0 mm 法线膨胀后使用 0.28 mm 体素重网格（Voxel Remesh）得到单壳闭合实心几何，再用逐三角形最近面 UV 投影（每三角形选取一个最近源面并做重心坐标 UV 插值，避免跨 UV 岛拉伸）恢复贴图。结果：

- 拓扑：1 连通体、0 开放边、0 非流形边、0 退化面；
- 官方采样：最小壁厚 **1.871 mm**（≥ 1.6）、向下悬垂比 **0.0716**（≤ 0.15）、`plan_v2` 判定 **`no_change`**；
- 保真：3 张 PNG 贴图字节一致、UV/材质保留、尺寸变化 2.84%，`ready=true`；
- 脚本保存在 `projects/panda/huahua/assets/repair-harness/scripts/voxel_repair_uv.py`。

Workbench 的 03 阶段会显示 AI 修复进度（评估轮数、通过数、最近壁厚/悬垂指标）并自动识别该候选；人工点击「确认加载修复模型到当前 Run」后，Repair 会在当前 Run 内归档旧输出、刷新项目 Pipeline 快照（含 `allow_no_change`）、重跑 analyze/plan（应得到 `no_change`）并继续后续自动阶段。

## 06 Parts 自动纹理分色与当前 Run 原地恢复（2026-12-19）

修复源通过 `no_change` 后，06 `parts` 曾因旧占位映射（`Test_Color → pla-red`）与实际材质 `Material_0` 不匹配而失败。现在项目 `pipeline.json` 的 `parts` 阶段启用了 `auto_material_assignment`（`texture_color_v1`）：按 design 约束把贴图分为白/黑/粉三色（黄色花心并入粉、绿色茎并入白），每个三角形采样 baseColor 贴图并多数投票，向内 Solidify 1.6 mm、以 0.3 mm 体素重网格清理，输出三个闭合单色 GLB：`part-001` 白、`part-002` 黑、`part-003` 粉，各自映射到 `pla-white` / `pla-black` / `pla-pink`。`parts.json` 记录每类面数、拓扑计数（开放边/非流形边均为 0）及方法；语义颜色、装配与打印仍需人工审核。项目 Pipeline 后续加入了 `label_smoothing_passes: 2` 与 `min_island_faces: 500`（邻接多数平滑与孤立小块清理）以进一步减少碎边和小碎片；当前 Run 的冻结快照保留其已完成的原始 `texture_color_v1` 配置（不加参数），重试或后续新 Run 才会采用项目中的平滑参数。

当前 Run `20261218T170619144906Z-9cd320f2` 通过 `fdm refresh-pipeline`（由 Web 失败阶段重试自动触发）把冻结配置原地更新到 `parts`，旧快照归档于 `pipeline-history/attempt-001/`，不新建 Run；重试 06 后已通过并停留在 07 `package` 人工导入关卡。07 需要人工在 Bambu Studio 用三个零件创建真实 `model.3mf`、按 `package-receipt` 核对对象/盘/槽位后导入并确认。自动分色的已知边界：贴图烘焙阴影/毛色过渡会造成粗糙边界；三色壳体为分别实体化的薄壳，装配缝隙、强度和支撑需人工在 Bambu 预览与实机确认。

## 源模型质量修正候选（2026-12-19，待人工确认加载）

用户反馈第一步 `source.glb` 存在表面切面/不圆润及小腿大面积白色块。诊断结果：

- 切面来自原始 Pixal3D 输出几何本身：原始与修复版本均为致密网格（0.27–0.34 mm 边），但表面法线/形状在 1–5 mm 尺度有起伏；去除 normal/ao/roughness 贴图、重算法线或改用平面着色后切面仍在，并非新 3D 查看器或法线贴图造成。
- 大腿/小腿灰白块来自原始 baseColor 贴图与 UV：直接采样腿部三角面约 63% 黑、28% 中灰、9% 白；参考图为黑色腿部。原 Workbench 预览因光照较暗不明显，新 WebGL PBR 查看器原环境光+主光强度过高（大腿灰区被抬到 ~193/255）而显得像大面积白块。已将查看器调整为较低环境光/主光与 1.0 曝光，减少高光溢出。

AI 修正候选脚本：`projects/panda/huahua/assets/repair-harness/scripts/source_smooth_recolor_uv.py`：

- 对几何做 Smooth（factor 0.5，150 次）消除大部分切面与棱块，高度收缩约 0.3%；
- 用四张参考图做包围盒对齐的正交投影，判断下身体（`z < -0.08`）表面应为黑色/非黑色区域，经面邻接多数平滑后，把黑色区域的 UV 重映射到原贴图内 128×128 干净深色毛发表（纹理、材质、法线/遮蔽图字节保持不变），去掉灰色/白色误色块；
- 顶部/脸部/花心等区域保持原贴图与 UV；参考投影未做逐像素深度遮挡，边界仍有轻微锯齿（毛茸茸边缘），属于已知边界，需要人工在 3D 预览中确认。

候选 SHA-256 `b66e25ff…` 已通过 `fdm repair-eval`：`ready=true`、`plan=no_change`、开放边 0、非流形边 0、退化面 0、单连通体；采样最小壁厚 **2.166 mm**（≥1.6）、向下悬垂比 **0.0734**（≤0.15）、尺寸变化 2.21%，纹理/材质/UV 校验通过；已提升到 `assets/repaired/source.glb`。**尚未写入当前 Run**：Workbench 在 01 与 03 阶段显示候选预览与确认卡片，人工点击「确认加载修复模型到当前 Run」后才会归档当前源模型与所有下游阶段（`repair-history/attempt-NNN`）并原地重跑 analyze/plan/manufacture/verify/parts，直到下一个关卡。该候选为外观/几何优化，不等同打印认证。
