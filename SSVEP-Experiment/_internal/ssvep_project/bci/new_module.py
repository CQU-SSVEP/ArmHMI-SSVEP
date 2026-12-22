"""Create a self-contained replay example without changing the registry or UI."""
import argparse
import json
from keyword import iskeyword
from pathlib import Path
import re

from .modules import KINDS, ROOT
from .plans import DEFAULT_PLAN

FIELDS = {
    "algorithms": {"min_share": dict(type="float", label="最低能量占比", default=.25, min=0, max=1)},
    "paradigms": {"full_trial": dict(type="bool", label="确认后继续解码", default=True)},
    "feedback": {"tone_hz": dict(type="float", label="音调 / Hz", default=880, min=1, max=11999)},
}

# The example expectations describe the starter, not a required result for new research.
EXAMPLES = {
    "algorithms": (
        {"min_share": .25},
        'self.assertEqual(len(session.windows), 9)\n'
        'self.assertIsNone(session.last_decision)\n'
        'self.assertFalse(session.feedback_events)',
        "首窗最高能量在 11.75 Hz，占比约 0.188。9 个窗均未达到 0.25，预期无确认、无反馈。",
    ),
    "paradigms": (
        {"cue_s": 1, "full_trial": True, "before": [{"kind": "fixation", "seconds": .5}]},
        'self.assertEqual(len(session.windows), 9)\n'
        'self.assertEqual(session.last_decision, 13.25)',
        "注视 0.5 秒后提示 1 秒。确认 13.25 Hz 后继续取窗，合计 9 窗。",
    ),
    "feedback": (
        {"tone_hz": 880},
        'self.assertEqual([e["module"] for e in session.feedback_events], [folder.name])\n'
        'self.assertTrue((session.directory / (folder.name + ".wav")).is_file())',
        "收到 13.25 Hz 的确认后，在本次记录目录生成与模块同名的 WAV 文件。",
    ),
}


def generate(kind, key, name=None):
    if kind not in KINDS:
        raise ValueError("未知模块类型")
    if not re.fullmatch("[a-z][a-z0-9_]*", key) or iskeyword(key):
        raise ValueError("标识请用小写字母开头的 snake_case，不能使用 Python 关键字")
    folder = ROOT / kind / key
    if folder.is_reserved() or folder.with_suffix(".py").exists() or folder.exists():
        raise ValueError(f"名称保留或已存在，不会覆盖 {folder}")
    templates = Path(__file__).with_name("templates")
    config, checks, expected = EXAMPLES[kind]
    manifest = dict(id=key, name=(name or key).strip() or key, version="0.1.0", parameters=FIELDS[kind])
    if kind == "algorithms":
        manifest.update(output="frequency", requires_frequencies=True)
    elif kind == "paradigms":
        # Remove "hz" from fields for tasks without flicker, such as motor imagery.
        manifest["stimuli"] = dict(label="刺激目标", fields=["image", "hz"], default=[
            dict(name="左", image="@icon/arrow_left", hz=9.25), dict(name="右", image="@icon/arrow_right", hz=11.25)])
        manifest["markers"] = {"trial_start": dict(code=1, label="执行开始"),
                               "trial_end": dict(code=2, label="执行结束")}
    plan = json.loads(DEFAULT_PLAN.read_text(encoding="utf-8"))
    plan["name"] = manifest["name"] + " · 接口试跑"
    plan["source"]["file"] = "@samples/" + Path(plan["source"]["file"]).name
    selection = dict(id=key, config=config)
    if kind == "feedback":
        plan["feedback"] = [selection]
    else:
        plan[kind.removesuffix("s")] = selection
        plan["feedback"] = plan["feedback"][:1]
    test = (templates / "replay_test.py").read_text(encoding="utf-8")
    test = test.replace("# MODULE_ASSERTIONS", checks.replace("\n", "\n            "))
    code = (templates / f"{kind}.py").read_text(encoding="utf-8")
    readme = f"""# {manifest['name']}

入口为 `module.py` 中的 `create(config, info)`。本例只依赖平台公共环境，使用内置 S01 第 1 试次。

{expected}

按[模块开发指南](../../DEVELOPMENT.md)准备开发环境，在源码目录运行以下命令。

```powershell
& $py -B -m bci --check --plan bci/{kind}/{key}/example.json
& $py -B -m unittest bci.{kind}.{key}.test_replay -v
& $py -B -m bci --headless --fast --plan bci/{kind}/{key}/example.json --output $out
```

提交前用真实的输入、输出、参数、依赖和验收结果替换本示例说明，同步更新测试和版本。
"""
    folder.mkdir()
    (folder / "module.py").write_text(code, encoding="utf-8")
    (folder / "test_replay.py").write_text(test, encoding="utf-8")
    (folder / "README.md").write_text(readme, encoding="utf-8")
    for filename, data in (("example.json", plan), ("module.json", manifest)):
        (folder / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    return folder


def main():
    parser = argparse.ArgumentParser(description="创建带离线样例和测试的独立模块")
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("id", help="唯一目录名，例如 lab_spectrum")
    parser.add_argument("--name", help="界面显示名")
    args = parser.parse_args()
    try:
        folder = generate(args.kind, args.id, args.name)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(folder)
    print(f"python -B -m unittest bci.{args.kind}.{args.id}.test_replay -v")


if __name__ == "__main__":
    main()
