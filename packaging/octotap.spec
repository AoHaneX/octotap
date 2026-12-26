# PyInstaller recipe for the Windows build: one folder, no console window.
# Run it through scripts/build_windows.ps1, which also tests and archives the result.

import re
from pathlib import Path

from PIL import Image
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

ROOT = Path(SPECPATH).parent
SOURCE = ROOT / "src" / "octotap"
VERSION = re.search(r'__version__ = "([^"]+)"', (SOURCE / "__init__.py").read_text(encoding="utf-8"))[1]
NUMBERS = tuple(int(part) for part in VERSION.split(".")) + (0,)

# Build the executable icon from the committed mascot instead of storing a binary copy.
ICON = Path(workpath) / "octotap.ico"
ICON.parent.mkdir(parents=True, exist_ok=True)
with Image.open(SOURCE / "assets" / "branding" / "octotap.png") as mascot:
    mascot.convert("RGBA").save(ICON, sizes=[(s, s) for s in (16, 20, 24, 32, 48, 64, 128, 256)])

VERSION_INFO = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040C04B0",
                    [
                        StringStruct("CompanyName", "BlueShrimp"),
                        StringStruct("FileDescription", "OctoTap - clics et touches automatisés"),
                        StringStruct("FileVersion", VERSION),
                        StringStruct("InternalName", "OctoTap"),
                        StringStruct("LegalCopyright", "Code MIT · illustrations : tous droits réservés"),
                        StringStruct("OriginalFilename", "OctoTap.exe"),
                        StringStruct("ProductName", "OctoTap"),
                        StringStruct("ProductVersion", VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [0x040C, 1200])]),
    ],
)

analysis = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    datas=collect_data_files("octotap", excludes=["**/__pycache__/**"]),
    excludes=["tkinter", "PIL"],
    noarchive=False,
)
# A widgets application: neither the software OpenGL renderer nor Qt Quick / QML are needed.
UNUSED_BINARIES = {"opengl32sw.dll", "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlModels.dll", "Qt6QmlMeta.dll", "Qt6Pdf.dll"}
analysis.binaries = [entry for entry in analysis.binaries if Path(entry[0]).name not in UNUSED_BINARIES]
# The interface is in French only: keep Qt's French translations.
analysis.datas = [
    entry
    for entry in analysis.datas
    if not (Path(entry[0]).parent.name == "translations" and not entry[0].endswith("_fr.qm"))
]

pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="OctoTap",
    console=False,
    icon=str(ICON),
    version=VERSION_INFO,
    upx=False,
)
COLLECT(exe, analysis.binaries, analysis.datas, name="OctoTap", upx=False)
