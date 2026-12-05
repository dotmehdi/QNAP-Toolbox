"""Explorateur de fichiers : systèmes de fichiers du PC et du NAS, opérations, transferts.

Le NAS est **lu** par SFTP (listes structurées, transferts octet par octet) et **modifié**
par des commandes shell (`mv`, `cp -a`, `rm -rf`, `ln -s`, `chmod`, `chown`) exécutées
avec le compte SSH ou, en mode administrateur, par sudo.

Garde-fous (`is_protected`) : jamais de suppression, de déplacement ni de renommage d'un
volume, d'un dossier partagé, d'un dossier d'applications ou d'un chemin système. Ces
éléments se gèrent dans l'onglet Dossiers partagés ou dans QTS.
"""

import hashlib
import os
import posixpath
import re
import shlex
import shutil
import stat as st
import string
import tarfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

RECYCLE = "@Recycle"
# Locale UTF-8 pour zip, unzip et 7z : sans elle (locale C du shell SSH), les noms
# accentués sont abîmés (« Été » → « #U00c9t#U00e9 »), constaté sur QTS 5.2.
UTF8 = "export LC_ALL=en_US.utf8; "
ARCHIVE_FORMATS = {"zip": ".zip", "tar.gz": ".tar.gz", "7z": ".7z"}
ACL_SPEC_RE = re.compile(r"^(d:)?[ug]:[A-Za-z0-9_.@\- ]{1,64}(:[r-][w-][x-])?$")


def archive_kind(name: str) -> str:
    """zip | tar | 7z, ou "" si le nom n'est pas celui d'une archive prise en charge."""
    low = name.lower()
    if low.endswith(".zip"):
        return "zip"
    if low.endswith((".7z", ".rar")):
        return "7z"
    if low.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
        return "tar"
    return ""


def archive_stem(name: str) -> str:
    """« photos.tar.gz » → « photos »."""
    low = name.lower()
    for ext in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tbz2", ".txz", ".tar", ".zip",
                ".7z", ".rar"):
        if low.endswith(ext):
            return name[:-len(ext)] or name
    return name


class FileOpError(Exception):
    """Échec d'une opération sur les fichiers (message destiné à l'utilisateur)."""


class ProtectedPath(FileOpError):
    pass


class RecycleUnavailable(FileOpError):
    pass


class Cancelled(Exception):
    pass


def q(path: str) -> str:
    return shlex.quote(path)


@dataclass
class Entry:
    name: str
    path: str
    is_dir: bool
    size: int = 0
    mtime: float = 0.0
    mode: int = 0
    owner: str = ""
    group: str = ""
    link: str = ""                  # cible d'un lien symbolique ("" sinon)
    win_hidden: bool = False        # attribut « caché » de Windows

    @property
    def is_link(self) -> bool:
        return bool(self.link)

    @property
    def hidden(self) -> bool:
        return self.name.startswith(".") or self.win_hidden

    @property
    def system(self) -> bool:
        """Dossiers techniques de QTS : @Recycle, .@__thumb, .streams…"""
        return self.name.startswith(("@", ".@")) or self.name == ".streams"

    @property
    def perms(self) -> str:
        return st.filemode(self.mode) if self.mode else ""


def is_protected(path: str) -> bool:
    """Vrai si le chemin du NAS ne doit être ni supprimé, ni déplacé, ni renommé."""
    parts = [p for p in posixpath.normpath(path or "/").split("/") if p]
    if ".qpkg" in parts:                                # dossier des applications
        return len(parts) <= parts.index(".qpkg") + 2
    if not parts or parts[0] != "share":
        return not (len(parts) >= 2 and parts[0] == "tmp")
    if len(parts) >= 2 and (parts[1].endswith("_DATA") or parts[1] in ("external", "homes")):
        return len(parts) <= 3          # /share/CACHEDEV3_DATA/<partage>, /share/homes/<u>
    return len(parts) <= 2              # /share, /share/<partage> (lien vers le partage)


def check_mutable(path: str):
    if is_protected(path):
        raise ProtectedPath(
            f"« {path} » est un volume, un dossier partagé ou un dossier système : il ne "
            "peut pas être supprimé, déplacé ni renommé depuis l'explorateur.")


# ---------------------------------------------------------------------------
# Dossiers partagés et corbeille réseau
# ---------------------------------------------------------------------------

def share_of(path: str, shares: dict) -> tuple[str, str] | None:
    """(nom, racine) du dossier partagé contenant `path`, par son chemin réel
    (/share/CACHEDEV3_DATA/Public) ou par son raccourci (/share/Public)."""
    path = posixpath.normpath(path)
    for name, info in shares.items():
        for root in (info.get("path", ""), f"/share/{name}"):
            if root and (path == root or path.startswith(root.rstrip("/") + "/")):
                return name, root
    return None


