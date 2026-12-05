"""Plex Media Server : informations, contrôle, vérification et mise à jour."""

import hashlib
import io
import json
import os
import posixpath
import re
import shlex
import ssl
import tarfile
import time
import urllib.parse
import urllib.request

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from ..logging_setup import get_logger
from . import qpkg as qpkg_mod
from .diskusage import human_size

log = get_logger("plex")

# Hôtes autorisés pour le téléchargement du paquet Plex (installé ensuite en root).
_TRUSTED_HOSTS = ("plex.tv", "downloads.plex.tv")


class IntegrityError(RuntimeError):
    """Le fichier téléchargé ne correspond pas à l'empreinte publiée par plex.tv."""

PLEX_DOWNLOADS_URL = "https://plex.tv/api/downloads/5.json"


def find_plex_qpkg(apps: list[dict]) -> dict | None:
    for app in apps:
        if "plex" in app["name"].lower() or "plex" in app["display_name"].lower():
            return app
    return None


def get_plex_info(ssh) -> dict:
    apps = qpkg_mod.list_qpkgs(ssh)
    app = find_plex_qpkg(apps)
    info = {
        "installed": app is not None,
        "qpkg": app,
        "qpkg_version": app["version"] if app else "",
        "enabled": app["enabled"] if app else False,
        "install_path": app["install_path"] if app else "",
        "running": False,
        "server_version": "",
        "machine_id": "",
        "port_open": False,
    }
    if app is None:
        return info

    # pgrep n'existe pas sur QTS : détection via ps ("[P]" évite l'auto-match)
    res = ssh.run('ps ww 2>/dev/null | grep -i "[P]lex Media Server" | head -3', timeout=15)
    if not res.out.strip():
        res = ssh.run('ps 2>/dev/null | grep -i "[P]lex Media Server" | head -3', timeout=15)
    info["running"] = bool(res.out.strip())

    res = ssh.run("netstat -tln 2>/dev/null | grep -c ':32400 '", timeout=15)
    info["port_open"] = res.out.strip() not in ("", "0")

    res = ssh.run("curl -sk --max-time 5 http://127.0.0.1:32400/identity", timeout=20)
    if res.out.strip().startswith("<"):
        try:
            root = ET.fromstring(res.out.strip())
            info["server_version"] = root.attrib.get("version", "")
            info["machine_id"] = root.attrib.get("machineIdentifier", "")
        except (ET.ParseError, DefusedXmlException):
            pass
    # Le serveur répond sur son API locale : il est forcément actif
    if info["server_version"]:
        info["running"] = True
    return info


_ARCH_BUILDS = {"x86_64": "linux-x86_64", "amd64": "linux-x86_64",
                "aarch64": "linux-aarch64", "arm64": "linux-aarch64"}


def nas_build(ssh) -> str:
    """Variante du paquet Plex adaptée au NAS (champ `build` de l'API plex.tv)."""
    machine = ssh.run("uname -m", timeout=10).out.strip().lower()
    if machine in _ARCH_BUILDS:
        return _ARCH_BUILDS[machine]
    if machine.startswith("armv7"):
        # Deux paquets ARMv7 : avec ou sans instructions NEON selon le processeur.
        neon = ssh.run("grep -c -w neon /proc/cpuinfo", timeout=10).out.strip()
        return "linux-armv7neon" if neon not in ("", "0") else "linux-armv7hf"
    raise RuntimeError(f"Architecture du NAS non prise en charge par Plex : {machine or '?'}")


