# P3：ComfyUI → DFAM 自动生成阶段与 Agent 交接

这一版实现**已注册的 ComfyUI API Workflow 输出 GLB → typed source.glb → DFAM** 的可恢复数据传递，不代表某个 Pixal3D 模型已在你的电脑上通过质量验收。

## 前置条件
1. 在 FDM 工作空间运行 `fdm workflow register pixal3d@1.0.0 --api YOUR_API.json --contract YOUR_CONTRACT.json`。必须使用真实的 ComfyUI **API 格式 JSON**；Contract 明确将 FRONT/LEFT/BACK/RIGHT 的四个命名输入映射到实际上传节点，输出 `nodes` 包含目标 GLB 输出节点。
2. 将四张参考图放在 `projects/<series>/<model>/references/original/`，文件名分别为 `front.png` / `left.png` / `back.png` / `right.png`。运行创建时复制到不可变 Run 输入快照。
3. 新建 Run **之前**，从 `workflows/pipelines/auto-generation.v3.json` 复制工程模板，修改 `generate.workflow_ref`、`generate.bindings`、`generate.output_bindings.source.glb.node`，使其与实际 Registry 的 Contract 一致。
4. 先运行 `fdm workflow check pixal3d@1.0.0 --offline` 检查注册，再进行服务器预检和正常运行。

## 实际交接

```text
Run input snapshots (four views) ─▶ Registered ComfyUI API
                                      └─ GLB output node ─▶ generate/source.glb
                                                               │
                                                  DFAM Analyze → Plan → Manufacture → Verify
                                                               │
                                                  Parts → Bambu slice → Slice audit → Human review
```

`output_bindings` 强制目标节点返回**恰好一个**满足所声明扩展名的文件；0 个或多个文件均失败，不猜测输出文件名、不静默挑选。已有 Prompt ID 可恢复，防止重复提交。

`fdm next <series/model> --run <RUN_ID>` 返回结构化 JSON，区分 `execute_pending_stage`、`human_import_and_approve`、`inspect_failed_stage` 等。**不会在未明确审核时自动调用 approve，也不发起打印。**

## 现实限制

Pixal3D 图生高保真彩色 GLB 是否成功仍取决于实际模型/节点/权重/多视图；DFAM P0 算子仍只覆盖窄范围几何，P1 只处理独立 Mesh 的 GLB 与显式耗材绑定，P2 只检查真实 G-code 指令的基本证据。

因此 v1.1 打通了工程层的数据交接与状态协议，**没有完成“任意图片自动打印”的成品质量目标**。真实 Win/ComfyUI/Blender/Bambu/P3C 需逐阶段验收。
