# 本地验证

在仓库根目录使用已安装当前项目和适用可选依赖的 Python 环境。依赖组见 [pyproject.toml](../../../pyproject.toml)。先确认导入路径，避免验证到另一份安装。

```sh
python -c "import fdm; print(fdm.__file__)"
python -m unittest discover -s tests -p 'test_pipeline_v3.py' -k queued_request -v
python -m unittest discover -s tests -p 'test_web_dashboard.py' -k busy_retry -v
```

上面是两条独立的排队反例。其他任务从[任务索引](../index.md)取文件名和方法名，替换 -p 和 -k。核对实际执行数量，0 项不能证明用例通过。

```sh
python -m unittest discover -s tests -v
fdm --help
fdm --version
python scripts/check_dev_docs.py
```

前端另跑 `node --test tests/workflow.test.cjs`。改开发工具另跑 `python -m unittest discover -s scripts -v` 和 `ruff check src tests scripts`。

## 实际引擎

[Blender 测试](../../../tests/test_blender_live.py) 用 shutil.which 查找 blender。macOS 安装了应用仍可能缺少命令路径，可在当前命令前加 `PATH="/Applications/Blender.app/Contents/MacOS:$PATH"`。记录实际版本与跳过原因。CI 的平台和 Blender 矩阵见 [ci.yml](../../../.github/workflows/ci.yml)。受控样件通过不能代替真实模型、多色切片或实物验收。
