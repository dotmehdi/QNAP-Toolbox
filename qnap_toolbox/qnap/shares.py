"""Dossiers partagés QTS : lecture des droits, droits effectifs par protocole, gestion.

Sources (vérifiées sur QTS 5.2) :
- `/etc/config/smb.conf` : un bloc par partage (`path`, `read list`, `write list`,
  `invalid users`, `recycle bin`…), groupes notés `@"nom"` ; réglages Samba globaux
  (`follow symlinks`, `wide links`) ;
- `/etc/config/nas_priv2.db` (SQLite) : privilèges applicatifs. `app_list(app_name,
  local)` + une table par application listant des comptes ; `local = 0` → la table est
  une liste de **refus**, `local = 1` → une liste d'**autorisation**. Les membres du
  groupe administrators ne sont jamais restreints ;
- `/etc/config/proftpd.conf` (QuFTP) : `ShowSymlinks` ;
- **écriture** exclusivement par l'outil officiel `qcli_sharedfolder` (QTS garde alors
  Samba, QuFTP et File Station cohérents), dans une session `qcli` ouverte avec le mot de
  passe du compte, transmis par l'entrée standard.
"""

import json
import os
import posixpath
import re
import shlex
import sqlite3
import tempfile
from dataclasses import dataclass, field

from .files import share_of

SMB_CONF = "/etc/config/smb.conf"
PRIV_DB = "/etc/config/nas_priv2.db"
PROFTPD_CONF = "/etc/config/proftpd.conf"
FTP_USER_RULES = "/etc/config/ftp_local_user_list.json"

# Protocoles présentés : (clé, libellé, table de privilèges applicatifs)
PROTOCOLS = [
    ("smb", "SMB (Windows, macOS)", "samba"),
    ("ftp", "FTP (QuFTP)", "ftp"),
    ("filestation", "File Station / Qfile", "filestation"),
    ("webdav", "WebDAV", "webserver"),
]

ACCESS_LABEL = {"rw": "Lecture/écriture", "ro": "Lecture seule", "wo": "Écriture seule",
                "deny": "Refusé", "none": "Aucun accès", "off": "Service désactivé",
                "app": "Application refusée"}
ACCESS_TONE = {"rw": "ok", "ro": "accent", "wo": "warn", "deny": "error", "none": "neutral",
               "off": "neutral", "app": "error"}

NAME_RE = re.compile(r'^[^"+=/\\:|*?<>;\[\]%,`\']{1,64}$')
ACCOUNT_RE = re.compile(r"^[A-Za-z0-9_.@\- ]{1,64}$")


class ShareError(Exception):
    pass


@dataclass
class Share:
    name: str
    path: str = ""
    comment: str = ""
    browsable: bool = True
    recycle: bool = False
    recycle_admin_only: bool = False
    ftp_write_only: bool = False
    read: list = field(default_factory=list)       # « nom » ou « @groupe »
    write: list = field(default_factory=list)
    deny: list = field(default_factory=list)
    options: dict = field(default_factory=dict)    # toutes les clés du bloc

    @property
    def guest_access(self) -> str:
        """Accès du compte invité : rw, ro, deny ou none. `public = yes` figure dans
        smb.conf même quand l'accès invité est refusé : il ne l'indique pas."""
        return share_access(self, "guest", {"guest"})


def parse_principals(value: str) -> list[str]:
    """'@"everyone","carol"' → ['@everyone', 'carol']."""
    out = []
    for raw in re.findall(r'@?"[^"]*"|[^,\s]+', value or ""):
        raw = raw.strip()
        group = raw.startswith("@")
        name = raw.lstrip("@").strip('"')
        if name:
            out.append(("@" if group else "") + name)
    return out


def _yes(value: str) -> bool:
    return value.strip().lower() in ("yes", "true", "1")


