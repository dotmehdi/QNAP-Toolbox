"""Gestion des applications QPKG : liste, actions, mises à jour, installation."""

import configparser
import posixpath
import re
import shlex
import time

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from ..logging_setup import get_logger

log = get_logger("qpkg")

QPKG_CONF = "/etc/config/qpkg.conf"
DEF_SHARE_INFO = "/etc/config/def_share.info"
ALLOWED_ACTIONS = {"start", "stop", "restart", "enable", "disable"}


# Un service lancé depuis une session SSH hérite de sa sortie et la garde ouverte : la
# commande ne se termine jamais, et fermer la session peut tuer le service (SIGPIPE).
# Constaté avec Plex (`plex.sh` lance le serveur par `… &` sans redirection).
DETACH = " > /dev/null 2>&1 < /dev/null"


class RelocationRisk(RuntimeError):
    """L'installation déplacerait l'application sur un autre volume (perte de config)."""


def sanitize_filename(name: str) -> str:
    """Nom de fichier sûr pour une commande shell exécutée en root.

    Un nom tel que `a$(reboot).qpkg` est valide sous Windows : sans assainissement,
    il exécutait `reboot` en root sur le NAS (audit SEC-02).
    """
    base = posixpath.basename(name.replace("\\", "/"))
    cleaned = "".join(c for c in base if c.isalnum() or c in "-_.").strip(".")
    if not cleaned.lower().endswith(".qpkg"):
        cleaned = (cleaned or "package") + ".qpkg"
    return cleaned


def default_volume(ssh) -> str:
    """Volume où QTS installe les QPKG (`defVolMP`), ex. /share/CACHEDEV1_DATA."""
    res = ssh.run(f"getcfg SHARE_DEF defVolMP -f {DEF_SHARE_INFO}", timeout=15)
    return res.out.strip().rstrip("/")


def install_path(ssh, name: str) -> str:
    if not name:
        return ""
    res = ssh.run(f"getcfg {shlex.quote(name)} Install_Path -f {QPKG_CONF}", timeout=20)
    return res.out.strip()


def relocation_risk(ssh, name: str) -> tuple[str, str]:
    """Renvoie (emplacement actuel, volume par défaut) si une installation manuelle
    déplacerait l'application ; ("", "") sinon.

    `qpkg_cli -m` installe toujours sur `defVolMP` : une application installée
    ailleurs serait réinstallée à neuf (configuration vide) — l'incident Plex.
    """
    current = install_path(ssh, name)
    default = default_volume(ssh)
    if current and default and not current.startswith(default + "/"):
        return current, default
    return "", ""


def parse_version(v: str):
    """Découpe une version en tuple comparable ('1.2.10' > '1.2.9')."""
    parts = re.findall(r"\d+|[a-zA-Z]+", v or "")
    key = []
    for p in parts:
        key.append((0, int(p)) if p.isdigit() else (1, p.lower()))
    return tuple(key)


def list_qpkgs(ssh) -> list[dict]:
    res = ssh.run(f"cat {QPKG_CONF}", timeout=20)
    if not res.ok:
        raise RuntimeError(f"Impossible de lire {QPKG_CONF} : {res.text}")
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    try:
        parser.read_string(res.out)
    except configparser.Error as e:
        raise RuntimeError(f"qpkg.conf illisible : {e}") from e
    apps = []
    for section in parser.sections():
        def get(k, d="", _section=section):
            return parser.get(_section, k, fallback=d)
        apps.append({
            "name": section,
            "display_name": get("Display_Name", section) or section,
            "version": get("Version"),
            "enabled": get("Enable", "FALSE").upper() == "TRUE",
            "install_path": get("Install_Path"),
            "shell": get("Shell"),
            "date": get("Date"),
            "author": get("Author"),
        })
    apps.sort(key=lambda a: a["display_name"].lower())
    return apps