def recycle_path(path: str, shares: dict) -> str:
    """Destination dans la corbeille réseau du partage (chemin relatif conservé, comme
    QTS) ; "" si le partage n'a pas de corbeille ou si l'élément y est déjà."""
    found = share_of(path, shares)
    if not found:
        return ""
    name, root = found
    rel = posixpath.relpath(posixpath.normpath(path), root)
    if rel == "." or rel.split("/")[0] == RECYCLE or not shares[name].get("recycle"):
        return ""
    return posixpath.join(root, RECYCLE, rel)


def original_path(path: str, shares: dict) -> str:
    """Emplacement d'origine d'un élément de la corbeille réseau (QTS y conserve le chemin
    relatif au partage) ; "" hors de @Recycle ou pour @Recycle lui-même."""
    found = share_of(path, shares)
    if not found:
        return ""
    _name, root = found
    parts = posixpath.relpath(posixpath.normpath(path), root).split("/")
    if len(parts) < 2 or parts[0] != RECYCLE:
        return ""
    return posixpath.join(root, *parts[1:])


def recycle_dir(path: str, shares: dict) -> str:
    """Dossier @Recycle du partage contenant `path` ("" hors partage)."""
    found = share_of(path, shares)
    return posixpath.join(found[1], RECYCLE) if found else ""


def numbered(path: str, n: int, join=posixpath.join, split=posixpath.split) -> str:
    """« rapport.pdf » → « rapport (2).pdf » ; dossiers : « Photos (2) »."""
    folder, name = split(path)
    stem, ext = os.path.splitext(name)
    if not stem:                        # « .bashrc »
        stem, ext = name, ""
    return join(folder, f"{stem} ({n}){ext}")


def unique_path(fs, path: str) -> str:
    if not fs.exists(path):
        return path
    n = 2
    while fs.exists(numbered(path, n, fs.join, fs.split)):
        n += 1
    return numbered(path, n, fs.join, fs.split)


# ---------------------------------------------------------------------------
# Systèmes de fichiers
# ---------------------------------------------------------------------------

class LocalFS:
    """Fichiers du PC. Le chemin "" est la liste des lecteurs."""

    kind = "local"
    label = "Ce PC"
    admin = False

    @staticmethod
    def join(a: str, *parts: str) -> str:
        return os.path.join(a, *parts)

    @staticmethod
    def split(p: str) -> tuple[str, str]:
        return os.path.split(p)

    @staticmethod
    def parent(p: str) -> str:
        if not p:
            return ""
        path = Path(p)
        return "" if path.parent == path else str(path.parent)

    @staticmethod
    def home() -> str:
        return str(Path.home())

    @staticmethod
    def roots() -> list[str]:
        return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]

    def listdir(self, path: str) -> list[Entry]:
        if not path:
            return [Entry(d, d, True) for d in self.roots()]
        entries = []
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        s = e.stat()
                    except OSError:
                        s = e.stat(follow_symlinks=False)
                    is_dir = e.is_dir()
                    entries.append(Entry(
                        e.name, e.path, is_dir, 0 if is_dir else s.st_size, s.st_mtime,
                        s.st_mode, link=os.readlink(e.path) if e.is_symlink() else "",
                        win_hidden=bool(getattr(s, "st_file_attributes", 0) & 2)))
        except OSError as e:
            raise FileOpError(f"Impossible de lire « {path} » : {e.strerror or e}") from e
        return entries

    def stat(self, path: str) -> Entry:
        s = os.stat(path)
        is_dir = st.S_ISDIR(s.st_mode)
        return Entry(os.path.basename(path.rstrip("\\/")) or path, path, is_dir,
                     0 if is_dir else s.st_size, s.st_mtime, s.st_mode)

    @staticmethod
    def exists(path: str) -> bool:
        return os.path.lexists(path)

    @staticmethod
    def is_dir(path: str) -> bool:
        return os.path.isdir(path)

    @staticmethod
    def _wrap(fn, *args):
        try:
            return fn(*args)
        except OSError as e:
            raise FileOpError(e.strerror or str(e)) from e

    def mkdir(self, path: str):
        self._wrap(os.makedirs, path)

    def makedirs(self, path: str):
        self._wrap(lambda p: os.makedirs(p, exist_ok=True), path)

    def rename(self, src: str, dst: str):
        if self.exists(dst):
            raise FileOpError(f"« {os.path.basename(dst)} » existe déjà.")
        self._wrap(os.rename, src, dst)

    def delete(self, path: str):
        if os.path.isdir(path) and not os.path.islink(path):
            self._wrap(shutil.rmtree, path)
        else:
            self._wrap(os.remove, path)

    def trash(self, path: str):
        from PySide6.QtCore import QFile
        if not QFile.moveToTrash(path):
            raise RecycleUnavailable(f"La corbeille de Windows a refusé « {path} ».")

    def disk_usage(self, path: str) -> int:
        total = 0
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.lstat(os.path.join(root, name)).st_size
                except OSError:
                    pass
        return total

    def search(self, root: str, pattern: str, limit: int = 500) -> list[str]:
        import fnmatch
        found = []
        for folder, dirs, files in os.walk(root):
            for name in dirs + files:
                if fnmatch.fnmatch(name.lower(), pattern.lower()):
                    found.append(os.path.join(folder, name))
                    if len(found) >= limit:
                        return found
        return found

    # ---- Outils ----
    def checksum(self, path: str) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()

    def compress(self, folder: str, names: list[str], archive: str, fmt: str):
        dest = os.path.join(folder, archive)
        if os.path.exists(dest):
            raise FileOpError(f"« {archive} » existe déjà.")
        if fmt == "zip":
            with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
                for name in names:
                    top = os.path.join(folder, name)
                    if os.path.isdir(top):
                        z.write(top, name)              # un dossier vide est conservé
                    for root, dirs, fnames in os.walk(top) if os.path.isdir(top) else \
                            [(folder, [], [name])]:
                        for d in dirs:
                            z.write(os.path.join(root, d), os.path.relpath(
                                os.path.join(root, d), folder))
                        for fn in fnames:
                            full = os.path.join(root, fn)
                            z.write(full, os.path.relpath(full, folder))
        elif fmt == "tar.gz":
            with tarfile.open(dest, "w:gz") as t:
                for name in names:
                    t.add(os.path.join(folder, name), arcname=name)
        else:
            raise FileOpError("Sur le PC, seuls les formats zip et tar.gz sont pris en charge.")

    def extract(self, archive: str, dest: str):
        kind = archive_kind(archive)
        os.makedirs(dest, exist_ok=True)
        if kind == "zip":
            with zipfile.ZipFile(archive) as z:
                z.extractall(dest)   # nosec B202 : zipfile neutralise « .. » et « / »
        elif kind == "tar":
            with tarfile.open(archive) as t:
                t.extractall(dest, filter="data")    # refuse liens et chemins hors de dest
        else:
            raise FileOpError("Sur le PC, seules les archives zip et tar sont prises en "
                              "charge ; extrayez les autres sur le NAS.")


