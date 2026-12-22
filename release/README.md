# 打包脑机实验平台.exe

生成的文件夹解压即用，不需要安装 Python，已包含 MuJoCo 仿真机械臂。只打包新平台，不含原便携包的旧程序。

```powershell
py -3.12 release\build.py --work D:\build\bci
```

`--work` 须在仓库之外。独立环境、下载缓存、文件夹 `dist\脑机实验平台` 和压缩包 `BCI-Platform-<版本>-win64.zip` 都写在这里。只打包 Git 已跟踪的文件，新增文件先 `git add`。

```text
脑机实验平台/
├── 脑机实验平台.exe
├── 先看这里.txt、使用手册.pdf
├── app/          平台源码、示例方案和样本。新模块放在 app/bci/ 下，重启后可选
├── _internal/    Python 和依赖库
└── 实验数据/      首次启动时创建：记录、方案库、设备设置、运行日志
```

模块可使用 Python 标准库、NumPy、SciPy、h5py、PySide6 和 MuJoCo。需要其他库时，加到 `release/requirements.txt` 和 `release/platform.spec` 后重新打包。

## 发布前检查

exe 没有控制台，用 `Start-Process -Wait` 取退出码：

```powershell
$exe = "D:\build\bci\dist\脑机实验平台\脑机实验平台.exe"
(Start-Process $exe "--check" -Wait -PassThru).ExitCode
(Start-Process $exe "--headless --fast" -Wait -PassThru).ExitCode
```

两次都应为 0，`实验数据` 里的新记录第三窗确认 13.25 Hz。再在一台没有 Python 的电脑上双击打开，用仿真机械臂试跑一次。