def qpkg_action(ssh, app: dict, action: str):
    """action : start | stop | restart | enable | disable

    Syntaxe QTS 5.2 confirmée : qpkg_service {action} {Nom QPKG} (positionnelle).
    """
    if action not in ALLOWED_ACTIONS:
        raise RuntimeError(f"Action QPKG non autorisée : {action}")
    name = shlex.quote(app["name"])
    d = DETACH if action in ("start", "restart") else ""
    attempts = [
        f"qpkg_service {action} {name}{d}",
        f"/usr/local/sbin/qpkg_service {action} {name}{d}",
    ]
    if action in ("start", "stop", "restart") and app.get("shell"):
        attempts.append(f"{shlex.quote(app['shell'])} {action}{d}")
    if action in ("enable", "disable"):
        flag = "TRUE" if action == "enable" else "FALSE"
        attempts.append(f"setcfg {name} Enable {flag} -f {QPKG_CONF}")
    errors = []
    for cmd in attempts:
        res = ssh.run_root(cmd, timeout=120)
        if res.ok:
            return res
        errors.append(f"$ {cmd}\n{res.text.strip()}")
    raise RuntimeError("Action échouée :\n\n" + "\n\n".join(errors))


def remove_qpkg(ssh, name: str, on_line):
    cmds = [
        f"qpkg_cli --remove {shlex.quote(name)}",
        f"/usr/local/sbin/qpkg_cli --remove {shlex.quote(name)}",
    ]
    for cmd in cmds:
        on_line(f"$ {cmd}")
        rc = ssh.run_stream(cmd, on_line, timeout=600, root=True)
        if rc == 0:
            on_line("✔ Désinstallation terminée.")
            return True
    on_line("✖ La désinstallation via qpkg_cli a échoué. "
            "Utilisez l'App Center de QTS pour la désinstaller.")
    return False


def update_from_store(ssh, name: str, on_line):
    """Tente d'installer/mettre à jour depuis le dépôt App Center."""
    cmds = [
        f"qpkg_cli --add {shlex.quote(name)}",
        f"/usr/local/sbin/qpkg_cli --add {shlex.quote(name)}",
    ]
    for cmd in cmds:
        on_line(f"$ {cmd}")
        rc = ssh.run_stream(cmd, on_line, timeout=1800, root=True)
        if rc == 0:
            on_line("✔ Opération terminée.")
            return True
    on_line("✖ Échec via qpkg_cli — vérifiez le rapport Diagnostics.")
    return False


def check_store_updates(ssh, installed: list[dict]) -> dict:
    """Compare les versions installées au cache XML du dépôt App Center.

    Renvoie {nom_qpkg: version_disponible} pour les applications à mettre à jour.
    """
    res = ssh.run(
        "ls /home/httpd/RSS/rssdoc/qpkgcenter_*.xml "
        "/home/httpd/RSS/rssdoc/opt_qpkgcenter_*.xml 2>/dev/null",
        timeout=20)
    xml_files = [line.strip() for line in res.out.splitlines() if line.strip()]
    # Une seule langue suffit : préférence à l'anglais s'il est présent
    eng = [f for f in xml_files if "_eng" in f]
    if eng:
        xml_files = eng
    if not xml_files:
        raise RuntimeError(
            "Cache du dépôt App Center introuvable (/home/httpd/RSS/rssdoc). "
            "Ouvrez l'App Center une fois sur le NAS puis réessayez, "
            "ou utilisez l'installation par fichier .qpkg.")

    store: dict[str, str] = {}
    for path in xml_files:
        content = ssh.run(f"cat {shlex.quote(path)}", timeout=60).out
        if not content.strip():
            continue
        try:
            root = ET.fromstring(content)
        except (ET.ParseError, DefusedXmlException):
            continue
        for item in root.iter():
            if item.tag.lower() not in ("item", "plugin", "qpkg", "application"):
                continue
            fields = {}
            for child in item:
                tag = child.tag.lower()
                if tag in ("internalname", "name", "version"):
                    fields[tag] = (child.text or "").strip()
            internal = fields.get("internalname") or fields.get("name")
            version = fields.get("version")
            if internal and version:
                old = store.get(internal)
                if old is None or parse_version(version) > parse_version(old):
                    store[internal] = version

    if not store:
        raise RuntimeError("Aucune application reconnue dans le cache du dépôt — "
                           "joignez le rapport Diagnostics à un signalement pour adapter le parseur.")
    updates = {}
    for app in installed:
        latest = store.get(app["name"]) or store.get(app["display_name"])
        if latest and parse_version(latest) > parse_version(app["version"]):
            updates[app["name"]] = latest
    return updates


