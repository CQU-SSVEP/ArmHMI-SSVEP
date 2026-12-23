"""Launch the console. Replay and simulated signals only; arm commands go to the MuJoCo simulation
when the device settings allow it, never in headless runs."""
import argparse
import json
import sys
import os
from pathlib import Path

from .modules import ROOT


def main():
    parser = argparse.ArgumentParser(description="离线闭环实验 · 文件与模拟信号")
    plans = parser.add_mutually_exclusive_group()
    plans.add_argument("--plan", type=Path, help="实验配置 JSON 或任务目录")
    plans.add_argument("--simulate", action="store_true", help="使用内置的多通道模拟信号任务")
    parser.add_argument("--file", type=Path, help="按目标拆分的 MAT 或已记录的 session.h5")
    parser.add_argument("--trial", type=int, metavar="N", help="覆盖任务的试次编号，换文件时默认沿用原编号")
    parser.add_argument("--algorithm", help="算法目录名")
    parser.add_argument("--output", type=Path, default=ROOT.parent / "bci_runs")
    parser.add_argument("--export-plan", type=Path, help="导出到新目录，不运行实验")
    parser.add_argument("--include-signals", action="store_true", help="导出时复制外部回放信号")
    parser.add_argument("--check", action="store_true", help="仅检查信号与模块初始化，不回放或创建记录")
    parser.add_argument("--headless", action="store_true", help="离屏运行整份任务一次，不打开仿真或外设")
    parser.add_argument("--fast", action="store_true", help="加速回放，仅用于离屏验证")
    args = parser.parse_args()
    if args.include_signals and not args.export_plan:
        parser.error("--include-signals 只能与 --export-plan 一起使用")
    if args.check and args.export_plan:
        parser.error("请先导出，再用 --check 检查目标目录")
    if args.trial is not None and args.trial < 1:
        parser.error("--trial 必须从 1 开始")
    if args.fast and not args.headless:
        parser.error("--fast 需要 --headless")
    if args.headless:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from .plans import DEFAULT_PLAN, SIMULATED_PLAN, plan_file, read_plan, select_algorithm

    path = plan_file(SIMULATED_PLAN if args.simulate else args.plan or DEFAULT_PLAN)
    try:
        plan = read_plan(path, allow_missing=bool(args.file))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if (args.file or args.trial) and "trials" in plan:
        parser.error("多试次任务请在“试次列表”中设置样本和试次")
    if args.file:
        plan["source"] = dict(file=str(args.file.resolve()), trial=plan["source"]["trial"])
    if args.trial:
        plan["source"]["trial"] = args.trial
    if args.algorithm:
        plan["algorithm"] = select_algorithm(plan, args.algorithm)
    if args.export_plan:
        from .portable import export_plan
        try:
            exported = export_plan(plan, args.export_plan, include_signals=args.include_signals)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        print(exported)
        if not args.include_signals:
            from .plans import SAMPLES, sources
            if any("file" in x and Path(x["file"]).parent != SAMPLES for x in sources(plan)):
                print("外部信号未复制。请在目标电脑重新选择，或用 --include-signals 导出。", file=sys.stderr)
        return 0
    if args.check:
        from .session import preflight
        try:
            report = preflight(plan)
        except Exception as exc:
            print(f"检查未通过：{exc}", file=sys.stderr)
            return 1
        print(json.dumps(report, ensure_ascii=False))
        return 0

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from .app import Console
    app = QApplication([])
    app.setApplicationName("BCI Replay")
    app.setStyle("Fusion")
    if args.headless and os.name == "nt":
        # Qt's offscreen backend on Windows starts with no system font catalog.
        from PySide6.QtGui import QFontDatabase
        fonts = Path(os.environ["WINDIR"]) / "Fonts"
        for file in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisb.ttf"):
            QFontDatabase.addApplicationFont(str(fonts / file))
    path = None if args.file or args.trial or args.algorithm else path.resolve()
    # Without a plan argument the window opens on Home with the default plan ready.
    chosen = args.plan or args.simulate or args.file or args.trial or args.algorithm
    window = Console(plan, args.output.resolve(), args.headless, args.fast, path,
                     page="plan" if chosen or args.headless else "home")
    # Release both independent windows while Qt still owns its screen and fonts.
    app.aboutToQuit.connect(window.participant.deleteLater)
    app.aboutToQuit.connect(window.deleteLater)
    window.show()
    if args.headless:
        def run():
            window.run_headless()
            if args.fast:
                # Offscreen batch runs need only the saved previews. Drive the same
                # sample clock without repainting the console between every two ticks.
                from concurrent.futures import wait
                while window.timer.isActive():
                    if window.session.pending:
                        wait([window.session.pending])
                    window.tick()

        QTimer.singleShot(0, run)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
