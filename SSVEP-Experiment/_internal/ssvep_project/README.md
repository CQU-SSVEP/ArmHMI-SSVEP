# SSVEP 桌面实验平台

这是一个基于 Python 和 PySide6 的 SSVEP 实验应用，支持刺激块配置、EEG 数据接收与回放、频率解码和代号发送。模型确认识别结果后，实验页会标记匹配的刺激块。开启发送后，同一结果也会按频率映射发给所选目标。

## 安装与启动

项目在 Windows 的 Conda `work` 环境中验证，使用 Python 3.11。在 `my` 项目根目录运行以下命令。

```powershell
conda activate work
python -m pip install -r requirements.txt
python main.py
```

依赖清单包含数据读取和信号处理、Qt 界面与通信，以及本地 Panda 仿真。TCP、UDP 和串口使用 PySide6 随包提供的 `QtNetwork` 和 `QtSerialPort`。

## 用本地样本体验解码

1. 在启动器中打开「SSVEP 实验」，添加一个刺激块。右键进入属性，将频率设为 `13.25 Hz`。
2. 打开「数据加载器」，选择「本地文件」，加载 `data/ssvep/Nakanishi2015_S01_by_target/target_03_13.25Hz.mat`。保持第 1 试次。
3. 打开「模型配置」，选择 FBSCCA，候选频率留空以使用内置的 Nakanishi 候选频率。点击「加载模型」，再点「开始连续解码」。
4. 回到数据加载器点击「播放」。模型页显示识别频率、各候选频率的相关分数，以及最后发送的频率。默认连续 3 个新解码窗口一致并达到分数阈值后，实验页才切换高亮。

## 发送识别代号

1. 从启动器打开「发送配置」。表格只需填写频率和代号，例如 `10 Hz → LEFT`。
2. 选择发送方式并填写目标参数。点击「应用配置」保存映射和发送设置，用「试发送选中代号」检查一条映射。
3. 点击「开始发送」后，程序会按映射处理最近一次已确认频率。此后每次确认新频率时发送对应代号。频率缺少映射时会显示提示。

| 发送方式 | 目标设置 | 代号格式 |
| --- | --- | --- |
| 本地 MuJoCo Panda | 选中后可点击「打开仿真窗口」。 | 直接交给 Panda 接收端，内置 `LEFT`、`RIGHT`、`HOME`。 |
| UDP | 填写目标地址和端口，默认 `127.0.0.1:5000`。 | 一个 UDP 数据报对应一个 UTF-8 代号，例如 `LEFT`。 |
| TCP 客户端 | 在接收端启动 TCP 服务，再填写其地址和端口，默认 `127.0.0.1:5000`。 | UTF-8 代号后跟换行符，例如 `LEFT\n`。 |
| 串口 | 填写串口名称和波特率，例如 `COM3`、`115200`，使用 8N1。 | UTF-8 代号后跟换行符，例如 `LEFT\n`。 |

原有 Panda 动作映射会生成 `PANDA_01` 等代号，动作由本地 Panda 接收端沿用。

## Panda 仿真

使用上面的 `13.25 Hz` 样本时，可把发送配置中的 `13.25 Hz` 映射为 `LEFT`，选择「本地 MuJoCo Panda」，然后打开仿真窗口并开始发送。模型确认 `13.25 Hz` 后，Panda 会执行左摆动作。

在编辑器里用 `work` 环境直接运行 `mujoco_arm/simulate.py`，也会打开独立的 MuJoCo 交互窗口。命令行运行 `python -m mujoco_arm.simulate` 可执行无窗口演示。 [Panda 仿真说明](mujoco_arm/README.md)

## 实验与解码控制

- **刺激块。** 左键拖动，右键修改名称、频率、相位、对比度、大小和静止颜色。块下面可以直接改名，块上方的频率标签可按块设置。顶部的「显示频率」用于批量设置标签。
- **视觉刺激。** 点击「开始刺激」播放闪烁，点击停止按钮或按 `Esc` 结束。刺激频率须低于当前屏幕刷新率的一半。
- **回放。** 支持暂停、停止、跳转和循环播放。多试次文件可循环当前目标下的全部试次，也可循环当前试次。波形默认按通道分轨，可切换为单通道查看。
- **连续解码。** 模型页提供 FBSCCA、FBCCA、SCCA 和 CCA。FBSCCA/SCCA 为子空间 CCA 及其滤波器组版本；FBCCA/CCA 为经典 CCA（Lin 等，2006）及其滤波器组版本（Chen 等，2015，子带 `[8k, top] Hz`、4 阶 Chebyshev I 型零相位滤波、`w(k)=k^-1.25+0.25` 加权平方相关）。单次解码用于预览当前窗口。连续模式下，切换数据源会按新采样率重新准备解码器。正在回放或自然播完后换文件，新文件从头播放。主动暂停或停止后，由用户再次开始播放。
- **高亮状态。** 实验页按刺激块设置中显示的频率精度匹配。同频刺激块一起高亮。短时低分或等待样本期间，实验页保留上一条已确认结果，直至收到新的稳定频率。

## 数据来源

### Neuracle Recorder

在 Recorder 中启用实时数据转发，然后在数据加载器中选择「Neuracle Recorder」。填写与转发设置一致的参数，点击「连接并播放」。

| 参数 | 默认值 |
| --- | --- |
| 地址 | `127.0.0.1` |
| TCP 端口 | `8712` |
| EEG 通道数 | `8` |
| 采样率 | `250 Hz` |

通道数只填写 EEG 通道。程序会单独处理转发帧末尾的触发字，并以 µV 显示波形。

### 本地文件

| 格式 | 数据约定 |
| --- | --- |
| `.h5`、`.hdf5` | 支持 SSVEPQT 会话格式。`raw_eeg` 按采样点 × 通道保存，采样率来自 `srate`。`channel_names` 和 `frequencies` 可随会话提供。 |
| `.mat` | 读取 `eeg`。文件按目标 × 通道 × 采样点 × 试次存放，也可以省略目标维。采样率取自 `sampling_rate_hz` 或项目内 Nakanishi 样本规格。 |
| `.set`、`.gdf`、`.edf`、`.bdf`、`.fif` | 使用 MNE 读取 EEG 通道。使用拆分存储的 EEGLAB 文件时，请将配套 `.fdt` 放在 `.set` 所引用的位置。 |

项目附带 Nakanishi 2015 样本，包括按受试者保存的原始文件与 S01 按目标拆分的文件。 [样本说明](data/ssvep/Nakanishi2015/readme.txt)

## 目录结构

```text
main.py                      启动器和页面间的信号连接
page/ssvep.py                 刺激实验页和属性编辑
page/loader.py                Recorder 与本地文件回放页
page/model.py                 模型选择、连续解码与稳定判定
page/sender.py                频率与代号映射、发送方式配置
core/ssvep_block.py           刺激块属性和绘制
core/ssvep_decoder.py         从 SSVEPQT 移入的解码器
core/eeg_sources.py           Recorder 协议与本地文件读取
core/code_transport.py        代号的 TCP、UDP 和串口传输
ui/                          Qt Designer 界面文件
data/ssvep/                   离线样本
mujoco_arm/                  Panda 场景、控制器和独立仿真演示
mujoco_arm/receiver.py        本地代号到 Panda 动作的映射
requirements.txt             已验证的 Python 依赖版本
```

MI、P300 和模型训练目前是占位入口。独立的「数据分析」页已有 `.set`、`.gdf` 读取逻辑，波形嵌入尚待接通。查看和回放波形请使用「数据加载器」。