def fetch_latest_plex(build: str = "linux-x86_64") -> dict:
    """Interroge plex.tv (depuis le PC) : dernière version QNAP pour la variante `build`
    (voir `nas_build`). Jamais de repli sur une autre architecture : le paquet ne
    s'installerait pas."""
    ctx = ssl.create_default_context()
    req = urllib.request.Request(PLEX_DOWNLOADS_URL,
                                 headers={"User-Agent": "QNAP-Toolbox/1.0"})
    with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:  # nosec B310 # URL constante HTTPS
        data = json.loads(resp.read().decode("utf-8"))

    nas = data.get("nas", {})
    qnap_entry = None
    for key, entry in nas.items():
        if "qnap" in key.lower() or "qnap" in str(entry.get("name", "")).lower():
            qnap_entry = entry
            break
    if qnap_entry is None:
        raise RuntimeError("Entrée QNAP introuvable dans l'API plex.tv.")

    version = qnap_entry.get("version", "")
    chosen = next((r for r in qnap_entry.get("releases", []) if r.get("build") == build), None)
    if not chosen or not chosen.get("url"):
        raise RuntimeError(f"plex.tv ne propose pas de paquet QNAP pour ce NAS ({build}).")
    short_version = version.split("-")[0] if version else ""
    return {"version": version, "short_version": short_version, "build": build,
            "url": chosen["url"], "checksum": (chosen.get("checksum") or "").lower()}


def _check_download_url(url: str):
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(host == h or host.endswith("." + h)
                                           for h in _TRUSTED_HOSTS):
        raise IntegrityError(f"Source de téléchargement non autorisée : {url[:100]}")


def download_plex(url: str, dest_path: str, progress=None, checksum: str = ""):
    """Télécharge le QPKG Plex sur le PC puis **vérifie son intégrité** (audit SEC-04).

    Le paquet est ensuite installé en root sur le NAS : HTTPS vers plex.tv imposé et
    empreinte SHA-1 publiée par plex.tv obligatoire. En cas d'écart, le fichier est
    supprimé et l'installation n'a pas lieu.
    """
    _check_download_url(url)
    if not checksum:
        raise IntegrityError("plex.tv n'a publié aucune empreinte pour ce paquet : "
                             "installation refusée par sécurité.")
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={"User-Agent": "QNAP-Toolbox/4.0"})
    sha1 = hashlib.sha1(usedforsecurity=False)   # algorithme imposé par plex.tv
    with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:  # nosec B310 # URL validée
        _check_download_url(resp.geturl())          # pas de redirection vers un autre hôte
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with open(dest_path, "wb") as f:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
                sha1.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    digest = sha1.hexdigest()
    if digest != checksum.lower():
        try:
            os.remove(dest_path)
        except OSError:
            pass
        log.error("Empreinte Plex invalide : attendu %s, obtenu %s", checksum, digest)
        raise IntegrityError(f"Empreinte invalide : attendu {checksum}, obtenu {digest}. "
                             "Fichier supprimé, rien n'a été installé.")
    log.info("Paquet Plex vérifié (SHA-1 %s)", digest)
    return dest_path


def version_is_newer(latest: str, installed: str) -> bool:
    if not latest or not installed:
        return False
    def norm(v):
        return re.split(r"[-_]", v.strip())[0]
    return qpkg_mod.parse_version(norm(latest)) > qpkg_mod.parse_version(norm(installed))


# ---------------------------------------------------------------------------
# Mise à jour EN PLACE (v4.1)
#
# Pourquoi : l'en-tête d'un .qpkg QDK installe dans « $QINSTALL_PATH/<Nom> » ; sans
# cette variable, il prend le volume du partage Public. `qpkg_cli -m` la fixe au volume
# PAR DÉFAUT. Quand Plex est installé sur un autre volume que celui-là (ou que celui du
# partage Public), ces deux méthodes le réinstallent à neuf ailleurs, avec une
# configuration vide (cas réel constaté pendant le développement). On exécute donc l'installeur nous-mêmes avec
# QINSTALL_PATH = volume actuel : qinstall.sh détecte l'installation existante, arrête
# Plex, remplace les binaires et redémarre. `Library/` (base, réglages, identité) n'est
# pas dans le paquet et n'est jamais listé dans `.list`, donc jamais touché.
# Le code de retour de l'installeur vaut toujours 10 (même « Installation Abort ») :
# seul le contrôle après coup fait foi.
# ---------------------------------------------------------------------------

