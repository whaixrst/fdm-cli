# 引擎适配

- 先查 [新增引擎指南](../../../docs/dev/playbooks/adapter.md)。区分执行引擎注册与 ComfyUI 版本化工作流注册。
- 通过 AdapterContext 取得阶段选项、路径和超时。保留 dispatch 诊断、异常和外部任务标识，未知提交结果不得盲目重投。
- 只有能以持久化标识继续原任务的实现才声明 reusable_submission。测试新提交、恢复、超时和不合法输出。
