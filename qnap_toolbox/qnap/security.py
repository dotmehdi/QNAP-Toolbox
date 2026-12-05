"""Audit de sécurité homelab : ports exposés, SSH, conteneurs à risque."""

import json
import re

from . import docker as docker_mod

# Sévérités : crit > warn > info > ok
SEVERITY_ORDER = {"crit": 0, "warn": 1, "info": 2, "ok": 3}

# Ports d'administration/sensibles qu'il vaut mieux ne pas exposer largement
SENSITIVE_PORTS = {
    "22": "SSH", "23": "Telnet", "21": "FTP", "445": "SMB", "139": "SMB",
    "3306": "MySQL/MariaDB", "5432": "PostgreSQL", "6379": "Redis",
    "27017": "MongoDB", "9000": "Portainer", "8080": "Admin Web",
    "5000": "Admin Web QTS", "5001": "Admin Web QTS (HTTPS)",
    "2375": "Docker API (non chiffré)", "2376": "Docker API",
}


def _finding(category, severity, title, detail, reco=""):
    return {"category": category, "severity": severity, "title": title,
            "detail": detail, "reco": reco}


def parse_sshd_config(text: str) -> dict[str, str]:
    """Directives globales de sshd_config, comme sshd les applique (audit REL-30) : la
    **première** occurrence d'une directive l'emporte, et les blocs `Match` (conditions
    particulières) ne sont pas mêlés à la configuration globale."""
    cfg: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"(\w+)\s*[=\s]\s*(.+)", line)
        if not m:
            continue
        key = m.group(1).lower()
        if key == "match":
            break
        cfg.setdefault(key, m.group(2).strip().strip('"'))
    return cfg


def audit_ssh(ssh) -> list[dict]:
    findings = []
    res = ssh.run("cat /etc/ssh/sshd_config 2>/dev/null", timeout=20)
    if not res.out.strip():
        return [_finding("SSH", "info", "Configuration SSH illisible",
                         "Impossible de lire /etc/ssh/sshd_config.", "")]
    cfg = parse_sshd_config(res.out)

    root_login = cfg.get("permitrootlogin", "prohibit-password (défaut)")
    if root_login.lower() in ("yes",):
        findings.append(_finding(
            "SSH", "crit", "Connexion root SSH autorisée",
            "PermitRootLogin yes : un attaquant peut tenter de se connecter "
            "directement en root.",
            "Mettre PermitRootLogin prohibit-password ou no dans sshd_config."))
    else:
        findings.append(_finding(
            "SSH", "ok", "Connexion root SSH restreinte",
            f"PermitRootLogin = {root_login}.", ""))

    pwd_auth = cfg.get("passwordauthentication", "yes (défaut)")
    if pwd_auth.lower().startswith("yes"):
        findings.append(_finding(
            "SSH", "warn", "Authentification SSH par mot de passe activée",
            "PasswordAuthentication yes : exposé aux attaques par force brute.",
            "Privilégier l'authentification par clé et désactiver le mot de passe, "
            "ou restreindre l'accès SSH au LAN."))
    else:
        findings.append(_finding(
            "SSH", "ok", "Authentification SSH par clé",
            f"PasswordAuthentication = {pwd_auth}.", ""))
    return findings


def audit_exposed_ports(ssh) -> list[dict]:
    """Services écoutant sur toutes les interfaces (0.0.0.0 / ::)."""
    res = ssh.run_root("netstat -tlnp 2>/dev/null", timeout=25)
    if not res.out.strip():
        res = ssh.run("netstat -tln 2>/dev/null", timeout=25)
    findings = []
    seen = set()
    for line in res.out.splitlines():
        parts = line.split()
        if len(parts) < 4 or not parts[0].startswith("tcp"):
            continue
        local = parts[3]
        m = re.search(r"(?:0\.0\.0\.0|::):(\d+)$", local)
        if not m:
            continue
        port = m.group(1)
        if port in seen:
            continue
        seen.add(port)
        if port in SENSITIVE_PORTS:
            prog = ""
            pm = re.search(r"\d+/([^\s]+)\s*$", line)
            if pm:
                prog = pm.group(1)
            findings.append(_finding(
                "Réseau", "warn",
                f"Service sensible exposé sur toutes les interfaces : {SENSITIVE_PORTS[port]} (port {port})",
                f"Le service {SENSITIVE_PORTS[port]}"
                + (f" ({prog})" if prog else "")
                + f" écoute sur 0.0.0.0:{port} — accessible depuis tout le réseau local"
                  " (et depuis Internet s'il est redirigé sur la box).",
                "Vérifier que ce port n'est pas redirigé sur le routeur ; "
                "restreindre l'accès au LAN ou via VPN si possible."))
    if not findings:
        findings.append(_finding(
            "Réseau", "ok", "Aucun service sensible exposé largement",
            "Aucun port d'administration critique en écoute sur 0.0.0.0.", ""))
    return findings


