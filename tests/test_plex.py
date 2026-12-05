"""Mise à jour Plex en place : lecture du paquet, contrôles préalables, vérification."""

import io
import tarfile

import pytest

from qnap_toolbox.qnap import plex

PATH = "/share/CACHEDEV2_DATA/.qpkg/PlexMediaServer"
IDENT = ('<?xml version="1.0"?><MediaContainer machineIdentifier="abc123" '
         'version="{v}"></MediaContainer>')


def make_qpkg(tmp_path, name="PlexMediaServer", ver="1.43.4"):
    """Paquet QDK minimal : en-tête shell (script_len) + tar externe contenant control.tar.gz."""
    cfg = f'QPKG_NAME="{name}"\nQPKG_VER="{ver}"\n'.encode()
    ctrl = io.BytesIO()
    with tarfile.open(fileobj=ctrl, mode="w:gz") as t:
        info = tarfile.TarInfo("./qpkg.cfg")
        info.size = len(cfg)
        t.addfile(info, io.BytesIO(cfg))
    outer = io.BytesIO()
    with tarfile.open(fileobj=outer, mode="w") as t:
        info = tarfile.TarInfo("control.tar.gz")
        info.size = len(ctrl.getvalue())
        t.addfile(info, io.BytesIO(ctrl.getvalue()))
    header = b"#!/bin/sh\nscript_len=200\n"
    header += b"#" * (200 - len(header))
    path = tmp_path / f"{name}-{ver}.qpkg"
    path.write_bytes(header + outer.getvalue().ljust(20480, b"\0") + b"DATA")
    return str(path)


def nas(fake_ssh, *, path=PATH, version="1.43.3", library_in_list="0",
        ident_version="1.43.3.10828", ident_id="abc123", free_kb="182000000"):
    return fake_ssh({
        "Install_Path": path,
        "Version -f": version,
        "test -x": "OK",
        "ProcessedMachineIdentifier": 'ProcessedMachineIdentifier="abc123"',
        "grep -c Library": library_in_list,
        "df -k": f"/dev/mapper/x 201000000 18000000 {free_kb} 9% /share/CACHEDEV2_DATA",
        "32400/identity": IDENT.format(v=ident_version).replace("abc123", ident_id),
    })


def test_read_package(tmp_path):
    assert plex.read_package(make_qpkg(tmp_path)) == {"name": "PlexMediaServer",
                                                      "version": "1.43.4"}


def test_read_package_rejects_garbage(tmp_path):
    bad = tmp_path / "x.qpkg"
    bad.write_bytes(b"pas un paquet")
    with pytest.raises(ValueError):
        plex.read_package(str(bad))


def test_preflight_ok(fake_ssh):
    pre = plex.preflight(nas(fake_ssh), package_size=107_000_000)
    assert pre["ok"], pre["checks"]
    assert pre["volume_dir"] == "/share/CACHEDEV2_DATA/.qpkg"
    assert pre["machine_id"] == "abc123"


@pytest.mark.parametrize("kwargs", [
    {"library_in_list": "3"},          # l'installeur pourrait supprimer des données
    {"free_kb": "1000"},               # disque plein
    {"ident_id": "autre"},             # identité incohérente avec les données
    {"path": ""},                      # Plex non enregistré
])
def test_preflight_bloque(fake_ssh, kwargs):
    assert not plex.preflight(nas(fake_ssh, **kwargs))["ok"]


def _pre():
    return {"install_path": PATH, "machine_id": "abc123"}


def test_verify_succes(fake_ssh):
    ssh = nas(fake_ssh, version="1.43.4", ident_version="1.43.4.10903")
    lines = []
    assert plex.verify_update(ssh, _pre(), "1.43.4", lines.append, timeout=1, interval=0)
    assert any("identité d'origine" in line for line in lines)


def test_verify_relocalisation_restauree(fake_ssh):
    ssh = nas(fake_ssh, path="/share/CACHEDEV1_DATA/.qpkg/PlexMediaServer", version="1.43.4")
    assert not plex.verify_update(ssh, _pre(), "1.43.4", lambda _: None, timeout=1, interval=0)
    restore = next(c for c in ssh.commands if "setcfg" in c)
    assert f"Install_Path {PATH}" in restore and "ln -sf" in restore


def test_verify_installeur_avorte(fake_ssh):
    ssh = nas(fake_ssh, version="1.43.3")          # version inchangée
    assert not plex.verify_update(ssh, _pre(), "1.43.4", lambda _: None, timeout=1, interval=0)


