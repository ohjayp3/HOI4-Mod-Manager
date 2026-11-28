#!/usr/bin/env python3
"""Build the single-file app: dist/HOI4WorkshopChecker.exe (on Windows).

    pip install -r packaging/requirements-build.txt
    python packaging/build_exe.py

The result bundles Python, the checker, the window page and its icon, so the
people who download it don't need Python installed. Building on Linux or
macOS works too (useful for testing) but makes a binary for that system.
"""

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "HOI4WorkshopChecker"


def main() -> int:
    import PyInstaller.__main__  # imported here so --help works without PyInstaller

    args = [
        str(ROOT / "hoi4_ugc_app.pyw"),
        "--name", NAME,
        "--onefile",
        "--windowed",                       # no black console window
        "--noconfirm",
        "--clean",
        "--icon", str(ROOT / "assets" / "icon.ico"),
        "--add-data", f"{ROOT / 'ui'}{os.pathsep}ui",
        "--add-data", f"{write_app_version()}{os.pathsep}.",  # the app's own version, for update notices
        "--hidden-import", "tkinter",       # used by the folder picker
        "--hidden-import", "tkinter.filedialog",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
    ]
    if sys.platform.startswith("win"):
        args += ["--version-file", str(write_version_file())]
    PyInstaller.__main__.run(args)
    exe = ROOT / "dist" / (NAME + (".exe" if sys.platform.startswith("win") else ""))
    print(f"\nBuilt: {exe}")
    return 0


def write_app_version() -> Path:
    """app_version.json inside the .exe: the release version it was built for (from APP_VERSION)."""
    version = os.environ.get("APP_VERSION", "").lstrip("vV") or "0.0.0"
    path = ROOT / "build" / "app_version.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": version}), encoding="utf-8")
    return path


def write_version_file() -> Path:
    """Windows 'Details' tab information (product name, version)."""
    version = os.environ.get("APP_VERSION", "0.0.0").lstrip("vV")
    # "1.2.3-beta" -> (1, 2, 3, 0); each part must fit in 16 bits.
    parts = []
    for piece in (version.split(".") + ["0"] * 4)[:4]:
        m = re.match(r"\d+", piece)
        parts.append(min(int(m.group()), 65535) if m else 0)
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={tuple(parts)}, prodvers={tuple(parts)}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('ProductName', 'HOI4 Workshop Checker'),
      StringStruct('FileDescription', 'HOI4 Workshop Checker'),
      StringStruct('FileVersion', {version!r}),
      StringStruct('ProductVersion', {version!r}),
      StringStruct('OriginalFilename', '{NAME}.exe'),
      StringStruct('InternalName', '{NAME}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    path = ROOT / "build" / "version_info.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


if __name__ == "__main__":
    sys.exit(main())
