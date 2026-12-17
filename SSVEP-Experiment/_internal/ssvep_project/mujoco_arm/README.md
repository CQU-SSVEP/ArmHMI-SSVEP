# Panda 机械臂仿真

本目录包含 Franka Emika Panda 的 MuJoCo 场景和控制代码。机械臂有 7 个转动关节，两个夹爪手指由同一个执行器驱动。模型来自 Google DeepMind 的 MuJoCo Menagerie，固定版本为 `fb36886b3023db08c198264e1e9956ab202c3e3b`。随模型提供原始 MJCF、网格和 Apache-2.0 许可证。 [上游模型](https://github.com/google-deepmind/mujoco_menagerie/tree/fb36886b3023db08c198264e1e9956ab202c3e3b/franka_emika_panda) · [本地许可证](models/franka_emika_panda/LICENSE)

## 运行

在 `my` 根目录激活已安装 MuJoCo 4.1.0 的 `work` 环境。

```powershell
conda activate work
python -m mujoco_arm.simulate
```

直接运行 `python mujoco_arm/simulate.py`，或在编辑器里用 `work` 环境运行 `simulate.py`，默认会打开交互窗口。直接运行时可加 `--headless` 使用无窗口模式。

默认演示从初始姿态出发，依次移动到两个姿态，同时开合夹爪，最后返回初始姿态。命令完成时输出仿真时间、实际关节角度和夹爪开口。

打开交互窗口观察动作。演示结束后，窗口会继续显示最后的姿态，可直接关闭窗口结束。

```powershell
python -m mujoco_arm.simulate --viewer
```

也可以指定关节 1 至 7 的目标角度和夹爪开口。本例的目标开口为 `0.04` 米，移动用时为 3 秒仿真时间。

```powershell
python -m mujoco_arm.simulate --viewer --joints-deg 25 -15 15 -110 8 105 -25 --gripper-width 0.04 --seconds 3
```

## 控制接口

`simulate.py` 负责加载场景、推进物理步和显示窗口。`control.py` 的 `PandaController` 负责关节限位检查、五次轨迹插值和夹爪命令。控制接口的角度单位是弧度，夹爪开口单位是米。每次调用 `mujoco.mj_step()` 前调用 `controller.update()`，即可推进控制轨迹。

`receiver.py` 负责处理主程序通过本地 MuJoCo 方式发来的代号。可在 `DEFAULT_ACTIONS` 中定义代号及对应的 Panda 动作。默认支持 `LEFT`、`RIGHT` 和 `HOME`。
