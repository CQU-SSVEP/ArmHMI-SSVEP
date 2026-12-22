# 接入自己的实验模块

当前接口以 [modules.py](modules.py) 和 [Session](session.py) 为准。已有组件能完成的实验，优先在[方案页](README.md#编辑与运行方案)配置，或直接[用代码编写方案](README.md#用代码编写方案)。需要新行为时，选下面一类模块。

| 想改变什么 | 目录 | 入口返回值 | 示例 |
|---|---|---|---|
| 信号如何变成预测、何时确认 | `algorithms/<id>/` | 有 `predict(window)` 的对象 | [频谱示例](templates/algorithms.py) |
| 试次准备、提示、确认后的行为 | `paradigms/<id>/` | 有 `after_decision(decision)` 的对象 | [整段取窗](templates/paradigms.py) |
| 收到一次新决策后如何反馈 | `feedback/<id>/` | 可调用对象 `preview(decision, directory)` | [生成确认音](templates/feedback.py) |

一份方案可选一个范式、一个算法、多个反馈。多模型融合在单个算法模块内部完成。操作台支持频率、类别、标量和向量。新增被试刺激类型、任意分支流程或硬件输出需要讨论底座接口。

## 从零跑通一个算法

先读仓库根目录的 [AGENTS.md](../../../../AGENTS.md)。以下命令用于个人开发副本或已确认隔离的测试副本。首次安装见[环境说明](README.md#首次配置)。在仓库根目录打开 PowerShell，先核对实际目录和解释器。

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
(Resolve-Path .).Path
& $py -I -B -c "import sys; print(sys.executable, sys.version)"
$out = Join-Path ([IO.Path]::GetTempPath()) "bci-module-runs"
$out
Set-Location .\SSVEP-Experiment\_internal\ssvep_project
```

确认输出目录属于测试用途。将 `lab_spectrum` 换成自己的标识，创建命令只运行一次。已经存在的目录不会被覆盖。

```powershell
& $py -B -m bci.new_module algorithms lab_spectrum --name "频谱练习"
& $py -B -m unittest bci.algorithms.lab_spectrum.test_replay -v
& $py -B -m bci --headless --fast --plan bci/algorithms/lab_spectrum/example.json --output $out
```

最后一条命令输出 JSON，`directory` 指向本次记录。退出码应为 0。示例使用 S01 的 13.25 Hz 第 1 试次，首窗最高能量在 11.75 Hz，占比约 0.188。9 窗均未达到 0.25，预期有预测、无确认、无反馈。这个简单算法用于演示接口。用同一段信号跑内置 FBSCCA 可核对成功确认的路径。

```powershell
& $py -B -m bci --headless --fast --output $out
```

另外两类模块各有可运行模板。只创建本次需要的目录。

```powershell
& $py -B -m bci.new_module paradigms lab_trial --name "整段取窗"
& $py -B -m bci.new_module feedback lab_chime --name "确认音练习"
```

创建后重启应用。方案页左侧可选范式、算法和反馈。在首页用“打开其他方案…”加载模块的 `example.json`，即可带入该示例的专属参数。切换模块时使用新模块自己的配置或默认值。

## 一个目录交付什么

- `module.json` 只放发现信息，例如 `{"id":"lab_spectrum","name":"频谱练习","version":"0.1.0"}`。标识与目录名一致，在同类中唯一，提交后保持稳定。改变行为时更新版本。
- `module.py` 提供 `create(config, info)`。实现代码和辅助文件放在同一目录，内部使用相对导入。无需注册到主窗口。扫描只读清单，创建选中模块时才导入 Python。
- `example.json` 保存最小回放方案。参数写在相应模块的 `config` 内。内置样本使用 `@samples/`，外部信号文件相对于方案目录解析。模型与素材请声明为 `file` 类型，以便重选、迁移和核对。
- `test_replay.py` 和 `README.md` 应随实现一起改。写清输入、依赖、参数默认值、预期判定和复现命令。不要把模板断言当成新算法的验收标准。

## 声明可配置参数

在 `module.json` 增加可选的 `parameters`。范式、算法和反馈使用相同格式。重启后选中模块，参数会直接显示在方案页左侧该模块下方。`label` 会作为输入框的名称，建议不超过 7 个汉字。可选的 `help` 显示为鼠标提示。下面展示带权重的算法可用的字段，按需取用。

```json
{
  "parameters": {
    "device": {"type": "choice", "label": "推理设备", "choices": ["auto", "cpu", "cuda"], "default": "auto"},
    "weights": {"type": "file", "label": "模型文件", "default": "models/model.pt"},
    "gain": {"type": "float", "label": "增益", "default": 1.0, "min": 0}
  }
}
```

- 每项需要 `type` 和 `default`，可提供 `label`。另支持 `int`、`bool`、`str`。数值可设包含边界的 `min`、`max`。`choice` 使用字符串列表。`window_s` 由底座提供。
- 方案的 `config` 覆盖默认值，未声明的私有字段仍会原样传递。普通相对路径仍按模块目录解析。底座在初始化前检查文件并将绝对路径传给 `create`。模型权重和个人路径不得随代码提交。
- 在 `create(config, info)` 中检查模型输入、通道顺序、依赖和设备可用性，失败时抛出含修复建议的异常。设备选项由算法解释，建议自动模式在 CUDA 不可用时回退 CPU。底座不导入深度学习框架。
- 运行 `python -B -m bci --check --plan bci/algorithms/lab_spectrum/example.json`。预检与实际启动共用数据源和模块初始化，预检完成即释放，不创建记录、不调用 `predict` 或反馈。单独预检和正式启动是两次独立加载。

## 交接与复现

- 用 [导出方案目录](README.md#迁移实验方案) 或 `export_plan(plan, destination)` 交接。算法的 `file` 参数进入 `models/`，范式与反馈的文件进入 `assets/`。目录只在需要时创建。模块代码和依赖仍由平台提供。
- 例如导出后的 `"weights": "@plan/models/model.pt"` 从 `experiment.json` 所在目录解析。不要在模块内拼接个人路径。私有字段原样保留，导出前检查其中是否含敏感信息或未声明的外部资源。
- `saved_with` 记录导出时的平台版本、模块版本和文件 SHA-256。运行快照 `provenance` 记录实际值。更换同名模型也会产生警告。版本号来自模块清单，模块行为变化时请更新版本。
- `revision` 由有效配置、文件名和已声明资源的内容标识计算。界面显示前 12 位。信号只计文件名和试次，不扫描大体积原始文件。核对原始数据是否相同需另行比较。检查和启动时会读取模型与素材，运行中请勿替换文件。

## 数据源与回放

[SignalSource](modules.py) 表示一段长度已知的离线信号。[文件](devices/replay.py)和[模拟器](devices/simulated.py)共用同一会话、时钟、窗口与记录逻辑。入口见 [open_source](devices/sources.py)。当前不提供硬件驱动。

- 旧方案 `{"file":"@samples/target_03_13.25Hz.mat","trial":1}` 仍然有效，省略 `kind` 等同于 `"file"`。HDF5 文件的试次号对应执行号。
- [模拟方案](algorithms/channel_rms/example.json)使用 `{"kind":"simulated","channels":4,"rate":256,"duration_s":6,"seed":42,"trial":1}`。采样率以 Hz 为单位。模拟器按种子、试次和绝对采样下标生成波形。切换来源时替换整个 `source`，不要混用文件和模拟字段。
- 适配器提供 `info`、`sample_count`、`dtype`、`onset` 和仅供记录及呈现使用的 `annotations`。`read(start, stop)` 返回源内左闭右开区间，形状为 `(stop - start, 通道数)`。会话只请求本次新到达的样本，从已记录的数据中取完整窗口。每次恢复或重做都重新计算窗口边界。
- 用 `python -m bci --simulate --headless --fast` 验证内置多通道示例。加上 `--algorithm 模块标识` 即可替换为不依赖候选频率的算法。训练、采集设备和外设不参与这条路径。

## Python 接口与职责

`config` 是该模块参数的副本。每次创建时只传配置和只读的 `SignalInfo`，包含采样率 `rate`（Hz）、按列排列的 `channels`、单位 `unit`、模态 `modality` 和可为空的候选频率 `frequencies`。算法另收到方案的 `window_s`。不要从样本文件名、真实标签或后续数据推断答案。

### 算法

在 `module.json` 中，`"output":"frequency"` 使用 Hz 网格，`"output":"channels"` 按输入通道顺序显示数值列表。省略时按通用类别、标量或向量显示。依赖候选频率的模块声明 `"requires_frequencies":true`。生成的频谱模板带有这两个字段，改做其他算法时同步调整。参见[均方根模块](algorithms/channel_rms/)。

默认每次执行创建新实例，包括重做和恢复。要复用模型，给算法实例实现无参 `reset_trial()`，参考 [CCA](algorithms/cca.py)。在 `create` 中加载一次模型并准备好初始状态。从第二次执行起，在首个预测前重置缓存、累计值和确认状态，保留模型权重。没有预测的执行不调用重置。暂停期间仍在计算的窗口归原执行，重置与预测在同一个工作线程串行运行。

单个工作线程依次调用 `predict`。输入为二维 NumPy 数组，形状是 `(样本数, 通道数)`，相邻窗口可重叠。默认示例为 `(512, 8)`，步长 64 点。返回 [Prediction](modules.py)。

```python
from bci.modules import Prediction

# 当前预测有值，暂时没有新决策。
prediction = Prediction(value=13.25, score=0.48, decision=None, details={"streak": 1})
```

- `value` 表示本窗预测，`score` 可省略。仅在需要触发反馈时给出 `decision`。数值 0 是有效决策，`None` 表示不触发。连续模式下重复返回决策会重复反馈。
- `details` 存放诊断信息，可选的 `scores` 顺序与候选频率一致。返回值须能写入 JSON，数组用 `.tolist()`，标量用 `.item()`，避免 NaN 和无穷值。
- 需要连续确认时可参考 FBSCCA 的 `threshold` 和 `confirmations` 声明。阈值范围为 0～1，确认窗数为正整数。判定逻辑由算法实现。

### 范式

每个会话创建一次。可复用 [CuedParadigm](components.py) 的 `before`、`cue_s`、`rest_s`、`rating_s`、`rating_every`、布局和相位设置，或直接实现 `after_decision`。查看[组件示例方案](examples/ssvep/presentation.json)。

收到决策后返回 `"feedback"` 会停止本试次的新取窗，保留信号到试次结束。返回 `"running"` 会继续取窗。两种返回值都会分发当前决策。暂停和重做由会话管理。跨试次复用的范式实例不应保存算法命中次数。

#### 刺激列表

范式在 `module.json` 声明 `stimuli` 后，方案页会出现对应的一行和编辑窗口，无需写界面代码。`fields` 决定编辑窗口有哪些列，`default` 是新选用该范式时的列表。可选的 `active` 是刺激阶段在运行页上的名称，默认“刺激”。

```json
{
  "active": "想象",
  "stimuli": {
    "label": "想象类别",
    "fields": ["image", "motion", "sound", "code"],
    "default": [
      {"name": "左手", "image": "@icon/left_hand", "motion": true, "code": 11},
      {"name": "右手", "image": "@icon/right_hand", "motion": true, "code": 12}
    ]
  }
}
```

| 字段 | 取值 |
|---|---|
| `name` | 必填，1～40 个字符，不重复 |
| `hz`、`phase_deg` | 闪烁频率和初相位。一份列表要么全部有 `hz`，要么全部没有 |
| `image` | `@icon/名称` 或图片文件。内置图标见 [stimuli.py](stimuli.py) 的 `ICONS` |
| `motion` | `true` 时在刺激阶段播放动画 |
| `sound` | 100～4000 的频率（Hz）或 WAV 文件 |
| `code` | 非负整数，刺激开始时写入记录，不可与事件标记重复 |
| 其他 | 原样保留，在 `draw` 中用 `stimulus.options` 读取 |

单段模拟信号加非空列表时，试次按“列表 × `repeats`”生成，每段长 `active_s` 秒。范式应把这两项声明为参数。文件回放时，试次项可写 `"stimulus": "左手"` 指明目标，省略时使用文件里的标签或频率。目标只用于呈现、操作台显示和记录，不会传给算法。

#### 自己画画面

不写 `draw` 时使用平台的闪烁网格。实现 `draw(painter, rect, scene)` 可以完全接管提示、刺激和反馈画面，编辑窗口的预览也会调用它。返回 `False` 表示这一幕仍用默认画面。

```python
from bci.drawing import single, write

def draw(self, painter, rect, scene):
    if scene.phase == "cue":
        return False
    stimulus = scene.stimuli[scene.target]
    single(painter, rect, stimulus, scene)  # 居中的大图标，按 motion 播放动画
    write(painter, rect.adjusted(0, 0, 0, -rect.height() * .8), f"{scene.elapsed:.0f} s", 32)
```

- `painter` 是 `QPainter`，`rect` 是整个画面。`scene` 的字段见 [drawing.py](drawing.py) 的 `Scene`，同一文件中的 `symbol`、`fixation`、`grid`、`luminance` 可直接使用。
- 每次屏幕刷新都会调用。画面只由 `scene` 决定，不读文件、不等待、不累计帧数，时间用 `scene.elapsed`。
- `scene.flicker` 为假时不得闪烁。绘制出错会停止本场实验并显示原因。
- 完整例子见[运动想象](paradigms/motor_imagery/module.py)。`python -m bci.new_module paradigms 名称` 生成的模板也包含 `draw`。

### 离线事件与 Marker

范式的 `module.json` 可声明默认 `markers`。方案中的同名字段整体覆盖默认表，`{}` 停用所有编码。每张表独立使用非负整数，同一张表内编码不可重复。未声明表的旧方案照常生成事件日志。

```json
{
  "markers": {
    "onset": {"code": 1, "label": "取窗起点"},
    "confirmed": {"code": 12, "label": "确认结果"}
  }
}
```

[自动事件](markers.py) 包括执行起止、取窗起点、决策、成功生成的每路反馈和人工控制操作。自定义名称可由界面或范式提交。范式可以实现以下两个方法，`bind_marker` 在会话开始时调用一次，回调仅在主线程的有效执行期间使用。

```python
def bind_marker(self, mark):
    self.mark = mark

def after_decision(self, decision):
    self.mark("confirmed", decision)
    return "feedback"
```

值应能序列化为 JSON。未分配编码的自定义事件仍作为 `annotation` 保留。底座不打开串口，不把历史标记当作新指令。采样区间和执行行的 `marker_range` 均左闭右开。回读 HDF5 时，`source_marker` 同时保留原始 `source_execution` 和 `source_sample`。

### 运行性能与长记录

- 查 `performance.json` 的 `clock`，区分 `realtime`、`fast` 和手动推进的 `manual`。`inference` 只测 `predict`，`turnaround` 从提交到接收，`feedback` 从提交到预览生成。无样本时平均值和峰值为空。
- `dispatch_lag` 表示提交时最新信号位置超出窗口末端的信号时长。原始点数见预测事件 `dispatch_lag_samples`。积压是已有完整输入、仍排在当前窗口之后的窗口数。超步长按实际软件耗时统计，不丢窗，不强行终止线程。
- 运行中只在 `Session.windows` 和 `feedback_events` 保留最近 128 条。当前执行总窗数用 `window_count`，会话总数看 `summary.json`。需要完整序列时逐行读 `events.jsonl`。

### 反馈

每个已选反馈在会话内各有一个实例，只收到已确认的决策及本次记录目录 `Path`。当前界面支持以下预览。

| 返回字典 | 效果 |
|---|---|
| `{"kind":"text","text":"静息"}` | 操作台显示本次反馈摘要 |
| `{"kind":"highlight","frequency":13.25}` | 高亮对应的候选频率 |
| `{"kind":"sound","file":"lab_chime.wav"}` | 由界面处理本次目录里的音频，离屏时只写文件 |
| `{"kind":"arm","command":"LEFT"}` | 由平台按本机“设备设置 → 机械臂”发出或只记录，见[机械臂指令](feedback/arm_command/README.md) |

使用独立文件名，避免多路输出相互覆盖。工厂、范式和反馈都在主线程运行，避免阻塞或直接操纵 Qt、串口、网络与播放器。设备输出只由平台执行，结果作为 `output` 事件写入记录，模块本身不连接设备。模块可实现无参 `close()`。复用实例在会话结束后释放，逐次新建的算法在换次时释放，底座始终等该实例的推理结束再关闭。可选依赖在选用模块时加载。离屏运行仍会执行所选模块的 Python 代码。

## 让 AI Agent 接手

可复制下面的任务给自己的 Agent，替换模块名和研究目标。

> 先读根目录 AGENTS.md 和 bci/DEVELOPMENT.md，核对开发目录、解释器和输出位置。把我的算法接入 algorithms/lab_spectrum。先跑模板，再替换 predict，保留能复现的样例和测试。只在本模块内改动。若公共接口缺少能力，单列缺口和最小改动建议。离屏验证，禁用外设，不改正式副本。报告实际运行命令、退出码、记录路径和未覆盖场景。

## 提交前验收

1. 运行本模块测试、样例和以下全量命令。全量测试会发现三类目录里的 `test_replay.py`。对他人 PR 的 AI 检查和执行先取得人的授权。
2. 核对 `snapshot.json` 中的模块 ID、版本、配置和 `external_output=false`（离线验证不应出现 `devices`）。检查 `events.jsonl` 的输入区间、判定以及各路反馈。用 `summary.json` 和 `session.h5` 核对有效性与原始样本数。记录中的执行编号从 1 开始，窗口区间左闭右开。
3. 内置 FBSCCA 基线应在 `[38,550)`、`[102,614)`、`[166,678)` 三窗后确认 13.25 Hz，同一决策产生高亮和确认音两个预览。涉及状态的改动另测暂停、重做、迟到结果和无确认路径。
4. 按 [PR 模板](../../../../.github/PULL_REQUEST_TEMPLATE.md) 提交。贴脱敏的结果摘要，保留原始数据和完整输出在本机。合并、真机验证、更新正式版分别处理。

```powershell
& $py -B -m unittest discover -s tests -v
```

若看不到新模块，先核对目录名、清单、入口和启动时的错误提示，随后重启。若只在选用时失败，检查依赖和 `create` 返回类型。若预测存在但没有反馈，先查 `decision` 和方案中启用的反馈列表。
