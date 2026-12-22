# PyInstaller cannot see the imports of the app folder, which stays outside the bundle so that
# students can add modules. The runtime therefore carries the standard library and whole packages.
import os
import sys
from importlib.util import find_spec

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

LEFT_OUT = {"antigravity", "ensurepip", "idlelib", "lib2to3", "test", "this", "tkinter", "turtle",
            "turtledemo", "venv", "_tkinter"}


def wanted(name):
    parts = name.split(".")
    return not {"tests", "test", "conftest", "studio", "__main__"} & set(parts)


hidden = ["PySide6." + name for name in ("QtCore", "QtGui", "QtNetwork", "QtSvg", "QtTest", "QtWidgets")]
for name in sorted(sys.stdlib_module_names - LEFT_OUT):
    spec = None if name == "__main__" else find_spec(name)
    if spec is not None:
        hidden += [name] if spec.submodule_search_locations is None else collect_submodules(name, wanted)
for name in ("numpy", "scipy", "h5py", "mujoco", "glfw"):
    hidden += collect_submodules(name, wanted)

a = Analysis(
    ["launch.py"],
    hiddenimports=hidden,
    binaries=collect_dynamic_libs("mujoco") + collect_dynamic_libs("glfw"),
    datas=collect_data_files("mujoco", excludes=["**/*.py", "**/include/**", "**/testdata/**", "**/doc/**", "**/studio/**"]),
    excludes=sorted(LEFT_OUT),
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="脑机实验平台", console=False, upx=False,
          icon=os.environ["BCI_ICON"])
COLLECT(exe, a.binaries, a.datas, name="脑机实验平台", upx=False)