def audit_containers(ssh) -> list[dict]:
    findings = []
    data = docker_mod.inspect_all(ssh, running_only=True)        # API d'abord (PERF-22)
    if data is None:
        try:
            docker = docker_mod.find_docker(ssh)
        except RuntimeError:
            return [_finding("Conteneurs", "info", "Docker indisponible",
                             "Container Station n'est pas détecté.", "")]
        ids = ssh.run(f"{docker} ps -q", timeout=120).out.split()
        if not ids:
            return [_finding("Conteneurs", "ok", "Aucun conteneur actif", "", "")]
        res = ssh.run(f"{docker} inspect {' '.join(ids)}", timeout=180)
        try:
            data = json.loads(res.out)
        except json.JSONDecodeError:
            return [_finding("Conteneurs", "info", "Inspection Docker illisible", "", "")]
    if not data:
        return [_finding("Conteneurs", "ok", "Aucun conteneur actif", "", "")]

    privileged, as_root, exposed = [], [], []
    for c in data:
        name = (c.get("Name") or "").lstrip("/")
        host = c.get("HostConfig") or {}
        conf = c.get("Config") or {}
        if host.get("Privileged"):
            privileged.append(name)
        user = (conf.get("User") or "").strip()
        if user in ("", "0", "root"):
            as_root.append(name)
        for port, binds in (host.get("PortBindings") or {}).items():
            for b in binds or []:
                hip = b.get("HostIp", "")
                if hip in ("", "0.0.0.0", "::"):  # nosec B104 # détection d'exposition, aucune écoute
                    exposed.append(f"{name}:{b.get('HostPort','?')}→{port}")

    if privileged:
        findings.append(_finding(
            "Conteneurs", "crit", f"{len(privileged)} conteneur(s) en mode privilégié",
            "Privilégié = accès quasi total à l'hôte : " + ", ".join(privileged),
            "Retirer --privileged si possible ; n'accorder que les capacités nécessaires."))
    if as_root:
        findings.append(_finding(
            "Conteneurs", "warn", f"{len(as_root)} conteneur(s) tournant en root",
            "Aucun utilisateur non-root défini : " + ", ".join(as_root[:12])
            + ("…" if len(as_root) > 12 else ""),
            "Définir un USER non-root (ou PUID/PGID) quand l'image le permet."))
    if exposed:
        findings.append(_finding(
            "Conteneurs", "info",
            f"{len(exposed)} port(s) de conteneur publié(s) sur toutes les interfaces",
            ", ".join(exposed[:14]) + ("…" if len(exposed) > 14 else ""),
            "Lier les ports sensibles à 127.0.0.1 ou au LAN si l'accès externe n'est pas voulu."))
    if not findings:
        findings.append(_finding("Conteneurs", "ok", "Conteneurs sans problème évident", "", ""))
    return findings


def audit_system(ssh) -> list[dict]:
    from .system import get_overview
    ov = get_overview(ssh)
    return [_finding(
        "Système", "info", f"Firmware QTS {ov.get('firmware', '?')}",
        f"Modèle {ov.get('model','?')}, noyau {ov.get('kernel','?')}.",
        "Vérifier dans le Centre de contrôle QTS qu'aucune mise à jour de sécurité "
        "n'est en attente.")]


def run_audit(ssh) -> dict:
    """Lance tous les contrôles, renvoie {findings, score, counts}."""
    findings = []
    for fn in (audit_system, audit_ssh, audit_exposed_ports, audit_containers):
        try:
            findings.extend(fn(ssh))
        except Exception as e:
            findings.append(_finding(fn.__name__, "info", "Contrôle interrompu",
                                     str(e), ""))
    findings.sort(key=lambda f: SEVERITY_ORDER.get(f["severity"], 9))
    counts = {s: sum(1 for f in findings if f["severity"] == s)
              for s in ("crit", "warn", "info", "ok")}
    # Score /100 : -25 par critique, -8 par avertissement
    score = max(0, 100 - counts["crit"] * 25 - counts["warn"] * 8)
    return {"findings": findings, "counts": counts, "score": score}