def find_upload_dir(ssh) -> str:
    from .system import share_path
    path = share_path(ssh, "Public")
    if not path:
        res = ssh.run("ls -d /share/Public 2>/dev/null", timeout=15)
        path = res.out.strip().splitlines()[0].strip() if res.out.strip() else ""
    if not path:
        # Pas de repli vers /tmp : répertoire partagé par tous les comptes du NAS,
        # exposé aux courses de lien symbolique (audit SEC-12).
        raise RuntimeError("Aucun partage « Public » trouvé pour déposer le paquet.")
    return path


def _wait_install(ssh, on_line, name: str, prev_version: str, timeout: int = 900,
                  known: set[str] | None = None) -> bool:
    """Attend la fin de l'installation QPKG (asynchrone via le démon qpkgd).

    - mise à jour (`name` + `prev_version`) : réussie quand la version de qpkg.conf change ;
    - installation d'un nom connu : réussie dès qu'une version est enregistrée ;
    - paquet à l'en-tête illisible (`name` vide) : réussie quand une **nouvelle section**
      apparaît dans qpkg.conf par rapport à `known`. L'ancien `sleep(30)` suivi d'un succès
      inconditionnel (audit REL-31) est supprimé.
    """
    on_line("⏳ Installation en cours (opération asynchrone — peut prendre "
            "plusieurs minutes, jusqu'à ~10). Patientez sans fermer cette fenêtre…")
    start = time.time()
    if not name:
        before = set(known or ())
        while time.time() - start < timeout:
            new = {a["name"] for a in list_qpkgs(ssh)} - before
            if new:
                on_line(f"  nouvelle application enregistrée : {', '.join(sorted(new))}")
                return True
            time.sleep(6)
        on_line("⌛ Délai d'attente dépassé : aucune nouvelle application enregistrée.")
        return False

    reported = ""
    while time.time() - start < timeout:
        ver = ssh.run(f"getcfg {shlex.quote(name)} Version -f {QPKG_CONF}", timeout=20).out.strip()
        if ver and ver != reported:
            on_line(f"  version en place : {ver}")
            reported = ver
        if ver:
            if not prev_version:
                return True                    # installation fraîche détectée
            if ver != prev_version:
                return True                    # mise à jour appliquée
        time.sleep(6)

    on_line("⌛ Délai d'attente dépassé.")
    return bool(reported and prev_version and reported != prev_version)


