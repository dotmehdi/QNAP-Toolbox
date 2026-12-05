"""Export « Infrastructure-as-Code » : sauvegarde la config de tous les conteneurs.

Pour chaque conteneur : reconstruit la commande `docker run` depuis docker inspect,
et récupère le fichier docker-compose.yml d'origine s'il provient d'un projet compose.
"""

import json
import posixpath
import re
import shlex

from . import docker as docker_mod

# Variables d'environnement dont la valeur est masquée à l'export (audit SEC-26)
SENSITIVE_KEY = re.compile(
    r"PASS|PASSWD|PWD|TOKEN|SECRET|API_?KEY|PRIVATE_?KEY|ACCESS_?KEY|AUTH|CREDENTIAL", re.I)
MASK = "********"
_ENV_FLAG = re.compile(r"""(-e\s+)('(?:[^']|'\\'')*'|"[^"]*"|\S+)""")
_KV_LINE = re.compile(r"^(\s*-?\s*)([A-Za-z_][A-Za-z0-9_.-]*)(\s*[=:]\s*)(\S.*?)(\s*)$")


def mask_secrets(text: str) -> str:
    """Masque les valeurs des variables sensibles dans un script `docker run` (`-e K=V`)
    ou un fichier compose (`- K=V`, `K: V`). Les clés restent lisibles pour la restauration."""
    def env_flag(m):
        try:
            raw = shlex.split(m.group(2))[0]
        except (ValueError, IndexError):
            return m.group(0)
        key, sep, _value = raw.partition("=")
        if sep and SENSITIVE_KEY.search(key):
            return m.group(1) + shlex.quote(f"{key}={MASK}")
        return m.group(0)

    out = []
    for line in _ENV_FLAG.sub(env_flag, text).splitlines():
        m = _KV_LINE.match(line)
        if (m and SENSITIVE_KEY.search(m.group(2)) and not line.lstrip().startswith("#")
                and m.group(4) not in ("|", ">", "|-", ">-")):
            line = f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}{m.group(5)}"
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def collect(ssh, on_line=None) -> dict:
    """Renvoie {containers: [...], compose_files: {path: contenu}}."""
    def log(msg):
        if on_line:
            on_line(msg)

    log("Inventaire des conteneurs…")
    data = docker_mod.inspect_all(ssh)                  # API d'abord (audit PERF-22)
    if data is None:
        docker = docker_mod.find_docker(ssh)
        ids = ssh.run(f"{docker} ps -aq", timeout=120).out.split()
        if not ids:
            return {"containers": [], "compose_files": {}}
        log(f"Inspection de {len(ids)} conteneur(s)…")
        res = ssh.run(f"{docker} inspect {' '.join(ids)}", timeout=180)
        data = json.loads(res.out)
    if not data:
        return {"containers": [], "compose_files": {}}

    containers = []
    compose_paths = set()
    for info in data:
        name = (info.get("Name") or "").lstrip("/")
        run_cmd = docker_mod.build_run_command(info)
        comp = docker_mod.compose_info(info)
        entry = {
            "name": name,
            "image": (info.get("Config") or {}).get("Image", ""),
            "run_cmd": run_cmd,
            "compose_project": comp["project"] if comp else "",
            "compose_files": [],
        }
        if comp and comp.get("config_files"):
            for f in comp["config_files"].split(","):
                f = f.strip()
                if not f:
                    continue
                if not f.startswith("/") and comp.get("workdir"):
                    f = posixpath.join(comp["workdir"], f)
                entry["compose_files"].append(f)
                compose_paths.add(f)
        containers.append(entry)

    # Récupère le contenu des fichiers compose (dédupliqués)
    compose_files = {}
    for path in sorted(compose_paths):
        log(f"Lecture de {path}")
        content = ssh.run(f'cat {_q(path)}', timeout=60).out
        if content.strip():
            compose_files[path] = content
    containers.sort(key=lambda c: c["name"].lower())
    return {"containers": containers, "compose_files": compose_files}


def _q(path: str) -> str:
    return shlex.quote(path)


def write_export(bundle: dict, dest_dir: str, host: str = "", mask: bool = True) -> list[str]:
    """Écrit l'export dans un dossier local (PC). Renvoie la liste des fichiers créés.

    `mask=True` (défaut) remplace les mots de passe, jetons et clés par `********` : le
    dossier Documents est souvent synchronisé dans le cloud (audit SEC-26)."""
    import datetime
    import os

    os.makedirs(dest_dir, exist_ok=True)
    written = []
    containers = bundle["containers"]
    compose_files = bundle["compose_files"]
    if mask:
        containers = [{**c, "run_cmd": mask_secrets(c["run_cmd"])} for c in containers]
        compose_files = {p: mask_secrets(t) for p, t in compose_files.items()}
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # 1. Script docker run regroupant tous les conteneurs
    run_path = os.path.join(dest_dir, "docker-run-all.sh")
    lines = [
        "#!/bin/sh",
        "# QNAP-Toolbox — export de configuration des conteneurs",
        f"# NAS : {host}    Généré le : {stamp}",
        f"# {len(containers)} conteneur(s). Commandes docker run reconstruites depuis docker inspect.",
        "",
    ]
    for c in containers:
        lines.append(f"# ---- {c['name']}  ({c['image']}) ----")
        if c["compose_project"]:
            lines.append(f"# (provient du projet docker-compose « {c['compose_project']} » — voir le dossier compose/)")
        lines.append(c["run_cmd"])
        lines.append("")
    with open(run_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    written.append(run_path)

    # 2. Fichiers compose d'origine, un dossier par projet
    if compose_files:
        comp_dir = os.path.join(dest_dir, "compose")
        for remote_path, content in compose_files.items():
            # nom de projet = dossier parent distant
            project = posixpath.basename(posixpath.dirname(remote_path)) or "stack"
            pdir = os.path.join(comp_dir, project)
            os.makedirs(pdir, exist_ok=True)
            fname = posixpath.basename(remote_path) or "docker-compose.yml"
            out = os.path.join(pdir, fname)
            with open(out, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
            written.append(out)

    # 3. Index lisible (markdown)
    idx_path = os.path.join(dest_dir, "README.md")
    md = [
        f"# Sauvegarde de configuration — {host or 'QNAP'}",
        f"_Généré le {stamp} par QNAP-Toolbox._",
        "",
        f"## {len(containers)} conteneur(s)",
        "",
        "| Conteneur | Image | Projet compose |",
        "|---|---|---|",
    ]
    for c in containers:
        md.append(f"| {c['name']} | `{c['image']}` | {c['compose_project'] or '—'} |")
    md += [
        "",
        "## Restauration",
        "- **Conteneurs simples** : `sh docker-run-all.sh` (adapter les chemins de volumes au besoin).",
        "- **Projets compose** : `cd compose/<projet> && docker compose up -d`.",
        "",
        "> Les commandes `docker run` sont reconstruites depuis `docker inspect` : "
        "vérifier les volumes, variables d'environnement et secrets avant de relancer.",
    ]
    if mask:
        md.append(f"> Les mots de passe, jetons et clés ont été remplacés par `{MASK}` : "
                  "complétez-les avant la restauration.")
    else:
        md.append("> **Cet export contient des secrets en clair.** Ne le rangez pas dans "
                  "un dossier synchronisé ou partagé.")
    with open(idx_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(md))
    written.append(idx_path)
    return written
