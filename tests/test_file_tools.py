"""Outils de l'explorateur : corbeille réseau, renommage en lot, comparaison, archives,
empreintes, ACL."""

import hashlib

import pytest

from qnap_toolbox.qnap import files, shares
from tests.conftest import FakeResult, FakeSSH
from tests.test_files import SMB


def _shares(recycle=True):
    _g, parsed = shares.parse_smb_conf(SMB)
    return shares.share_map(parsed, recycle)


# ---- Corbeille réseau ----

def test_emplacement_d_origine():
    m = _shares()
    assert files.original_path("/share/CACHEDEV3_DATA/Public/@Recycle/a/b.txt", m) == \
        "/share/CACHEDEV3_DATA/Public/a/b.txt"
    assert files.original_path("/share/Public/@Recycle/x", m) == "/share/Public/x"
    assert files.original_path("/share/CACHEDEV3_DATA/Public/@Recycle", m) == ""
    assert files.original_path("/share/CACHEDEV3_DATA/Public/a.txt", m) == ""
    assert files.recycle_dir("/share/Public/a/b", m) == "/share/Public/@Recycle"


def test_corbeille_globale_desactivee():
    # sans la corbeille réseau de QTS, aucun partage n'a de corbeille
    assert files.recycle_path("/share/CACHEDEV3_DATA/Public/a.txt", _shares(False)) == ""
    assert files.recycle_path("/share/CACHEDEV3_DATA/Public/a.txt", _shares(True))


def test_restauration_numerote_si_l_original_existe():
    ssh = FakeSSH()
    fs = files.RemoteFS(ssh)
    fs.shares = _shares()
    existing = {"/share/CACHEDEV3_DATA/Public/a/b.txt"}
    fs.exists = lambda p: p in existing
    dest = fs.restore("/share/CACHEDEV3_DATA/Public/@Recycle/a/b.txt")
    assert dest == "/share/CACHEDEV3_DATA/Public/a/b (2).txt"
    assert "mkdir -p -- /share/CACHEDEV3_DATA/Public/a && mv -- " in ssh.commands[-1]
    with pytest.raises(files.FileOpError):
        fs.restore("/share/CACHEDEV3_DATA/Public/a/c.txt")


# ---- Renommage en lot ----

def test_masques_compteur_et_casse():
    plan = files.rename_plan([("IMG_001.JPG", False), ("IMG_002.JPG", False), ("Album", True)],
                             "Vacances [C]", "[E]", case="lower", digits=2)
    assert plan == [("IMG_001.JPG", "vacances 01.jpg"), ("IMG_002.JPG", "vacances 02.jpg"),
                    ("Album", "vacances 03")]
    plan = files.rename_plan([("rapport v1.txt", False)], search=r"v(\d)", replace=r"version\1",
                             regex=True)
    assert plan == [("rapport v1.txt", "rapport version1.txt")]
    assert files.rename_plan([(".bashrc", False)]) == [(".bashrc", ".bashrc")]


def test_erreurs_du_plan():
    plan = [("a.txt", "b.txt"), ("c.txt", "b.txt"), ("d.txt", "e.txt"), ("f.txt", "x/y")]
    errors = files.plan_errors(plan, ["a.txt", "c.txt", "d.txt", "f.txt", "e.txt"])
    assert errors["c.txt"].startswith("même nom")
    assert errors["d.txt"] == "existe déjà"
    assert errors["f.txt"] == "nom invalide"
    assert "a.txt" not in errors


def test_renommage_avec_echange_de_noms(tmp_path):
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    (tmp_path / "b.txt").write_text("B", encoding="utf-8")
    fs = files.LocalFS()
    n = files.apply_renames(fs, str(tmp_path), [("a.txt", "b.txt"), ("b.txt", "a.txt")])
    assert n == 2
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "B"
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "A"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.txt", "b.txt"]


# ---- Comparaison ----

def _e(name, mtime=100.0, size=1, is_dir=False):
    return files.Entry(name, "/" + name, is_dir, size, mtime, 0, "", "", "")


def test_comparaison_des_panneaux():
    left = [_e("seul_g"), _e("recent", 200), _e("ancien", 100), _e("taille", 100, 5),
            _e("pareil", 100, 3), _e("Dossier", is_dir=True), _e("arrondi", 101)]
    right = [_e("seul_d"), _e("recent", 100), _e("ancien", 200), _e("taille", 100, 9),
             _e("pareil", 100, 3), _e("Dossier", is_dir=True), _e("arrondi", 100)]
    sel_l, sel_r = files.compare_entries(left, right)
    assert sel_l == {"seul_g", "recent", "taille"}
    assert sel_r == {"seul_d", "ancien", "taille"}


# ---- Archives et empreintes ----

def test_noms_d_archives():
    assert files.archive_kind("a.ZIP") == "zip" and files.archive_kind("b.tar.gz") == "tar"
    assert files.archive_kind("c.rar") == "7z" and files.archive_kind("d.txt") == ""
    assert files.archive_stem("photos.tar.gz") == "photos"
    assert files.archive_stem("x.7z") == "x"


