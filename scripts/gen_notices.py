"""Génère THIRD-PARTY-NOTICES.md : composants embarqués dans l'exécutable et licences.

Parcourt la fermeture des dépendances d'exécution (requirements.txt) dans
l'environnement courant et reproduit le texte de licence de chaque paquet.
Usage : python scripts/gen_notices.py
"""

import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LICENSE_FILES = re.compile(r"(LICEN[CS]E|COPYING|NOTICE)", re.I)


def runtime_closure() -> list[metadata.Distribution]:
    tops = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line:
            tops.append(re.split(r"[<>=!~\[ ;]", line)[0])
    seen, todo, dists = set(), list(tops), []
    while todo:
        name = todo.pop()
        key = name.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        dists.append(dist)
        for req in dist.requires or []:
            if "extra ==" in req:
                continue
            if ";" in req and "sys_platform" in req and "win32" not in req:
                continue
            todo.append(re.split(r"[<>=!~\[ ;(]", req)[0])
    return sorted(dists, key=lambda d: d.metadata["Name"].lower())


def license_of(dist) -> str:
    meta = dist.metadata
    expr = meta.get("License-Expression")
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or []
                   if c.startswith("License ::")]
    lic = (meta.get("License") or "").strip()
    return ", ".join(classifiers) or (lic if lic and len(lic) < 80 else "voir le texte")


def license_texts(dist) -> list[tuple[str, str]]:
    texts = []
    for f in dist.files or []:
        parent = str(f.parent).lower()
        if LICENSE_FILES.search(f.name) and ("dist-info" in parent or "licenses" in parent):
            try:
                data = Path(dist.locate_file(f)).read_bytes()
            except OSError:
                continue
            texts.append((f.name, data.decode("utf-8", errors="replace")))
    return texts


def main():
    dists = runtime_closure()
    out = ["# Composants tiers et licences", "",
           "QNAP-Toolbox est distribué avec les composants ci-dessous, chacun sous sa propre "
           "licence. Ce fichier est généré par `scripts/gen_notices.py`.", "",
           "## Bibliothèques sous LGPL (Qt / PySide6, paramiko)", "",
           "Qt for Python (PySide6, shiboken6) est utilisé sous les termes de la **GNU LGPL "
           "version 3** et paramiko sous la **GNU LGPL version 2.1**. Conformément à ces "
           "licences :", "",
           "- ces bibliothèques sont livrées **sous forme de fichiers séparés** (dossier "
           "`_internal` de l'installation) : vous pouvez les remplacer par une version "
           "modifiée de votre choix ;",
           "- leur code source correspondant est disponible : Qt "
           "<https://download.qt.io/official_releases/qt/>, PySide6 "
           "<https://code.qt.io/cgit/pyside/pyside-setup.git/>, paramiko "
           "<https://github.com/paramiko/paramiko> ; l'éditeur de QNAP-Toolbox le fournit "
           "aussi sur simple demande (voir `docs/RELEASE.md`) ;",
           "- QNAP-Toolbox n'apporte aucune modification à ces bibliothèques.", "",
           "## Inventaire", "", "| Composant | Version | Licence |", "|---|---|---|"]
    out.append(f"| Python (interpréteur embarqué) | {sys.version.split()[0]} | PSF-2.0 |")
    out.append("| PyInstaller (programme d'amorçage) | — | GPL-2.0 avec exception "
               "d'amorçage (n'impose aucune licence à l'application) |")
    for d in dists:
        out.append(f"| {d.metadata['Name']} | {d.version} | {license_of(d)} |")
    out += ["", "## Textes des licences", ""]
    for d in dists:
        texts = license_texts(d)
        out.append(f"### {d.metadata['Name']} {d.version}")
        out.append("")
        if not texts:
            out.append(f"Licence : {license_of(d)} (texte non fourni par le paquet).")
            out.append("")
        for name, text in texts:
            out += [f"`{name}`", "", "```text", text.strip(), "```", ""]
    (ROOT / "THIRD-PARTY-NOTICES.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"{len(dists)} composants")


if __name__ == "__main__":
    main()
