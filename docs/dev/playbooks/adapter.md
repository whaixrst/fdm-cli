# 接入新引擎

先确认是否只需增加一个[版本化 ComfyUI 工作流](../../workflow-registry.md)。若阶段契约不变且现有执行器已具备能力，优先走工作流注册。

1. 在 [base.py](../../../src/fdm/adapters/base.py) 更新 ADAPTER_KINDS。实现 `adapters/base.py::EngineAdapter` 的 execute，需要额外约束时覆盖 validate_stage。在 [registry.py](../../../src/fdm/adapters/registry.py) 注册实例。manual 和 skip 保留为控制类型。
2. 使用 AdapterContext 的 workspace、project、run、stage、options、config、manifest 和 timeout。明确外部进程失败后的日志与输出处理。若设置 reusable_submission，覆盖 resume 并证明按持久化标识恢复不会重复提交。基类默认 resume 会再次调用 execute。
3. 检查 `adapters/registry.py::run_adapter` 的分派条件与 [Pipeline 契约](../contracts/pipeline.md)。添加模板前先确认输入角色、产物类型、失败条件及人工关卡。不能在 engine.py 复制执行逻辑。
4. 运行 `tests/test_architecture.py::test_registry_and_facade`，再补参数拒绝、输出缺失、超时和恢复反例。分别报告替身验证和真实引擎验证。更新[索引](maintain.md)。
