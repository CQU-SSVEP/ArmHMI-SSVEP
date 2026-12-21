# 结果摘要

在操作台显示类别或标量。对一维数值列表，显示绝对值最大的分量及其带符号的值，分量编号从 1 开始。无额外依赖，不发送外设命令。

`precision`（界面左侧“有效数字位数”）控制向量摘要的有效数字位数，取值 1～12，默认 4。预测和决策日志保留完整数值。

从源码目录运行 `python -m bci --headless --fast --plan bci/feedback/value_summary/example.json`。S01 文件经 RMS 处理后应生成 15 个窗口和 15 条文本反馈。
