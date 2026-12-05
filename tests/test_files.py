"""Explorateur de fichiers : garde-fous, corbeille, transferts, partages et droits."""

import os
import sqlite3
import threading

import pytest

from qnap_toolbox.qnap import files, shares
from tests.conftest import FakeSSH

SMB = """
[global]
follow symlinks = yes
wide links = yes

[Public]
path = /share/CACHEDEV3_DATA/Public
recycle bin = yes
invalid users = "guest","console"
read list = @"everyone","carol"
write list = "admin",@"administrators"

[Multimedia]
path = /share/CACHEDEV5_DATA/Multimedia
recycle bin = no
ftp write only = yes
read list = @"everyone"
write list = "admin",@"administrators","bob"
invalid users = "console"

[Jeux]
path = /share/CACHEDEV3_DATA/Jeux
write list = "console",@"administrators"
"""

PASSWD = """admin:x:0:0:admin:/share/homes/admin:/bin/sh
guest:x:65534:65534:guest:/tmp:/bin/sh
httpdusr:x:99:0:Apache:/tmp:/bin/sh
alice:x:1000:100::/share/homes/alice:/bin/sh
carol:x:1001:100::/share/homes/carol:/bin/sh
bob:x:1003:100::/share/homes/bob:/bin/sh
console:x:1004:100::/share/homes/console:/bin/sh
"""
GROUP = """administrators:x:0:admin,alice
everyone:x:100:admin,alice,carol,bob,console
guest:x:65534:guest
"""


# ---- Garde-fous ----

@pytest.mark.parametrize("path,protected", [
    ("/", True), ("/etc/config", True), ("/share", True),
    ("/share/CACHEDEV3_DATA", True), ("/share/CACHEDEV3_DATA/Public", True),
    ("/share/Public", True), ("/share/homes/alice", True), ("/share/external/DEV3302_1", True),
    ("/share/CACHEDEV3_DATA/.qpkg/PlexMediaServer", True),
    ("/share/CACHEDEV3_DATA/.qpkg/PlexMediaServer/Library", False),
    ("/share/CACHEDEV3_DATA/Public/photo.jpg", False), ("/share/Public/a/b", False),
    ("/share/homes/alice/notes.txt", False), ("/tmp/x", False),
    ("/share/CACHEDEV3_DATA/Public/../..", True),
])
def test_is_protected(path, protected):
    assert files.is_protected(path) is protected


def test_check_mutable_refuses_share_root():
    with pytest.raises(files.ProtectedPath):
        files.check_mutable("/share/CACHEDEV3_DATA/Public")


# ---- Corbeille réseau ----

def test_recycle_path():
    _g, parsed = shares.parse_smb_conf(SMB)
    m = shares.share_map(parsed)
    assert files.recycle_path("/share/CACHEDEV3_DATA/Public/a/b.txt", m) == \
        "/share/CACHEDEV3_DATA/Public/@Recycle/a/b.txt"
    assert files.recycle_path("/share/Public/a.txt", m) == "/share/Public/@Recycle/a.txt"
    assert files.recycle_path("/share/CACHEDEV3_DATA/Public/@Recycle/a.txt", m) == ""
    assert files.recycle_path("/share/CACHEDEV5_DATA/Multimedia/film.mkv", m) == ""  # désactivée
    assert files.recycle_path("/tmp/a", m) == ""


def test_numbered_and_unique():
    assert files.numbered("/a/rapport.pdf", 2) == "/a/rapport (2).pdf"
    assert files.numbered("/a/Photos", 3) == "/a/Photos (3)"
    assert files.numbered("/a/.bashrc", 2) == "/a/.bashrc (2)"

    class FS:
        join, split = staticmethod(os.path.join), staticmethod(os.path.split)
        existing = {os.path.join("d", "x.txt"), os.path.join("d", "x (2).txt")}

        def exists(self, p):
            return p in self.existing
    assert files.unique_path(FS(), os.path.join("d", "x.txt")) == os.path.join("d", "x (3).txt")


