"""Local readout. Preserve full precision in the prediction log."""


def create(config, info):
    precision = config.get("precision", 4)

    def preview(decision, directory):
        if isinstance(decision, list) and decision:
            index = max(range(len(decision)), key=lambda i: abs(decision[i]))
            text = f"第 {index+1} 维幅值最大   ·   {decision[index]:.{precision}g}"
        else:
            text = f"输出   ·   {decision}"
        return {"kind": "text", "text": text}
    return preview
