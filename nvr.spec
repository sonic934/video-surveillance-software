# -*- mode: python ; coding: utf-8 -*-
"""Windows onedir build. Files stay on disk; the installer packs this folder."""

import shutil
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs

block_cipher = None
root = Path(SPECPATH)

# Demo stills stay in the source tree for tests. The shipped package starts
# with an empty camera list and does not include demo media.
datas = [
    (str(root / "src" / "nvr" / "ui" / "icons"), "nvr/ui/icons"),
    (str(root / "resources" / "onvifnvr.ico"), "."),
]
for _name in ("yolov8n.onnx", "yolov8s.onnx"):
    _model = root / "resources" / "models" / _name
    if _model.is_file():
        datas.append((str(_model), "models"))
binaries = []
hiddenimports = [
    "nvr",
    "nvr.app",
    "nvr.ui.main_window",
    "nvr.update",
    "nvr.detect.objects",
    "nvr.events",
    "nvr.remote",
    "qrcode",
    "cv2",
    "av",
    "av.codec.hwaccel",
    "numpy",
    "requests",
    "socks",
    "sockshandler",
    "cryptography",
    "shiboken6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSvg",
]

# One ffmpeg.exe for recording and demo clips. OpenCV keeps its own decode DLL.
# imageio-ffmpeg is only the source of that binary and is not shipped.
try:
    import imageio_ffmpeg

    staged = root / "build" / "ffmpeg-bundle" / "ffmpeg.exe"
    staged.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), staged)
    binaries.append((str(staged), "."))
except Exception:
    pass

binaries += collect_dynamic_libs("cv2")
try:
    binaries += collect_dynamic_libs("av")
except Exception:
    pass

# Modules the UI never imports. The post-filter below drops any leftovers.
EXCLUDES = [
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtDesigner",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtShaderTools",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.Qt3DCore",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtTest",
    "PySide6.QtSql",
    "PySide6.QtHelp",
    "PySide6.QtUiTools",
    "PySide6.QtPrintSupport",
    "imageio_ffmpeg",
    "tkinter",
    "unittest",
]

a = Analysis(
    [str(root / "run.py")],
    pathex=[str(root / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(root / "scripts" / "pyi_rth_onvifnvr.py")],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

_DROP_SUBSTR = (
    "webengine",
    "qt6quick",
    "qtquick",
    "qt6qml",
    "qtqml",
    "/qml/",
    "quick3d",
    "designer",
    "qt6pdf",
    "qtpdf",
    "shadertools",
    "qmlls",
    "qmlformat",
    "qmllint",
    "qmltyperegistrar",
    "assistant.exe",
    "linguist.exe",
    "lupdate.exe",
    "lrelease.exe",
    "uic.exe",
    "opengl32sw",
    "qt6opengl",
    "qtopengl",
    "qt63d",
    "qt3d",
    "multimedia",
    "qt6charts",
    "datavisualization",
    "qt6graphs",
    "devtools",
    ".pak",
    "v8_context_snapshot",
    "imageio_ffmpeg",
    "ffmpeg-win-",
    ".pyi",
    "/include/",
    ".debug.",
)

_KEEP_QT_ROOT = {
    "qt6core.dll",
    "qt6gui.dll",
    "qt6widgets.dll",
    "qt6network.dll",
    "qt6svg.dll",
    "qtcore.pyd",
    "qtgui.pyd",
    "qtwidgets.pyd",
    "qtnetwork.pyd",
    "qtsvg.pyd",
    "pyside6.abi3.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "concrt140.dll",
    "vccorlib140.dll",
    "vcamp140.dll",
    "vcomp140.dll",
}
_KEEP_PLUGIN_DIRS = {"platforms", "styles", "imageformats", "iconengines"}
_KEEP_PLATFORMS = {"qwindows.dll", "qdirect2d.dll", "qminimal.dll", "qoffscreen.dll"}
_KEEP_IMAGEFORMATS = {"qjpeg.dll", "qico.dll", "qgif.dll", "qicns.dll"}
_KEEP_TRANSLATIONS = {"qt_ru.qm", "qtbase_ru.qm"}


def _keep(dest_name: str) -> bool:
    name = dest_name.replace("\\", "/").lower()
    base = name.rsplit("/", 1)[-1]
    if any(part in name for part in _DROP_SUBSTR):
        return False
    if name.startswith("pyside6/") or "/pyside6/" in name:
        rel = name.split("pyside6/", 1)[1]
        if "/" not in rel:
            return rel in _KEEP_QT_ROOT
        if rel.startswith("plugins/"):
            parts = rel.split("/")
            if len(parts) < 3 or parts[1] not in _KEEP_PLUGIN_DIRS:
                return False
            if parts[1] == "platforms":
                return parts[2] in _KEEP_PLATFORMS
            if parts[1] == "imageformats":
                return parts[2] in _KEEP_IMAGEFORMATS
            return True
        if rel.startswith("translations/"):
            return base in _KEEP_TRANSLATIONS
        if rel == "resources/icudtl.dat":
            return True
        return False
    return True


a.binaries = [entry for entry in a.binaries if _keep(entry[0])]
a.datas = [entry for entry in a.datas if _keep(entry[0])]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# UPX is disabled. Packed .pyd and DLL files are a common cause of silent
# startup failures on Windows. The exclude list is unused while upx=False.
_UPX_EXCLUDE = [
    "python3.dll",
    "python312.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "Qt6Core.dll",
    "Qt6Gui.dll",
    "Qt6Widgets.dll",
    "Qt6Network.dll",
    "pyside6.abi3.dll",
    "shiboken6.abi3.dll",
    "qwindows.dll",
    "qdirect2d.dll",
    "qminimal.dll",
    "qoffscreen.dll",
    "qmodernwindowsstyle.dll",
    "qjpeg.dll",
    "qico.dll",
    "qgif.dll",
    "qicns.dll",
]

def _windows_version_file() -> str | None:
    """Файл версии для свойств OnvifNvr.exe. Собирается только на Windows."""
    import re
    import sys

    if sys.platform != "win32":
        return None
    text = (root / "src" / "nvr" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__ = "([^"]+)"', text)
    version = match.group(1) if match else "0.0.0"
    parts = [int(item) for item in version.split(".")]
    while len(parts) < 4:
        parts.append(0)
    dest = root / "build" / "file_version_info.txt"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        "\n".join(
            [
                "VSVersionInfo(",
                "  ffi=FixedFileInfo(",
                f"    filevers=({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]}),",
                f"    prodvers=({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]}),",
                "    mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)",
                "  ),",
                "  kids=[",
                "    StringFileInfo([StringTable('040904B0', [",
                "      StringStruct('CompanyName', 'OnvifNvr'),",
                "      StringStruct('FileDescription', 'Видеонаблюдение ONVIF'),",
                f"      StringStruct('FileVersion', '{version}'),",
                "      StringStruct('InternalName', 'OnvifNvr'),",
                "      StringStruct('OriginalFilename', 'OnvifNvr.exe'),",
                "      StringStruct('ProductName', 'Видеонаблюдение ONVIF'),",
                f"      StringStruct('ProductVersion', '{version}')])]),",
                "    VarFileInfo([VarStruct('Translation', [1033, 1200])])",
                "  ]",
                ")",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return str(dest)


exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OnvifNvr",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=_UPX_EXCLUDE,
    console=False,
    disable_windowed_traceback=False,
    icon=str(root / "resources" / "onvifnvr.ico"),
    version=_windows_version_file(),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=_UPX_EXCLUDE,
    name="OnvifNvr",
)
