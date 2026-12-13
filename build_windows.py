"""Build a Windows desktop bundle using the active Python environment."""
from pathlib import Path
import subprocess
import sys

from desktop_app import BUNDLED_FILES


def main():
    if sys.platform != "win32":
        raise SystemExit("请在 Windows 环境中运行此脚本。")
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--onefile", "--windowed", "--name", "金融实体对齐系统"]
    for file in BUNDLED_FILES:
        args.extend(["--add-data", f"{file};{Path(file).parent}"])
    for package in ("streamlit", "sentence_transformers", "torch", "sklearn", "matplotlib",
                    "pandas", "pyarrow", "openai"):
        args.extend(["--exclude-module", package])
    subprocess.run([*args, "desktop_app.py"], check=True, cwd=Path(__file__).resolve().parent)


if __name__ == "__main__":
    main()
