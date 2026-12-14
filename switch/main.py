#!/usr/bin/env python3
"""Start of the single-file program that .github/workflows/controller-hub.yml builds.

The same file is the window and, run as root with --helper, the part behind it.
--check is for the build: it opens everything once and reports what is missing.
"""

from __future__ import annotations

import os
import shutil
import sys

TOOLS = {"hciconfig": "bluez", "rfkill": "rfkill", "systemctl": "systemd"}


def use_system_libraries() -> None:
    """Programs we start must not load the libraries packed in this file."""
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        os.environ["LD_LIBRARY_PATH"] = original
    elif getattr(sys, "frozen", False):
        os.environ.pop("LD_LIBRARY_PATH", None)


def check() -> int:
    import app
    import helper                       # noqa: F401  brings in the Bluetooth parts
    from PyQt6.QtGui import QIcon, QPixmap
    from PyQt6.QtWidgets import QApplication
    qt = QApplication(sys.argv[:1])
    problems = [name for name in ("dongle.png", "switch-menu.jpg", "switch-grip.jpg")
                if QPixmap(str(app.HERE / name)).isNull()]
    if QIcon(str(app.HERE / "icon.svg")).pixmap(32, 32).isNull():
        problems.append("icon.svg")
    if not (app.HERE / "sdp.xml").exists():
        problems.append("sdp.xml")
    app.Hub.start_helper = lambda hub: None
    window = app.Hub()
    window.show()
    qt.processEvents()
    print("missing: " + ", ".join(problems) if problems else f"ok ({qt.platformName()})")
    return bool(problems)


def main() -> int:
    use_system_libraries()
    if "--helper" in sys.argv:
        import helper
        return helper.main()
    if "--check" in sys.argv:
        return check()
    import app
    missing = sorted({package for tool, package in TOOLS.items() if not shutil.which(tool)})
    return app.main(f"Some parts of Linux are missing. Install them, then start again:\n\n"
                    f"sudo apt install {' '.join(missing)}" if missing else "")


if __name__ == "__main__":
    sys.exit(main())