def test_remote_trash_moves_into_recycle(fake_ssh):
    ssh = fake_ssh()
    fs = files.RemoteFS(ssh)
    fs.shares = {"Public": {"path": "/share/CACHEDEV3_DATA/Public", "recycle": True}}
    fs.exists = lambda p: False
    dest = fs.trash("/share/CACHEDEV3_DATA/Public/dossier/a b.txt")
    assert dest == "/share/CACHEDEV3_DATA/Public/@Recycle/dossier/a b.txt"
    assert ssh.commands[-1] == ("mkdir -p -- /share/CACHEDEV3_DATA/Public/@Recycle/dossier && "
                                "mv -- '/share/CACHEDEV3_DATA/Public/dossier/a b.txt' "
                                "'/share/CACHEDEV3_DATA/Public/@Recycle/dossier/a b.txt'")


def test_remote_delete_refuses_protected(fake_ssh):
    ssh = fake_ssh()
    fs = files.RemoteFS(ssh, admin=True)
    with pytest.raises(files.ProtectedPath):
        fs.delete("/share/Public")
    assert ssh.commands == []


# ---- Transferts (PC → PC : même moteur que PC ↔ NAS) ----

def _tree(root, spec: dict):
    os.makedirs(root, exist_ok=True)
    for name, content in spec.items():
        path = os.path.join(root, name)
        if isinstance(content, dict):
            os.makedirs(path, exist_ok=True)
            _tree(path, content)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("policy,expected", [
    ("overwrite", "nouveau"), ("skip", "ancien"), ("rename", "ancien"),
])
def test_transfer_policies(tmp_path, policy, expected):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src, {"dossier": {"a.txt": "nouveau", "sous": {"b.txt": "b"}}})
    _tree(dst, {"dossier": {"a.txt": "ancien"}})
    fs = files.LocalFS()
    progress = []
    ok = files.transfer(fs, [str(src / "dossier")], fs, str(dst),
                        files.TransferOptions(policy=policy),
                        progress=lambda d, t: progress.append((d, t)))
    assert ok
    if policy == "rename":
        assert _read(dst / "dossier (2)" / "a.txt") == "nouveau"
    else:
        assert _read(dst / "dossier" / "sous" / "b.txt") == "b"
    assert _read(dst / "dossier" / "a.txt") == expected
    assert progress[-1][0] == progress[-1][1] == 8      # « nouveau » + « b »


def test_transfer_move_keeps_source_when_something_skipped(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src, {"d": {"a.txt": "1", "b.txt": "2"}})
    _tree(dst, {"d": {"a.txt": "x"}})
    fs = files.LocalFS()
    files.transfer(fs, [str(src / "d")], fs, str(dst),
                   files.TransferOptions(move=True, policy="skip"))
    assert (src / "d" / "a.txt").exists()          # rien perdu
    assert _read(dst / "d" / "b.txt") == "2"


def test_transfer_move_local(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src, {"f.txt": "x"})
    os.makedirs(dst)
    fs = files.LocalFS()
    assert files.transfer(fs, [str(src / "f.txt")], fs, str(dst), files.TransferOptions(move=True))
    assert not (src / "f.txt").exists() and _read(dst / "f.txt") == "x"


def test_transfer_cancel(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src, {"f.txt": "x"})
    os.makedirs(dst)
    cancel = threading.Event()
    cancel.set()
    fs = files.LocalFS()
    with pytest.raises(files.Cancelled):
        files.transfer(fs, [str(src / "f.txt")], fs, str(dst), files.TransferOptions(),
                       cancel=cancel)


def test_transfer_on_nas_uses_server_side_commands(fake_ssh):
    ssh = fake_ssh()
    fs = files.RemoteFS(ssh)
    fs.exists = lambda p: p == "/share/Public/dest/a"
    fs.is_dir = lambda p: True
    fs.stat = lambda p: files.Entry("a", p, True, mtime=1)
    ok = files.transfer(fs, ["/share/Public/src/a", "/share/Public/src/b"], fs,
                        "/share/Public/dest", files.TransferOptions(move=True))
    assert ok
    assert "cp -a -- /share/Public/src/a/. /share/Public/dest/a/" in ssh.commands
    assert "rm -rf -- /share/Public/src/a" in ssh.commands
    assert "mv -f -- /share/Public/src/b /share/Public/dest/b" in ssh.commands


def test_transfer_on_nas_refuses_copy_into_itself(fake_ssh):
    ssh = fake_ssh()
    fs = files.RemoteFS(ssh)
    fs.exists = lambda p: False
    assert not files.transfer(fs, ["/share/Public/a"], fs, "/share/Public/a/sub",
                              files.TransferOptions())
    assert not any(c.startswith(("cp", "mv")) for c in ssh.commands)