class RemoteFS:
    """Fichiers du NAS (SFTP pour lire, shell pour modifier)."""

    kind = "nas"

    def __init__(self, ssh, admin: bool = False):
        self.ssh = ssh
        self.admin = admin
        self.shares: dict = {}          # nom → {"path", "recycle"}
        self._sftp = None
        self._lock = threading.Lock()

    @property
    def label(self) -> str:
        return "NAS (administrateur)" if self.admin else "NAS"

    join = staticmethod(posixpath.join)
    split = staticmethod(posixpath.split)

    @staticmethod
    def parent(p: str) -> str:
        p = posixpath.normpath(p or "/")
        return "" if p == "/" else posixpath.dirname(p)

    @staticmethod
    def home() -> str:
        return "/share"

    # ---- Lecture (SFTP) ----
    def _client(self):
        if self._sftp is None or self._sftp.sock.closed:
            self._sftp = self.ssh.sftp()
        return self._sftp

    def reset(self):
        with self._lock:
            sftp, self._sftp = self._sftp, None
        if sftp is not None:
            try:
                sftp.close()
            except Exception:
                pass

    def _sftp_call(self, fn, *args):
        with self._lock:
            try:
                return fn(self._client(), *args)
            except OSError as e:
                if isinstance(e, FileNotFoundError) or getattr(e, "errno", None) == 2:
                    raise FileOpError(f"« {args[0]} » n'existe pas.") from e
                if isinstance(e, PermissionError) or getattr(e, "errno", None) == 13:
                    raise FileOpError(f"Accès refusé à « {args[0]} »."
                                      + ("" if self.admin else
                                         " Le mode administrateur peut être nécessaire.")) from e
                self._sftp = None           # canal peut-être cassé : rouvert au prochain appel
                raise FileOpError(f"{args[0]} : {e}") from e

    def listdir(self, path: str) -> list[Entry]:
        path = path or "/"

        def read(sftp, p):
            entries = []
            for a in sftp.listdir_attr(p):
                full = posixpath.join(p, a.filename)
                fields = (a.longname or "").split(None, 8)
                owner, group = (fields[2], fields[3]) if len(fields) >= 4 else ("", "")
                mode = a.st_mode or 0
                link, is_dir = "", st.S_ISDIR(mode)
                if st.S_ISLNK(mode):
                    try:
                        link = sftp.readlink(full) or "?"
                        is_dir = st.S_ISDIR(sftp.stat(full).st_mode)
                    except OSError:
                        link, is_dir = link or "?", False       # lien cassé
                entries.append(Entry(a.filename, full, is_dir,
                                     0 if is_dir else (a.st_size or 0), a.st_mtime or 0,
                                     mode, owner, group, link))
            return entries
        return self._sftp_call(read, path)

    def stat(self, path: str) -> Entry:
        def read(sftp, p):
            a = sftp.stat(p)
            is_dir = st.S_ISDIR(a.st_mode or 0)
            link = ""
            if st.S_ISLNK(sftp.lstat(p).st_mode or 0):
                link = sftp.readlink(p) or "?"
            return Entry(posixpath.basename(p) or p, p, is_dir, 0 if is_dir else a.st_size or 0,
                         a.st_mtime or 0, a.st_mode or 0, str(a.st_uid), str(a.st_gid), link)
        return self._sftp_call(read, path)

    def exists(self, path: str) -> bool:
        try:
            self._sftp_call(lambda sftp, p: sftp.lstat(p), path)
            return True
        except FileOpError:
            return False

    def is_dir(self, path: str) -> bool:
        try:
            return self.stat(path).is_dir
        except FileOpError:
            return False

    # ---- Modification (shell) ----
    def sh(self, cmd: str, timeout: float = 120):
        res = self.ssh.run_root(cmd, timeout=timeout) if self.admin \
            else self.ssh.run(cmd, timeout=timeout)
        if not res.ok:
            detail = (res.err or res.out).strip().splitlines()
            raise FileOpError(detail[-1] if detail else f"code de retour {res.rc}")
        return res

    def mkdir(self, path: str):
        self.sh(f"mkdir -- {q(path)}")

    def makedirs(self, path: str):
        self.sh(f"mkdir -p -- {q(path)}")

    def rename(self, src: str, dst: str):
        check_mutable(src)
        if self.exists(dst):
            raise FileOpError(f"« {posixpath.basename(dst)} » existe déjà.")
        self.sh(f"mv -- {q(src)} {q(dst)}")

    def delete(self, path: str):
        check_mutable(path)
        self.sh(f"rm -rf -- {q(path)}", timeout=3600)

    def trash(self, path: str) -> str:
        """Déplace dans la corbeille réseau du partage ; renvoie la destination."""
        check_mutable(path)
        dest = recycle_path(path, self.shares)
        if not dest:
            raise RecycleUnavailable(
                f"« {posixpath.basename(path)} » ne peut pas aller à la corbeille : la corbeille "
                "réseau est désactivée (pour ce partage, ou pour tout le NAS dans Configuration "
                "▸ Services ▸ Corbeille réseau), ou l'élément y est déjà.")
        dest = unique_path(self, dest)
        self.sh(f"mkdir -p -- {q(posixpath.dirname(dest))} && mv -- {q(path)} {q(dest)}",
                timeout=600)
        return dest

    def copy_here(self, src: str, dst: str, merge: bool = False):
        """Copie côté NAS (aucun octet ne transite par le PC)."""
        if merge:       # dossier existant : fusion du contenu
            self.sh(f"cp -a -- {q(src)}/. {q(dst)}/", timeout=86400)
        else:
            self.sh(f"cp -a -- {q(src)} {q(dst)}", timeout=86400)

    def move_here(self, src: str, dst: str, merge: bool = False):
        check_mutable(src)
        if merge:
            self.copy_here(src, dst, merge=True)
            self.sh(f"rm -rf -- {q(src)}", timeout=3600)
        else:
            self.sh(f"mv -f -- {q(src)} {q(dst)}", timeout=86400)

    def symlink(self, target: str, link: str):
        if self.exists(link):
            raise FileOpError(f"« {posixpath.basename(link)} » existe déjà.")
        self.sh(f"ln -s -- {q(target)} {q(link)}")

    def chmod(self, path: str, mode: int, recursive: bool = False):
        self.sh(f"chmod {'-R ' if recursive else ''}{mode & 0o7777:o} -- {q(path)}",
                timeout=3600)

    def chown(self, path: str, owner: str, group: str, recursive: bool = False):
        spec = f"{owner}:{group}" if group else owner
        self.sh(f"chown {'-R ' if recursive else ''}{q(spec)} -- {q(path)}", timeout=3600)

    def acl(self, path: str) -> str:
        res = self.ssh.run(f"getfacl -p -- {q(path)} 2>&1", timeout=30)
        return res.out.strip()

    def disk_usage(self, path: str) -> int:
        res = self.ssh.run_root(f"du -sk -- {q(path)} 2>/dev/null", timeout=1800)
        try:
            return int(res.out.split()[0]) * 1024
        except (IndexError, ValueError):
            raise FileOpError(f"Taille de « {path} » indisponible.") from None

    def search(self, root: str, pattern: str, limit: int = 500) -> list[str]:
        res = self.ssh.run(f"find {q(root)} -iname {q(pattern)} 2>/dev/null | head -n {int(limit)}",
                           timeout=600)
        return [line for line in res.out.splitlines() if line.strip()]

    # ---- Corbeille réseau ----
    def restore(self, path: str) -> str:
        """Remet un élément de @Recycle à son emplacement d'origine ; renvoie la destination
        (numérotée si l'original a été recréé entre-temps)."""
        dest = original_path(path, self.shares)
        if not dest:
            raise FileOpError(f"« {posixpath.basename(path)} » n'est pas dans une corbeille "
                              "réseau.")
        dest = unique_path(self, dest)
        self.sh(f"mkdir -p -- {q(posixpath.dirname(dest))} && mv -- {q(path)} {q(dest)}",
                timeout=600)
        return dest

    # ---- Outils ----
    def checksum(self, path: str) -> str:
        res = self.sh(f"sha256sum -- {q(path)}", timeout=7200)
        return res.out.split()[0] if res.out.split() else ""

    def compress(self, folder: str, names: list[str], archive: str, fmt: str):
        """Archive créée sur le NAS (rien ne transite par le PC)."""
        dest = posixpath.join(folder, archive)
        check_mutable(dest)
        if self.exists(dest):
            raise FileOpError(f"« {archive} » existe déjà.")
        items = " ".join(q("./" + n) for n in names)        # « ./ » : un nom en « - » reste un nom
        cmd = {"zip": f"cd {q(folder)} && zip -r -q -y {q(dest)} {items}",
               "tar.gz": f"tar -czf {q(dest)} -C {q(folder)} {items}",
               "7z": f"cd {q(folder)} && 7z a -bd -y {q(dest)} {items} >/dev/null"}.get(fmt)
        if cmd is None:
            raise FileOpError(f"Format d'archive inconnu : {fmt}.")
        self.sh(UTF8 + cmd, timeout=86400)

    def extract(self, archive: str, dest: str):
        """Extrait dans `dest` (dossier neuf, créé ici)."""
        kind = archive_kind(archive)
        cmd = {"zip": f"unzip -q -o {q(archive)} -d {q(dest)}",
               "tar": f"tar -xf {q(archive)} -C {q(dest)}",
               "7z": f"7z x -bd -y -o{q(dest)} {q(archive)} >/dev/null"}.get(kind)
        if cmd is None:
            raise FileOpError(f"« {posixpath.basename(archive)} » n'est pas une archive prise "
                              "en charge (zip, 7z, rar, tar, tar.gz, tar.bz2, tar.xz).")
        check_mutable(dest)
        self.sh(f"{UTF8}mkdir -p -- {q(dest)} && {cmd}", timeout=86400)

    # ---- ACL POSIX ----
    def acl_supported(self, path: str) -> bool:
        """Faux si le volume est monté sans ACL (« noacl » : permissions avancées des
        dossiers désactivées dans QTS) ; setfacl y répond « Operation not supported »."""
        res = self.ssh.run(f"m=$(df -P -- {q(path)} | awk 'NR==2{{print $6}}'); "
                           "awk -v m=\"$m\" '$2==m{print $4}' /proc/mounts | tail -n 1",
                           timeout=30)
        return "noacl" not in res.out.split(",")

    def set_acl(self, path: str, modify: list[str], remove: list[str], recursive: bool = False):
        """`modify` : « u:alice:rwx », « d:g:compta:r-x » ; `remove` : « u:alice »,
        « d:u:alice ». Récursif : les entrées par défaut ne vont qu'aux dossiers."""
        check_mutable(path)
        for spec in modify + remove:
            if not ACL_SPEC_RE.match(spec):
                raise FileOpError(f"Entrée d'ACL invalide : « {spec} ».")
        r = "-R " if recursive else ""
        cmds = []
        for opt, specs in (("-x", remove), ("-m", modify)):
            access = [s for s in specs if not s.startswith("d:")]
            default = [s for s in specs if s.startswith("d:")]
            if access:
                cmds.append(f"setfacl {r}{opt} {q(','.join(access))} -- {q(path)}")
            if default and recursive:
                cmds.append(f"find {q(path)} -type d -exec setfacl {opt} "
                            f"{q(','.join(default))} {{}} +")
            elif default:
                cmds.append(f"setfacl {opt} {q(','.join(default))} -- {q(path)}")
        if cmds:
            self.sh(" && ".join(cmds), timeout=3600)