PLEX_NAME = "PlexMediaServer"
QPKG_CONF = qpkg_mod.QPKG_CONF          # une seule définition (audit QUA-23)
_PREFS = "Library/Plex Media Server/Preferences.xml"
# Rétention des sauvegardes `.qtb-backup` (audit QUA-26) : la copie intégrale pèse souvent
# des dizaines de Go, on n'en garde qu'une ; les sauvegardes de réglages sont légères.
KEEP_FULL_BACKUPS = 1
KEEP_SETTINGS_BACKUPS = 3
_BACKUP_RE = re.compile(r"^plex(-full)?-\d{8}-\d{6}$")
_DETACH = qpkg_mod.DETACH


def read_package(path: str) -> dict:
    """Nom et version d'un .qpkg local, lus dans son en-tête (sans l'exécuter)."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
            m = re.search(rb"script_len=(\d+)", head)
            if not m:
                raise ValueError("en-tête QDK absent")
            f.seek(int(m.group(1)))
            outer = f.read(20480)       # l'en-tête lit toujours 20 480 octets de contrôle
        with tarfile.open(fileobj=io.BytesIO(outer)) as t:
            ctrl = t.extractfile(next(n for n in t.getnames()
                                      if n.endswith("control.tar.gz"))).read()
        with tarfile.open(fileobj=io.BytesIO(ctrl), mode="r:gz") as c:
            cfg = c.extractfile(next(n for n in c.getnames()
                                     if n.endswith("qpkg.cfg"))).read().decode("utf-8", "replace")
    except (OSError, ValueError, StopIteration, tarfile.TarError, AttributeError) as e:
        raise ValueError(f"Paquet .qpkg illisible : {e}") from None
    fields = dict(re.findall(r'^(QPKG_NAME|QPKG_VER)="([^"]*)"', cfg, re.M))
    return {"name": fields.get("QPKG_NAME", ""), "version": fields.get("QPKG_VER", "")}


def _identity(ssh) -> dict:
    res = ssh.run("curl -s --max-time 5 http://127.0.0.1:32400/identity", timeout=20)
    try:
        attrs = ET.fromstring(res.out.strip()).attrib if res.out.strip().startswith("<") else {}
    except (ET.ParseError, DefusedXmlException):
        attrs = {}
    return {"version": attrs.get("version", ""), "machine_id": attrs.get("machineIdentifier", "")}


def preflight(ssh, package_size: int = 0) -> dict:
    """Contrôles préalables, en lecture seule. `ok` = la mise à jour en place est sûre."""
    q = shlex.quote
    checks = []

    def check(label, ok, detail=""):
        checks.append({"label": label, "ok": bool(ok), "detail": detail})

    path = qpkg_mod.install_path(ssh, PLEX_NAME)
    info = {"install_path": path, "volume_dir": posixpath.dirname(path) if path else "",
            "version": "", "machine_id": "", "server_version": "", "checks": checks}
    check("Plex enregistré dans qpkg.conf", path, path or "Install_Path absent")
    if not path:
        info["ok"] = False
        return info
    qp = q(path)
    info["version"] = ssh.run(f"getcfg {PLEX_NAME} Version -f {QPKG_CONF}", timeout=15).out.strip()

    res = ssh.run_root(f"test -x {qp}/'Plex Media Server' && echo OK", timeout=15)
    check("Programme Plex présent à cet emplacement", res.out.strip() == "OK", path)

    res = ssh.run_root(f"grep -o 'ProcessedMachineIdentifier=\"[^\"]*\"' {qp}/{q(_PREFS)}",
                       timeout=15)
    prefs_id = res.out.strip().partition('="')[2].rstrip('"')
    check("Données Plex (Library) présentes", prefs_id, prefs_id[:12] + "…" if prefs_id else
          "Preferences.xml introuvable")

    res = ssh.run_root(f"grep -c Library {qp}/.list 2>/dev/null || echo 0", timeout=15)
    count = res.out.strip().splitlines()[-1] if res.out.strip() else "?"
    check("La mise à jour ne peut pas supprimer de données", count == "0",
          f"{count} fichier(s) de Library dans .list")

    res = ssh.run(f"df -k {q(info['volume_dir'])} | tail -1", timeout=15)
    try:
        free_kb = int(res.out.split()[-3])
    except (IndexError, ValueError):
        free_kb = 0
    need_kb = max(package_size * 3 // 1024, 500 * 1024)
    check("Espace libre suffisant sur le volume", free_kb >= need_kb,
          f"{human_size(free_kb * 1024)} libres, {human_size(need_kb * 1024)} requis")

    ident = _identity(ssh)
    info["server_version"] = ident["version"]
    info["machine_id"] = ident["machine_id"] or prefs_id
    if ident["machine_id"]:
        check("Identité du serveur cohérente avec ses données",
              ident["machine_id"] == prefs_id, ident["machine_id"][:12] + "…")
    info["ok"] = all(c["ok"] for c in checks)
    return info


def _restore_location(ssh, path: str, on_line):
    """Filet de sécurité : remet qpkg.conf sur l'emplacement d'origine (procédure validée
    lors de la restauration de juillet 2026)."""
    q = shlex.quote
    on_line(f"↩ Rétablissement de l'emplacement d'origine : {path}")
    ssh.run_root(f"/etc/init.d/plex.sh stop; "
                 f"setcfg {PLEX_NAME} Install_Path {q(path)} -f {QPKG_CONF}; "
                 f"setcfg {PLEX_NAME} Shell {q(path + '/plex.sh')} -f {QPKG_CONF}; "
                 f"ln -sf {q(path + '/plex.sh')} /etc/init.d/plex.sh; "
                 f"/etc/init.d/plex.sh start{_DETACH}", timeout=180)


def verify_update(ssh, pre: dict, target_version: str, on_line, timeout: int = 300,
                  interval: float = 5.0) -> bool:
    """Après installation : même emplacement, nouvelle version, même identité, serveur actif."""
    path = qpkg_mod.install_path(ssh, PLEX_NAME)
    if path != pre["install_path"]:
        on_line(f"⚠ Emplacement modifié par l'installeur : {path or '(vide)'}")
        _restore_location(ssh, pre["install_path"], on_line)
        return False
    on_line(f"✔ Emplacement inchangé : {path}")
    version = ssh.run(f"getcfg {PLEX_NAME} Version -f {QPKG_CONF}", timeout=15).out.strip()
    if version != target_version:
        on_line(f"✖ Version enregistrée : {version or '?'} (attendue {target_version}) — "
                "l'installeur n'a pas abouti. Plex reste sur sa version précédente.")
        # qinstall.sh arrête Plex avant d'installer : on le relance s'il est resté arrêté.
        if not _identity(ssh)["version"]:
            on_line("▶ Redémarrage de Plex…")
            ssh.run_root("/etc/init.d/plex.sh start" + _DETACH, timeout=120)
        return False
    on_line(f"✔ Version enregistrée : {version}")
    on_line("⏳ Attente du redémarrage de Plex (migration éventuelle de la base)…")
    deadline = time.monotonic() + timeout
    ident = {}
    while time.monotonic() < deadline:
        ident = _identity(ssh)
        if ident["version"]:
            break
        time.sleep(interval)
    if not ident.get("version"):
        on_line(f"✖ Plex ne répond pas après {timeout} s. Vérifiez « Démarrer » dans l'onglet ; "
                "vos données n'ont pas été modifiées.")
        return False
    if pre["machine_id"] and ident["machine_id"] != pre["machine_id"]:
        on_line(f"✖ IDENTITÉ DIFFÉRENTE : {ident['machine_id']} (attendue {pre['machine_id']})")
        return False
    on_line(f"✔ Plex {ident['version']} répond avec son identité d'origine "
            f"({ident['machine_id'][:12]}…) : bibliothèques et partages conservés.")
    return True


_DB = "Library/Plex Media Server/Plug-in Support/Databases/com.plexapp.plugins.library.db"


def full_backup(ssh, pre: dict, on_line) -> str:
    """Copie intégrale du dossier Plex (données + programmes actuels), Plex ARRÊTÉ pour
    une base cohérente. Vérifie le nombre de fichiers et l'intégrité de la base copiée.
    Renvoie le dossier de sauvegarde ; lève RuntimeError (Plex relancé) en cas d'échec."""
    q = shlex.quote
    path, vol = pre["install_path"], pre["volume_dir"]
    dest = f"{vol}/.qtb-backup/plex-full-{time.strftime('%Y%m%d-%H%M%S')}"
    size_kb = int(ssh.run_root(f"du -sk {q(path)} | cut -f1", timeout=600).out.strip() or "0")
    free_kb = int((ssh.run(f"df -k {q(vol)} | tail -1", timeout=15).out.split() or ["0"] * 3)[-3])
    if not size_kb or free_kb < size_kb * 1.2:
        raise RuntimeError(f"Espace insuffisant pour la sauvegarde complète "
                           f"({human_size(size_kb * 1024)} à copier, {human_size(free_kb * 1024)} libres).")
    on_line(f"⏹ Arrêt de Plex pour une copie cohérente ({size_kb // 1024} Mo à copier)…")
    ssh.run_root("/etc/init.d/plex.sh stop", timeout=180)
    try:
        started = time.monotonic()
        res = ssh.run_root(f"mkdir -p {q(dest)} && cp -a {q(path)} {q(dest)}/ && "
                           f"sed -n '/^\\[{PLEX_NAME}\\]/,/^\\[/p' {QPKG_CONF} "
                           f"> {q(dest)}/qpkg.conf.section && chmod 700 {q(dest)} && echo OK",
                           timeout=7200)
        if res.out.strip() != "OK":
            raise RuntimeError(f"Copie échouée : {res.text.strip()[:300]}")
        copy = f"{dest}/{posixpath.basename(path)}"
        counts = ssh.run_root(f"find {q(path)} | wc -l; find {q(copy)} | wc -l",
                              timeout=600).out.split()
        if len(counts) != 2 or counts[0] != counts[1]:
            raise RuntimeError(f"Copie incomplète : {counts} fichiers (source / copie).")
        on_line(f"✔ Copie terminée en {time.monotonic() - started:.0f} s : {counts[1]} "
                f"fichiers, identiques en nombre à l'original")
        check = ssh.run_root(f"cd {q(path)} && LD_LIBRARY_PATH={q(path + '/lib')} "
                             f"./'Plex SQLite' {q(copy + '/' + _DB)} 'PRAGMA integrity_check;'",
                             timeout=900).out.strip()
        if check == "ok":
            on_line("✔ Base de données copiée intègre (PRAGMA integrity_check)")
        else:
            on_line(f"⚠ Contrôle d'intégrité de la copie non concluant : {check[:200]}")
    except Exception:
        on_line("▶ Échec de la sauvegarde : redémarrage de Plex, aucune mise à jour effectuée.")
        ssh.run_root("/etc/init.d/plex.sh start" + _DETACH, timeout=180)
        raise
    on_line(f"💾 Sauvegarde complète : {dest}")
    return dest


