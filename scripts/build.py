"""Construction de la version distribuable de QNAP-Toolbox.

  python scripts/build.py            dossier dist/QNAP-Toolbox + installateur + empreintes
  python scripts/build.py --no-setup sans l'installateur (Inno Setup absent)

Étapes : icône .ico et ressource de version Windows générées, notices tierces à jour,
PyInstaller en mode **dossier** (bibliothèques Qt/LGPL remplaçables, démarrage rapide),
auto-test de l'exécutable, installateur Inno Setup, fichier SHA256SUMS.txt.
"""

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qnap_toolbox import APP_AUTHOR, APP_COPYRIGHT, APP_NAME, __version__  # noqa: E402

BUILD = ROOT / "build"
DIST = ROOT / "dist"
PY = sys.executable
# Modules Qt hors LGPL (GPL seulement pour l'usage libre) : jamais embarqués.
QT_EXCLUDES = ["PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
               "PySide6.QtVirtualKeyboard", "PySide6.QtWebEngineCore",
               "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick3D",
               "tkinter",
               # Outils de développement présents dans l'environnement : jamais livrés
               "mypy", "ast_serialize", "pytest", "_pytest", "ruff", "bandit", "pip_audit",
               "radon", "coverage", "pydantic.mypy", "google.genai.tests"]
# Fichiers retirés après PyInstaller (relatifs à _internal/PySide6) :
# - Qt Virtual Keyboard est sous GPL-3.0 seule (pas LGPL) : ajouté d'office par le
#   greffon de saisie, il ne doit pas être distribué ; Qt Quick/QML ne servent qu'à lui ;
# - lecture PDF et OpenGL logiciel : inutiles pour une interface Qt Widgets.
QT_PRUNE = ["plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll",
            "Qt6VirtualKeyboard.dll", "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlModels.dll",
            "Qt6QmlMeta.dll", "Qt6QmlWorkerScript.dll",
            "plugins/imageformats/qpdf.dll", "Qt6Pdf.dll", "opengl32sw.dll"]
ISCC_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Inno Setup 6/ISCC.exe",
    Path("C:/Program Files (x86)/Inno Setup 6/ISCC.exe"),
    Path("C:/Program Files/Inno Setup 6/ISCC.exe"),
]


def step(title):
    print(f"\n=== {title}", flush=True)


def make_icon(path: Path):
    """Icône multi-tailles (PNG dans un conteneur ICO), dessinée comme dans l'appli."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])
    from qnap_toolbox.ui.main_window import app_icon

    icon = app_icon()
    images = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        icon.pixmap(size, size).toImage().save(buf, "PNG")
        images.append((size, bytes(buf.data())))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = b"", b""
    for size, png in images:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(blobs))
        blobs += png
    path.write_bytes(header + entries + blobs)
    del app


def version_file(path: Path):
    nums = [int(x) for x in __version__.split(".")[:3]] + [0]
    t = tuple(nums[:4])
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040C04B0', [
      StringStruct('CompanyName', '{APP_AUTHOR}'),
      StringStruct('FileDescription', '{APP_NAME} — administration de NAS QNAP'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', '{APP_NAME}'),
      StringStruct('LegalCopyright', '{APP_COPYRIGHT}'),
      StringStruct('OriginalFilename', '{APP_NAME}.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [0x040C, 1200])])
  ]
)
""", encoding="utf-8")


def pyinstaller(icon: Path, version: Path):
    data = [f"--add-data={ROOT / name}{os.pathsep}." for name in
            ("LICENSE", "THIRD-PARTY-NOTICES.md", "PRIVACY.md")]
    cmd = [PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
           f"--name={APP_NAME}", f"--icon={icon}", f"--version-file={version}",
           f"--distpath={DIST}", f"--workpath={BUILD / 'pyinstaller'}",
           f"--specpath={BUILD}",
           "--collect-all=anthropic", "--collect-all=google.genai", "--collect-all=keyring",
           "--hidden-import=keyring.backends.Windows", "--hidden-import=win32ctypes.core",
           "--hidden-import=defusedxml.ElementTree",
           *[f"--exclude-module={m}" for m in QT_EXCLUDES], *data, str(ROOT / "main.py")]
    subprocess.run(cmd, check=True, cwd=ROOT)


