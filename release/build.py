"""Build the double-click release: python release/build.py --work D:\\build

Everything goes to --work: its own environment, caches, the unpacked folder and the zip.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SOURCE = REPO / "SSVEP-Experiment/_internal/ssvep_project"
NAME = "脑机实验平台"
# What the new platform needs from the source tree. The old program is not part of the release.
PARTS = ("bci", "mujoco_arm", "core", "data/ssvep/Nakanishi2015_S01_by_target",
         "data/ssvep/Nakanishi2015/readme.txt")
ICON = """
import sys
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtCore import QRectF, Qt
from PySide6.QtSvg import QSvgRenderer
from bci.style import GLYPHS
app = QGuiApplication([])
svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="none" stroke="white" '
       f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="{GLYPHS["wave"]}"/></svg>')
image = QImage(256, 256, QImage.Format.Format_ARGB32)
image.fill(Qt.GlobalColor.transparent)
p = QPainter(image)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
p.setPen(Qt.PenStyle.NoPen)
p.setBrush(QColor("#1f4e79"))
p.drawRoundedRect(QRectF(8, 8, 240, 240), 44, 44)
QSvgRenderer(svg.encode()).render(p, QRectF(44, 44, 168, 168))
p.end()
image.save(sys.argv[1])
from PIL import Image
Image.open(sys.argv[1]).save(sys.argv[2], sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
"""
NOTE = """脑机实验平台 {version}

1. 把整个文件夹解压到有空间的硬盘，例如 D 盘。不要在压缩包里直接打开。
2. 双击“脑机实验平台.exe”。不需要安装 Python。
3. 第一次使用请看“使用手册.pdf”。

如果提示“Windows 已保护你的电脑”，是因为软件没有购买数字签名。
确认下载自 github.com/CQU-SSVEP/ArmHMI-SSVEP 后，点“更多信息”，再点“仍要运行”。

实验数据、自己的方案和设备设置都在“实验数据”文件夹。升级时请保留它，复制到新版本里。
自己的算法、范式和反馈模块放在 app\\bci 下对应的文件夹。
"""


def run(*command, **options):
    subprocess.run([str(x) for x in command], check=True, **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True, help="仓库之外的构建目录")
    parser.add_argument("--no-zip", action="store_true", help="只生成文件夹")
    args = parser.parse_args()
    work = args.work.resolve()
    if work.is_relative_to(REPO):
        parser.error("--work 须在仓库之外")
    if sys.version_info[:2] != (3, 12):
        parser.error("请使用 Python 3.12")
    work.mkdir(parents=True, exist_ok=True)
    (work / "temp").mkdir(exist_ok=True)
    env = os.environ | dict(PIP_CACHE_DIR=str(work / "pip-cache"), PYINSTALLER_CONFIG_DIR=str(work / "cache"),
                            TMP=str(work / "temp"), TEMP=str(work / "temp"), BCI_ICON=str(work / "app.ico"),
                            PYTHONNOUSERSITE="1", PYTHONUTF8="1")
    env.pop("PYTHONPATH", None)

    python = work / "venv/Scripts/python.exe"
    if not python.is_file():
        run(sys.executable, "-m", "venv", work / "venv", env=env)
    run(python, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", HERE / "requirements.txt", env=env)
    run(python, "-B", "-c", ICON, work / "app.png", work / "app.ico", cwd=SOURCE,
        env=env | dict(QT_QPA_PLATFORM="offscreen"))
    run(python, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--distpath", work / "dist",
        "--workpath", work / "build", HERE / "platform.spec", env=env, cwd=work)

    folder = work / "dist" / NAME
    # Copy tracked files only, so local records and caches never reach a release.
    listed = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "-z", *PARTS], cwd=SOURCE, check=True,
                            capture_output=True).stdout.decode().split("\0")
    for name in filter(None, listed):
        target = folder / "app" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE / name, target)
    shutil.copy2(REPO / "docs/manual/使用手册.pdf", folder)
    shutil.copy2(REPO / "LICENSE", folder)
    version = re.search(r'__version__ = "(.+)"', (SOURCE / "bci/__init__.py").read_text(encoding="utf-8"))[1]
    (folder / "先看这里.txt").write_text(NOTE.format(version=version), encoding="utf-8-sig")
    print(folder)
    if not args.no_zip:
        print(shutil.make_archive(str(work / f"BCI-Platform-{version}-win64"), "zip", folder.parent, NAME))


if __name__ == "__main__":
    main()
