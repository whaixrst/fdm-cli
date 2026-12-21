# 文字建模 · 圆形变径转接头

当前支持同轴、两端直筒、中间锥形过渡的空心转接头。A 端从 Z=0 开始。适合用已知目标尺寸生成设计样件。旧的 `--route parametric` 项目继续使用原有流程。

## 在 Web 中建模

1. 在仓库根目录用运行 FDM 的 Python 环境安装 `python -m pip install ".[cad]"`，在工作空间启动 `fdm web`。首次加载 CadQuery 可能较慢。
2. 选择「文字描述建模」和「工程模型」，输入下方示例。缺少依赖时仍可保存需求、预览参数。
3. 点击「核对尺寸」。确认六项尺寸后点击「确认参数并新建版本」，再点击「继续执行」。程序生成模型并回读两个文件，停在设计确认。
4. 检查三维预览和九项实测值。调整时在对话中记录“把 B 端内径改为 65 mm”，点击「填入最近需求」，或直接编辑修改内容。重新核对后生成新版本。未指定的五项输入保持不变，B 端外径随内径变化。可在版本列表切回旧版。

示例使用测试尺寸，实际使用前请测量配合对象并确定间隙。

> 做一个空气净化器转接头，A端内径80mm，B端内径60mm，A端插深20mm，B端插深15mm，过渡高度30mm，壁厚2mm

解析器使用明确的中文字段，每项需注明 mm 或毫米，以逗号、分号、顿号或换行分隔。支持“插入深度”和“插深”。允许 0.1 到 1000 mm、最多三位小数，两端内径差至少 0.1 mm。壁厚沿径向定义，锥面法向厚度会随斜率变化。外径等于内径加两倍径向壁厚，总高等于两端插深与过渡高度之和。出现重复、缺项、未支持的约束或无变化的修改会提示用户。不会猜测公差、自动补偿收缩或按自由文本运行代码。

## CLI 示例

在已初始化的工作空间运行下列 PowerShell 命令。

```powershell
$p = "misc/duct"
fdm new duct --text-kind engineering --brief "做一个空气净化器转接头，A端内径80mm，B端内径60mm，A端插深20mm，B端插深15mm，过渡高度30mm，壁厚2mm"
fdm cad $p
$first = fdm cad $p --create | ConvertFrom-Json
fdm run $p --run $first.run_id

$edit = "把 B 端内径改为 65 mm"
fdm cad $p --from-run $first.run_id --request $edit
$second = fdm cad $p --from-run $first.run_id --request $edit --create | ConvertFrom-Json
fdm run $p --run $second.run_id
fdm compare $p --run $first.run_id --other $second.run_id
```

`fdm cad` 默认只预览。首次需求不完整时，用 `--request` 传入完整需求。创建时可用 `--request-id` 传入 32 位小写十六进制请求 ID，相同请求可重试。每次生成都要重新复测和人工审核。只需执行到复测阶段可加 `--target measure`。

## 如何检查产物

| Run 内的文件 | 用途 |
|---|---|
| `design.snapshot.json` | 保存需求、六项参数、修改字段、父版本及父设计摘要 |
| `cad/parameters.json`、`cad/rebuild.py` | 保存参数、CadQuery 版本和重建源码。将这两个文件复制到空目录，使用相同依赖版本执行 `python rebuild.py` |
| `cad/model.step` | CAD 实体，检查单一有效实体及四组同轴内外圆 |
| `cad/model.stl` | 毫米网格，检查三角形、网格顶点半径及轴向截面 |
| `cad/preview.glb` | Web 交互预览 |
| `measure/dimensions.json` | 目标、STEP 与 STL 各自的实测值、最大偏差和文件摘要 |

STEP 尺寸限差为 0.00001 mm，STL 顶点限差为 0.001 mm，仅用于检查文件几何。圆形截面经网格化后会产生弦高误差。这些检查无法保证实际通孔净空、密封性、最小法向壁厚、打印尺寸或装配效果。

核对后可导入 `review.md` 并人工确认。最终校验和完整证据包复验都需要 CAD 依赖。归档等级为 `structural_archive`，不含切片、打印设置或实物验证。
