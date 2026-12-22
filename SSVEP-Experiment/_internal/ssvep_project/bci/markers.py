"""Offline event codes belong to the plan. No hardware or timing assumptions."""
from copy import deepcopy

from .stimuli import entries

# Other names are available to a paradigm or to the operator.
AUTOMATIC = {
    "trial_start": "执行开始", "onset": "取窗起点", "decision": "算法确认",
    "feedback": "反馈预览", "trial_end": "执行结束", "pause": "暂停",
    "resume": "恢复", "redo": "重做", "skip": "跳过", "invalid": "标记无效",
}


def validate_markers(table):
    if not isinstance(table, dict):
        raise ValueError("markers 应为按事件名索引的编码表")
    codes = set()
    for name, item in table.items():
        if not isinstance(name, str) or not name.strip() or name != name.strip() or not isinstance(item, dict):
            raise ValueError("请填写有效的事件名和 Marker 配置")
        code, label = item.get("code"), item.get("label")
        if type(code) is not int or code < 0 or code in codes:
            raise ValueError(f"{name} 的编码应为非负整数，同一张表内不能重复")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"请填写 {name} 的含义")
        codes.add(code)


def run_markers(plan, registry):
    """The table one run uses: event codes plus the code of each stimulus, sent when its period starts."""
    table = marker_table(plan, registry)
    for item in entries(plan):
        if item.get("code") is not None:
            # A replayed record already lists the same code. Only a different one is a mistake.
            if table.get(item["name"], item)["code"] != item["code"]:
                raise ValueError(f"事件标记和刺激列表都定义了“{item['name']}”，请保留一处")
            table[item["name"]] = dict(code=item["code"], label=item["name"])
    try:
        validate_markers(table)
    except ValueError as exc:
        raise ValueError(f"事件标记与刺激的标记码冲突：{exc}") from exc
    return table


def marker_table(plan, registry):
    key = (plan["paradigm"] or {}).get("id")
    defaults = registry.entries.get(("paradigms", key), {}).get("markers", {})
    return deepcopy(plan.get("markers", defaults))