def prune_backups(ssh, volume_dir: str, on_line, keep_full: int = KEEP_FULL_BACKUPS,
                  keep_settings: int = KEEP_SETTINGS_BACKUPS) -> list[str]:
    """Supprime les sauvegardes les plus anciennes au-delà de la rétention. Seuls les
    noms au format `plex-AAAAMMJJ-HHMMSS` / `plex-full-…` sont considérés : un `rm -rf`
    en root ne part jamais d'un nom qu'on n'a pas vérifié. Renvoie les dossiers supprimés."""
    q = shlex.quote
    base = f"{volume_dir}/.qtb-backup"
    res = ssh.run_root(f"ls -1 {q(base)} 2>/dev/null", timeout=30)
    names = sorted(n.strip() for n in res.out.splitlines() if _BACKUP_RE.match(n.strip()))
    full = [n for n in names if n.startswith("plex-full-")]
    settings = [n for n in names if not n.startswith("plex-full-")]
    doomed = full[:max(len(full) - keep_full, 0)] + settings[:max(len(settings) - keep_settings, 0)]
    removed = []
    for name in doomed:
        path = f"{base}/{name}"
        if ssh.run_root(f"rm -rf {q(path)}", timeout=1800).ok:
            removed.append(path)
            on_line(f"🧹 Ancienne sauvegarde supprimée : {path}")
    return removed