# ---- Partages et droits ----

def test_parse_smb_conf():
    glob, parsed = shares.parse_smb_conf(SMB)
    assert glob["wide links"] == "yes"
    public = parsed[0]
    assert public.name == "Public" and public.recycle
    assert public.read == ["@everyone", "carol"]
    assert public.write == ["admin", "@administrators"]
    assert public.deny == ["guest", "console"]


def test_access_priority_deny_then_write_then_read():
    _g, parsed = shares.parse_smb_conf(SMB)
    acc = shares.parse_accounts(PASSWD, GROUP)
    assert set(acc.users) == {"admin", "alice", "carol", "bob", "console"}
    public, multimedia, _jeux = parsed
    assert shares.share_access(public, "alice", acc.users["alice"]) == "rw"     # via groupe
    assert shares.share_access(public, "carol", acc.users["carol"]) == "ro"
    assert shares.share_access(public, "console", acc.users["console"]) == "deny"       # refus prioritaire
    assert shares.share_access(multimedia, "bob", acc.users["bob"]) == "rw"


def _privileges_db(path):
    con = sqlite3.connect(path)
    con.execute("create table app_list (app_name text, local integer, domain integer)")
    for app, local in (("samba", 0), ("ftp", 0), ("filestation", 0), ("DownloadStation", 1)):
        con.execute("insert into app_list values (?, ?, 0)", (app, local))
        con.execute(f'create table "{app}" (name text, uid integer, type integer)')
    con.execute("insert into samba values ('console', 1004, 1)")
    con.execute("insert into filestation values ('bob', 1003, 1)")
    con.execute("insert into DownloadStation values ('carol', 1001, 1)")
    con.commit()
    con.close()


def test_app_privileges_and_protocol_matrix(tmp_path):
    db = tmp_path / "priv.db"
    _privileges_db(db)
    priv = shares.parse_app_privileges(str(db))
    assert priv["samba"] == ("deny", {"console"})
    assert priv["DownloadStation"] == ("allow", {"carol"})
    acc = shares.parse_accounts(PASSWD, GROUP)
    assert shares.app_allowed(priv, "DownloadStation", "carol", acc)
    assert not shares.app_allowed(priv, "DownloadStation", "bob", acc)
    assert shares.app_allowed(priv, "DownloadStation", "alice", acc)     # administrateur

    _g, parsed = shares.parse_smb_conf(SMB)
    multimedia, jeux_share = parsed[1], parsed[2]
    services = {"smb": True, "ftp": True, "filestation": True, "webdav": False}
    bob_acces = shares.protocol_access(multimedia, "bob", acc, services, priv)
    assert bob_acces == {"smb": "rw", "ftp": "wo", "filestation": "app", "webdav": "off"}
    console = shares.protocol_access(jeux_share, "console", acc, services, priv)
    assert console["smb"] == "app" and console["ftp"] == "rw"


def test_copie_des_privileges_sous_un_nom_imprevisible():
    ssh = FakeSSH({"mktemp": "/etc/passwd"})        # chemin inattendu : rien n'est lu
    ssh.username = "alice"
    assert shares.read_privileges(ssh) == {}
    assert "mktemp /tmp/.qtb-priv.XXXXXX" in ssh.commands[0]
    assert "chown alice" in ssh.commands[0] and "chmod 644" not in ssh.commands[0]


def test_symlink_visibility():
    glob, parsed = shares.parse_smb_conf(SMB)
    services = {"smb": True, "ftp": True, "filestation": True}
    rows = dict((p, (ok, why)) for p, ok, why in shares.symlink_visibility(
        "/share/CACHEDEV3_DATA/Public/Films", "/share/CACHEDEV5_DATA/Multimedia/Films",
        parsed, glob, services, ftp_show_symlinks=False))
    assert rows["SMB"][0] is True and "wide links" in rows["SMB"][1]
    assert rows["FTP"][0] is False and "ShowSymlinks" in rows["FTP"][1]
    assert rows["File Station / Qfile"][0] is None

    glob["wide links"] = "no"
    rows = dict((p, ok) for p, ok, _w in shares.symlink_visibility(
        "/share/CACHEDEV3_DATA/Public/Films", "/share/CACHEDEV5_DATA/Multimedia/Films",
        parsed, glob, services, ftp_show_symlinks=False))
    assert rows["SMB"] is False