def test_verify_identite_differente(fake_ssh):
    ssh = nas(fake_ssh, version="1.43.4", ident_version="1.43.4.10903", ident_id="neuf")
    assert not plex.verify_update(ssh, _pre(), "1.43.4", lambda _: None, timeout=1, interval=0)


def _backup_nas(fake_ssh, counts="2737\n2737", integrity="ok", free_kb="182000000"):
    return fake_ssh({
        "du -sk": "6000000",
        "df -k": f"/dev/x 201000000 18000000 {free_kb} 9% /share/CACHEDEV2_DATA",
        "cp -a": "OK",
        "find ": counts,
        "integrity_check": integrity,
    })


def _full_pre():
    return {"install_path": PATH, "volume_dir": "/share/CACHEDEV2_DATA/.qpkg"}


def test_sauvegarde_complete(fake_ssh):
    ssh = _backup_nas(fake_ssh)
    lines = []
    dest = plex.full_backup(ssh, _full_pre(), lines.append)
    assert dest.startswith("/share/CACHEDEV2_DATA/.qpkg/.qtb-backup/plex-full-")
    stop = next(i for i, c in enumerate(ssh.commands) if "plex.sh stop" in c)
    copy = next(i for i, c in enumerate(ssh.commands) if "cp -a" in c)
    assert stop < copy                                   # Plex arrêté AVANT la copie
    assert not any("plex.sh start" in c for c in ssh.commands)   # relancé par l'installeur
    assert any("intègre" in line for line in lines)


@pytest.mark.parametrize("kwargs", [{"counts": "2737\n2000"}, {"free_kb": "1000"}])
def test_sauvegarde_complete_echec_relance_plex(fake_ssh, kwargs):
    ssh = _backup_nas(fake_ssh, **kwargs)
    with pytest.raises(RuntimeError):
        plex.full_backup(ssh, _full_pre(), lambda _: None)
    stopped = any("plex.sh stop" in c for c in ssh.commands)
    # Si Plex a été arrêté, il doit avoir été relancé
    assert not stopped or any("plex.sh start" in c for c in ssh.commands)


def test_update_complete_detache_plex_de_la_session(fake_ssh, tmp_path):
    """Régression du 03/10/2026 : Plex, lancé par l'installeur, gardait la session SSH
    ouverte (commande bloquée). Installeur et démarrages doivent être détachés."""
    ssh = nas(fake_ssh, version="1.43.4", ident_version="1.43.4.10903")
    ssh.responses = {"cp -p": "OK", "ls -d /share/Public": "/share/CACHEDEV1_DATA/Public",
                     **ssh.responses}
    assert plex.update_in_place(ssh, make_qpkg(tmp_path), lambda _: None)
    install = next(c for c in ssh.commands if "QINSTALL_PATH" in c)
    assert "QINSTALL_PATH=/share/CACHEDEV2_DATA/.qpkg sh" in install
    assert "< /dev/null" in install and "install.log" in install
    upload = next(i for i, c in enumerate(ssh.commands) if c.startswith("<upload>"))
    assert upload < ssh.commands.index(install)
    assert any("rm -f" in c for c in ssh.commands[ssh.commands.index(install):])


def test_demarrages_plex_detaches(fake_ssh):
    ssh = nas(fake_ssh, path="/share/CACHEDEV1_DATA/.qpkg/PlexMediaServer", version="1.43.4")
    plex.verify_update(ssh, _pre(), "1.43.4", lambda _: None, timeout=1, interval=0)
    starts = [c for c in ssh.commands if "plex.sh start" in c]
    assert starts and all(c.rstrip().endswith("< /dev/null") for c in starts)


def test_update_refuse_autre_paquet(fake_ssh, tmp_path):
    ssh = nas(fake_ssh)
    with pytest.raises(ValueError):
        plex.update_in_place(ssh, make_qpkg(tmp_path, name="Qsync"), lambda _: None)
    assert ssh.commands == []


def test_update_bloque_avant_toute_modification(fake_ssh, tmp_path):
    ssh = nas(fake_ssh, library_in_list="2")
    assert not plex.update_in_place(ssh, make_qpkg(tmp_path), lambda _: None)
    assert not any(k in c for c in ssh.commands for k in ("mkdir", "QINSTALL_PATH", "setcfg"))