def install_qpkg_file(ssh, local_path: str, on_line, progress=None,
                      wait_name: str = "", prev_version: str = "",
                      allow_relocation: bool = False) -> bool:
    """Téléverse un .qpkg puis l'installe via qpkg_cli -m.

    L'installation étant asynchrone, on garde le fichier (-K) et on attend
    sa fin — supprimer le .qpkg trop tôt interromprait l'installation.
    """
    filename = sanitize_filename(local_path)
    # Garde-fou PRÉVENTIF (audit SEC-03) : on refuse AVANT toute modification si
    # l'installeur déplacerait l'application hors de son volume actuel.
    prev_path = install_path(ssh, wait_name)
    if prev_path:
        on_line(f"Emplacement actuel de {wait_name} : {prev_path}")
    current, default = relocation_risk(ssh, wait_name) if wait_name else ("", "")
    if current and not allow_relocation:
        on_line("")
        on_line("⛔ INSTALLATION BLOQUÉE — aucun changement n'a été effectué.")
        on_line(f"   {wait_name} est installé sur : {current}")
        on_line(f"   qpkg_cli installe toujours sur : {default}")
        on_line("   L'application serait réinstallée À NEUF sur l'autre volume :")
        on_line("   configuration, index et partages seraient perdus (cf. incident Plex).")
        on_line("   → Mettez-la à jour depuis l'App Center de QTS (Installation manuelle),")
        on_line("     qui conserve l'emplacement d'origine.")
        log.warning("Installation bloquée (relocalisation %s → %s)", current, default)
        raise RelocationRisk(
            f"{wait_name} est sur {current} ; une installation manuelle le déplacerait "
            f"sur {default} avec une configuration vide. Utilisez l'App Center de QTS.")
    known = set()
    if not wait_name:
        try:
            known = {a["name"] for a in list_qpkgs(ssh)}
        except RuntimeError:
            known = set()
    remote_dir = find_upload_dir(ssh)
    remote_path = posixpath.join(remote_dir, filename)
    q_remote = shlex.quote(remote_path)
    on_line(f"Téléversement vers {remote_path}…")
    ssh.upload(local_path, remote_path, progress=progress)
    on_line("Téléversement terminé. Lancement de l'installation…")
    # -A : ignorer la vérification de signature (les QPKG tiers comme Plex ne sont
    #      pas signés par QNAP — sans -A, l'installation est refusée silencieusement).
    # -K : conserver le fichier (l'installation asynchrone en a besoin).
    on_line(f"$ qpkg_cli -m {remote_path} -A -K")
    rc = ssh.run_stream(f"qpkg_cli -m {q_remote} -A -K", on_line, timeout=3600, root=True)
    if rc != 0:
        on_line(f"⚠ qpkg_cli -m a renvoyé le code {rc} — repli sur l'installeur intégré…")
        on_line(f"$ sh {remote_path}")
        rc = ssh.run_stream(f"cd {shlex.quote(remote_dir)} && sh {shlex.quote('./' + filename)}",
                            on_line, timeout=3600, root=True)

    ok = rc == 0 and _wait_install(ssh, on_line, wait_name, prev_version, known=known)
    # Nettoyage seulement maintenant (après la fin de l'installation)
    ssh.run(f"rm -f {q_remote}", timeout=30)

    # ⚠ Garde-fou anti-relocalisation : `qpkg_cli -m` installe sur le volume PAR DÉFAUT
    # et ignore l'emplacement existant. Si l'app était sur un autre volume, QTS bascule
    # sur une installation NEUVE (config vide) et les données d'origine sont orphelines.
    if wait_name and prev_path:
        new_path = install_path(ssh, wait_name)
        if new_path and new_path != prev_path:
            on_line("")
            on_line("=" * 62)
            on_line("⚠️  ALERTE : L'APPLICATION A ÉTÉ RELOCALISÉE PAR L'INSTALLEUR")
            on_line(f"   Avant : {prev_path}")
            on_line(f"   Après : {new_path}")
            on_line("   L'app tourne maintenant sur une installation NEUVE (config vide).")
            on_line("   Vos données d'origine sont INTACTES dans l'ancien dossier.")
            on_line("   Pour revenir à l'installation d'origine (app arrêtée) :")
            on_line(f'     setcfg {wait_name} Install_Path "{prev_path}" -f {QPKG_CONF}')
            on_line(f'     setcfg {wait_name} Shell "{prev_path}/{wait_name.lower()}.sh" -f {QPKG_CONF}')
            on_line(f'     setcfg {wait_name} Version "{prev_version}" -f {QPKG_CONF}')
            on_line("   puis redémarrer l'application.")
            on_line("=" * 62)
            return False  # succès technique, mais résultat indésirable → on alerte

    if ok:
        on_line("✔ Installation terminée avec succès.")
    else:
        on_line("✖ L'installation semble ne pas avoir abouti (version inchangée).")
    return ok