def parse_smb_conf(text: str) -> tuple[dict, list[Share]]:
    """(réglages globaux, partages) de smb.conf."""
    glob, shares, current = {}, [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        m = re.match(r"^\[(.+)\]$", line)
        if m:
            name = m.group(1)
            if name.lower() == "global":
                current = glob
            elif name.lower() in ("printers", "homes", "print$"):
                current = None
            else:
                share = Share(name)
                shares.append(share)
                current = share.options
            continue
        if current is not None and "=" in line:
            key, _, value = line.partition("=")
            current[key.strip().lower()] = value.strip()
    for s in shares:
        o = s.options
        s.path = o.get("path", "")
        s.comment = o.get("comment", "")
        s.browsable = _yes(o.get("browsable", o.get("browseable", "yes")))
        s.recycle = _yes(o.get("recycle bin", "no"))
        s.recycle_admin_only = _yes(o.get("recycle bin administrators only", "no"))
        s.ftp_write_only = _yes(o.get("ftp write only", "no"))
        s.read = parse_principals(o.get("read list", ""))
        s.write = parse_principals(o.get("write list", ""))
        s.deny = parse_principals(o.get("invalid users", ""))
    return glob, shares


def share_map(shares: list[Share], recycle_enabled: bool = True) -> dict:
    """Forme attendue par `files.RemoteFS.shares`. Sans la corbeille réseau globale de QTS
    (`[Network Recycle Bin] Enable`), aucun partage n'a de corbeille : QTS n'y range rien
    et ne purge pas @Recycle."""
    return {s.name: {"path": s.path, "recycle": s.recycle and recycle_enabled}
            for s in shares}


# ---------------------------------------------------------------------------
# Comptes
# ---------------------------------------------------------------------------

@dataclass
class Accounts:
    users: dict          # nom → ensemble des groupes
    groups: list

    def is_admin(self, user: str) -> bool:
        return user == "admin" or "administrators" in self.users.get(user, ())


def parse_accounts(passwd: str, group: str) -> Accounts:
    """Comptes réels (admin et uid ≥ 1000 hors guest) et leurs groupes."""
    users = {}
    for line in passwd.splitlines():
        parts = line.split(":")
        if len(parts) < 3 or not parts[2].isdigit():
            continue
        name, uid = parts[0], int(parts[2])
        if (uid == 0 and name == "admin") or (1000 <= uid < 65534):
            users[name] = {"everyone"}
    groups = []
    for line in group.splitlines():
        parts = line.split(":")
        if len(parts) < 4:
            continue
        gname = parts[0]
        groups.append(gname)
        for member in filter(None, parts[3].split(",")):
            if member in users:
                users[member].add(gname)
    return Accounts(users, groups)


def share_access(share: Share, user: str, groups) -> str:
    """Droit d'un compte sur un partage, selon la priorité de QTS :
    refus > lecture/écriture > lecture seule."""
    principals = {user} | {f"@{g}" for g in groups}
    if principals & set(share.deny):
        return "deny"
    if principals & set(share.write):
        return "rw"
    if principals & set(share.read):
        return "ro"
    return "none"


# ---------------------------------------------------------------------------
# Privilèges applicatifs et services
# ---------------------------------------------------------------------------

def parse_app_privileges(db_path: str) -> dict:
    """{application: ("deny" | "allow", {comptes})} depuis une copie de nas_priv2.db."""
    out = {}
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        for app, local in con.execute("select app_name, local from app_list"):
            if app not in tables:
                continue
            names = {r[0] for r in con.execute(f'select name from "{app}"')}  # nosec B608 # nom issu de sqlite_master
            out[app] = ("allow" if local else "deny", names)
    finally:
        con.close()
    return out


def app_allowed(privileges: dict, app: str, user: str, accounts: Accounts) -> bool:
    if accounts.is_admin(user) or app not in privileges:
        return True
    mode, names = privileges[app]
    return (user in names) if mode == "allow" else (user not in names)


def protocol_access(share: Share, user: str, accounts: Accounts, services: dict,
                    privileges: dict) -> dict:
    """Droit effectif par protocole : {clé: code de ACCESS_LABEL}."""
    base = share_access(share, user, accounts.users.get(user, {"everyone"}))
    out = {}
    for key, _label, app in PROTOCOLS:
        if not services.get(key, False):
            out[key] = "off"
        elif base in ("deny", "none"):
            out[key] = base
        elif not app_allowed(privileges, app, user, accounts):
            out[key] = "app"
        elif key == "ftp" and share.ftp_write_only and base == "rw":
            out[key] = "wo"
        else:
            out[key] = base
    return out


# ---------------------------------------------------------------------------
# Liens symboliques : visibilité par protocole
# ---------------------------------------------------------------------------

def symlink_visibility(link: str, target: str, shares: list[Share], smb_global: dict,
                       services: dict, ftp_show_symlinks: bool) -> list[tuple]:
    """[(protocole, visible : True | False | None, explication)] pour un lien `link`
    pointant vers `target` (None = non déterminable automatiquement)."""
    by_name = share_map(shares)
    link_share = share_of(link, by_name)
    target_share = share_of(target, by_name)
    rows = []

    if not services.get("smb"):
        rows.append(("SMB", False, "Le service SMB est désactivé."))
    elif not link_share:
        rows.append(("SMB", False, "Le lien n'est dans aucun dossier partagé."))
    else:
        opts = next(s.options for s in shares if s.name == link_share[0])
        follow = _yes(opts.get("follow symlinks", smb_global.get("follow symlinks", "yes")))
        wide = _yes(opts.get("wide links", smb_global.get("wide links", "no")))
        same = target_share and target_share[0] == link_share[0]
        if not follow:
            rows.append(("SMB", False, "Samba ne suit pas les liens (follow symlinks = no)."))
        elif not same and not wide:
            rows.append(("SMB", False, "La cible est hors du partage et Samba l'interdit "
                                       "(wide links = no)."))
        else:
            rows.append(("SMB", True, "Samba suit le lien" + (
                "" if same else " vers un autre partage (wide links = yes)")
                + " ; l'accès dépend des droits sur la cible."))

    if not services.get("ftp"):
        rows.append(("FTP", False, "Le service FTP (QuFTP) est désactivé."))
    elif not ftp_show_symlinks:
        rows.append(("FTP", False, "QuFTP masque les liens symboliques (ShowSymlinks off)."))
    else:
        rows.append(("FTP", None, "Affiché, mais un chemin absolu est relatif à la racine "
                                  "FTP (/share) : vérifiez que la cible s'ouvre."))

    if not services.get("filestation"):
        rows.append(("File Station / Qfile", False, "File Station est désactivé."))
    elif not link_share:
        rows.append(("File Station / Qfile", False, "Le lien n'est dans aucun dossier partagé."))
    else:
        rows.append(("File Station / Qfile", None,
                     "Non déterminable automatiquement : ouvrez le dossier dans File Station "
                     "pour vérifier."))
    if target_share is None:
        rows.append(("Cible", None, "La cible n'est dans aucun dossier partagé : seuls les "
                                    "comptes ayant les droits Unix sur ce chemin y accèdent."))
    return rows


# ---------------------------------------------------------------------------
# Lecture groupée depuis le NAS
# ---------------------------------------------------------------------------

@dataclass
class ShareState:
    smb_global: dict
    shares: list
    accounts: Accounts
    services: dict
    privileges: dict
    ftp_show_symlinks: bool
    ftp_user_rules: dict
    recycle_enabled: bool = True        # corbeille réseau globale de QTS


def _getcfg(ssh, section, key, file):
    return ssh.run(f"getcfg {shlex.quote(section)} {shlex.quote(key)} -f {file}",
                   timeout=15).out.strip()


def load_state(ssh) -> ShareState:
    smb = ssh.run_root(f"cat {SMB_CONF}", timeout=30)
    if not smb.ok:
        raise ShareError("Lecture de smb.conf impossible.")
    glob, shares = parse_smb_conf(smb.out)
    accounts = parse_accounts(ssh.run("cat /etc/passwd", timeout=15).out,
                              ssh.run("cat /etc/group", timeout=15).out)
    services = {
        "smb": _getcfg(ssh, "Samba", "Enable", "/etc/config/uLinux.conf").upper() != "FALSE",
        "ftp": _getcfg(ssh, "QuFTP", "Enable", "/etc/config/qpkg.conf").upper() == "TRUE"
        or _getcfg(ssh, "FTP", "Enable", "/etc/config/uLinux.conf").upper() == "TRUE"
        and _getcfg(ssh, "FTP", "DisabledByQPKG", "/etc/config/uLinux.conf").upper() != "TRUE",
        "filestation": any(_getcfg(ssh, app, "Enable", "/etc/config/qpkg.conf").upper() == "TRUE"
                           for app in ("FileStation5", "FileStation6")),
        # WebDAV : clé Enable_WebDAV de la section QWEB (constaté sur QTS 5.2)
        "webdav": _getcfg(ssh, "QWEB", "Enable_WebDAV", "/etc/config/uLinux.conf") in ("1", "TRUE"),
    }
    ftp_conf = ssh.run_root(f"grep -i '^ShowSymlinks' {PROFTPD_CONF}", timeout=15).out
    try:
        rules = json.loads(ssh.run_root(f"cat {FTP_USER_RULES}", timeout=15).out or "{}")
    except ValueError:
        rules = {}
    recycle = _getcfg(ssh, "Network Recycle Bin", "Enable", "/etc/config/uLinux.conf")
    return ShareState(glob, shares, accounts, services, read_privileges(ssh),
                      "on" in ftp_conf.lower(), rules, recycle.upper() != "FALSE")


def read_privileges(ssh) -> dict:
    """Rapatrie une copie de nas_priv2.db (pas de sqlite3 sur le NAS) et la lit."""
    # Nom imprévisible (mktemp, mode 600) remis au compte connecté : ni lisible par les
    # autres comptes du NAS, ni détournable par un lien symbolique posé à l'avance.
    res = ssh.run_root(f't=$(mktemp /tmp/.qtb-priv.XXXXXX) && cp {PRIV_DB} "$t" && '
                       f'chown {shlex.quote(ssh.username or "root")} "$t" && echo "$t"',
                       timeout=20)
    tmp_remote = res.out.strip()
    if not res.ok or not re.fullmatch(r"/tmp/\.qtb-priv\.\w+", tmp_remote):  # nosec B108 : contrôle du nom donné par mktemp
        return {}
    fd, local = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        sftp = ssh.sftp()
        try:
            sftp.get(tmp_remote, local)
        finally:
            sftp.close()
        return parse_app_privileges(local)
    except (OSError, sqlite3.Error):
        return {}
    finally:
        ssh.run_root(f"rm -f -- {tmp_remote}", timeout=15)
        try:
            os.remove(local)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Écriture par qcli_sharedfolder
# ---------------------------------------------------------------------------

class QcliSession:
    """Session QCLI (`with QcliSession(ssh) as qcli: qcli.run("qcli_sharedfolder -f …")`)."""

    def __init__(self, ssh):
        self.ssh = ssh
        self.sid = ""

    def __enter__(self):
        user = getattr(self.ssh, "username", "")
        res = self.ssh.run_root(
            f'read -r P; qcli -l user={shlex.quote(user)} pw="$P" saveauthsid=no 2>&1',
            timeout=60, feed_password=True)
        m = re.search(r"sid is\s+(\w+)", res.out)
        if not m:
            raise ShareError("Connexion à QCLI refusée : la gestion des partages exige le mot "
                             "de passe d'un compte administrateur (pas une clé SSH seule).")
        self.sid = m.group(1)
        return self

    def run(self, command: str, timeout: float = 120, check: bool = True,
            stdin_data: str = "") -> str:
        """`check=False` pour les lectures dont le contenu peut citer « failed »
        (journaux, descriptions) : seul le code de retour compte alors."""
        res = self.ssh.run_root(f"{command} sid={self.sid} 2>&1", timeout=timeout,
                                stdin_data=stdin_data)
        out = res.out.strip()
        if res.rc != 0 or check and re.search(r"(?i)\b(error|fail(ed)?|lost|invalid|not exist|illegal|cannot|"
                                              r"not allowed|already exist|unrecognized|"
                                              r"please check|permission denied)\b", out):
            raise ShareError(out.splitlines()[-1] if out else f"code de retour {res.rc}")
        return out

    def __exit__(self, *exc):
        if self.sid:
            self.ssh.run_root(f"qcli -lo sid={self.sid} >/dev/null 2>&1", timeout=30)
        return False


def _kv(**params) -> str:
    return " ".join(shlex.quote(f"{k}={v}") for k, v in params.items() if v not in (None, ""))


def validate_name(name: str) -> str:
    name = name.strip()
    if not NAME_RE.match(name) or name.startswith("."):
        raise ShareError("Nom invalide : 1 à 64 caractères, sans \" + = / \\ : | * ? < > ; "
                         "[ ] % , ` ' et sans point initial.")
    return name


def _accounts(names) -> str:
    names = [n for n in names if n]
    for n in names:
        if not ACCOUNT_RE.match(n):
            raise ShareError(f"Nom de compte invalide : « {n} ».")
    return ",".join(names)


def parse_volumes(text: str) -> list[dict]:
    """Sortie de `qcli_volume -i` → [{id, alias, capacity, free, status}].
    Colonnes : volumeID poolID Capacity FreeSize Type FileSystem Thin SSDCache Threshold
    Encrypt Status Alias Staticvolume SystemCache Allocated (tailles en deux mots)."""
    vols = []
    for line in text.splitlines():
        t = line.split()
        if len(t) >= 18 and t[0].isdigit() and t[1].isdigit():
            vols.append({"id": int(t[0]), "capacity": f"{t[2]} {t[3]}", "free": f"{t[4]} {t[5]}",
                         "status": t[13], "alias": " ".join(t[14:-3])})
    return vols


def list_volumes(ssh) -> list[dict]:
    with QcliSession(ssh) as qcli:
        return parse_volumes(qcli.run("qcli_volume -i"))


def parse_permissions(text: str) -> list[dict]:
    """Sortie de `qcli_sharedfolder -u` → [{principal ('@g' ou 'u'), action R|W|I,
    effective}]. Colonnes : groupOruser (1 groupe, 2 utilisateur) action ldap preview
    name grouplist."""
    rows = []
    for line in text.splitlines():
        t = line.split()
        if len(t) >= 6 and t[0] in ("1", "2") and t[1] in ("R", "W", "I"):
            name = " ".join(t[4:-1])
            rows.append({"principal": ("@" if t[0] == "1" else "") + name, "action": t[1],
                         "effective": "" if t[3] == "--" else t[3]})
    return rows


ACTION_KEYS = {"W": ("userrw", "grouprw"), "R": ("userrd", "grouprd"), "I": ("userno", "groupno")}


def _perm_args(perms: dict) -> dict:
    """{principal: R|W|I} → paramètres userrw=…, grouprd=…"""
    buckets: dict[str, list] = {}
    for principal, action in perms.items():
        user_key, group_key = ACTION_KEYS[action]
        key = group_key if principal.startswith("@") else user_key
        buckets.setdefault(key, []).append(principal.lstrip("@"))
    return {k: _accounts(v) for k, v in buckets.items()}


GUEST_CREATE = {"deny": "deny", "ro": "rd_only", "rw": "full"}
GUEST_TYPE = {"deny": "I", "ro": "R", "rw": "W"}


def create_share(ssh, name: str, volume_id: int, comment: str = "", perms: dict | None = None,
                 recycle: bool = True, recycle_admin_only: bool = False, hidden: bool = False,
                 path: str = "", guest: str = "deny") -> str:
    """Crée un partage. L'accès invité est **toujours** explicite : sans `guest=`,
    qcli 5.2 crée le partage ouvert en lecture/écriture aux invités (vérifié sur le NAS,
    contrairement à son aide qui annonce « deny »)."""
    name = validate_name(name)
    params = dict(sharename=name, volumeID=int(volume_id), comment=comment,
                  guest=GUEST_CREATE[guest],
                  hidden=int(hidden), RecycleBinEnable="yes" if recycle else "no")
    if recycle:
        params["RecycleAdministratorsOnly"] = "yes" if recycle_admin_only else "no"
    if path:
        params.update(path_type="manual", path=path)
    perms = perms or {}
    # `-s` n'accepte que des utilisateurs (userrw/userrd/userno) : les groupes sont
    # ajoutés ensuite par `-B`, dans la même session.
    users = {p: a for p, a in perms.items() if not p.startswith("@")}
    groups = {p: a for p, a in perms.items() if p.startswith("@")}
    with QcliSession(ssh) as qcli:
        out = qcli.run(f"qcli_sharedfolder -s {_kv(**params)} {_kv(**_perm_args(users))}",
                       timeout=300)
        if groups:
            out += "\n" + qcli.run(f"qcli_sharedfolder -B {_kv(sharename=name)} "
                                   f"{_kv(**_perm_args(groups))}")
    return out


SHARE_DIR_RE = re.compile(r"^/share/[A-Za-z0-9]+_DATA/[^/]+$")


def delete_share(ssh, name: str, delete_data: bool = False, path: str = "") -> str:
    """Supprime le partage ; avec `delete_data`, efface aussi son dossier `path`.

    `delete_data=yes` de qcli 5.2 laisse le dossier en place (vérifié sur le NAS) :
    l'effacement est donc fait ici, seulement pour un dossier de premier niveau d'un
    volume (/share/CACHEDEVn_DATA/<dossier>) qu'aucun autre partage n'utilise plus."""
    with QcliSession(ssh) as qcli:
        out = qcli.run(f"qcli_sharedfolder -D {_kv(sharename=name)} "
                       f"delete_data={'yes' if delete_data else 'no'}", timeout=3600)
    if delete_data and path:
        path = posixpath.normpath(path)
        if not SHARE_DIR_RE.match(path):
            raise ShareError(f"Partage supprimé, mais « {path} » n'a pas été effacé : "
                             "chemin inattendu.")
        _glob, remaining = parse_smb_conf(ssh.run_root(f"cat {SMB_CONF}", timeout=30).out)
        if any(posixpath.normpath(s.path) == path for s in remaining):
            raise ShareError(f"Partage supprimé, mais « {path} » est encore utilisé par un "
                             "autre partage : il n'a pas été effacé.")
        res = ssh.run_root(f"rm -rf -- {shlex.quote(path)}", timeout=3600)
        if not res.ok:
            raise ShareError(f"Partage supprimé, mais l'effacement de « {path} » a échoué : "
                             f"{(res.err or res.out).strip()}")
        out += f"\nDossier {path} effacé."
    return out


def set_guest_access(ssh, name: str, access: str) -> str:
    """Accès invité d'un partage existant : deny, ro ou rw."""
    with QcliSession(ssh) as qcli:
        return qcli.run(f"qcli_sharedfolder -U {_kv(sharename=name, guesttype=GUEST_TYPE[access])}")


def set_share_properties(ssh, name: str, **props) -> str:
    """Propriétés de `qcli_sharedfolder -e` (new_sharename, comment, hidden, oplocks,
    RecycleBinEnable, RecycleAdministratorsOnly, FTP_writeonly…)."""
    if props.get("new_sharename"):
        props["new_sharename"] = validate_name(props["new_sharename"])
    with QcliSession(ssh) as qcli:
        return qcli.run(f"qcli_sharedfolder -e {_kv(sharename=name, **props)}")


def share_permissions(ssh, name: str) -> list[dict]:
    with QcliSession(ssh) as qcli:
        return parse_permissions(qcli.run(f"qcli_sharedfolder -u {_kv(sharename=name)}"))


def apply_permissions(ssh, name: str, wanted: dict) -> list[str]:
    """Aligne les droits du partage sur `wanted` ({principal: R|W|I}) : ajout (-B),
    modification (-b) et retrait (-M). Renvoie les commandes exécutées (journal)."""
    done = []
    with QcliSession(ssh) as qcli:
        current = {r["principal"]: r["action"]
                   for r in parse_permissions(qcli.run(f"qcli_sharedfolder -u {_kv(sharename=name)}"))}
        removed = [p for p in current if p not in wanted]
        added = {p: a for p, a in wanted.items() if p not in current}
        changed = {p: a for p, a in wanted.items() if p in current and current[p] != a}
        if removed:
            users = _accounts(p for p in removed if not p.startswith("@"))
            groups = _accounts(p.lstrip("@") for p in removed if p.startswith("@"))
            cmd = f"qcli_sharedfolder -M {_kv(sharename=name, user=users, group=groups)}"
            qcli.run(cmd)
            done.append(cmd)
        for flag, subset in (("-B", added), ("-b", changed)):
            if subset:
                cmd = f"qcli_sharedfolder {flag} {_kv(sharename=name, **_perm_args(subset))}"
                qcli.run(cmd)
                done.append(cmd)
    return done


def share_for_path(path: str, shares: list[Share]) -> Share | None:
    found = share_of(posixpath.normpath(path), share_map(shares))
    return next((s for s in shares if found and s.name == found[0]), None)