def prune(app_dir: Path):
    """Retire les composants Qt non distribuables ou inutiles, puis vérifie que chaque
    DLL restante se charge (aucune dépendance manquante)."""
    import ctypes

    qt = app_dir / "_internal" / "PySide6"
    for rel in QT_PRUNE:
        path = qt / rel
        if path.exists():
            path.unlink()
            print(f"retiré : {rel}")
    leftovers = [p.name for p in qt.rglob("*.dll")
                 if any(k in p.name for k in ("VirtualKeyboard", "Charts", "DataVisualization"))]
    if leftovers:
        sys.exit(f"Modules Qt non LGPL encore présents : {leftovers}")
    with os.add_dll_directory(str(qt)), os.add_dll_directory(str(app_dir / "_internal")):
        for dll in sorted(qt.rglob("*.dll")):
            try:
                ctypes.WinDLL(str(dll))
            except OSError as e:
                sys.exit(f"Dépendance manquante après élagage : {dll.name} ({e})")
    print("Toutes les DLL Qt restantes se chargent correctement.")


def smoke(exe: Path):
    with tempfile.TemporaryDirectory() as tmp:
        result = Path(tmp) / "smoke.txt"
        env = dict(os.environ, QNAP_TOOLBOX_SMOKE=str(result), QT_QPA_PLATFORM="offscreen",
                   QNAP_TOOLBOX_CONFIG_DIR=str(Path(tmp) / "cfg"))
        subprocess.run([str(exe)], env=env, timeout=180, check=False)
        text = result.read_text(encoding="utf-8") if result.exists() else "aucun résultat"
    if text != "OK":
        sys.exit(f"Auto-test de l'exécutable en échec :\n{text}")
    print("Auto-test : OK")


def installer(source: Path) -> Path | None:
    iscc = next((p for p in ISCC_CANDIDATES if p.is_file()), None)
    if iscc is None:
        print("Inno Setup introuvable : installateur non construit.")
        return None
    out = DIST / "installer"
    subprocess.run([str(iscc), f"/DAppVersion={__version__}", f"/DAppPublisher={APP_AUTHOR}",
                    f"/DSourceDir={source}", f"/DRootDir={ROOT}", f"/O{out}",
                    str(ROOT / "packaging" / "installer.iss")], check=True)
    return out / f"{APP_NAME}-Setup-{__version__}.exe"


def checksums(files: list[Path]):
    lines = []
    for f in files:
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        lines.append(f"{digest}  {f.name}")
    (DIST / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main():
    no_setup = "--no-setup" in sys.argv
    step("Nettoyage")
    for d in (BUILD, DIST / APP_NAME):
        shutil.rmtree(d, ignore_errors=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    step("Icône et ressource de version")
    icon, version = BUILD / "qnap-toolbox.ico", BUILD / "version_info.txt"
    make_icon(icon)
    version_file(version)
    step("Notices tierces")
    subprocess.run([PY, str(ROOT / "scripts" / "gen_notices.py")], check=True)
    step("PyInstaller (mode dossier)")
    pyinstaller(icon, version)
    exe = DIST / APP_NAME / f"{APP_NAME}.exe"
    step("Élagage des composants Qt")
    prune(DIST / APP_NAME)
    step("Auto-test")
    smoke(exe)
    artifacts = []
    if not no_setup:
        step("Installateur")
        setup = installer(DIST / APP_NAME)
        if setup:
            artifacts.append(setup)
    step("Archive portable")
    portable = shutil.make_archive(str(DIST / f"{APP_NAME}-{__version__}-portable"), "zip",
                                   DIST, APP_NAME)
    artifacts.append(Path(portable))
    step("Empreintes SHA-256")
    checksums(artifacts)


if __name__ == "__main__":
    main()
