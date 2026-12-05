"""Panneau de configuration : lecture et réglage de QTS par l'API officielle QCLI.

Chaque panneau décrit ses champs : paramètre d'écriture, nom dans la sortie de lecture,
type, et champs « interrupteurs » à renvoyer avec lui (QCLI n'accepte par exemple le port
FTP qu'accompagné de `EnableFTP=Enabled`). Options longues de préférence, chacune vérifiée
sur le NAS : l'aide ignore la casse des options courtes (`-I` affiche `-i`) mais annonce
aussi des noms longs refusés (`--msnetinfo`, `--powereup`…), d'où quelques options courtes
sans homonyme en majuscule. Référence : docs/QTS-REFERENCE.md.

Écriture complète : plusieurs commandes QCLI remettent à leur valeur par défaut les
paramètres qu'on ne leur donne pas (constaté : `--settime dateformat=8` repasse la
synchronisation NTP à la minute, `--systemconnectionlogoptionmgmt SAMBA=Enabled` coupe le
journal des autres protocoles). Chaque commande reçoit donc tous ses paramètres, y compris
des champs cachés lus sur le NAS et renvoyés tels quels.
"""

import re
import shlex
from dataclasses import dataclass

from .shares import ACCOUNT_RE, QcliSession, ShareError

QtsError = ShareError

TRUE_WORDS = {"enabled", "enable", "yes", "1", "true", "on"}
EMPTY = {"", "--", "---"}


# ---- Sorties QCLI ----

def parse_kv(text: str) -> dict[str, str]:
    """« clé   valeur » par ligne ; la clé peut contenir une espace (« NTP enable »)."""
    out = {}
    for line in text.splitlines():
        line = line.rstrip()
        if not line.strip() or line.startswith(" "):
            continue
        m = re.match(r"^(\S+(?: \S+)*?)\s{2,}(.*)$", line)
        key, value = (m.group(1), m.group(2)) if m else (line.split(" ", 1) + [""])[:2]
        out.setdefault(key.strip(), value.strip())
    return out