@pytest.mark.parametrize("fmt", ["zip", "tar.gz"])
def test_archive_locale_aller_retour(tmp_path, fmt):
    src = tmp_path / "src"
    (src / "Photos" / "Été").mkdir(parents=True)
    (src / "Photos" / "Été" / "plage.jpg").write_bytes(b"jpeg")
    (src / "notes.txt").write_text("é", encoding="utf-8")
    fs = files.LocalFS()
    archive = "lot" + files.ARCHIVE_FORMATS[fmt]
    fs.compress(str(src), ["Photos", "notes.txt"], archive, fmt)
    with pytest.raises(files.FileOpError):
        fs.compress(str(src), ["notes.txt"], archive, fmt)        # existe déjà
    dest = tmp_path / "out"
    fs.extract(str(src / archive), str(dest))
    assert (dest / "Photos" / "Été" / "plage.jpg").read_bytes() == b"jpeg"
    assert (dest / "notes.txt").read_text(encoding="utf-8") == "é"


def test_archives_sur_le_nas_cote_serveur():
    ssh = FakeSSH()
    fs = files.RemoteFS(ssh)
    fs.exists = lambda p: False
    utf8 = "export LC_ALL=en_US.utf8; "      # sans elle, unzip abîme les noms accentués
    fs.compress("/share/Public/a", ["-x", "b c"], "lot.zip", "zip")
    assert ssh.commands[-1] == (utf8 + "cd /share/Public/a && zip -r -q -y "
                                "/share/Public/a/lot.zip ./-x './b c'")
    fs.compress("/share/Public/a", ["d"], "lot.tar.gz", "tar.gz")
    assert ssh.commands[-1] == utf8 + "tar -czf /share/Public/a/lot.tar.gz -C /share/Public/a ./d"
    fs.extract("/share/Public/a/lot.7z", "/share/Public/a/lot")
    assert ssh.commands[-1].startswith(utf8 + "mkdir -p -- /share/Public/a/lot && 7z x -bd -y "
                                       "-o/share/Public/a/lot")
    with pytest.raises(files.FileOpError):
        fs.extract("/share/Public/a/doc.pdf", "/share/Public/a/doc")


def test_empreinte_locale(tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(b"abc" * 1000)
    assert files.LocalFS().checksum(str(f)) == hashlib.sha256(b"abc" * 1000).hexdigest()
    ssh = FakeSSH({"sha256sum": "deadbeef  /share/Public/x"})
    assert files.RemoteFS(ssh).checksum("/share/Public/x") == "deadbeef"


# ---- ACL ----

GETFACL = """# file: /share/Public/Compta
# owner: admin
# group: administrators
user::rwx
user:alice:r-x
group::r-x
group:compta:rwx	#effective:r-x
mask::r-x
other::---
default:user::rwx
default:user:alice:r-x
default:group::r-x
default:mask::r-x
default:other::---
"""


def test_lecture_et_changements_d_acl():
    entries = files.parse_acl(GETFACL)
    named = [e for e in entries if e.name]
    assert [e.spec for e in named] == ["u:alice:r-x", "g:compta:rwx", "d:u:alice:r-x"]
    after = [files.AclEntry(e.kind, e.name, e.perms, e.default) for e in entries
             if e.key != "g:compta"]
    after.append(files.AclEntry("user", "bob", "rwx"))
    next(e for e in after if e.key == "u:alice").perms = "rwx"
    modify, remove = files.acl_changes(entries, after)
    assert modify == ["u:alice:rwx", "u:bob:rwx"] and remove == ["g:compta"]


def test_acl_appliquees_recursivement_sans_heritage_sur_les_fichiers():
    ssh = FakeSSH()
    fs = files.RemoteFS(ssh)
    fs.set_acl("/share/Public/Compta", ["u:bob:rwx", "d:u:bob:rwx"], ["g:compta"], recursive=True)
    cmd = ssh.commands[-1]
    assert cmd.startswith("setfacl -R -x g:compta -- /share/Public/Compta && ")
    assert "setfacl -R -m u:bob:rwx -- /share/Public/Compta" in cmd
    assert "find /share/Public/Compta -type d -exec setfacl -m d:u:bob:rwx {} +" in cmd
    with pytest.raises(files.FileOpError):
        fs.set_acl("/share/Public/Compta", ["u:bob;rm -rf /:rwx"], [])
    with pytest.raises(files.ProtectedPath):
        fs.set_acl("/share/Public", ["u:bob:rwx"], [])          # racine d'un partage


def test_volume_sans_acl_detecte():
    ssh = FakeSSH({"/proc/mounts": "rw,usrjquota=aquota.user,user_xattr,noacl"})
    assert not files.RemoteFS(ssh).acl_supported("/share/Public")
    ssh = FakeSSH({"/proc/mounts": FakeResult("rw,size=64M")})
    assert files.RemoteFS(ssh).acl_supported("/tmp")
