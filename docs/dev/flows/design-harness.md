# 受限设计计划和模型审核

[操作入口](../../web-ui.md)在文字建模下。CLI、Web 和外部 Agent 复用同一组设计接口。项目规则仍要求人工验收。

## 发现与授权

`core/capabilities.py::discover` 对应 capability 命令和 GET /api/capabilities。依赖探测仅检查模块或路径，null 表示仍需确认配置。五条路线的七阶段描述供规划使用。参数化收纳盒、非圆行星齿轮和[通用机械装配](mechanical.md)接入设计执行器。[参考图重建、面色与安装底座](visual-design.md)通过确认的设计计划生成候选。其余生产路径继续由冻结 Pipeline 管理。`core/capabilities.py::invoke` 区分 pipeline 与 design 权限。旧适配器的恢复、超时和提交状态仍由 `adapters/registry.py::run_adapter` 和原流程负责。

`core/harness.py::plan` 获取当前对话、活动版本和设计摘要。规则、外部程序或本地模型只提出初稿。harness/plans 存放按摘要寻址的计划，harness/external.json 指向最新外部提案。Web 读取和执行都需要最新上下文。POST /api/design-execute 必须携带完整计划与单独确认。对话、模型和工具目录都不授予执行权限。

## 执行与交接

`core/harness.py::execute` 以项目内 harness/runtime/fdm.lock 排除重复并发建模。在工作空间锁内检查计划，释放工作空间锁后执行，发布前重新加锁并核对基线。每轮在临时目录运行隔离模式 Python 解释器，只解析有限数值指令，不接受代码、用户路径、任意命令或插件。进程限时 90 秒（所有轮次合计），Unix 上另设每轮 CPU 和文件大小上限。解释器隔离模式不提供操作系统级沙箱。

`validators/organizer.py::measure` 重新读取 STEP，检查实体、尺寸、打印空间和与目标实体的双向差集。STL 和 GLB 分别校验封闭体、连通性、边界及体积。缺失或未知结果阻断发布。复测不通过时只允许在相同目标内切换构造策略。预算耗尽时记录在 harness/failed，不创建 Run。异常退出不自动重试。

`core/harness.py::stage` 随新 Run 原子发表收纳盒 agent/ 或齿轮 inputs/agent/ 记录和 generate/source.glb。标记 awaiting_review，未继承任何审批。按同一计划重放时先校验已有版本和证据。普通轮询只读标识，按需调用 `core/harness.py::evidence`。分析、修正和后续局部编辑沿用冻结的最长边。设计证据仅供本次模型审核，原有制造、切片、发布和离线核验契约不变。

## 工程装配和运动校验

`core/capabilities.py::guidance` 将设计、活动版本、阶段状态及 Run 决策映射到生成式、参数化、上色、改造或混合路线。Web 与 Agent 上下文共享 guidance。missing 是当前阶段提示，摘要没有校验所有文件。实际操作仍由原 Run 决策和门禁控制。遇到未知提交时继续沿用原恢复策略。

`core/planetary.py::proposal` 锁定目标，`core/planetary.py::sections` 在固定中心坐标系下采样非圆行星轮运动并构造太阳轮及内齿圈的扫掠包络。三颗行星轮间隔 120°，内齿圈需要合并全部三个位置的扫掠区域。程序集仅允许指定齿数和偏移，不接收任意用户代码。首轮设计支持规则或外部 Agent 提案。带保持架时由 `core/carrier.py::solids` 在确认的总厚度内生成四根轴、外圈、上下止挡与桥接臂。

`validators/motion.py::measure` 从 3MF 重建五个活动件及可选保持架，比较 GLB 和 STL 的实体边界及体积，使用齿轮高度 75% 处的截面逐角度检查齿轮配对。行星轮之间使用外接圆排除干涉。使用半度步长，同时覆盖生成角度和相邻角度中点。轨迹由程序指定，几何接近不能证明实际啮合和扭矩传递。

齿轮证据写入 inputs/agent 并登记为冻结输入。`validators/frozen_evidence.py::verify_motion_receipt` 绑定 GLB、装配文件、复测结果和计划，覆盖执行、导入、审核及最终核验。完整证据包包含这些输入，普通交付包仍按原有边界处理。零件选区从原 GLB 节点解析，保持三角面序号。局部改动需重新规划，禁止直接套用平滑结果替代原装配。

带保持架时另查初始三维最小距离和每个活动件轴向移动 ±1.4 mm 后的相交体积，两个方向均须大于 0.1 mm³。桥接跨度为估计值。`validators/motion.py::validate_report` 在生成和后续核验时校对五个活动件的测量值与结论，拒绝缺项和非有限值。

## 复测失败与选件改色

`core/harness.py::save_diagnosis` 保存失败时的目标、程序、分项结果和当前上下文。Web 轮询仅读取最新失败摘要，Agent 上下文返回完整诊断。`core/harness.py::redesign` 只在原对话仍有效且失败项限于运动、间隙或接近程度时接受不同的偏移量。可由规则、外部 Agent 或已配置的本地 Ollama 提议，修订不继承授权。

`core/harness.py::paint_plan` 重新解析最近用户消息的选区，只修改命中零件的配色，执行时比对原始 STL 摘要。新版本再次复测。Web 的 POST /api/gear-paint 与 CLI 的 --paint-blank 共用 `core/gear_handoff.py::paint`。先查版本证据，再对照原装配逐面比对 Bambu 单网格、单实例空白工程，允许整体平移及实例绕 Z 轴旋转。按唯一同色槽映射后复用 compile_paint 生成副本。此操作不写入 Run、不签发切片回执，不代表实际设备已装载对应耗材。