# ---------------------------------------------------------------------------
# Transferts
# ---------------------------------------------------------------------------

POLICIES = ("overwrite", "skip", "rename", "newer")


@dataclass
class TransferOptions:
    move: bool = False
    policy: str = "overwrite"       # overwrite | skip | rename | newer
    preserve_times: bool = True
    verify: bool = False


@dataclass
class _Report:
    files: int = 0
    skipped: int = 0
    failed: list = field(default_factory=list)


def _walk(fs, path: str):
    """(chemin, chemin relatif, est_dossier, taille, mtime) sous `path` ; les liens
    symboliques vers des dossiers ne sont pas suivis (pas de boucle)."""
    for entry in fs.listdir(path):
        if entry.is_dir and not entry.is_link:
            yield entry.path, entry.name, True, 0, entry.mtime
            for sub, rel, is_dir, size, mtime in _walk(fs, entry.path):
                yield sub, f"{entry.name}/{rel}", is_dir, size, mtime
        elif not entry.is_dir:
            yield entry.path, entry.name, False, entry.size, entry.mtime


def plan_conflicts(dst_fs, names: list[str], dst_dir: str) -> list[str]:
    """Noms qui existent déjà à destination (pour demander quoi faire avant de copier)."""
    return [n for n in names if dst_fs.exists(dst_fs.join(dst_dir, n))]


