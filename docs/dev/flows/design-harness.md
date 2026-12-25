# 受限设计计划和模型审核

[操作入口](../../web-ui.md)在文字建模下。CLI、Web 和外部 Agent 复用同一组设计接口。项目规则仍要求人工验收。

## 发现与授权

`core/capabilities.py::discover` 对应 capability 命令和 GET /api/capabilities。依赖探测仅检查模块或路径，null 表示仍需确认配置。五条路线的七阶段描述供规划使用。当前只有参数化收纳盒接入设计执行器，其余生产路径继续由冻结 Pipeline 管理。`core/capabilities.py::invoke` 区分 pipeline 与 design 权限。旧适配器的恢复、超时和提交状态仍由 `adapters/registry.py::run_adapter` 和原流程负责。

`core/harness.py::plan` 获取当前对话、活动版本和设计摘要。规则、外部程序或本地模型只提出初稿。harness/plans 存放按摘要寻址的计划，harness/external.json 指向最新外部提案。Web 读取和执行都需要最新上下文。POST /api/design-execute 必须携带完整计划与单独确认。对话、模型和工具目录都不授予执行权限。

## 执行与交接

`core/harness.py::execute` 以项目内 harness/runtime/fdm.lock 排除重复并发建模。在工作空间锁内检查计划，释放工作空间锁后执行，发布前重新加锁并核对基线。每轮在临时目录运行隔离模式 Python 解释器，只解析有限数值指令，不接受代码、用户路径、任意命令或插件。进程限时 90 秒（所有轮次合计），Unix 上另设每轮 CPU 和文件大小上限。解释器隔离模式不提供操作系统级沙箱。

`validators/organizer.py::measure` 重新读取 STEP，检查实体、尺寸、打印空间和与目标实体的双向差集。STL 和 GLB 分别校验封闭体、连通性、边界及体积。缺失或未知结果阻断发布。复测不通过时只允许在相同目标内切换构造策略。预算耗尽时记录在 harness/failed，不创建 Run。异常退出不自动重试。

`core/harness.py::stage` 随新 Run 原子发表 agent/ 记录和 generate/source.glb。标记 awaiting_review，未继承任何审批。按同一计划重放时先校验已有版本和证据。普通轮询只读标识，按需调用 `core/harness.py::evidence`。分析、修正和后续局部编辑沿用冻结的最长边。设计证据仅供本次模型审核，原有制造、切片、发布和离线核验契约不变。
