# Pipeline 执行图

`core/v3.py::validate_pipeline` 检查阶段声明，`core/v3.py::stage_order` 提供执行顺序。模板及声明顺序可查[自动索引](../generated/code.md)，不能直接把 JSON 排列当执行顺序。

- v3 的 `core/changes.py::scope` 合并 depends_on 与 inputs 里的 from_stage。目标及祖先是执行范围，目标及后代是变化影响范围。v2 沿用顺序前缀和后缀。
- --until 取拓扑前缀，--target 只运行声明的依赖子图。其他分支仍可能因运行中、失败或提交不确定而阻断。最终 review 仍需完整依赖。
- 目标重试使用冻结配置，改配置先显式 refresh-pipeline。图外的隐式文件无法从声明推导复用许可。
- 输入检查见 `core/v3.py::require_dependencies`，输出检查见 `core/v3.py::check_outputs`。添加输入时检查跨阶段篡改反例 `tests/test_pipeline_v3.py::test_transitive_input_tamper_blocks_review`。

完整格式见 [Pipeline v3](../../pipeline-v3.md)。
