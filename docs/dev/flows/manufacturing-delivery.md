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

## 自动配置与大刀路

- `core/delivery.py::prepare` 按当前 Run 的拆件或多色设计选择试算方式。独立确认和 CLI `--prepare` 共用逻辑。模板和预设摘要、设备程序摘要、排盘及活动版本进入基线。项目诊断锁内生成临时副本，工作空间锁内重新检查，完整目录原子改名为 BASELINE.prepared。仅同基线可重放。读取时复查结果摘要、工程摘要，下载还需匹配页面显示的摘要。模板或预设变化后重新生成，旧文件不作为新版本证据。
- `slicing/plates.py::build` 保留原网格和排盘位置，按设备宽度的 1.2 倍偏移第二盘，向模板写入盘号和对象实例。核对模板对象、切片对象、槽位、网格、变换、每盘材料和有效刀路。仅支持单材料一至两盘。原几何导出入口保持独立。Bambu Studio 02.09.02.62 使用不同模板机型切换到目标机型的 estimate-mode，结果只供诊断。
- `slicing/plates.py::color_trials` 按齿轮设计颜色复制同材料预设，调用现有逐面涂色与核对工具。第二轮取原层高 1.2 倍与喷嘴直径 0.6 倍中的小值，若无法增加则取原层高 0.8 倍。复测源设计运动，在工程中保留原始网格。两轮估算均不自动采用。
- 工程预览按 G-code 成员名匹配盘号，避免依赖 ZIP 内顺序。超过 25 万个沉积动作按 20 层查询，解析仍从盘首开始，保持坐标、挤出和换料状态。单次返回最多 25 万段。外部多色上传仍使用整盘预览。
- 真实复测用 `python scripts/verify_plate_delivery.py EXECUTABLE PRESETS_DIR`，预设目录含三份目标预设与两份模板。另加 `--stress` 验证大刀路分组。仅在隔离目录内生成测试件和切片，不需要人工作假验收。

## 台账 M4.1 逐盘支撑检查

`preflight.slice_summary` 对照盘、各耗材支撑标志和按特征标注的实际挤出路径。`validators/support.py::assess` 将模型、支撑分别栅格化，XY 间距取喷嘴直径的一半，线宽按三个像素近似。按实际沉积高度排序，模型与支撑独立分层时，在一个喷嘴直径范围内补齐相邻高度间的占用，避免把仅打印支撑的高度误判为模型开口。

先在模型占用网格填充封闭空腔，检查是否包住支撑。网格接触时保留复核。其余沿打印坐标 ±X、±Y、±Z 检查所有支撑能否一起直线移出。忽略平台，未模拟分段、旋转、夹持、粘结或材料变形。无共同方向不代表无法拆除。仅支持单喷嘴、每盘最多 25 万个沉积动作、5000 个高度、2400 万个网格单元。缺少 assembly 依赖、标注不全、支撑记录冲突、含支撑的盘有圆弧沉积或超限均保留未知。

`recommend` 只在唯一疑点为悬垂且各盘均有退出方向时将复核改为一体试打。困料时须明确允许接头且未锁定装配方向才建议拆分。无支撑沿用几何判断。单色和多色按无支撑或有退出方向、受限或未知、封闭困料的顺序比较，再看原有警告与成本。诊断基线包含 `support-access.v1`，旧缓存需重新试算。复跑见 R017。所有结果保留 `physical_verified=false`。

## 台账 M4.7 从异常层到修订 Run

1. 在通用机械项目的单盘单色对比中选中桥接或悬垂层。Web 通过 `POST /api/delivery-risk` 传入 project、run、risk，CLI 从 `fdm delivery PROJECT --run RUN --guide-risk JSON` 读取相同 risk 对象。字段包括 baseline、context_id、request_id（32 位小写十六进制）、index（0 或 1）、layer（从 1 开始的沉积层序号）、archive（预览的 3MF SHA-256）。服务端持工作空间锁，校验活动版本，重读工程、标注和逆变换。拒绝客户端指定坐标。相同请求重放只写一次。
2. `core/slice_risk.py::guide` 取该层所有桥接、悬垂线段端点的模型 XYZ 包围盒，各侧向外扩一个喷嘴直径。相距较远的标注会合并为一个范围，范围内可能包含无关路径。原层与统计区域的支撑段数可以不同。通过项目对话交给外部 Agent，沿用 `design_inputs` 和通用机械设计计划入口。最后一条用户指令来自同一活动 Run 时，`mechanical_spec` 绑定原证据并要求目标不变。提交新指令后按新的方向规划。计划读取、执行与发布模型前保留原有上下文和授权检查。
3. 修订 Run 要单独确认两轮试算。按原轮次、预设、填充和朝向对照。两份工程各自逆变换到模型坐标。对各层线段逐轴裁剪，汇总落入原区域的非零长度、风险段、支撑段，并列出整盘风险段。统计依据为切片器注释，不能证明不同设计的语义特征相同，不能以段数单独判断质量。全盘需具备完整的直线沉积路径，使用已有交互预览上限。外部工程、多色、分盘和仅有预览的其他路线不进入该链路。
4. 真实切片复跑用 `python scripts/verify_risk_recheck.py EXECUTABLE PRESETS_DIR`。使用 R018 的可信设备、工艺和耗材预设，临时工作空间内两次建模、四次切片，复查替换工程、模型和修改预设后不能展示旧结论。脚本提供固定机械指令，未接入模型服务。

## 台账 M4.8 单件生产与发布

- `core/harness.py::plan` 仅在显式指定 body_filament 时为无材质的收纳盒或机械实体冻结单色分配。仅当 Blender 对象完全没有材质槽时才使用 __unassigned__。原有颜色、未映射材质和多件装配不能靠该配置覆盖。
- 源模型单独验收后，执行标准 operators 流程，直到 Parts 匹配原模型。Web 的 `POST /api/delivery-production-draft` 和 CLI 的 `fdm delivery PROJECT --run RUN --production-draft BASELINE NEW_DIR` 共用 `core/delivery.py::production_draft`。版本和预设变化即丢弃结果。使用 profiles/delivery 下展开的 machine、process、filament 三份 JSON，按当前推荐朝向在盘上居中。该流程直接加载目标设备，不调用估算模式。仅支持单盘、单对象、单槽、保持原始几何的工程，依赖 assembly。
- 输出未切片的 model.3mf 和 assembly_review 为空的 package-receipt.json。用户须在 Studio 核对后填写记录，导入文件后仍需审批。按标准 Bambu、独立审计和终审流程继续，发布时使用 --include-evidence。详见[证据契约](../contracts/evidence.md)和[用户操作](../../web-ui.md#制造交付中心)。
- 显式集成回归用 `python tests/live_production_release.py STUDIO BLENDER PRESETS_DIR`。仅使用可信的本机可执行文件和展开的 P1S、0.4 mm、PLA Basic 预设。临时项目内审批均为测试夹具，脚本不读取用户项目、不打印。移走原 Run 后先验证完整包，再逐项修改文件、审批、回执和几何，最后恢复复测。P1S 和 P3C 只在明确的机器结束块识别 T255。未识别机型、启动段 T1000 或模型段超范围工具均保持拒绝。
