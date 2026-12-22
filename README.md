# ArmHMI-SSVEP

面向稳态视觉诱发电位（SSVEP）脑机接口实验与机械臂控制的 Windows x64 便携包。

## 新版实验底座 · 模拟信号与文件回放

**手册**　[使用手册](docs/manual/使用手册.md)（[PDF](docs/manual/使用手册.pdf)）介绍现有功能和操作方法；[设计手册](docs/manual/设计手册.md)（[PDF](docs/manual/设计手册.pdf)）介绍设计思路、架构、产品设计要素和开发进度。

![首页显示系统状态、实验任务和最近实验](docs/home.png)

在 [Releases](https://github.com/CQU-SSVEP/ArmHMI-SSVEP/releases) 下载压缩包，解压后双击 **脑机实验平台.exe** 打开首页，不需要安装 Python。开发者可在配好独立环境后双击 [启动离线闭环.cmd](启动离线闭环.cmd) 从源码运行。打包方法见 [release/README.md](release/README.md)。

首页显示系统状态、自己的实验任务和最近实验。点“从模板新建”选 SSVEP、运动想象或连续解码，改好设置后保存；已有任务双击修改。任务页左侧集中了数据、试次安排、试次流程、算法和反馈的全部设置。点“试跑”检查一个试次，点“开始实验…”按组数和顺序自动跑完全部试次。被试屏幕、机械臂和 Recorder 在“系统设置…”配置一次。此入口使用文件回放或模拟信号，默认不向外设发送。

![正式实验的运行页](docs/run.png)

- **用代码写任务**　任务是一个 JSON 文件，可用文本编辑器或 AI 直接写，保存后界面自动载入。见[用代码编写任务](SSVEP-Experiment/_internal/ssvep_project/bci/README.md#用代码编写任务)。
- **运行页**　显示第几组第几个试次、剩余时间、信号和两端记录状态。只有暂停和中止：刺激中暂停即作废，继续时重做本试次。
- **仿真机械臂**　反馈选“机械臂指令”，系统设置选“仿真机械臂（MuJoCo）”后，判定结果驱动 [`mujoco_arm`](SSVEP-Experiment/_internal/ssvep_project/mujoco_arm/README.md) 中的 Panda 仿真。exe 已自带；从源码运行时 `mujoco` 需装在独立环境，见[安装仿真机械臂](SSVEP-Experiment/_internal/ssvep_project/bci/README.md#安装仿真机械臂)。
- **Recorder 连接检查**　在系统设置中检查 Recorder 是否在转发数据。实时采集尚未接入。

**换电脑运行**　点击“更多 → 导出任务到其他电脑”，复制整个目录，在目标电脑打开 `experiment.json` 并执行“实验前检查”。模型与素材按模块声明收集，外部原始信号默认不复制。详见[迁移实验任务](SSVEP-Experiment/_internal/ssvep_project/bci/README.md#迁移实验任务)。

在“试次流程 → 事件标记”中设置软件 Marker。运行时点击“更多 → 运行监测”查看最近标记、延迟和积压。[离线长记录验证](SSVEP-Experiment/_internal/ssvep_project/bci/README.md#长记录验证) 提供 60 分钟模拟样例。

**回看历史实验**　点击[实验记录](SSVEP-Experiment/_internal/ssvep_project/bci/README.md#回看实验记录)，按被试、任务或日期搜索。选中一次执行，再点预测窗口、标记或反馈，核对对应信号。“载入回放”会把所选执行带回控制台，手动开始后另存新记录。

**分析数据**　在首页点[数据分析](SSVEP-Experiment/_internal/ssvep_project/bci/README.md#数据分析)，查看正确率、混淆矩阵、ITR、频谱和波形，或换参数重新解码，可导出 CSV。波形可以滤波和缩放，只影响显示，不改数据。

首次安装、无界面运行和复查记录见[离线实验说明](SSVEP-Experiment/_internal/ssvep_project/bci/README.md)。另见[架构与模块接入](ARCHITECTURE.md)和[需求与验收场景](REQUIREMENTS.md)。

## 开发流程

```mermaid
flowchart TD
    A[从 GitHub 拉取最新 main] --> B[创建个人开发分支]
    B --> C[开发与测试]
    C --> D[提交 PR 到 main]
    D --> E[AI 审查与试跑]
    E -->|通过| F[合并到 main]
    E -->|未通过| C
```

所有改动都走 PR。负责人授权后，AI 才能审查和试跑待合并版本。需要修改时，继续推送到原个人分支，更新同一个 PR。

**开发自己的算法、范式或反馈**　先读 [AI Agent 工作约定](AGENTS.md)和[模块开发指南](SSVEP-Experiment/_internal/ssvep_project/bci/DEVELOPMENT.md)。生成器会在一个新目录中建立入口、样例任务、测试和说明。重启后可在界面选择。

## 原有便携包

包内包含 SSVEP 实验平台（刺激块呈现、EEG 数据回放、频率识别、代号发送）、ArmHMI v7 波形控制主程序、Python 3.12 运行时与全部依赖、22 个 Nakanishi 2015 离线样本以及 MuJoCo Panda 机械臂模型。解压后无需联网、无需安装 Python 即可运行。

## 目录结构

```text
./
├── ArmHMI-WaveControl-v7-SSVEP.exe   ArmHMI v7 波形控制主程序
├── 启动机械臂SSVEP控制.cmd             同时启动 ArmHMI 与 SSVEP 实验平台
├── 使用说明.txt                        快速上手说明（英文）
├── ssvep-sender.ini                    发送配置模板（与 SSVEP-Experiment/ 下的一致）
├── LICENSE                             MIT 许可证
└── SSVEP-Experiment/
    ├── SSVEP-Experiment.exe            SSVEP 实验平台（PySide6）
    ├── ssvep-sender.ini                便携启动器读取的发送配置
    └── _internal/
        ├── python312.dll 等              Python 3.12 运行时与第三方依赖
        └── ssvep_project/                应用源码（exe 运行时直接加载此目录的 .py/.ui）
            ├── main.py / page/ / core/ / ui/
            ├── data/ssvep/               Nakanishi 2015 样本
            └── mujoco_arm/               Panda 仿真模型与控制
```

`SSVEP-Experiment.exe` 是 PyInstaller 壳：启动器把 `_internal/ssvep_project` 加入 `sys.path` 后导入 `main`，因此修改该目录下的 `.py`/`.ui` 即可直接改变 exe 行为，无需重新打包。

## 快速开始

1. 将整个文件夹解压到 Windows 电脑（x64）。
2. 用 USB 连接 myCobot 并上电（如系统未识别 COM 口，先安装 USB 串口驱动）。
3. 双击 `启动机械臂SSVEP控制.cmd`，会同时打开 ArmHMI 与 SSVEP 实验平台。
4. 在 ArmHMI 波形控制页选择「SSVEP UDP 5000」，点击「连接并启用」。
5. 在 SSVEP 发送窗口中配置 EEG 采集与模型。默认映射为：`9.25 Hz → FORWARD`、`11.25 Hz → BACK`、`13.25 Hz → LEFT`、`12.25 Hz → RIGHT`。准备好控制机械臂时再点击「开始发送」。
6. 结束时用 ArmHMI 的断开按钮结束会话。

包内不含机械臂本体、电源与 EEG 采集设备。更多说明见 `使用说明.txt` 与 [`SSVEP-Experiment/_internal/ssvep_project/README.md`](SSVEP-Experiment/_internal/ssvep_project/README.md)。

## 用本地样本体验解码

1. 启动后打开「SSVEP 实验」页，添加刺激块（右键可改频率，设为 `13.25 Hz`）。
2. 打开「数据加载器」，选择「本地文件」，加载 `SSVEP-Experiment/_internal/ssvep_project/data/ssvep/Nakanishi2015_S01_by_target/target_03_13.25Hz.mat`（保持第 1 试次）。
3. 打开「模型配置」，选择算法（FBSCCA / FBCCA / SCCA / CCA），候选频率留空以使用内置 Nakanishi 候选频率，点击「加载模型」。
4. 回到数据加载器点击「播放」。模型页显示识别频率与各候选频率分数；连续 3 个新窗口一致且达到分数阈值（默认 0.4）后，实验页高亮对应刺激块并按映射发送代号。

## 频率识别算法

模型页提供四种无校准解码算法，实现在 `core/ssvep_decoder.py`：

| 算法 | 说明 |
| --- | --- |
| **FBSCCA** | 子空间 CCA 的滤波器组版本：4 个 3 阶 Butterworth 子带（起点 `max(2, min(freq)*0.65)` Hz 的 1–4 倍，上限 88 Hz 且受带通上限约束），各子带典型相关按 `k^-1.3` 权重加权平均。 |
| **FBCCA** | 经典滤波器组 CCA（Chen 等，2015）：4 阶 Chebyshev I 型（0.5 dB 纹波）子带 `[8k, top] Hz`，权重 `w(k)=k^-1.25+0.25`，分数取加权平方相关的归一化平方根（保持 [0,1] 相关尺度，argmax 与原文一致）。 |
| **SCCA** | 子空间法 CCA：逐通道标准化后取秩截断（≤12）的列空间正交基，与参考模板基的最大奇异值即最大典型相关。 |
| **CCA** | 经典 CCA（Lin 等，2006）：去均值后 EEG 与正弦/余弦谐波参考模板列空间正交基的最大典型相关。 |

公共设置（`page/model.py`）：

- 预处理：4 阶 Butterworth 带通，下限 `min(3, 最低候选频率*0.5)` Hz、上限 `max(40, 最高候选频率*1.1)` Hz 并受 `0.95·Nyquist` 限制；50 Hz 陷波（候选频率距 50 Hz 小于 2 Hz 时自动关闭）。
- 参考模板：每个候选频率取 1–2 次谐波的正弦/余弦对（`n_harmonics=2`，四种算法一致）。
- 默认参数：解码窗口 2 s（0.25–5 s，步进 0.25 s）、分数阈值 0.4、连续确认次数 3。

在 Nakanishi 2015 的 10 名被试 × 12 目标 × 15 试次上离线评估的平均准确率（默认预处理与参数，每段从刺激起始点取整窗口；8 通道下 SCCA 与 CCA 数值相同）：

| 窗口 | SCCA / CCA | FBSCCA | FBCCA |
| --- | --- | --- | --- |
| 1 s | 0.375 | 0.443 | 0.404 |
| 2 s | 0.787 | 0.847 | 0.816 |
| 3 s | 0.881 | 0.918 | 0.900 |

## 从源码运行（可选）

源码位于 `SSVEP-Experiment/_internal/ssvep_project`。在 Windows 的 Conda `work` 环境（Python 3.11，按 `requirements.txt` 验证）中运行：

```powershell
conda activate work
python -m pip install -r requirements.txt
python main.py
```

- 源码项目说明见 [`SSVEP-Experiment/_internal/ssvep_project/README.md`](SSVEP-Experiment/_internal/ssvep_project/README.md)。
- 直接 `python main.py` 启动时，发送页映射保存在本机 QSettings，不读取 `ssvep-sender.ini`（后者由便携启动器使用）。
- 数据来源：本地文件支持 `.h5/.hdf5`（SSVEPQT 会话）、`.mat`（目标 × 通道 × 采样点 × 试次，可省略目标维）、`.set/.gdf/.edf/.bdf/.fif`（经 MNE 读取）；实时数据支持 Neuracle Recorder TCP 转发。
- 发送方式：本地 MuJoCo Panda、UDP、TCP 客户端、串口。

## 已知限制

- MI、P300 实验与模型训练为占位入口（仅提示框）；「数据分析」页的波形嵌入尚未接通。
- `fbtrca` 校准分支保留在解码器中，但没有采集校准试次的界面入口。
- `SSVEP-Experiment-error.log` 中的 `SystemExit: 0` 是正常退出记录（冻结启动器捕获了 `BaseException`），不是错误。
- 根目录与 `SSVEP-Experiment/` 下各有一份 `ssvep-sender.ini`，exe 实际读取与 `SSVEP-Experiment.exe` 同目录的那份。

## 数据与第三方组件

- **Nakanishi 2015 数据集**：12 目标、8 通道、256 Hz、15 试次，视觉刺激起始于第 39 个采样点（0 起始下标 38）。引用：Nakanishi M., Wang Y., Wang Y.-T., Jung T.-P. (2015). *A Comparison Study of Canonical Correlation Analysis Based Methods for Detecting Steady-State Visual Evoked Potentials.* PLoS ONE 10(10): e0140703.
- **Franka Emika Panda 模型**：来自 MuJoCo Menagerie，Apache-2.0，许可证见 `SSVEP-Experiment/_internal/ssvep_project/mujoco_arm/models/franka_emika_panda/LICENSE`。
- **运行时与依赖库**（随 `SSVEP-Experiment/_internal` 打包）：Python 3.12（PSF License）、PySide6 / Qt 6.12.0（LGPL-3.0）、pyqtgraph 0.14.0（MIT）、NumPy 2.4.6（BSD-3-Clause 等）、SciPy 1.17.1（BSD-3-Clause）、MNE 1.13.2（BSD-3-Clause）、h5py 3.16.0（BSD-3-Clause）、Matplotlib 3.11.2（Matplotlib License）、MuJoCo 4.1.0（Apache-2.0），以及 Pillow、PyOpenGL、MarkupSafe、tqdm、certifi、charset-normalizer、kiwisolver、contourpy、shiboken6、setuptools、tzdata 等，各自遵循上游许可证；部分许可证文本位于 `_internal/*.dist-info/licenses/`。
- `ArmHMI-WaveControl-v7-SSVEP.exe` 为配套的 ArmHMI v7 主程序。

## 许可证

本仓库中由本项目作者原创的源代码、界面文件与文档采用 [MIT License](LICENSE)（Copyright © 2026 Anemone Wan）。第三方组件、Nakanishi 2015 数据集与 Panda 模型不在该授权范围内，遵循各自原有许可证与使用条款。
