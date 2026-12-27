# 输入路线与模型生成

先核对项目的 route 和文字意图，避免让工程需求误入视觉重建。旧项目需要保留按 route 识别的路径。

- 参考图候选由 `core/candidates.py::create` 保存，挑选进入 Run 时用 `core/candidates.py::freeze` 固定证据。创建候选不会切换活动 Run。参见[候选说明](../../candidates.md)。
- 新版网页创建参考图项目时生成项目 ID，采用默认的导入或轮廓草模流程。「准备素材」的高级选择由 `core/reference_intake.py::choose` 在工作空间锁内处理，只接受仍无 Run、流程未被另行修改的新项目。切换不启动任务；首次确认创建版本时在同一把锁内重验流程。旧的显式编号或预设请求仍沿用原合同。
- 工程文字参数先经 `core/cad.py::parse` 和 `core/cad.py::validate`，执行见 [CAD 重建](../../../src/fdm/adapters/cad/rebuild.py)。核对[受支持规格](../../cad.md)和真实 STEP、STL 尺寸。缺少引擎或信息不足时保留阻断。
- ComfyUI 的 `adapters/comfyui/registry.py::register` 管理工作流版本，`adapters/comfyui/registry.py::compile_stage` 绑定阶段。修改时检查 API 图、输入绑定、输出节点与快照。详见[工作流契约](../../workflow-registry.md)。

反例从 `tests/test_workflow_registry.py::test_bad_api_contract_and_version_rejected` 开始。替身只能验证协议，不能证明真实重建质量。