QCLI_U = """sharename  Multimedia
guesttype  I

User/Group:
groupOruser action ldap preview name           grouplist
1           R      0    --      everyone       --
2           W      0    W       admin          administrators,everyone
1           W      0    --      administrators --
2           I      0    R       console            Utilisateurs,everyone
"""

QCLI_VOL = """Volume Count
4
volumeID poolID Capacity FreeSize Type FileSystem Thin SSDCache Threshold Encrypt Status Alias Staticvolume SystemCache Allocated
4        291    1818 GB  1818 GB  Data EXT4       no   no       80 %      --      Ready  HDD2T yes          Enabled     --
3        288    5478 GB  3073 GB  Data EXT4       no   no       80 %      --      Ready  HDD6T yes          Enabled     --
"""


def test_parse_qcli_outputs():
    perms = shares.parse_permissions(QCLI_U)
    assert perms[0] == {"principal": "@everyone", "action": "R", "effective": ""}
    assert perms[2]["principal"] == "@administrators"
    assert perms[3] == {"principal": "console", "action": "I", "effective": "R"}
    vols = shares.parse_volumes(QCLI_VOL)
    assert vols[1] == {"id": 3, "capacity": "5478 GB", "free": "3073 GB", "status": "Ready",
                       "alias": "HDD6T"}


def test_apply_permissions_computes_minimal_changes(fake_ssh):
    ssh = fake_ssh({"qcli -l": "Authentication success!\nsid is abc123", "-u ": QCLI_U})
    ssh.username = "alice"
    done = shares.apply_permissions(ssh, "Multimedia", {
        "@everyone": "R", "admin": "W", "console": "R", "bob": "W"})
    assert done == [
        "qcli_sharedfolder -M sharename=Multimedia group=administrators",
        "qcli_sharedfolder -B sharename=Multimedia userrw=bob",
        "qcli_sharedfolder -b sharename=Multimedia userrd=console",
    ]
    login = next(c for c in ssh.commands if "qcli -l" in c)
    assert 'pw="$P"' in login            # mot de passe lu sur l'entrée standard
    assert ssh.commands[-1].startswith("qcli -lo sid=abc123")


def test_share_name_validation():
    assert shares.validate_name(" Photos ") == "Photos"
    for bad in ("", ".cache", "a/b", 'x"y', "a" * 65):
        with pytest.raises(shares.ShareError):
            shares.validate_name(bad)


def test_guest_access_ignores_public_flag():
    _g, parsed = shares.parse_smb_conf(SMB + '\n[Ouvert]\npath = /share/CACHEDEV3_DATA/Ouvert\n'
                                       'public = yes\nwrite list = @"administrators","guest"\n')
    by_name = {s.name: s for s in parsed}
    assert by_name["Public"].guest_access == "deny"
    assert by_name["Ouvert"].guest_access == "rw"
    assert by_name["Jeux"].guest_access == "none"


def test_create_share_is_explicit_about_guests_and_adds_groups_after(fake_ssh):
    ssh = fake_ssh({"qcli -l": "sid is abc123"})
    ssh.username = "alice"
    shares.create_share(ssh, "Essai", 1, perms={"@administrators": "W", "carol": "R"})
    create = next(c for c in ssh.commands if "-s " in c)
    assert "guest=deny" in create and "userrd=carol" in create and "group" not in create
    assert any("-B sharename=Essai grouprw=administrators" in c for c in ssh.commands)


def test_delete_share_erases_folder_only_when_safe(fake_ssh):
    ssh = fake_ssh({"qcli -l": "sid is abc123", "cat /etc/config/smb.conf": SMB})
    ssh.username = "alice"
    shares.delete_share(ssh, "Essai", True, "/share/CACHEDEV3_DATA/Essai")
    assert "rm -rf -- /share/CACHEDEV3_DATA/Essai" in ssh.commands

    for path in ("/share/CACHEDEV3_DATA/Public",          # encore utilisé par un partage
                 "/share/CACHEDEV3_DATA/a/b", "/etc"):    # chemin inattendu
        ssh = fake_ssh({"qcli -l": "sid is abc123", "cat /etc/config/smb.conf": SMB})
        ssh.username = "alice"
        with pytest.raises(shares.ShareError):
            shares.delete_share(ssh, "Essai", True, path)
        assert not any(c.startswith("rm ") for c in ssh.commands)