def transfer(src_fs, paths: list[str], dst_fs, dst_dir: str, opts: TransferOptions,
             log=lambda line: None, progress=lambda done, total: None,
             cancel: threading.Event | None = None) -> bool:
    """Copie (ou déplace) `paths` de `src_fs` vers le dossier `dst_dir` de `dst_fs`.

    Politique en cas de conflit appliquée à chaque fichier ; les dossiers existants sont
    fusionnés. En déplacement, la source n'est supprimée que si tout son contenu est
    arrivé (rien d'ignoré, rien en échec). Renvoie True si aucune erreur.
    """
    cancel = cancel or threading.Event()
    verb = "Déplacement" if opts.move else "Copie"
    if src_fs.kind == "nas" and dst_fs.kind == "nas":
        return _transfer_on_nas(src_fs, paths, dst_fs, dst_dir, opts, log, progress, cancel)

    # Inventaire : taille totale pour une progression en octets.
    plan = []
    for path in paths:
        name = src_fs.split(path.rstrip("/\\"))[1]
        if src_fs.is_dir(path):
            items = [(path, "", True, 0, 0)] + [
                (p, rel, d, s, m) for p, rel, d, s, m in _walk(src_fs, path)]
        else:
            e = src_fs.stat(path)
            items = [(path, "", False, e.size, e.mtime)]
        plan.append((path, name, items))
        if cancel.is_set():
            raise Cancelled()
    total = sum(size for _p, _n, items in plan for *_x, d, size, _m in items if not d)
    done = 0
    report = _Report()
    log(f"{verb} de {len(paths)} élément(s) vers {dst_dir} ({_size(total)})")
    progress(0, total)

    sftp = None
    if "nas" in (src_fs.kind, dst_fs.kind):
        sftp = (src_fs if src_fs.kind == "nas" else dst_fs).ssh.sftp()
    try:
        for top, name, items in plan:
            top_ok = True
            dst_top = dst_fs.join(dst_dir, name)
            if opts.policy == "rename" and dst_fs.exists(dst_top):
                dst_top = unique_path(dst_fs, dst_top)      # « Photos (2) »
            if (opts.move and src_fs.kind == dst_fs.kind == "local"
                    and not dst_fs.exists(dst_top)):
                shutil.move(top, dst_top)                   # même PC : simple renommage
                report.files += 1
                continue
            for src, rel, is_dir, size, mtime in items:
                if cancel.is_set():
                    raise Cancelled()
                dst = dst_fs.join(dst_top, *rel.split("/")) if rel else dst_top
                if is_dir:
                    dst_fs.makedirs(dst)
                    continue
                if dst_fs.exists(dst):
                    if opts.policy == "skip" or (
                            opts.policy == "newer" and mtime <= _mtime(dst_fs, dst)):
                        report.skipped += 1
                        top_ok = False
                        done += size
                        progress(done, total)
                        log(f"Ignoré (existe déjà) : {dst}")
                        continue
                    if opts.policy == "rename":
                        dst = unique_path(dst_fs, dst)
                base = done

                def on_bytes(sent, _total, base=base):
                    if cancel.is_set():
                        raise Cancelled()
                    progress(base + sent, total)
                try:
                    _copy_file(src_fs, src, dst_fs, dst, sftp, on_bytes, opts, mtime, size)
                    report.files += 1
                except Cancelled:
                    _discard(dst_fs, dst)
                    raise
                except (OSError, FileOpError) as e:
                    report.failed.append(src)
                    top_ok = False
                    log(f"Échec : {src} — {e}")
                done = base + size
                progress(done, total)
            if opts.move and top_ok:
                try:
                    src_fs.delete(top)
                except FileOpError as e:
                    report.failed.append(top)
                    log(f"Copié mais non supprimé de la source : {top} — {e}")
    finally:
        if sftp is not None:
            sftp.close()
    log(f"Terminé : {report.files} fichier(s) transféré(s), {report.skipped} ignoré(s), "
        f"{len(report.failed)} échec(s).")
    return not report.failed


