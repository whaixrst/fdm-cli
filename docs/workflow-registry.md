# ComfyUI Workflow Registry — v0.4.0

## 1. 目的与范围

Registry 管理用户已经验证过的 ComfyUI API Workflow、可选的 UI Workflow、命名输入输出契约及版本。它不生成或下载 Pixal3D/Hunyuan3D 模型，不自动安装节点或修改服务，不猜测实际节点 ID。既有直接指定 workflow、uploads、patches 的 Pipeline 仍然可用；下面的额外约束只作用于注册式 Workflow。

```mermaid
flowchart LR
  UI["ComfyUI 编辑器"] --> API["API JSON"]
  UI --> UIS["可选 UI JSON"]
  API --> INSPECT["workflow inspect"]
  INSPECT --> CONTRACT["命名契约"]
  API --> REG["Workflow Registry"]
  UIS --> REG
  CONTRACT --> REG
  REG --> CHECK["workflow check: /object_info"]
  REG --> BIND["workflow bind: 项目 Pipeline"]
  BIND --> SNAP["new-run: API + 契约 + SHA256 快照"]
  SNAP --> PREFLIGHT["运行时 Preflight"]
  PREFLIGHT --> ADAPTER["ComfyUI Adapter"]
  ADAPTER --> SERVER["upload / prompt / history / view"]
  ADAPTER --> ART["Run 阶段产物 + Manifest + 日志"]
```

## 2. 注册目录与命令

每个 workspace 独立管理，不依赖全局数据库。使用精确版本 NAME@MAJOR.MINOR.PATCH，不提供 latest 别名，不覆盖已有版本。

```text
workflows/comfyui/
  contract.example.json
  bindings.example.json
  registry/
    pixal3d/
      1.0.0/
        api.json
        contract.json
        ui.json            # 可选
        metadata.json      # SHA256 与版本身份
```

| 命令 | 输入 | 产出 |
|---|---|---|
| fdm workflow inspect API_JSON | 本地 API JSON | 节点 ID、class_type、输入字段名（不执行节点） |
| fdm workflow register REF --api FILE --contract FILE [--ui FILE] | 已验证的工作流与契约 | 不可覆盖的版本目录与哈希 |
| fdm workflow list | workspace | 所有版本、完整性检查 |
| fdm workflow show REF | 精确版本 | 元数据、契约、哈希 |
| fdm workflow check REF [--offline] [--bindings FILE] | 注册版本及可选实际绑定 | 离线完整性或服务节点目录检查 |
| fdm workflow bind PROJECT STAGE REF [--bindings FILE] [--timeout SECONDS] | 项目、阶段、版本、命名值 | 项目 pipeline.json（不会修改旧 Run） |

所有命令支持 --verbose。管理操作获取工作空间锁；inspect 只读取指定文件。失败使用非零退出码及诊断日志。旧工作空间可以重复运行 fdm init 补齐缺失的示例文件；不会覆盖原有配置、规则或工作流。

## 3. 从实际 Pixal3D Workflow 开始

先在 ComfyUI UI 中成功完成一次实际工作流并确认输出节点，导出 API 格式 JSON。UI 格式可另存供人工编辑，不能直接提交 /prompt。

```powershell
fdm init
fdm workflow inspect ".\workflows\comfyui\pixal.api.json"
```

根据输出填写 contract.json。下面的 12、20、99 是**示例节点 ID**，并不是已确认的 Pixal3D 节点。字段必须与实际 API JSON 相符。

```json
{
  "schema": "fdm.comfy.contract.v1",
  "description": "Pixal3D geometry workflow",
  "inputs": {
    "front": {"kind": "image", "target": "12.inputs.image"},
    "seed": {"kind": "value", "type": "integer", "target": "20.inputs.seed", "default": 42}
  },
  "outputs": {
    "nodes": ["99"],
    "local_files": [],
    "required_extensions": [".glb"]
  }
}
```

输入名是小写 slug。image 必须提供图片路径；value 支持 integer、number、boolean、string，允许默认值。没有默认值则必填；未知名称、错误类型、重复绑定、修改已有节点连线都会被拒绝。四个独立视图可以定义 front、left、back、right 四个 image 输入，拼图工作流则定义一个输入，必须按实际工作流而定。

