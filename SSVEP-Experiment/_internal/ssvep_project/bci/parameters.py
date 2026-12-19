"""Small, optional module.json fields shared by discovery, forms and offline runs."""
from math import isfinite


def check_value(key, field, value):
    kind = field["type"]
    name = field.get("label", key)
    if kind in ("int", "float"):
        if type(value) not in (int, float) or not isfinite(value) or (kind == "int" and type(value) != int):
            raise ValueError(f"{name} 应为{'整数' if kind == 'int' else '有限数值'}")
        if "min" in field and value < field["min"]:
            raise ValueError(f"{name} 不能小于 {field['min']}")
        if "max" in field and value > field["max"]:
            raise ValueError(f"{name} 不能大于 {field['max']}")
    elif kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{name} 应为布尔值")
    elif not isinstance(value, str):
        raise ValueError(f"{name} 应为文本")
    elif kind == "choice" and value not in field["choices"]:
        raise ValueError(f"{name} 请选择 {' / '.join(field['choices'])}")


def validate_fields(fields):
    if not isinstance(fields, dict):
        raise ValueError("parameters 应为对象")
    for key, field in fields.items():
        if not key.isidentifier() or key == "window_s" or not isinstance(field, dict):
            raise ValueError(f"参数声明无效或名称保留：{key}")
        kind = field.get("type")
        if kind not in ("int", "float", "bool", "str", "choice", "file") or "default" not in field:
            raise ValueError(f"{key} 需要有效的 type 和 default")
        if not isinstance(field.get("label", key), str) or not field.get("label", key).strip():
            raise ValueError(f"{key} 的 label 应为非空文本")
        for bound in ("min", "max"):
            if bound in field:
                if kind not in ("int", "float"):
                    raise ValueError(f"{key} 不是数值参数，不能设置 {bound}")
                check_value(key, {"type": kind}, field[bound])
        if kind == "choice":
            options = field.get("choices")
            if not isinstance(options, list) or not options or not all(isinstance(x, str) and x for x in options):
                raise ValueError(f"{key} 需要非空文本列表 choices")
        check_value(key, field, field["default"])


def parameters(spec, config):
    """Resolve just the declared keys. Private/nested module settings stay untouched."""
    result = {}
    for key, field in spec.get("parameters", {}).items():
        value = config.get(key, field["default"])
        try:
            check_value(key, field, value)
        except ValueError as exc:
            raise ValueError(f"{spec['id']}.{key} · {exc}") from exc
        result[key] = value
    return result
