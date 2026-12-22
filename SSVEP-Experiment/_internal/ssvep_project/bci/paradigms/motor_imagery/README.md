# 运动想象

每个试次：准备步骤 → 提示类别 → 想象并记录 → 休息。平台按“每个类别 × 每类次数”自动生成试次，组数和随机顺序在“试次安排”中设置。

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `stimuli` | 左手、右手、双脚、静息 | 每个类别的 `name`、`image`、`motion`、`sound`、`code` |
| `cue_s` | 1.5 | 提示阶段，图标静止 |
| `active_s` | 4 | 想象阶段，记录信号。回放文件时以文件长度为准 |
| `rest_s` | 2 | 试次后休息 |
| `repeats` | 5 | 一组里每个类别出现几次 |
| `during` | 图标 | 想象时显示 `图标` 或 `注视十字` |
| `show_name` | true | 图标下显示名称 |

`stimuli` 的写法见[模块开发指南](../../DEVELOPMENT.md#刺激列表)。`code` 在想象开始的采样点写入记录。

## 当前范围

- 没有自带的运动想象解码算法。`example.json` 使用模拟信号，只用于检查画面、流程和记录。
- 接入算法后，每次确认都会分发反馈，想象阶段始终进行到结束。算法返回类别名称时，运行页会对照提示的类别显示正确或错误。
- 只记录想象阶段。提示阶段和休息期间的信号要等实时采集接入后才能记录。

## 验证

```powershell
& $py -B -m bci --check --plan bci/paradigms/motor_imagery/example.json
& $py -B -m unittest bci.paradigms.motor_imagery.test_replay -v
& $py -B -m bci --headless --fast --plan bci/paradigms/motor_imagery/example.json --output $out
```

示例共 40 个试次、40000 个采样点，每类 10 次，每个试次写入 4 条标记。
