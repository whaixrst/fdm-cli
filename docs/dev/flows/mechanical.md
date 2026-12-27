# S1 · 从 Agent 计划到机械模型送审

[产品边界](../decisions/0002-agent-workflows.md) · [台账](../progress.md) · [设计执行](design-harness.md)

## 入口与权限

外部 Agent 用 `fdm agent misc/joint context` 读取需求、上下文摘要、工具依赖、最新失败报告及活动设计。计划由 Agent 提供，工作台读取和展示计划，用户单独确认。没有配置外部 Agent 时不会自动生成机械方案。本地模型仍只建议。不能从对话提交任意代码或文件路径。

`core/harness.py::dispatch` 将已确认的设计交给项目锁内的设计执行器，将服务端构造的 ExecutionRequest 交给 `core/run_service.py::run_to_gate`。JSON 不能伪装成这个类型。Web 沿用原有后台任务和错误恢复。旧 Run 仅在下一步允许执行时支持以下 CLI 操作。

```sh
fdm harness misc/joint --pipeline-plan RUN > pipeline-task.json
fdm harness misc/joint --confirm-pipeline pipeline-task.json
```

第二条命令仅在核对计划后使用。限定当前活动版本，重新计算授权范围，在写锁内核对对话、版本和清单。流程在下一决策点停下。导入、审核、外部提交不明和重试仍走[原恢复流程](execution-recovery.md)。设计授权不包含生产阶段。

## 机械任务的输入契约

`core/mechanical.py::validate` 检查 fdm.csg.v1 的有界数字指令。毫米坐标，Z 轴朝上，零件从 0 编号。每件须为一个连通实体。规划时先固定目标，再按依赖组合 csg.build、csg.measure 和可选的 csg.rotate。缺少依赖时停止，不跳过检查。

| 输入 | 定义 |
| --- | --- |
| goal.bed | 三轴可用打印空间，按装配初始姿态比较 |
| goal.bounds | 每件的最小 x、y、z 和三轴长度，按程序顺序排列 |
| goal.probes | 每行依次为 hole 或 pin、零件编号、中心 x、y、起始 z、半径、高度。孔内为空且外侧 0.1 mm 环带有材料，轴芯有材料且外环为空 |
| goal.rotation | 可选，依次为活动件编号、竖轴 x、y、从零开始的有符号终止角度、最小允许间隙。提供后强制运动检查 |
| program | 1～8 个零件，每件 1～24 行。box 和 cut 后接最小坐标及长宽高，cylinder 和 bore 后接中心 x、y、起始 z、半径、高度。首行须为正实体 |
| repairs | 可选，至多两组含 on 和 program 的对象。按顺序仅在对应检查失败时改用指定程序，目标固定 |
| revision_of | 前次失败报告的 diagnosis_id。修订须引用同一上下文最新报告，不能重用刚失败的程序或更换验收目标 |

`validators/mechanical.py::measure` 从 STEP 回读尺寸、实体、相互分离、探针和打印空间，按零件核对 STL 和 GLB 的封闭性、包围盒及体积。`validators/mechanical.py::rotate` 按最大 1° 步长含首尾采样活动件相对其他零件的最近距离。无法证明角度之间连续无碰撞、轴向保持、载荷或实物装配。通过后仅创建待审版本。

## C6 复现输入

在临时工作空间执行 `fdm new joint --text-kind mechanical --brief '双安装孔折叠支架，竖轴半径3毫米，转动90度，间隙至少0.3毫米'`。把以下故意干涉的初稿保存为项目外的 a.json。

```json
{"goal":{"bed":[220,220,220],"bounds":[[-10,-10,0,80,20,12],[-8,-8,6,60,16,5]],"probes":[["pin",0,0,0,5,3,7],["hole",0,25,0,0,2,5],["hole",0,60,0,0,2,5],["hole",1,0,0,6,3.4,5]],"rotation":[1,0,0,90,0.3]},"program":[[["box",-10,-10,0,80,20,5],["cylinder",0,0,4,3,8],["bore",25,0,-1,2,7],["bore",60,0,-1,2,7],["box",3,8.5,4,4,1.5,5]],[["box",-8,-8,6,60,16,5],["bore",0,0,5,3.4,7]]]}
```

1. 用 `fdm harness misc/joint --plan a.json > first.json` 生成计划。核对后在测试工作空间执行 `fdm harness misc/joint --confirm first.json > failure.json`。应停在 blocked，保留失败程序、复测数据和摘要，无新 Run。
2. 用 `fdm agent misc/joint context` 核对 design_failure。复现修正时将第一件最后一个 box 的高度由 5 调到 1.5，在顶层加入 revision_of，值取本次 failure.json 中的 diagnosis_id。保存为 b.json。重新规划并单独确认。只允许进入 awaiting_review。用 `fdm harness misc/joint --inspect RUN` 回读证据。
3. 已授权的条件修正与失败后的新提案分开处理。每次确认最多 3 轮、合计 90 秒。CLI 的 --pause、--resume、--cancel 后接计划 id。暂停和撤销在工作进程边界检查，当前子进程可运行到返回，但不会再发布。恢复须等待工作进程退出，只解除暂停，重新确认从头计算。撤销不可恢复。回退保留前一活动版本，已发布的方案按已有[版本机制](version-restore.md)恢复。
4. 新需求下 `core/harness.py::design_inputs` 重新核对父版本证据。新计划列出相同的零件指令、变化的约束及按 generate 依赖失效的阶段。相同指令可作为建模输入，仍重建并独立复测。若替换源文件或修改需求，旧计划被拒。

回归可用 `python -m unittest discover -s tests -k mechanical -v`、`python -m unittest discover -s tests -k dispatch_pipeline -v` 和 `python -m unittest discover -s tests -k harness_pipeline -v`。真实 CAD 测试需要 cadquery 和 trimesh。

## 直线行程与卡扣

goal.slide 为 [活动件编号, X 位移, Y 位移, Z 位移, 最小间隙]。行程 1～80 mm，在初始装配上以不超过 0.5 mm 的间隔采样。`validators/mechanical.py::translate` 默认对所有其他零件检查间隙。可选 goal.snap 为 [配对件编号, 最小峰值相交体积, 最大峰值相交体积]，体积单位 mm³。只允许指定配对件在中间姿态发生约定干涉。两端及其他零件始终检查间隙。旋转和直线行程各自从初始姿态开始。刚体采样不能验证弹性变形、插拔力、寿命或采样间的碰撞。
