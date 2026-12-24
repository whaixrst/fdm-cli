# 切片与逐盘复核

先定位问题发生在工程交接、调用引擎还是审计阶段。

1. 工程、零件或耗材绑定问题查 `slicing/package_receipt.py::verify_package_handoff` 和[交接说明](../../package-receipt.md)。文件摘要匹配时仍需核对槽位和颜色。
2. 引擎执行查 [Bambu 适配器](../../../src/fdm/adapters/bambu/adapter.py)，确定输入角色、配置、超时和实际输出。外部估算与生产回执分开。
3. 刀路查 [audit](../../../src/fdm/slicing/audit.py) 和 [motion](../../../src/fdm/slicing/motion.py)。逐盘检查有效沉积，空文件、只有注释、Z 跳动或其他盘有挤出不能证明本盘合格。
4. `slicing/evidence.py::verify_slice_evidence` 复核[证据关联](../contracts/evidence.md)。保留 `tests/test_changes.py::test_each_plate_needs_deposition` 与 `tests/test_slicing_audit.py::test_z_hop_does_not_create_printing_layer`。

实机结论另需目标设备与耗材验证。