outputs.nodes 是实际会出现在 history 的文件输出节点，每个声明节点必须返回文件。required_extensions 表示至少出现每一种指定扩展名；不代表内容已通过完整制造验证。自定义节点只写本地文件时可以将 nodes 设为空并填写 local_files，例如 D:/exports/{run_id}/mesh.glb；路径必须包含独立的 {run_id} 目录组件或文件名 stem。输出文件名必须由实际工作流配置保证匹配，不能使用目录扫描或最新文件猜测产物。对远程 ComfyUI，local_files 需要 FDM 主机可访问的共享路径；否则使用 history/view。

```powershell
fdm workflow register pixal3d@1.0.0 --api ".\workflows\comfyui\pixal.api.json" --contract ".\workflows\comfyui\contract.json"
fdm workflow list
fdm workflow show pixal3d@1.0.0
fdm workflow check pixal3d@1.0.0 --offline
fdm workflow check pixal3d@1.0.0 --verbose
```

在线检查使用 config.local.json 的 comfyui_url 查询 /object_info：检查缺少节点类、缺少必需输入、已公布非空枚举中的固定选项（例如 checkpoint 名称）以及输出节点标记。动态选项和部分自定义节点只能给出警告；不会加载权重，也不能证明 CUDA、VRAM、模型版本或真实推理可用。绑定文件可以通过 --bindings 一并检查。

## 4. 绑定项目并执行

在工作空间根目录创建 bindings.json（下面使用 views 阶段已导入并审核的图片）：

```json
{
  "front": "{run}/01_views/front.png",
  "seed": 42
}
```

还可使用 {inputs}/original/front.png 指向 new-run 从项目 references/ 复制的输入快照。注册式图片输入仅接受 Run 中已记录且哈希未变的原始参考或更早阶段的已完成/已审批产物；绝对路径若指向该 Run 外部则在提交前拒绝。外部图片先放入项目 references，或通过 fdm import 导入适当阶段。

```powershell
fdm new huahua --series panda
fdm workflow bind panda/huahua geometry pixal3d@1.0.0 --bindings ".\bindings.json" --timeout 1800
fdm plan panda/huahua
fdm new-run panda/huahua
```

将 $rid 设置为 new-run 输出的实际 Run ID。然后使用既有阶段审核机制：

```powershell
fdm run panda/huahua --run $rid --until geometry --verbose
fdm import panda/huahua --run $rid views "D:/refs/front.png"
fdm approve panda/huahua --run $rid views --by owner --note "已检查参考图"
fdm resume panda/huahua --run $rid --until geometry --verbose
```

import / approve 仅是实际人工审核的操作示例；如果需要四视图，导入全部图片并填写对应的四个绑定。不要自动代用户审批。最终 review 阶段禁止绑定为自动工作流。

项目 pipeline.json 保存 workflow_ref、workflow_registry_sha256、bindings、timeout。new-run 将它转换成旧 Adapter 可用的 uploads、patches、output_nodes、local_outputs，同时保存 workflow_registry 身份与契约和原始 API JSON 快照。旧 Run 不会随 Registry 或项目变更而改变；注册目录被篡改将阻止新的 Run。

新建时，CLI 和 Web 都检查明确绑定到 `{inputs}/...`（或 `{run}/inputs/...`）的参考文件已进入冻结快照；绑定到之前阶段的产物继续在执行时校验。没有通用的“四张图”限制。确实要求同尺寸 PNG 的 ComfyUI 阶段可显式设置 `equal_size_refs: true`，该选项只约束它绑定到冻结素材的图片；随附的 `auto-generation.v3.json` 已设置。已有项目模板不会被覆盖，按实际工作流手动合并该选项。

新任务提交前会校验输入来源和 API 快照，再执行 /object_info 检查并保存 preflight.<stage>.json。检查失败不会上传图片或提交任务；修复服务环境后可 resume。如果已有 prompt_id，resume 使用原有任务，不重复预检或提交。产物不满足契约会使阶段失败，不允许绕过阶段审核。已有任务提交不确定时仍遵循 v0.3.2 防重复提交规则。

## 5. 验收边界

新增测试覆盖注册、完整性、错误契约、命名绑定、快照、节点目录检查、实际本地 HTTP 测试服务的上传/提交/轮询/下载与恢复、拒绝未跟踪图片。HTTP 测试服务返回测试 GLB，并不执行 Pixal3D。真实工作站仍需以真实 API JSON、节点版本、权重和图像完成一次推理，并审核几何、颜色和打印结果。服务生命周期管理、安装及 GPU 调度暂不在 v0.4.0 范围内。
