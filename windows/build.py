import os
from importlib.metadata import version
from pathlib import Path
import subprocess
import sys


root = Path(__file__).resolve().parents[1]
compiler = Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe"
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "ImageGopher.spec"],
               cwd=root, check=True)
subprocess.run([compiler, "/Qp", f"/DAppVersion={version('imagegopher')}", "windows/setup.iss"],
               cwd=root, check=True)
