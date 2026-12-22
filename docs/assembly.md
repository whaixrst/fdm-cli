# 拆件、装配与独立打印

在源码目录安装 `python -m pip install ".[assembly]"`，然后回到工作空间执行 `fdm web`。打开已有模型版本，展开「拆件与装配设计」，填写最长边并识别壳体。核对名称和参数后选择「新建装配版本」，点击「继续执行」。在「设计复核」查看装配预览、间隙和逐件 STL。原版本、审批和切片记录均保留在原处。

仅支持带类型声明的 v3 参考图或艺术建模版本。源模型可选已完成或已确认的 generate，或通过独立 verify 复核的 manufacture。限定内嵌资源的静态三角 GLB，最大 64 MiB、30 万面、24 个闭合正体积壳体。装配预览用颜色区分零件，原始纹理与耗材映射不会自动转入 STL。

## 从命令行建立方案

将 PROJECT 和 PARENT 换成项目标识和源版本号。若选择制造模型，前三条 fdm assembly 命令都要加 `--stage manufacture`。

```sh
fdm assembly PROJECT --run PARENT --size-mm 85 > inspect.json
python -c 'import json; print(json.dumps(json.load(open("inspect.json"))["plan"], ensure_ascii=False, indent=2))' > plan.json
# 编辑 plan.json，保留 source_sha256
fdm assembly PROJECT --run PARENT --plan plan.json
fdm assembly PROJECT --run PARENT --plan plan.json --create
# CHILD 使用上一条命令返回的 run_id
fdm run PROJECT --run CHILD
```

不加 `--create` 时校验参数、壳体和配置，执行 split 时才做布尔运算和干涉检测。若调整切面、插销或配置，请从 PARENT 建立新方案。自动化可给创建命令指定 32 位小写十六进制 `--request-id`，重试时复用同一方案和标识。

- **已分离壳体**。shells 按包围盒排序，沿用一一对应且唯一的 GLB 节点名。对照 inspect.json 中的 nodes 和 bounds_mm 修改 names。该规则无法从粘连网格自行识别肢体或道具。
- **单一实体**。plane 沿水平面切成下件和上件。坐标由 glTF 的 Y 向上转换为 Z 向上，包围盒底面中心为原点，按最长边等比缩放，长度均以毫米计。height_mm 是切面离底面的高度。每件都必须保持单一连通实体。
- **定位结构**。joint 为 null 时只切分。以下示例在下件增加圆销，上件开盲孔。radial_gap 是单边间隙，孔径比销径大 0.5 mm。end_gap 是额外孔深。wall 指定孔周及两端需保留的实体厚度。单圆销允许旋转，不能防转或锁紧。

```json
{
  "x": 0, "y": 0, "radius": 3, "length": 6,
  "radial_gap": 0.25, "end_gap": 0.4, "wall": 1.6
}
```

## 核对结果

子版本的 split 目录保存共用装配坐标的 STL、assembly.glb 和 assembly.json。程序回读导出的 STL，逐对检查相交体积（阈值 0.00001 mm³），从 96 边圆销和孔底顶点复测轴向间隙并计算保守的径向间隙下界。只检查最终装配位置。插入路径、材料收缩、强度、拆支撑空间和实际配合仍需人工核对和试打。

orient 目录保存单独放平的 STL 和 print-plan.json。每件比较 ±X、±Y、±Z 六个朝上方向，排除超出平台和接触面积小于喷嘴直径平方的方向。优先降低向下悬垂面的投影面积乘离床高度之和，再比较接触面积和高度。支撑可能落在模型自身上，几何估重可能偏高。方案仅用于逐件打印，不含多件排版。

机型配置放在 `profiles/printers/名称.json`，耗材配置放在 `profiles/filaments/名称.json`。分别将名称填入 plan 的 printer 和 filament。可复制内置的 [机型示例](../src/fdm/resources/templates/workspace/profiles/printers/assembly-example.json) 和 [耗材示例](../src/fdm/resources/templates/workspace/profiles/filaments/assembly-example.json)。两者默认均未验证。model_fraction 和 support_fraction 分别是实体与支撑的估算材料体积分数。材料费按克重乘每千克单价再除以 1000，不含电费、工时和失败损耗。

## 用本机 Bambu Studio 比较

在 config.local.json 配置 bambu_studio_exe。准备可信的本地目录 PRESETS，包含已展开继承的 machine.json、process.json 和 filament.json。确保三者兼容，按需开启支撑，并核对实际机型、材料、喷嘴和价格。几何估算配置不会自动改写切片预设。

