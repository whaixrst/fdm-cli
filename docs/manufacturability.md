# 通用 DFAM 可制造性设计（目标架构，非 v0.6 已完成清单）

## 0. 决策

**不为花瓣、莲花、动物、奥特曼或某个角色编写专用制造流水线。**

模型的几何形态是输入数据；制造难题（壁厚、悬垂、连通性、支撑、颜色、装配等）才是可复用的业务抽象。特定对象可以使用不同的形态先验或参数化生成器，但这些只能作为通用算子的一种实现，不能成为 DFAM Core 的固定逻辑。

系统目标是：给定 **彩色源模型 + 打印机与耗材 Profile + 目标尺寸 + 外观保真约束**，输出可制造零件集合、工艺配置及可核查证据。没有足够质量证据时，应返回可解释的阻断结果，而非无条件输出所谓最终模型。

## 1. 模块与数据流

```mermaid
flowchart TD
    SRC["源模型 GLB + 设计约束"] --> A["Analyzer"]
    P["Printer / Material Profile"] --> A
    A --> I["Manufacturing Issues + 定位证据"]
    I --> PL["Planner：规则 + 可选 AI Agent"]
    P --> PL
    PL --> DEC{"制造策略"}
    DEC -->|形状基本合格| R["局部网格修复"]
    DEC -->|几何弱特征| T["局部加厚 / 特征简化"]
    DEC -->|复杂悬垂或装饰| S["调整朝向 / 拆件"]
    DEC -->|修复会破坏外观| B["局部参数化重建"]
    DEC -->|无法可靠处理| FAIL["阻断：人工处理 / 重新生成"]
    R --> PART["零件集合"]
    T --> PART
    S --> PART
    B --> PART
    PART --> C["Color Mapper：纹理重投影 / 语义耗材映射"]
    C --> V["Manufacturing Validator"]
    V -->|通过几何门禁| SL["Bambu Studio：切片与支撑检查"]
    V -->|失败| PL
    SL -->|不满足打印约束| PL
    SL -->|可交付候选| H["人工验收 / Release"]
```

系统边界：

- **FDM Core** 只管理 Task/Stage、Artifact、Run、审计、质量门禁和回退。
- **Analyzer、Planner、Operator、Color Mapper、Validator** 是 DFAM 领域能力，不能直接硬编码进 Core 状态机。
- **Blender、ComfyUI、Bambu Studio** 是可替换的计算/执行 Adapter，不承担跨工具的业务策略。
- **Agent** 可以分析视觉和提出制造方案，但执行必须通过受约束、可测试的操作集合；不能用任意生成代码代替质量控制。

## 2. 应识别的问题类别

| issue.kind | 检测证据 | 可选策略 | 错误处理风险 |
|---|---|---|---|
| `disconnected_fragment` | 连通分量、体积、与主体位置关系 | 分类保留、删除、组合或独立打印 | 误删合理的独立装配零件 |
| `thin_wall` | 采样厚度、目标喷嘴/线宽 | 局部加厚、几何重建 | 破坏比例、遮挡或外观 |
| `small_feature` | 局部最小特征尺寸 | 保留重点、局部简化、放大模型 | 损失角色识别特征 |
| `overhang_support` | 方向、悬垂角度、支撑接触风险 | 重定向、拆件、辅助连接、结构重建 | 支撑难拆与表面损伤 |
| `self_intersection` | 自交位置、面索引 | 局部修复、布尔重建 | 大面积 Remesh 丢失纹理 |
| `nonmanifold` | 边界边、非流形边 | 封孔、修补表面、分离合法壳 | 把设计开口错误封死 |
| `color_region` | 语义区域与纹理差异 | 分区着色、材料映射、贴图重投影 | 丢失眼圈、标志、花纹 |
| `assembly` | 零件接触、装配方向与接口 | 榫卯/插柱/卡扣/胶合、公差验证 | 无法装配或强度不足 |

**任何几何阈值都必须在目标尺寸和工艺 Profile 下解释**。不能将“不止一个连通组件”直接等同于缺陷，也不能把“网格闭合”直接等同于“可打印”。

## 3. 建议的数据契约

