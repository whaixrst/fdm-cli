# M4 制造交付与试打反馈

本阶段目标是把五类设计工作流的产物交给同一套打印准备、交付验收和试打反馈流程。操作人指导方向、提供真实观察并验收，Agent 读取受限的设计和制造证据，工具执行可复核的操作。使用方式见[工作台手册](../../web-ui.md#制造交付中心)。

## 本阶段任务与验收范围

| 任务 | 本轮可验收 | 剩余工作 |
| --- | --- | --- |
| M4.1 打印优化 | 毫米 STL 六向比较、薄壁与悬垂初筛、已拆件排盘与分盘导出 3MF、本机单色诊断切片、Bambu 多色工程用量与逐盘刀路核对 | 按需求自动选择拆件策略，结合多轮实际切片优化支撑和多色换料，在切片器中自动配置分盘工程的设备和工艺 |
| M4.2 统一交付 | 各路线从相同 Web 入口按需核对当前版本，区分待审核、结构归档、制造证据，下载已有文件和核对报告 | 扩展各路线的制造工程自动生成，补齐逐层可视化和风险定位 |
| M4.3 试打反馈 | 记录实际机型、材料、层高和观察，绑定本版产物与诊断，向 Agent 提供上下文。齿轮可预览间隙修订，确认后建新版本并复测 | 跨模型的原因分析和修订策略，真实试打与多轮对照验证 |

M3 的开放式机械建模、外观保护和混合建模验收继续单列。某一齿轮通过采样或试算不能替代这些验收。

## 共用入口与证据

- `core/delivery.py::inspect` 是 CLI 和 Web 的按需入口。先检查当前活动 Run、冻结输入、阶段文件及设计摘要，再调用 `validators/gate.py::report`。轮询不做这类深检。交付清单只列出现有文件，下载还要校验显示时的摘要。只有完整通过且 validation_grade 为 manufacturing_evidence 才显示制造证据通过。结构归档与制造交付的区别见[证据契约](../contracts/evidence.md)。
- `slicing/preflight.py::screen` 在 STL 上回读实体，沿面法线向内采样对向距离。对于多实体装配保留 +Z。若没有可信尺寸或设备预设，限制可用操作。其他流程沿用原有 DFAM 分析和已记录的工程。`slicing/preflight.py::assembly_layout` 先检查拆件和朝向证据，用定向后的 STL 重新测量包围盒，按深度降序逐行摆放，超限另起一盘。
- `core/delivery.py::plate_bytes` 重验基线和零件文件，按毫米坐标平移已定向网格。每盘由 `parts/package.py::write_3mf` 导出独立对象，保留零件名，无耗材和设备配置。
- `core/delivery.py::diagnose` 要求单独确认。诊断只使用本地固定预设和配置的切片器，对临时副本调用 Bambu Studio，复核盘号、机型、用料和真实沉积层。在项目内串行计算，写入缓存前在工作空间锁内重验基线。缓存只保存估算报告。缺少结果、任务中断、预设或清单变化时不得将旧结果绑定到新版本。
- `core/delivery.py::compare_slice` 复用装配三角面匹配及整面槽位核验。`slicing/preflight.py::slice_summary` 复核当前工程的配置、每盘估算和刀路。外部输入不会导入阶段或创建切片回执。工程中的网格及耗材标签匹配无法证明刀路源自该网格。生产流程仍需独立的工程交接、执行回执与切片审计。
- `core/delivery.py::feedback` 在工作空间锁内复核上下文、活动版本、文件与预设后，用 `core/dialogue.py::_append` 一次写入用户反馈和关联信息。请求号只支持原样重放。外部 Agent 读取 print_feedback，本地建议只传递有限观察、目标和估算字段。试打值不能被普通需求解析器直接解释成建模参数。
- `core/delivery.py::trial_plan` 仅允许最新匹配的偏紧或偏松反馈，其他目标固定。保存提案、执行前及创建版本前分别校验基线。新版本仍需审核。没有实机证据时 physical_print_verified 保持 false。

## 回归

```sh
python -m unittest discover -s tests -k delivery -v
python -m unittest discover -s tests -p test_slicing_audit.py -v
node --test tests/workflow.test.cjs
```

浏览器另测切换 Run、文件替换、未配置切片器、用户反馈和修订预览。使用真实机器时单独记录预设、工艺偏差和打印结果。

## S4 增量

上方 M4.1～M4.3 为早期分组。当前编号和未验范围见[台账](../progress.md)。

- `slicing/preflight.py::prepare` 将项目根目录 manufacturing.json 的载荷轴、外观面和连接许可纳入六向比较。它输出建议，保留原装配方向，未提供的轴不参与排序。切换方向后按新方向复核悬垂。配置纳入试算基线，旧缓存留在原处，条件变化需重新确认。
- `core/delivery.py::optimize` 与单次 diagnose 分别确认。两次调用本地切片器，单次 180 秒，工艺只替换填充图案。回读层高、喷嘴、支撑、材料和填充图案。工程必须是可回读的毫米单实例，核对定向网格的三角面及盘内刚体变换。项目诊断锁内计算，工作空间锁内复核，临时目录一次改名发布到 session/diagnostics 下的 BASELINE.rounds。两轮未齐不发布。再次读取核对结果和两份工程摘要，异常需保留损坏目录供排障，移出缓存后重新确认试算。诊断不创建正式回执。
- `core/delivery.py::toolpath` 只接受已登记的当前阶段工程或两轮试算索引。按需调用 `slicing/motion.py::scan_plate`，按真实正挤出且有平面移动的已知起终点绘制。注释仅用于标识桥接、悬垂、支撑等。风险范围由 `slicing/experiment.py::locate` 逆变换至源模型坐标，范围可能覆盖多个独立区域。圆弧使用端点。外部双槽工程在每次预览时再核对逐面配色，工具切换按有沉积的相邻工具统计。冲刷矩阵缺失时保留未知，工具映射不能由槽位表证明。
- 在仓库 Python 3.12 环境用 `python scripts/verify_delivery_slice.py EXECUTABLE PRESETS_DIR` 显式运行真实 C2 临时案例。传入本机 Bambu Studio 可执行文件和可信的三份展开预设所在目录。它会实际切片两次、复用缓存，再分别篡改临时模型、工程和 G-code 验证拦截。没有用户验收或下发打印。
