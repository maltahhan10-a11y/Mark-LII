import os
import subprocess
import sys
import platform
from pathlib import Path

print("Installing requirements...")
subprocess.run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"], check=True)

print("Installing Playwright browsers...")
subprocess.run([sys.executable, "-m", "playwright", "install",
                *(["chromium"] if platform.system() == "Windows" else [])], check=True)

if platform.system() == "Windows":
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        postinstall = Path(sys.executable).parent / "Scripts" / "pywin32_postinstall.py"
        print(
            "\n⚠️  pywin32 did not install correctly — desktop shortcut creation "
            "will fall back to a slower method that may not work on this machine.\n"
            "    Try fixing it manually with:\n"
            f'    "{sys.executable}" -m pip install --force-reinstall pywin32\n'
            f'    "{sys.executable}" "{postinstall}" -install\n'
        )

    if "CI" not in os.environ:
        # The shortcut the hub's settings would make, without opening the hub.
        root = Path(__file__).resolve().parent
        try:
            from win32com.client import Dispatch
            shell = Dispatch("WScript.Shell")
            link = shell.CreateShortCut(str(Path(shell.SpecialFolders("Desktop")) / "J.A.R.V.I.S.lnk"))
            link.TargetPath = str(Path(sys.executable).with_name("pythonw.exe"))
            link.Arguments = '-X utf8 "%s"' % (root / "main.py")
            link.WorkingDirectory = str(root)
            link.IconLocation = str(root / "config" / "jarvis.ico")
            link.save()
            print("Shortcut on the desktop: J.A.R.V.I.S")
        except Exception as exc:
            print(f"No desktop shortcut ({exc}); start.bat does the same.")

print("\n✅ Setup complete! " + ("Run start.bat" if platform.system() == "Windows" else "Run 'python main.py'") + " to start MARK LII.")

