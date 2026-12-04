# PyInstaller spec for the desktop app. Build from the repo root:
#   pyinstaller --noconfirm packaging/ai_studio_bridge.spec
# Output: dist/AI Studio Bridge.app (macOS) or dist/AI Studio Bridge/ (Windows, Linux).
# The Camoufox browser itself is not bundled: the app downloads it on first launch.

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
NAME = "AI Studio Bridge"
ICON = ROOT / "studio_bridge" / "icon.png"  # PyInstaller converts it to .icns/.ico (needs Pillow)

datas, binaries, hiddenimports = [], [], []
# Packages that read data files (JSON, YAML, models) from their own folder at runtime.
for pkg in ("camoufox", "browserforge", "language_tags", "apify_fingerprint_datapoints", "ua_parser", "ua_parser_builtins"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h
datas += [(str(ICON), "studio_bridge")]  # window icon at runtime
# Playwright's Node driver (playwright/driver) runs Camoufox.
datas += collect_data_files("playwright")
hiddenimports += collect_submodules("uvicorn") + ["studio_bridge.desktop"]

a = Analysis(
    [str(ROOT / "packaging" / "desktop_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtPdf"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    icon=str(ICON),
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{NAME}.app",
        icon=str(ICON),
        bundle_identifier="dev.local.aistudiobridge",
        info_plist={
            "CFBundleShortVersionString": "0.1.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
