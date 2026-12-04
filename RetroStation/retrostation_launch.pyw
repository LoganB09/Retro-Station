"""Show startup errors when RetroStation is opened from its Windows launcher."""
from pathlib import Path
import os
import runpy
import sys
import tempfile
import traceback


def main():
    folder = Path(__file__).resolve().parent
    os.chdir(folder)
    sys.path.insert(0, str(folder))
    try:
        runpy.run_path(str(folder / "station.py"), run_name="__main__")
    except Exception:
        details = traceback.format_exc()
        log = Path(tempfile.gettempdir()) / "RetroStation-startup.log"
        try:
            log.write_text(details, encoding="utf-8")
            message = f"{details.splitlines()[-1]}\n\nStartup log:\n{log}"
        except OSError:
            message = details.splitlines()[-1]
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "RetroStation startup error", 0x10)


if __name__ == "__main__":
    main()
