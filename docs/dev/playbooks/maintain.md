# 在同一次变更里维护知识

- 改命令、业务入口或反例时更新[任务表](../index.md)。每行给出用户措辞、专题、首查符号和测试。源码引用用反引号包住从 src/fdm 起算的 Python 路径、双冒号和函数名或类.方法。测试从 tests/ 起算。例子见 `core/runtime.py::read_run`、`tests/test_pipeline_v3.py::test_tamper_blocks_release`。
- 跨目录调用关系改变时更新 flows，字段与兼容性更新 contracts，独有开发限制写局部规则。影响后续设计的选择在 decisions 追加背景、取舍和适用条件。已有说明直接链接，避免维护两份事实。
- 在根目录用 Python 3.12 对齐 CI。生成脚本从当前源码构建 CLI 解析器，拦截参数解析，不执行用户命令。AST 收集 Python 声明和静态导入，另读引擎注册及内置 Pipeline。无需网络、模型服务或用户工作空间。

```sh
python scripts/generate_dev_index.py
python scripts/generate_dev_index.py --check
python scripts/check_dev_docs.py
python -m unittest discover -s scripts -v
```

提交 [generated/code.md](../generated/code.md) 前查看差异。只改说明时可直接跑检查。检查覆盖根规则、tests 和 src/fdm 直属包的局部规则及 docs/dev 下的 Markdown。它校验普通相对链接的文件路径、约定格式的 Python 声明和生成内容，不检查远程链接、标题锚点、运行时调用关系或业务语义。新增动态注册方式时同步检查生成器输出。