def _copy_file(src_fs, src, dst_fs, dst, sftp, on_bytes, opts, mtime, size):
    if src_fs.kind == "local" and dst_fs.kind == "nas":
        sftp.put(src, dst, callback=on_bytes, confirm=True)
        if opts.preserve_times and mtime:
            sftp.utime(dst, (mtime, mtime))
    elif src_fs.kind == "nas" and dst_fs.kind == "local":
        sftp.get(src, dst, callback=on_bytes)
        if opts.preserve_times and mtime:
            os.utime(dst, (mtime, mtime))
    else:
        (shutil.copy2 if opts.preserve_times else shutil.copyfile)(src, dst)
        on_bytes(size, size)
    if opts.verify:
        got = dst_fs.stat(dst).size
        if got != size:
            raise FileOpError(f"taille différente après transfert ({got} au lieu de {size} octets)")


def _transfer_on_nas(src_fs, paths, dst_fs, dst_dir, opts, log, progress, cancel) -> bool:
    """Copie ou déplacement à l'intérieur du NAS : `cp -a` / `mv`, rien ne transite."""
    failed = 0
    progress(0, len(paths))
    for i, src in enumerate(paths):
        if cancel.is_set():
            raise Cancelled()
        name = posixpath.basename(src.rstrip("/"))
        dst = posixpath.join(dst_dir, name)
        if posixpath.normpath(dst) == posixpath.normpath(src) and opts.move:
            log(f"Ignoré (même dossier) : {src}")
            continue
        merge = False
        if dst_fs.exists(dst) or posixpath.normpath(dst) == posixpath.normpath(src):
            if opts.policy == "skip" or (
                    opts.policy == "newer" and _mtime(src_fs, src) <= _mtime(dst_fs, dst)):
                log(f"Ignoré (existe déjà) : {dst}")
                progress(i + 1, len(paths))
                continue
            if opts.policy == "rename" or posixpath.normpath(dst) == posixpath.normpath(src):
                dst = unique_path(dst_fs, dst)
            else:
                merge = dst_fs.is_dir(dst) and src_fs.is_dir(src)
        if posixpath.normpath(dst).startswith(posixpath.normpath(src) + "/"):
            log(f"Échec : impossible de copier « {name} » dans lui-même.")
            failed += 1
            continue
        log(f"{'mv' if opts.move else 'cp -a'} {src} → {dst}")
        try:
            (dst_fs.move_here if opts.move else dst_fs.copy_here)(src, dst, merge=merge)
        except FileOpError as e:
            failed += 1
            log(f"Échec : {src} — {e}")
        progress(i + 1, len(paths))
    log(f"Terminé : {len(paths) - failed} élément(s), {failed} échec(s).")
    return failed == 0


