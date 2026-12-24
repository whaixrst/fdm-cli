# 设计快照保存、选择与分支

| 动作 | 写入和并发条件 |
| --- | --- |
| 保存 | `core/versions.py::save_version` 对照预检摘要，在 versions 下准备副本，复核后原子发表。以清单摘要区分版本。 |
| 列表 | `core/versions.py::list_versions` 展示摘要和 revision。列表可见不能保证所有大文件完好。 |
| 恢复 | `core/versions.py::restore_version` 在写锁内先比较 expected_revision，再读取并检查副本。选择变化才递增 version_revision 并保存 selected_version。 |
| 基于版本改色 | `core/versions.py::fork_version` 需要请求 ID，以版本为来源创建新 Run，遵循[分支约束](../domains/recolor.md)。 |

旧项目缺少修订号时从 0 开始。选择 A → B → A 后，旧页面仍持有过期修订号。恢复只改变选择，不覆盖活动 Run 或重授历史审批。先看 `tests/test_versions.py::test_concurrent_selection_and_aba` 和 `tests/test_versions.py::test_restore_after_source_changes_and_fork_from_saved_bytes`。
