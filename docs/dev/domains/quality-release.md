# 校验与发布

页面摘要、最终校验和发布各有不同成本。`validators/gate.py::validate_run` 在写锁内读取并保存校验结果。`core/release.py::release` 会重新调用 `validators/gate.py::report`，不要靠改 validation.json 来改变门禁。

发布时先检查版本号与目的目录，在临时目录复制已检查的阶段产物和快照。复制后核对字节数和摘要，拒绝跨阶段路径、文件变化或已有同名版本。

- delivery 模式列出未包含的输入，见 `tests/test_release_evidence.py::test_delivery_release_declares_omitted_inputs`。
- evidence 模式额外复制冻结证据，组包后复核。离线入口 `core/release.py::verify_release` 需要完整证据包。测试须覆盖脱离原 Run 后的篡改。

目标等级见[质量门禁](../../quality-gates.md)。发布不代表打印机已接收任务或实物已验证。