def _mtime(fs, path) -> float:
    try:
        return fs.stat(path).mtime
    except (OSError, FileOpError):
        return 0.0


def _discard(fs, path):
    """Supprime un fichier partiel après une annulation."""
    try:
        if fs.kind == "local":
            os.remove(path)
        else:
            fs.sh(f"rm -f -- {q(path)}")
    except (OSError, FileOpError):
        pass


def _size(n: float) -> str:
    from .diskusage import human_size
    return human_size(n)


# ---------------------------------------------------------------------------
# Renommage en lot (masques à la Total Commander)
# ---------------------------------------------------------------------------

CASES = ("", "lower", "upper", "title")
BAD_NAME = re.compile("[/\\\\\x00]")          # barre oblique, contre-oblique, octet nul


def rename_plan(items: list[tuple[str, bool]], name_mask: str = "[N]", ext_mask: str = "[E]",
                search: str = "", replace: str = "", regex: bool = False, case: str = "",
                start: int = 1, step: int = 1, digits: int = 1) -> list[tuple[str, str]]:
    """[(ancien, nouveau)] pour des éléments (nom, dossier ?) dans l'ordre donné.

    Masques : [N] nom sans extension, [E] extension, [C] compteur (début, pas, chiffres) ;
    puis rechercher/remplacer (texte ou expression régulière) et casse."""
    plan = []
    pattern = re.compile(search) if regex and search else None
    for i, (old, is_dir) in enumerate(items):
        stem, ext = (old, "") if is_dir else os.path.splitext(old)
        if not stem:                                   # « .bashrc »
            stem, ext = old, ""
        values = {"[N]": stem, "[E]": ext.lstrip("."),
                  "[C]": str(start + i * step).zfill(max(1, digits))}
        new_stem, new_ext = (re.sub(r"\[[NEC]\]", lambda m, v=values: v[m.group()], mask)
                             for mask in (name_mask, ext_mask))
        new = f"{new_stem}.{new_ext}" if new_ext else new_stem
        if pattern is not None:
            new = pattern.sub(replace, new)
        elif search:
            new = new.replace(search, replace)
        new = {"lower": new.lower(), "upper": new.upper(), "title": new.title()}.get(case, new)
        plan.append((old, new.strip()))
    return plan