def update_in_place(ssh, local_path: str, on_line, progress=None,
                    full: bool = False) -> bool:
    """Met à jour Plex sans changer d'emplacement. Voir le commentaire de section."""
    q = shlex.quote
    pkg = read_package(local_path)
    if pkg["name"] != PLEX_NAME:
        raise ValueError(f"Ce paquet n'est pas Plex Media Server ({pkg['name'] or '?'}).")
    on_line(f"Paquet : {pkg['name']} {pkg['version']}")

    pre = preflight(ssh, os.path.getsize(local_path))
    for c in pre["checks"]:
        on_line(f"{'✔' if c['ok'] else '✖'} {c['label']} — {c['detail']}")
    if not pre["ok"]:
        on_line("⛔ Contrôles préalables non satisfaits : aucune modification effectuée.")
        return False
    path, vol = pre["install_path"], pre["volume_dir"]

    backup = f"{vol}/.qtb-backup/plex-{time.strftime('%Y%m%d-%H%M%S')}"
    res = ssh.run_root(
        f"mkdir -p {q(backup)} && cp -p {q(path + '/' + _PREFS)} {q(backup)}/ && "
        f"sed -n '/^\\[{PLEX_NAME}\\]/,/^\\[/p' {QPKG_CONF} > {q(backup)}/qpkg.conf.section && "
        f"chmod -R go-rwx {q(backup)} && echo OK", timeout=60)
    if res.out.strip() != "OK":
        on_line(f"⛔ Sauvegarde impossible ({res.text.strip()[:200]}) : mise à jour annulée.")
        return False
    on_line(f"💾 Réglages et identité sauvegardés : {backup}")

    # Téléversement AVANT tout arrêt de Plex : un échec réseau ici ne coupe rien.
    remote = posixpath.join(qpkg_mod.find_upload_dir(ssh), qpkg_mod.sanitize_filename(local_path))
    on_line(f"⬆ Téléversement vers {remote}…")
    ssh.upload(local_path, remote, progress=progress)
    try:
        if full:
            full_backup(ssh, pre, on_line)   # Plex reste arrêté : l'installeur le relancera
        on_line(f"▶ Installation en place sur {vol} (QINSTALL_PATH)…")
        # Sortie de l'installeur dans un journal, pas dans la session : l'installeur
        # démarre Plex en arrière-plan, qui garderait sinon la session ouverte
        # indéfiniment (constaté lors de la mise à jour 1.43.3 → 1.43.4).
        log_file = f"{backup}/install.log"
        ssh.run_stream(f"cd {q(posixpath.dirname(remote))} && "
                       f"QINSTALL_PATH={q(vol)} sh {q('./' + posixpath.basename(remote))} "
                       f"> {q(log_file)} 2>&1 < /dev/null; cat {q(log_file)}",
                       on_line, timeout=1800, root=True)
    finally:
        ssh.run_root(f"rm -f {q(remote)}", timeout=30)
    ok = verify_update(ssh, pre, pkg["version"], on_line)
    log.info("Mise à jour Plex en place %s → %s : %s", pre["version"], pkg["version"],
             "réussie" if ok else "ÉCHEC")
    if ok:
        prune_backups(ssh, vol, on_line)        # la sauvegarde du jour est la plus récente
    return ok
