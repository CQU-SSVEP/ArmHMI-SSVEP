"""Turn a decision into a named arm command. Only the platform decides whether and where it is sent."""
import math
import re

COMMAND = re.compile(r"[A-Z][A-Z0-9_]*")


def parse(text):
    """Read "13.25=LEFT, 12.25=RIGHT" into (key, command) pairs. Keys are numbers or class names."""
    pairs = []
    for part in re.split(r"[,，;；\n]+", text):
        if not part.strip():
            continue
        key, sep, command = part.partition("=")
        key, command = key.strip(), command.strip().upper()
        if not sep or not key or not COMMAND.fullmatch(command):
            raise ValueError(f"无法识别“{part.strip()}”，请写成 结果=指令，例如 13.25=LEFT")
        try:
            value = float(key)
            key = value if math.isfinite(value) else key
        except ValueError:
            pass
        if any(same(key, other) for other, _ in pairs):
            raise ValueError(f"结果 {key} 出现了两次")
        pairs.append((key, command))
    if not pairs:
        raise ValueError("请至少写一条 结果=指令")
    return pairs


def same(key, decision):
    if isinstance(key, float) and isinstance(decision, (int, float)) and not isinstance(decision, bool):
        return abs(key - decision) < 1e-6
    return str(key) == str(decision)


def create(config, info):
    pairs = parse(config.get("commands", "13.25=LEFT, 12.25=RIGHT, 9.25=HOME"))

    def preview(decision, directory):
        command = next((name for key, name in pairs if same(key, decision)), None)
        return {"kind": "arm", "command": command, "decision": decision}
    return preview
