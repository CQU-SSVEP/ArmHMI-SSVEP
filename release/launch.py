"""Entry point of 脑机实验平台.exe. The platform itself runs from the editable app folder."""
import ctypes
import os
import sys
from pathlib import Path

NAME = "脑机实验平台"


def fail(text):
    ctypes.windll.user32.MessageBoxW(None, text, NAME, 0x10)
    raise SystemExit(1)


def main():
    home = Path(sys.executable).resolve().parent
    app, data = home / "app", home / "实验数据"
    if not (app / "bci").is_dir():
        fail(f"找不到程序文件：\n{app}\n\n请把压缩包完整解压后再打开。")
    try:
        data.mkdir(exist_ok=True)
        log = open(data / "运行日志.txt", "a", encoding="utf-8", buffering=1)
    except OSError as exc:
        fail(f"无法写入实验数据文件夹：\n{data}\n\n请把整个文件夹移到有写入权限的位置，例如 D 盘。\n\n{exc}")
    # Redirected output starts in the system code page, which cannot hold a Chinese folder name.
    for stream in filter(None, (sys.stdout, sys.stderr)):
        stream.reconfigure(encoding="utf-8", errors="replace")
    # A windowed exe has no console. Keep warnings where the user can find them.
    sys.stdout, sys.stderr = sys.stdout or log, sys.stderr or log
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
        os.environ.setdefault(name, "1")
    sys.path.insert(0, str(app))
    sys.argv[1:1] = ["--output", str(data)]  # A later --output from the command line still wins.
    from bci.__main__ import main as run
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
