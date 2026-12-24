"""What the Windows login item runs when JARVIS should be kept going: core/remote/keeper.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if sys.stdout is None:                               # Jarvis.exe has no console
    sys.stdout = sys.stderr = open(Path.home() / "AppData" / "Local" / "Jarvis" / "keeper.log", "a", encoding="utf-8", buffering=1)
from core.remote import keeper  # noqa: E402

sys.exit(keeper._run())