def plan_errors(plan: list[tuple[str, str]], existing: list[str]) -> dict[str, str]:
    """{ancien: problème} : nom vide ou interdit, doublon, collision avec un autre élément."""
    errors = {}
    renamed = {old for old, _new in plan}
    others = set(existing) - renamed
    seen: dict[str, str] = {}
    for old, new in plan:
        if not new or new in (".", "..") or BAD_NAME.search(new):
            errors[old] = "nom invalide"
        elif new in others:
            errors[old] = "existe déjà"
        elif new in seen:
            errors[old] = f"même nom que « {seen[new]} »"
        seen.setdefault(new, old)
    return errors


def apply_renames(fs, folder: str, plan: list[tuple[str, str]], log=None) -> int:
    """Renomme ; un passage par des noms temporaires évite les échanges (a→b, b→a)."""
    todo = [(o, n) for o, n in plan if o != n]
    olds = {o for o, _n in todo}
    tmp = [(o, n, f".qtb-renommage-{i}-{os.getpid()}") for i, (o, n) in enumerate(todo)]
    swap = any(n in olds for _o, n in todo)
    if swap:
        for o, _n, t in tmp:
            fs.rename(fs.join(folder, o), fs.join(folder, t))
    for o, n, t in tmp:
        fs.rename(fs.join(folder, t if swap else o), fs.join(folder, n))
        if log:
            log(f"{o} → {n}")
    return len(todo)


# ---------------------------------------------------------------------------
# Comparaison de deux dossiers
# ---------------------------------------------------------------------------

def compare_entries(left: list[Entry], right: list[Entry],
                    tolerance: float = 2.0) -> tuple[set, set]:
    """Noms à sélectionner de chaque côté : absents en face, plus récents, ou de même
    date mais de taille différente. Les dossiers ne comptent que s'ils manquent en face.
    `tolerance` : écart de date ignoré (FAT, arrondis SFTP)."""
    lmap, rmap = {e.name: e for e in left}, {e.name: e for e in right}
    sel_l, sel_r = set(), set()
    for name, a in lmap.items():
        b = rmap.get(name)
        if b is None or b.is_dir != a.is_dir:
            sel_l.add(name)
            if b is not None:
                sel_r.add(name)
            continue
        if a.is_dir:
            continue
        if a.mtime > b.mtime + tolerance:
            sel_l.add(name)
        elif b.mtime > a.mtime + tolerance:
            sel_r.add(name)
        elif a.size != b.size:
            sel_l.add(name)
            sel_r.add(name)
    sel_r |= set(rmap) - set(lmap)
    return sel_l, sel_r


# ---------------------------------------------------------------------------
# ACL POSIX
# ---------------------------------------------------------------------------

@dataclass
class AclEntry:
    kind: str           # user | group | mask | other
    name: str           # "" : propriétaire, groupe propriétaire, masque, autres
    perms: str          # « rwx », « r-x »…
    default: bool = False

    @property
    def spec(self) -> str:
        return f"{'d:' if self.default else ''}{self.kind[0]}:{self.name}:{self.perms}"

    @property
    def key(self) -> str:
        return f"{'d:' if self.default else ''}{self.kind[0]}:{self.name}"


def parse_acl(text: str) -> list[AclEntry]:
    """Sortie de `getfacl` → entrées (commentaires et « #effective » ignorés)."""
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        parts = line.split(":")
        default = parts[0] == "default"
        if default:
            parts = parts[1:]
        if len(parts) != 3 or parts[0] not in ("user", "group", "mask", "other"):
            continue
        out.append(AclEntry(parts[0], parts[1], parts[2].strip(), default))
    return out


def acl_changes(before: list[AclEntry], after: list[AclEntry]) -> tuple[list, list]:
    """(à poser, à retirer) pour les entrées nommées (utilisateurs et groupes)."""
    named = {e.key: e for e in before if e.name}
    wanted = {e.key: e for e in after if e.name}
    modify = [e.spec for k, e in wanted.items() if k not in named or named[k].perms != e.perms]
    remove = [k for k in named if k not in wanted]
    return modify, remove