```sh
fdm assembly PROJECT --run CHILD --estimate --presets PRESETS > estimates.json
```

分别以原装配方向和推荐方向离线切片，每次只放一个 STL，关闭自动定向。按件核对 baseline、candidate、warning 和汇总 totals。lower_mass_up 与 faster_up 可能不同。未返回的支撑分项、冲刷重量等保留 null。结果包含预设和可执行文件的摘要，保存在命令指定的外部文件中。该命令不修改版本、不导出生产 3MF、不下发打印。

人工确认后只允许作为 structural_archive 归档。独立切片预测不能代替实物装配、打印或多色 3MF 验收。

### 如何判断比较结果是否有效

- 网页会在当前版本复核完成后更新可选来源。源模型被替换或选中的制造模型失效时，旧草稿会被清空，需要重新识别壳体。
- 每个方向单独记录 status。sliced 表示切片完成，ineligible 表示未通过冻结方案的平台或接触面检查，failed 表示本次切片失败。缺少的数值及相应的合计为 null。若全部失败，命令以错误退出。产物摘要不一致会直接中止。
- 两个方向都切片成功、没有警告且存在所需数值时，才填写 faster_up 或 lower_mass_up。只成功一个方向时可查看该方向的原始数值，无法据此断言更省。
- profile_differences 列出平台包围尺寸、喷嘴直径、材料、密度的差异或缺失值。比较仅适用于本次传入的 Bambu 预设。没有列出差异也不能证明全部工艺一致，尤其是异形平台的禁用区、支撑和填充设置。

## 试打记录与偏差分析

也可以在[工作台的设计复核页面](web-ui.md#装配试打与偏差分析)选择估算文件，逐件录入并下载实测表和偏差报告。

完成逐件切片估算后，使用同一个装配 Run 生成试打表。旧估算没有装配清单和摆放方案的摘要，需要重新执行一次估算。以下命令的输出文件放在 Run 目录外，使用 UTF-8 保存。

```sh
fdm assembly PROJECT --run CHILD --estimate --presets PRESETS > estimates.json
fdm assembly PROJECT --run CHILD --trial estimates.json > trial.json
# 将 trial.json 复制为 measured.json，完成试打后再填入观测值
fdm assembly PROJECT --run CHILD --trial estimates.json --measurements measured.json > comparison.json
```

先看表中的预设和 `profile_differences`。机型、耗材或密度与实际打印设置不一致时，应先核对预设并重新估算。选用的 STL 路径相对于当前装配 Run。每件单独打印，按实际使用的文件选方向。记录一次完整试打时只填写下列字段。

| 字段 | 如何填写 |
| --- | --- |
| `operator`、`note` | 记录人及观察说明。可注明机型、材料批次、测量方法、异常和实际设置差异 |
| `parts[].choice` | 从本件的 `choices` 中选择 `baseline` 或 `candidate`，分别对应 split 原方向和 orient 推荐方向。允许各件选不同方向 |
| `parts[].total_g`、`parts[].time_s` | 该件实际总耗材克重和打印秒数，均为正数。用料统计应包含支撑等过程消耗，仅称成品会低估消耗 |
| `fit` | 实际装配观察。填 `fits`、`too_tight`、`too_loose` 或 `cannot_assemble` |
| `joint` | 单圆销方案填写销直径、孔直径、销长和孔深，单位为毫米。无圆销时保留 null |

只提供通过摆放检查、切片成功、无警告且用量和时间完整的方向。任意零件没有可选方向时停止生成表格。不要修改估算文件、零件顺序、摘要、可选方向或单价。重新估算后须重新生成表格。

报告按实际选择逐件比较，再汇总顺序打印的耗时、克重和材料成本。偏差为实测值减估算值，百分比以估算值为分母。成本按同一冻结单价计算，只反映耗材差异。径向间隙为孔径减销径后除以二，端部间隙为孔深减销长，负值保留。间隙的比较基准为设计值，实际配合结论由记录人填写。

试打表绑定估算文件的完整字节，比较报告还记录实测表摘要。请一起保存三个输入和输出文件。命令能检查 Run、装配清单、摆放方案、STL 和表格之间的一致性，无法认证外部估算来源或人工填写的数值。报告始终保留 `physical_print_verified=false`，不改变审批、交付等级或打印机状态。
