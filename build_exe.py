#!/usr/bin/env python3
"""使用 PyInstaller 打包唯一的 Kivy 主程序。"""
from pathlib import Path
import sys
import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent

EXCLUDES = [
    "--exclude-module=kivy.uix.filechooser",
    "--exclude-module=kivy.tests",
    "--exclude-module=kivy.tools",
    "--exclude-module=kivy.core.camera",
    "--exclude-module=kivy.core.video",
    "--exclude-module=kivy.core.spelling",
    "--exclude-module=kivy.lib.gstplayer",
    # 本程序不使用科学计算栈；避免 NumPy/MKL 占用约 200MB。
    "--exclude-module=numpy",
    "--exclude-module=scipy",
    "--exclude-module=pandas",
    "--exclude-module=matplotlib",
    "--exclude-module=sklearn",
    "--exclude-module=statsmodels",
    "--exclude-module=llvmlite",
    "--exclude-module=numba",
    "--exclude-module=torch",
    "--exclude-module=bokeh",
    "--exclude-module=plotly",
    "--exclude-module=sympy",
    "--exclude-module=IPython",
    "--exclude-module=jupyter",
    "--exclude-module=notebook",
    "--exclude-module=docutils",
    "--exclude-module=setuptools",
]

def build_variant(name: str, mode: str, distpath: Path, workpath: Path):
    font_dir = ROOT / "fonts"
    args = [
        str(ROOT / "main.py"),
        f"--name={name}",
        mode,
        "--windowed",
        "--clean",
        "--noconfirm",
        f"--distpath={distpath}",
        f"--workpath={workpath}",
        f"--specpath={workpath}",
        "--collect-data=kivy",

        "--hidden-import=chardet",







        "--log-level=ERROR",
        *EXCLUDES,
    ]
    if font_dir.exists():
        args.append(f"--add-data={font_dir};fonts")
    icon_dir = ROOT / "assets" / "icon"
    if (icon_dir / "icon.ico").exists():
        # exe 文件和任务栏用 .ico；窗口左上角的图标在运行时读 icon.png
        args.append(f"--icon={icon_dir / 'icon.ico'}")
        args.append(f"--add-data={icon_dir / 'icon.png'};assets/icon")

    print(f"开始打包 {name} ({mode})...")
    PyInstaller.__main__.run(args)
    print(f"打包完成: {distpath / name}")

def build():
    # 单文件版：方便复制，但首次启动需要解压运行环境。
    build_variant(
        "TXT转EPUB",
        "--onefile",
        ROOT / "dist",
        ROOT / "build"
    )
    # 文件夹版：运行时不需要每次解压，启动速度明显更快。
    build_variant(
        "TXT转EPUB快速版",
        "--onedir",
        ROOT / "dist_fast",
        ROOT / "build_fast"
    )

if __name__ == "__main__":
    try:
        build()
    except Exception as exc:
        print(f"打包失败: {exc}", file=sys.stderr)
        raise