下述 JSON 是 **下一阶段建议的设计草案**，不是 v0.6 支持的 API。若实施，需要独立版本化 Schema 与兼容性测试。

`issues.json`：

```json
{
  "schema": "fdm.manufacturability.issues.v1",
  "source_artifact": "source-mesh",
  "units": "mm",
  "printer_profile": "printer-profile-id",
  "issues": [
    {
      "id": "issue-001",
      "kind": "thin_wall",
      "scope": {"part_id": "part-2", "face_ids": [12, 13]},
      "measured": {"min_thickness_mm": 0.5},
      "policy": {"min_thickness_mm": 1.2},
      "status": "requires_action"
    }
  ]
}
```

`manufacturing_plan.json`：

```json
{
  "schema": "fdm.manufacturing.plan.vNext",
  "source_artifact": "source-mesh",
  "operations": [
    {
      "id": "op-001",
      "kind": "localized_thicken",
      "targets": ["issue-001"],
      "parameters": {"min_thickness_mm": 1.2},
      "preserve": ["overall_silhouette", "semantic_color_regions"],
      "requires_review": true
    }
  ]
}
```

生产实现必须记录原始产物哈希、工具版本、参数、执行结果、质量损失/失败信息。计划引用的 issue 必须能回溯到实际模型几何；抽象 JSON 不能代替真实网格测量和外观验证。

## 4. 策略选择规则

**保留优先：** 自动修复不得无目标地整体平滑、强制 Voxel Remesh 或全局减面。先定义哪些部位允许修改、哪些特征必须保持。

**局部优先：** 在满足最小壁厚和结构强度的前提下，尽量局部修改，并保留原始模型用于比对。

**复合形态优先考虑拆件：** 薄片、重复装饰、复杂悬垂和多色结构都可评估独立零件方案；并非所有复杂模型都必须拆件。

**参数化是通用能力，不是对象特例：** 对适合几何表达的局部形态，可使用曲线/旋转体/阵列/厚壳等生成算子；特定模型的形状描述是参数，而不是硬编码“莲花”。

**分色在几何变化后复核：** 由纹理和语义定义最终区域，避免粗暴将万色贴图量化成少量灰阶材料。

**制造反馈是独立验证：** 必须在真实尺寸和实际工艺参数下检查壁厚、悬垂、支撑与切片；质量阈值可随材料/喷嘴/打印方向改变。

## 5. 分阶段建设与验收

| 阶段 | 能力 | 验收条件 |
|---|---|---|
| 现有 v0.6 | 基础拓扑扫描、保守清理、日志、哈希、门禁 | 现有单元测试 + 工作站真实 Blender 的 GLB 回归 |
| **优先 P0** | 毫米尺寸确认、厚度与悬垂检测、组件角色区分 | 不同形态测试模型可定位问题；多零件不被简单误判 |
| **P1** | 受约束的加厚、局部修复、朝向与拆件算子 | 对典型薄片/突出物/多组件案例保留目标外观并通过几何复检 |
| **P2** | 分色、装配接口及切片反馈 | 实际材料映射正确；装配样件与打印支撑满足验收要求 |
| **P3** | AI Planner 通用自动选择策略 | 独立模型集上的质量、失败诊断和人工干预率满足项目目标 |

用至少以下**不同形态的回归模型**评价通用性：单体有机雕像、薄片/花瓣状装饰、分叉枝条、细长悬臂、明确多零件组件、多色角色、功能性公差连接件。花瓣只是“薄壁 + 大悬垂 + 复杂装饰”的一个实例，并不是制造逻辑中的专属对象。

## 6. v0.6 已知限制（按代码事实）

当前 `src/fdm/dfam/contracts.py` 的 Planner 仅根据全局 `components`、`non_manifold_edges`、`degenerate_faces` 判断是否允许执行固定的 `remove_loose` / `recalculate_normals`。

当前 `src/fdm/dfam/blender_worker.py` 不做厚度检测、拓扑语义识别、自动分件、自动几何加厚、实际耗材映射或打印方向选择。其 Blender 导入/导出还必须在真实工作站验证材质保真度。

因此本文件是**通用 DFAM 的下一阶段架构设计**，不能被当作已经交付的 v0.6 功能清单。