def parse_table(text: str, first: str = "") -> list[dict[str, str]]:
    """Tableau à colonnes alignées : on découpe aux positions des titres de l'en-tête
    (une valeur peut contenir des espaces ou être vide). `first` : nom de la première
    colonne, pour sauter ce qui précède ; sinon le premier bloc de lignes."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines)
                  if line.strip() and (not first or line.split()[0] == first)), None)
    if start is None:
        return []
    header = lines[start]
    cols = [(m.start(), m.group()) for m in re.finditer(r"\S+", header)]
    rows = []
    for line in lines[start + 1:]:
        if not line.strip() or line.startswith("Total "):
            break
        row = {}
        for i, (pos, name) in enumerate(cols):
            end = cols[i + 1][0] if i + 1 < len(cols) else None
            value = line[pos:end].strip() if end else line[pos:].strip()
            row[name] = "" if value in EMPTY else value
        rows.append(row)
    return rows


def is_on(raw: str) -> bool:
    return str(raw).strip().lower() in TRUE_WORDS


# ---- Description des panneaux ----

@dataclass
class Field:
    key: str                         # paramètre d'écriture
    label: str
    kind: str = "bool"               # bool | int | text | choice
    read: str = ""                   # nom dans la sortie de lecture (défaut : key)
    tokens: tuple = ("Enabled", "Disabled")   # écriture d'un booléen (oui, non)
    choices: tuple = ()              # ((jeton, libellé, alias lus…), …)
    lo: int = 0
    hi: int = 0
    unit: str = ""
    help: str = ""
    readonly: str = ""               # raison affichée si non modifiable ici
    needs: tuple = ()                # clés à renvoyer avec ce champ
    write: str = ""                  # commande d'écriture propre au champ
    warn_on: str = ""                # avertissement quand on l'active
    warn_off: str = ""               # avertissement quand on le désactive
    enabled_if: tuple = ()           # ((clé, valeur), …) en plus des interrupteurs de `needs`
    hidden: bool = False             # jamais affiché, renvoyé tel que lu (écriture complète)

    @property
    def source(self) -> str:
        return self.read or self.key

    def value(self, raw: str):
        raw = (raw or "").strip()
        if self.kind == "bool":
            return is_on(raw)
        if self.kind == "int":
            m = re.search(r"-?\d+", raw)
            return int(m.group()) if m else 0
        if self.kind == "choice":
            low = raw.lower()
            for token, label, *aliases in self.choices:
                if low in {token.lower(), label.lower(), *(a.lower() for a in aliases)}:
                    return token
            for token, _label, *aliases in self.choices:     # « Last 180 days » ⊃ « 180 »
                if any(a and a.lower() in low for a in aliases):
                    return token
            return raw
        return "" if raw in EMPTY else raw

    def token(self, value) -> str:
        if self.kind == "bool":
            return self.tokens[0] if value else self.tokens[1]
        if self.kind == "int":
            value = int(value)
            if self.hi and not self.lo <= value <= self.hi:
                raise QtsError(f"{self.label} : valeur entre {self.lo} et {self.hi}.")
            return str(value)
        return str(value)

    def label_of(self, value) -> str:
        if value is None:
            return "—"
        if self.kind == "bool":
            return "Activé" if value else "Désactivé"
        if self.kind == "choice":
            return next((c[1] for c in self.choices if c[0] == value), str(value) or "—")
        if value in ("", None):
            return "—"
        return f"{value} {self.unit}".strip()


@dataclass
class Panel:
    key: str
    title: str
    group: str
    read: tuple                      # commandes de lecture (sorties fusionnées)
    write: str                       # commande d'écriture par défaut
    fields: list
    summary: str = ""                # clé du champ qui résume l'état (pastille)
    note: str = ""
    states: tuple = ()               # libellés (allumé, éteint) de l'état résumé

    def field(self, key: str) -> Field:
        return next(f for f in self.fields if f.key == key)

    def active(self, f: Field, values: dict) -> bool:
        """Un champ n'a de sens que si ses interrupteurs sont allumés (port FTP avec le FTP,
        vitesse fixe en pilotage fixe…) : sinon il est grisé et jamais envoyé."""
        for need in f.needs:
            nf = self.field(need)
            if nf.kind == "bool" and not values.get(need):
                return False
        return all(values.get(k) == v for k, v in f.enabled_if)


YES_NO = ("yes", "no")
ONE_ZERO = ("1", "0")
SMB_NOTE = ("Option avancée de Microsoft Networking : à régler dans QTS. Sa commande QCLI "
            "réécrit aussi WINS, AIO et le mode noyau, que l'application ne gère pas.")
SSH_NOTE = ("L'application dépend de SSH et de SFTP : ces réglages restent dans QTS "
            "(Panneau de configuration ▸ Services réseau ▸ Telnet/SSH).")

PANELS = [
    # -- Système --
    Panel("heure", "Date et heure", "Système",
          ("qcli_timezone --timeinfo",), "qcli_timezone --settime", [
              Field("timezone", "Fuseau horaire", "choice",        # choix lus sur le NAS
                    needs=("timesetting",)),
              Field("dateformat", "Format de date", "choice", needs=("timesetting",), choices=(
                  ("1", "AAAA/MM/JJ"), ("2", "AAAA-MM-JJ"), ("3", "AAAA.MM.JJ"),
                  ("4", "MM/JJ/AAAA"), ("5", "MM-JJ-AAAA"), ("6", "MM.JJ.AAAA"),
                  ("7", "JJ/MM/AAAA"), ("8", "JJ-MM-AAAA"), ("9", "JJ.MM.AAAA"))),
              Field("timeformat", "Format d'heure", "choice", needs=("timesetting",),
                    choices=(("24", "24 heures"), ("12", "12 heures (AM/PM)"))),
              Field("AMPM_option", "AM/PM", "choice", hidden=True, needs=("timesetting",),
                    enabled_if=(("timeformat", "12"),), choices=(("AM", "AM"), ("PM", "PM"))),
              Field("timesetting", "Synchroniser avec un serveur de temps", read="NTP enable",
                    tokens=("2", "1"),
                    readonly="Le réglage manuel de l'heure se fait dans QTS (il exige la date "
                             "et l'heure complètes)."),
              Field("server", "Serveur de temps", "text", needs=("timesetting",)),
              Field("timeinterval", "Synchroniser toutes les", "int", lo=1, hi=99,
                    needs=("timesetting",)),
              Field("interval_type", "Unité", "choice", needs=("timesetting",),
                    choices=(("1", "heures", "hour"), ("2", "jours", "day"))),
          ], summary="timesetting", states=("Synchronisée (NTP)", "Réglée à la main"),
          note="Modifiable quand l'heure se synchronise avec un serveur de temps (NTP)."),
    Panel("materiel", "Matériel", "Système",
          ("qcli_hardware --gethardwareinfo", "qcli_hardware --getbuzzerinfo"),
          "qcli_hardware --sethardware", [
              Field("configuration_reset", "Bouton de réinitialisation actif",
                    help="Le bouton Reset à l'arrière du NAS rétablit le mot de passe admin "
                         "et le réseau (3 s) ou tous les réglages (10 s)."),
              Field("hard_disk_standby", "Mise en veille des disques"),
              Field("time", "Veille après", "int", lo=1, hi=1440, unit="min",
                    needs=("hard_disk_standby",)),
              Field("falert_size", "Alerte d'espace libre sous", "int", lo=0, hi=10_000_000,
                    unit="Mo"),
              Field("write_cache", "Cache d'écriture EXT4 (allocation différée)",
                    warn_on="Une coupure de courant brutale peut alors faire perdre les "
                            "dernières écritures."),
              Field("system_operation", "Bip au démarrage, à l'arrêt et aux mises à jour",
                    write="qcli_hardware --setbuzzer"),
              Field("system_events", "Bip en cas d'erreur ou d'avertissement",
                    write="qcli_hardware --setbuzzer"),
          ], summary="hard_disk_standby", states=("Veille des disques", "Disques toujours actifs")),
    Panel("ventilation", "Ventilation", "Système",
          ("qcli_hardware --getsmartfaninfo",), "qcli_hardware --setsmartfan", [
              Field("fan_type", "Pilotage", "choice",
                    choices=(("1", "Ventilateur intelligent"), ("0", "Vitesse fixe"))),
              Field("fan_speed", "Vitesse fixe", "int", lo=1, hi=100, unit="%",
                    needs=("fan_type",), enabled_if=(("fan_type", "0"),)),
              Field("fan_action", "Régulation", "choice", needs=("fan_type",),
                    enabled_if=(("fan_type", "1"),),
                    choices=(("0", "Automatique selon la température"),
                             ("1", "Seuils de température personnalisés"))),
              Field("fan_mode", "Mode automatique", "choice", needs=("fan_type", "fan_action"),
                    enabled_if=(("fan_type", "1"), ("fan_action", "0")),
                    choices=(("0", "Normal"), ("1", "Silencieux"), ("2", "Performance"))),
              Field("temp_high", "Pleine vitesse au-dessus de", "int", lo=45, hi=60, unit="°C",
                    needs=("fan_type", "fan_action"),
                    enabled_if=(("fan_type", "1"), ("fan_action", "1"))),
              Field("temp_auto", "Régulation autour de", "int", lo=35, hi=44, unit="°C",
                    needs=("fan_type", "fan_action"),
                    enabled_if=(("fan_type", "1"), ("fan_action", "1"))),
              Field("temp_low", "Vitesse minimale sous", "int", lo=25, hi=34, unit="°C",
                    needs=("fan_type", "fan_action"),
                    enabled_if=(("fan_type", "1"), ("fan_action", "1"))),
          ], summary="fan_mode",
          note="Les seuils ne s'appliquent qu'en régulation personnalisée, la vitesse fixe "
               "qu'en pilotage à vitesse fixe."),
    Panel("alimentation", "Alimentation", "Système",
          ("qcli_power --powerinfo",), "", [
              Field("eup", "Mode EuP (consommation minimale à l'arrêt)", read="EuP_Enable",
                    tokens=YES_NO, write="qcli_power -e",
                    help="Désactive le Wake-on-LAN et la reprise après coupure."),
              Field("wol", "Wake-on-LAN", read="wakeOnLan", tokens=YES_NO,
                    write="qcli_power -w"),
              Field("recover", "Après une coupure de courant", "choice",
                    read="powerRecoverymode", write="qcli_power -r",
                    choices=(("LAST_STATE", "Revenir à l'état précédent"),
                             ("POWER_ON", "Démarrer le NAS"),
                             ("POWER_OFF", "Laisser le NAS éteint"))),
              Field("enableschedule", "Planification de l'alimentation", read="ScheduleEnabled",
                    tokens=YES_NO, write="qcli_power --powerschedule"),
              Field("postponeschedule", "Reporter si une réplication est en cours",
                    read="PostponeScheduleEnabled", tokens=YES_NO,
                    write="qcli_power --powerschedule", needs=("enableschedule",)),
          ], summary="wol", states=("Wake-on-LAN actif", "Sans Wake-on-LAN")),
    Panel("microprogramme", "Mise à jour du microprogramme", "Système",
          ("qcli_firmwareupdate --firmwareinfo",), "qcli_firmwareupdate --autocheck", [
              Field("enableLiveUpdate", "Mises à jour automatiques", "choice", read="Auto_update",
                    needs=("update_type",),
                    choices=(("Enabled", "Installer automatiquement"),
                             ("Notify", "Prévenir seulement"),
                             ("Disabled", "Désactivées"))),
              Field("update_type", "Mises à jour installées", "choice", read="Update_type",
                    needs=("enableLiveUpdate",), enabled_if=(("enableLiveUpdate", "Enabled"),),
                    choices=(("All", "Toutes"), ("Quality", "Qualité et sécurité"),
                             ("Critical", "Correctifs critiques seulement"))),
              Field("notify_beta_version", "Signaler les versions bêta",
                    read="Notify_beta_version", needs=("enableLiveUpdate", "update_type")),
              Field("desktop_notifications", "Notifications sur le bureau QTS",
                    read="Desktop_notifications", needs=("enableLiveUpdate", "update_type")),
          ], summary="enableLiveUpdate",
          note="La mise à jour manuelle du microprogramme se fait dans QTS (Panneau de "
               "configuration ▸ Système ▸ Mise à jour du microprogramme)."),

    # -- Services réseau et fichiers --
    Panel("smb", "Partage Windows (SMB)", "Services",
          ("qcli_networkservice -s",), "qcli_networkservice --editmsnet", [
              Field("msServerEnabled", "Service SMB",
                    warn_off="Les partages ne seront plus accessibles depuis Windows et macOS "
                             "(SMB)."),
              Field("workgroup", "Groupe de travail", "text", needs=("msServerEnabled",)),
              Field("serverDescription", "Description du serveur", "text",
                    needs=("msServerEnabled",)),
              Field("SMBVersion", "Version SMB la plus haute", "choice", readonly=SMB_NOTE,
                    choices=(("3", "SMB 3", "smb3.0"), ("2", "SMB 2.1", "smb2.1"),
                             ("1", "SMB 2", "smb2.0"), ("0", "SMB 1 (déconseillé)", "smb1.0"))),
              Field("allowonlyNTLMv2", "Authentification NTLMv2 seulement", readonly=SMB_NOTE),
          ], summary="msServerEnabled"),
    Panel("afp", "Partage Apple (AFP)", "Services",
          ("qcli_networkservice --applenetinfo",), "qcli_networkservice --editapplenet", [
              Field("EnableAFP", "Service AFP"),
              Field("DHX2", "Authentification DHX2", needs=("EnableAFP",)),
              Field("Zone", "Zone", "text", hidden=True, needs=("EnableAFP",)),
          ], summary="EnableAFP",
          note="AFP est abandonné par Apple : macOS utilise SMB depuis la version 10.9."),
    Panel("nfs", "NFS", "Services",
          ("qcli_networkservice --nfsinfo",), "qcli_networkservice --editnfs", [
              Field("nfsServerEnabled", "NFS v2/v3"),
              Field("nfsServerEnabledV4", "NFS v4"),
          ], summary="nfsServerEnabled",
          note="Les droits d'accès NFS se règlent par dossier partagé dans QTS."),
    Panel("ftp", "FTP (QuFTP)", "Services",
          ("qcli_networkservice --ftpinfo",), "qcli_networkservice --editftp", [
              Field("EnableFTP", "Service FTP",
                    warn_off="Les comptes et appareils qui utilisent le FTP perdront l'accès."),
              Field("Standard", "FTP standard", needs=("EnableFTP",)),
              Field("Explicit", "FTP chiffré (TLS explicite)", needs=("EnableFTP",)),
              Field("PortNumber", "Port", "int", lo=1, hi=65535, needs=("EnableFTP",)),
              Field("unicode", "Noms de fichiers Unicode", needs=("EnableFTP",)),
              Field("anonymous", "Connexion anonyme", needs=("EnableFTP",),
                    warn_on="N'importe qui pourra se connecter sans mot de passe."),
              Field("maxallconnections", "Connexions simultanées (total)", "int", lo=2, hi=256,
                    needs=("EnableFTP",)),
              Field("maxsingleconnections", "Connexions par compte", "int", lo=2, hi=256,
                    needs=("EnableFTP",)),
              Field("FTPtransferlimitation", "Limiter le débit", needs=("EnableFTP",)),
              Field("Maximumuploadrate", "Envoi maximal", "int", lo=0, hi=99999, unit="Ko/s",
                    needs=("EnableFTP", "FTPtransferlimitation")),
              Field("Maximumdownloadrate", "Réception maximale", "int", lo=0, hi=99999,
                    unit="Ko/s", needs=("EnableFTP", "FTPtransferlimitation")),
              Field("PassiveFTPPortType", "Ports du mode passif", "choice", needs=("EnableFTP",),
                    choices=(("1", "Par défaut (55536-56559)", "default"),
                             ("2", "Plage choisie", "manual"))),
              Field("PassivePortStart", "Premier port passif", "int", lo=1025, hi=65535,
                    needs=("EnableFTP", "PassiveFTPPortType"),
                    enabled_if=(("PassiveFTPPortType", "2"),)),
              Field("PassivePortEnd", "Dernier port passif", "int", lo=1025, hi=65535,
                    needs=("EnableFTP", "PassiveFTPPortType"),
                    enabled_if=(("PassiveFTPPortType", "2"),)),
              Field("RespondwithexternalIP", "Répondre avec l'adresse externe", hidden=True,
                    needs=("EnableFTP",)),
              Field("Externaladdress", "Adresse externe", "text", hidden=True,
                    needs=("EnableFTP", "RespondwithexternalIP")),
          ], summary="EnableFTP"),
    Panel("ssh", "Telnet et SSH", "Services",
          ("qcli_networkservice --telsshinfo",), "qcli_networkservice --edittelssh", [
              Field("Allowtelnet", "Telnet", needs=("AllowSSH", "sshport", "EnableSFTP"),
                    warn_on="Telnet transmet les mots de passe en clair sur le réseau."),
              Field("telnetport", "Port Telnet", "int", lo=1, hi=65535,
                    needs=("Allowtelnet", "AllowSSH", "sshport", "EnableSFTP")),
              Field("AllowSSH", "SSH", readonly=SSH_NOTE),
              Field("sshport", "Port SSH", "int", readonly=SSH_NOTE),
              Field("EnableSFTP", "SFTP", readonly=SSH_NOTE),
          ], summary="AllowSSH",
          note="Seuls les comptes du groupe administrators peuvent se connecter en SSH."),
    Panel("ntp", "Serveur de temps (NTP)", "Services",
          ("qcli_ntp --getntpinfo",), "qcli_ntp --setntp", [
              Field("NTPservice", "Le NAS sert l'heure aux appareils du réseau"),
              Field("Broadcast", "Diffusion (broadcast)", needs=("NTPservice",)),
              Field("Multicast", "Multicast", hidden=True, needs=("NTPservice",)),
              Field("Multicast_IP", "Adresse multicast", "text", hidden=True,
                    needs=("NTPservice", "Multicast")),
              Field("Manycast", "Manycast", hidden=True, needs=("NTPservice",)),
              Field("Manycast_IP", "Adresse manycast", "text", hidden=True,
                    needs=("NTPservice", "Manycast")),
          ], summary="NTPservice"),
    Panel("corbeille", "Corbeille réseau", "Services",
          ("qcli_networkrecyclebin --recyclebininfo",), "qcli_networkrecyclebin --setrecyclebin", [
              Field("enable", "Corbeille réseau", tokens=ONE_ZERO,
                    help="Sans elle, les fichiers supprimés par SMB, AFP ou File Station "
                         "disparaissent aussitôt, même si le partage a sa corbeille."),
              Field("enable_retentionday", "Vider les fichiers anciens", tokens=ONE_ZERO,
                    needs=("enable",)),
              Field("retentionday", "Conserver", "int", lo=1, hi=9999, unit="jours",
                    needs=("enable", "enable_retentionday")),
              Field("enable_excludefile", "Exclure des extensions", tokens=ONE_ZERO,
                    needs=("enable",)),
              Field("excludefile", "Extensions exclues", "text",
                    needs=("enable", "enable_excludefile"),
                    help="Séparées par des virgules, sans point (tmp, temp)."),
          ], summary="enable"),
    Panel("quota", "Quota des utilisateurs", "Utilisateurs",
          ("qcli_quota --quotainfo",), "qcli_quota --setquota", [
              Field("EnableQuota", "Quota pour tous les utilisateurs"),
              Field("QuotaSize", "Espace par utilisateur", "int", lo=1, hi=2_097_152, unit="Mo",
                    needs=("EnableQuota",)),
          ], summary="EnableQuota"),
    Panel("journal", "Journal des connexions", "Journaux",
          ("qcli_log --systemconnectionlogoptioninfo",), "qcli_log --systemconnectionlogoptionmgmt",
          [Field(p, f"Journaliser les connexions {label}") for p, label in (
              ("SAMBA", "SMB"), ("FTP", "FTP"), ("SSH", "SSH"), ("HTTP", "HTTP (QTS, File Station)"),
              ("TELNET", "Telnet"), ("AFP", "AFP"), ("NFS", "NFS"), ("WebDAV", "WebDAV"),
              ("iSCSI", "iSCSI"), ("RADIUS", "RADIUS"))] + [
              Field("retention", "Conserver les entrées", "choice", read="Retention",
                    choices=(("0", "Sans limite", "any"), ("1", "30 jours", "30"),
                             ("2", "90 jours", "90"), ("3", "180 jours", "180"),
                             ("4", "365 jours", "365")))],
          summary="SAMBA"),
]
PANEL = {p.key: p for p in PANELS}

# Services sans commande QCLI : affichés en lecture seule (getcfg Section Clé).
CFG_SERVICES = [
    ("WebDAV", "QWEB", "Enable_WebDAV"),
    ("Serveur web", "QWEB", "Enable"),
    ("SNMP", "SNMP", "Server Enable"),
    ("Découverte UPnP", "UPnP Service", "Enable"),
    ("Découverte Bonjour", "Bonjour Service", "Enable"),
    ("HTTPS imposé pour QTS", "System", "Force SSL"),
]


# ---- Lecture et écriture ----

def read_panel(qcli, panel: Panel) -> dict:
    """Valeurs typées du panneau {clé: valeur}."""
    raw, sources = {}, {f.source for f in panel.fields}
    for cmd in panel.read:
        out = qcli.run(cmd, check=False)
        rows = parse_table(out)
        # Tableau (en-tête de noms de champs, une ligne de valeurs) ou « clé valeur » :
        # l'en-tête d'un tableau nomme au moins deux champs du panneau.
        header = set(rows[0]) if rows else set()
        parsed = rows[0] if len(header & sources) >= 2 else parse_kv(out)
        for k, v in parsed.items():
            raw.setdefault(k, v)
    # absent de la sortie : None (affiché « — », non modifiable, jamais renvoyé)
    return {f.key: f.value(raw[f.source]) if f.source in raw else None for f in panel.fields}


def _sendable(f: Field, value, changed: bool):
    """Jeton à envoyer, ou None pour laisser QCLI tel quel (valeur lue inconnue, liste de
    fuseaux non chargée, texte vide)."""
    if value is None and not changed:
        return None
    if f.kind == "choice" and not changed:
        if not f.choices or value not in {c[0] for c in f.choices}:
            return None
    if f.kind == "text" and not changed and value in ("", None):
        return None
    return f.token(value)


def changes(panel: Panel, current: dict, wanted: dict) -> list[str]:
    """Commandes QCLI (sans sid) qui font passer de `current` à `wanted` : chaque commande
    touchée reçoit tous ses paramètres actifs (écriture complète, voir l'en-tête)."""
    wanted = {**current, **wanted}
    changed = {f.key for f in panel.fields
               if not f.readonly and wanted.get(f.key) != current.get(f.key)}
    command = {f.key: f.write or panel.write for f in panel.fields}
    keys = [f.key for f in panel.fields]
    cmds = []
    for cmd in dict.fromkeys(command[k] for k in keys if k in changed):
        params: dict[str, str] = {}
        for f in panel.fields:
            if command[f.key] != cmd or f.readonly:
                continue
            if (f.needs or f.enabled_if) and not panel.active(f, wanted):
                continue                # champ sans objet : jamais envoyé
            token = _sendable(f, wanted.get(f.key), f.key in changed)
            if token is None:
                continue
            params[f.key] = token
            for need in f.needs:
                nf = panel.field(need)
                if (nf.needs or nf.enabled_if) and not panel.active(nf, wanted):
                    continue
                need_token = _sendable(nf, wanted.get(need), need in changed)
                if need_token is not None:
                    params.setdefault(need, need_token)
        if not params:
            continue                    # seul un champ sans objet a changé
        # les interrupteurs d'abord : QCLI lit les options dépendantes après eux
        order = sorted(params, key=keys.index)
        cmds.append(cmd + " " + " ".join(shlex.quote(f"{k}={params[k]}") for k in order))
    return cmds


def apply_panel(ssh, panel: Panel, current: dict, wanted: dict) -> list[str]:
    cmds = changes(panel, current, wanted)
    if cmds:
        with QcliSession(ssh) as qcli:
            for cmd in cmds:
                qcli.run(cmd)
    return cmds


def read_panels(ssh, keys=None) -> dict:
    """{clé: valeurs ou Exception} en une seule session QCLI."""
    out = {}
    with QcliSession(ssh) as qcli:
        for panel in PANELS:
            if keys and panel.key not in keys:
                continue
            try:
                out[panel.key] = read_panel(qcli, panel)
            except QtsError as e:
                out[panel.key] = e
    return out


def timezones(ssh) -> tuple:
    """Choix de fuseaux ((index, libellé), …) lus sur le NAS."""
    with QcliSession(ssh) as qcli:
        out = qcli.run("qcli_timezone --timezonelist", check=False)
    return tuple((r["timezone"], r["Name"]) for r in parse_table(out, "timezone")
                 if r.get("timezone", "").isdigit())


def cfg_services(ssh) -> list[tuple[str, bool]]:
    from .system import multi_run
    outs = multi_run(ssh, [f"getcfg {shlex.quote(sec)} {shlex.quote(key)}"
                           for _label, sec, key in CFG_SERVICES])
    return [(label, is_on(out)) for (label, _s, _k), out in zip(CFG_SERVICES, outs, strict=True)]


def system_info(ssh) -> dict:
    with QcliSession(ssh) as qcli:
        info = parse_kv(qcli.run("qcli_systemstatus --systeminfo", check=False))
        info.update(parse_kv(qcli.run("qcli_firmwareupdate --firmwareinfo", check=False)))
    return info


def check_firmware(ssh) -> dict:
    with QcliSession(ssh) as qcli:
        return parse_kv(qcli.run("qcli_firmwareupdate --checkupdate", check=False, timeout=180))


def empty_recycle_bins(ssh):
    with QcliSession(ssh) as qcli:
        qcli.run("qcli_networkrecyclebin --emptyrecyclebin", timeout=600)


# ---- Planification de l'alimentation ----

SCHEDULE_ACTIONS = {"1": "Arrêter", "2": "Redémarrer", "3": "Démarrer"}
SCHEDULE_DAYS = {"1": "En semaine", "2": "Le week-end", "3": "Tous les jours", "4": "Le lundi",
                 "5": "Le mardi", "6": "Le mercredi", "7": "Le jeudi", "8": "Le vendredi",
                 "9": "Le samedi", "10": "Le dimanche"}


def power_schedule(ssh) -> list[dict]:
    with QcliSession(ssh) as qcli:
        out = qcli.run("qcli_power --powerinfo", check=False)
    return parse_table(out.split("Power Schedule:", 1)[-1], "ActionNumber")


def _schedule_word(value: str, table: dict) -> str:
    """Le NAS peut renvoyer le numéro ou le mot anglais : on revient au numéro."""
    if value in table:
        return value
    english = {"shutdown": "1", "restart": "2", "turn on the server": "3", "turn on": "3",
               "weekday": "1", "weekend": "2", "daily": "3", "monday": "4", "tuesday": "5",
               "wednesday": "6", "thursday": "7", "friday": "8", "saturday": "9", "sunday": "10"}
    return english.get(value.strip().lower().replace("_", " "), value)   # « Turn_on_the_server »


def add_power_action(ssh, action: str, day: str, hour: int, minute: int):
    if action not in SCHEDULE_ACTIONS or day not in SCHEDULE_DAYS:
        raise QtsError("Action ou jour inconnu.")
    with QcliSession(ssh) as qcli:
        qcli.run(f"qcli_power --powerschedule enableschedule=yes action=1 ActionType={action} "
                 f"DaySchedule={day} Hour={int(hour)} Min={int(minute)}")


def remove_power_actions(ssh, numbers: list[str]):
    ids = ",".join(str(int(n)) for n in numbers)
    with QcliSession(ssh) as qcli:
        qcli.run(f"qcli_power --powerschedule enableschedule=yes action=2 ActionNumber={ids}")


# ---- Journaux ----

LOG_TYPES = {"0": "Tous", "1": "Information", "2": "Avertissement", "3": "Erreur"}


def event_log(ssh, kind: str = "0", count: int = 200, connections: bool = False) -> tuple:
    """(entrées, total) du journal système ou du journal des connexions."""
    opt = "--systemconnectionloglist" if connections else "--systemeventloglist"
    with QcliSession(ssh) as qcli:
        out = qcli.run(f"qcli_log {opt} type={int(kind)} upper={int(count)}",
                       check=False, timeout=120)
    m = re.search(r"^Total (\d+)", out, re.M)
    return parse_table(out, "type"), int(m.group(1)) if m else 0


def online_users(ssh) -> list[dict]:
    with QcliSession(ssh) as qcli:
        out = qcli.run("qcli_log --onlineuser", check=False)
    return parse_table(out, "pid")


# ---- Utilisateurs et groupes ----

APP_PRIVILEGES = [("SAMBA", "SMB (Windows, macOS)"), ("FTP", "FTP"), ("WFM", "File Station"),
                  ("WEBDAV", "WebDAV"), ("AFP", "AFP"), ("DOWNLOAD_STATION", "Download Station"),
                  ("Qsync", "Qsync")]
PROTECTED_GROUPS = {"administrators", "everyone"}
PROTECTED_USERS = {"admin", "guest"}
PASSWORD_MAX = 16


# QTS refuse ces caractères dans un nom d'utilisateur (« Illegal name… ») ; un nom de
# groupe accepte le tiret.
NEW_USER_RE = re.compile(r"""^[^\s\-@#+=/\\:|*?<>;\[\]%,`'"]{1,32}$""")
NEW_GROUP_RE = re.compile(r"""^[^\s@#+=/\\:|*?<>;\[\]%,`'"]{1,128}$""")
FORBIDDEN = "@ # + = / \\ : | * ? < > ; [ ] % , ` ' \""


def _new_name(name: str, pattern, what: str) -> str:
    name = name.strip()
    if not pattern.match(name):
        dash = " ni tiret" if what == "compte" else ""
        raise QtsError(f"Nom de {what} invalide : « {name} ». Sans espace{dash} ni {FORBIDDEN}.")
    return name


def _account(name: str) -> str:
    name = name.strip()
    if not ACCOUNT_RE.match(name) or name.startswith("-"):
        raise QtsError(f"Nom de compte invalide : « {name} ».")
    return name


def _q(key: str, value) -> str:
    return shlex.quote(f"{key}={value}")


def list_users(ssh) -> dict:
    """{'users': […], 'groups': […], 'home': bool} ; chaque utilisateur porte ses groupes."""
    with QcliSession(ssh) as qcli:
        out = qcli.run("qcli_users --userlist upper=4096", check=False)
        users = parse_table(out, "username")
        home = is_on(parse_kv(out).get("home_folder_enable", "0"))
        groups = parse_table(qcli.run("qcli_usergroups --usergrouplist upper=4096",
                                      check=False), "groupname")
        members = {}
        for g in groups:
            rows = parse_table(qcli.run(f"qcli_usergroups --groupuserinfo "
                                        f"{_q('groupname', g['groupname'])} upper=4096",
                                        check=False), "username")
            members[g["groupname"]] = sorted(r["username"] for r in rows if r.get("choose") == "1")
    for u in users:
        u["groups"] = sorted(g for g, m in members.items() if u["username"] in m)
        u["enabled"] = is_on(u.get("status", ""))
    for g in groups:
        g["members"] = members.get(g["groupname"], [])
    return {"users": users, "groups": groups, "home": home}


def user_privileges(ssh, user: str) -> dict:
    with QcliSession(ssh) as qcli:
        kv = parse_kv(qcli.run(f"qcli_users --appprivilegeinfo {_q('username', _account(user))}",
                               check=False))
    # valeur vide : application absente du NAS (Qsync…), privilège non modifiable par QCLI
    return {key: kv[key] == "1" for key, _label in APP_PRIVILEGES if kv.get(key) in ("0", "1")}


def check_password(password: str) -> None:
    """QCLI refuse au-delà de 16 caractères (« Password only can have 0-16 characters »)."""
    if not password:
        raise QtsError("Mot de passe requis.")
    if "\n" in password:
        raise QtsError("Le mot de passe ne peut pas contenir de retour à la ligne.")
    if len(password) > PASSWORD_MAX:
        raise QtsError(f"QCLI limite le mot de passe à {PASSWORD_MAX} caractères ; pour un mot "
                       "de passe plus long, utilisez l'interface de QTS.")


def add_user(ssh, name: str, password: str, description: str = "", groups=(),
             email: str = "") -> None:
    name = _new_name(name, NEW_USER_RE, "compte")
    check_password(password)
    params =" ".join(_q(k, v) for k, v in (("description", description), ("email", email),
                                            ("groupname", ",".join(groups))) if v)
    with QcliSession(ssh) as qcli:
        qcli.run(f'read -r P; qcli_users --adduser {_q("username", name)} password="$P" '
                 f'passwordVerify="$P" {params}'.rstrip(), stdin_data=password + "\n")


def set_password(ssh, name: str, password: str) -> None:
    name = _account(name)
    if name == "admin":
        raise QtsError("Le mot de passe du compte admin se change dans QTS (il exige l'ancien).")
    check_password(password)
    with QcliSession(ssh) as qcli:
        qcli.run(f'read -r P; qcli_users --changepassword {_q("username", name)} '
                 f'password="$P" passwordVerify="$P"', stdin_data=password + "\n")


PROFILE_KEYS = ("status", "email", "phone_number", "description")


def edit_user(ssh, name: str, enabled: bool | None = None, description: str | None = None,
              email: str | None = None) -> str:
    """Profil d'un compte. `--edituserprofile` réécrit les champs qu'on ne lui donne pas
    (constaté : changer la description a réactivé un compte désactivé) : on relit le profil
    et on renvoie tous ses champs."""
    name = _account(name)
    if enabled is False and name == getattr(ssh, "username", ""):
        raise QtsError("Impossible de désactiver le compte utilisé par l'application.")
    with QcliSession(ssh) as qcli:
        profile = parse_kv(qcli.run(f"qcli_users --userprofileinfo {_q('username', name)}",
                                    check=False))
        if profile.get("username") != name:
            raise QtsError(f"Compte « {name} » introuvable.")
        values = {k: "" if profile.get(k, "") in EMPTY else profile[k] for k in PROFILE_KEYS}
        if enabled is not None:
            values["status"] = "Enabled" if enabled else "Disabled"
        if description is not None:
            values["description"] = description
        if email is not None:
            values["email"] = email
        cmd = (f"qcli_users --edituserprofile {_q('username', name)} type=0 "
               + " ".join(_q(k, v) for k, v in values.items() if v or k == "description"))
        qcli.run(cmd)
    return cmd


def set_user_groups(ssh, name: str, add=(), remove=()) -> None:
    name = _account(name)
    if name == getattr(ssh, "username", "") and "administrators" in remove:
        raise QtsError("Le compte utilisé par l'application doit rester administrateur.")
    parts = [_q("select_group", ",".join(map(_account, add)))] if add else []
    parts += [_q("unselect_group", ",".join(map(_account, remove)))] if remove else []
    if parts:
        with QcliSession(ssh) as qcli:
            qcli.run(f"qcli_users --editusergroup {_q('username', name)} " + " ".join(parts))


def set_app_privileges(ssh, name: str, wanted: dict, current: dict) -> list[str]:
    name = _account(name)
    if all(current.get(k) == v for k, v in wanted.items()):
        return []
    # tous les privilèges connus (écriture complète, comme le reste de QCLI)
    cmd = f"qcli_users --editappprivilege {_q('username', name)} " + " ".join(
        _q(k, 1 if v else 0) for k, v in {**current, **wanted}.items())
    with QcliSession(ssh) as qcli:
        qcli.run(cmd)
    return [cmd]


def delete_users(ssh, names: list[str], delete_home: bool = False) -> None:
    names = [_account(n) for n in names]
    me = getattr(ssh, "username", "")
    if blocked := [n for n in names if n in PROTECTED_USERS or n == me]:
        raise QtsError(f"Compte non supprimable : {', '.join(blocked)}.")
    with QcliSession(ssh) as qcli:
        qcli.run(f"qcli_users --deleteuser {_q('username', ','.join(names))} "
                 f"delete_homefolder={'true' if delete_home else 'false'}", timeout=600)


def add_group(ssh, name: str, members=()) -> None:
    name = _new_name(name, NEW_GROUP_RE, "groupe")
    extra = f" {_q('username', ','.join(map(_account, members)))}" if members else ""
    with QcliSession(ssh) as qcli:
        qcli.run(f"qcli_usergroups --addusergroup {_q('groupname', name)}{extra}")


def set_group_members(ssh, name: str, add=(), remove=()) -> None:
    name = _account(name)
    me = getattr(ssh, "username", "")
    if name == "administrators" and me in remove:
        raise QtsError("Le compte utilisé par l'application doit rester administrateur.")
    parts = [_q("select_user", ",".join(map(_account, add)))] if add else []
    parts += [_q("unselect_user", ",".join(map(_account, remove)))] if remove else []
    if parts:
        with QcliSession(ssh) as qcli:
            qcli.run(f"qcli_usergroups --editgroupuser {_q('groupname', name)} " + " ".join(parts))


def delete_groups(ssh, names: list[str]) -> None:
    names = [_account(n) for n in names]
    if blocked := [n for n in names if n in PROTECTED_GROUPS]:
        raise QtsError(f"Groupe non supprimable : {', '.join(blocked)}.")
    with QcliSession(ssh) as qcli:
        qcli.run(f"qcli_usergroups --deleteusergroup {_q('groupname', ','.join(names))}")


# ---- Applications livrées avec QTS ----

SYSTEM_APPS = {
    # QPKG: (rôle, ce que son arrêt coupe — vide si sans conséquence pour les accès)
    "Samba": ("Partage Windows et macOS (SMB)", "l'accès SMB aux partages"),
    "QuFTP": ("Serveur FTP et FTPS", "l'accès FTP"),
    "FileStation5": ("Gestionnaire de fichiers web (ancienne version)", ""),
    "FileStation6": ("Gestionnaire de fichiers web et accès Qfile", "File Station et Qfile"),
    "netmgr": ("Réseau, adresses IP, DHCP, VLAN", "la configuration réseau dans QTS"),
    "QuLog": ("Journaux système et de connexion", "la consultation des journaux"),
    "NotificationCenter": ("Alertes par courriel, SMS et notifications", "les alertes"),
    "ResourceMonitor": ("Supervision du processeur, de la mémoire et des disques", ""),
    "HybridBackup": ("Sauvegarde, restauration et synchronisation", "les tâches de sauvegarde"),
    "MalwareRemover": ("Recherche de logiciels malveillants", "les analyses planifiées"),
    "SecurityCounselor": ("Conseiller de sécurité (Security Center)", "les analyses de sécurité"),
    "QcloudSSLCertificate": ("Certificats SSL (Let's Encrypt)", "le renouvellement des certificats"),
    "MyCloudNas": ("Accès à distance myQNAPcloud", "l'accès à distance par myQNAPcloud"),
    "CloudLink": ("Relais myQNAPcloud Link", "l'accès à distance par relais"),
    "LicenseCenter": ("Licences des applications", "l'activation des licences"),
    "MultimediaConsole": ("Indexation et miniatures multimédias", "l'indexation multimédia"),
    "helpdesk": ("Diagnostic et assistance QNAP", ""),
    "SSDLaboratory": ("Tests de SSD (SSD Profiling Tool)", ""),
    "QDMS": ("Diffusion DLNA (Media Streaming Add-on)", "la diffusion DLNA"),
    "qufirewall": ("Pare-feu QTS", "le filtrage des connexions"),
    "Qcenter-Agent": ("Agent de supervision Q'center", ""),
}
