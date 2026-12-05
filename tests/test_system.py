"""Analyseurs des sorties QTS et généralisation aux autres NAS (sorties de référence)."""

import io
import json

import pytest

from qnap_toolbox.qnap import diskusage, docker, plex, qpkg, security, system

SEP = system.SEP


def joined(*parts):
    """Sortie d'un multi_run : sections séparées par le marqueur."""
    return f"\n{SEP}\n".join(parts)


# ---- Système ----
def test_overview_avec_repli_coretemp(fake_ssh):
    out = joined("TS-464", "nas-salon", "5.2.4", "20260101", "93784.12 1000.0", "5.10.60",
                 " Intel(R) Celeron(R) N5105", "", "38 C", "MemTotal: 8000000 kB\n"
                 "MemAvailable: 4000000 kB", "0.50 0.40 0.30 1/200 1234", "1", "1200 RPM",
                 "4", "47000")
    info = system.get_overview(fake_ssh({"getsysinfo model": out}))
    assert info["model"] == "TS-464" and info["firmware"] == "5.2.4 build 20260101"
    assert info["uptime"] == "1 j 2 h 3 min"
    assert info["cpu_temp"] == "47 °C (coretemp)"      # repli sans root
    assert info["loadavg"] == "0.50 0.40 0.30" and round(info["mem_pct"]) == 50


def test_overview_sans_sudo_pas_de_faux_zeros(fake_ssh):
    """Constaté sous Windows (connexion par clé, sans mot de passe donc sans sudo) :
    getsysinfo répondait « 0 C/32 F » et « 0 RPM », affichés comme des mesures."""
    out = joined("TS-264", "nas", "5.2.11", "20261023", "100.0 1.0", "5.10.60", " N5095",
                 "0 C/32 F", "0 C/32 F", "MemTotal: 8000000 kB\nMemAvailable: 4000000 kB",
                 "0.5 0.4 0.3 1/2 3", "1", "0 RPM", "4", "54000")
    ssh = fake_ssh({"getsysinfo model": out})
    ssh.is_root, ssh.sudo_available = False, False
    info = system.get_overview(ssh)
    assert info["sys_temp"] == "—" and info["fan"] == "—"
    assert info["cpu_temp"] == "54 °C (coretemp)"     # sonde lisible sans root conservée
    ssh.sudo_available = True                          # avec sudo : valeurs de getsysinfo
    assert system.get_overview(ssh)["fan"] == "0 RPM"


DF = """Filesystem 1024-blocks Used Available Capacity Mounted on
none 409600 300000 109600 74% /
tmpfs 65536 100 65436 1% /tmp
/dev/mapper/cachedev1
              5765004288 5476754073 288250215 95% /share/CACHEDEV1_DATA
/dev/mapper/cachedev2 207264736 19083104 188181632 10% /share/CACHEDEV2_DATA
zpool1/zfs530 1000000000 500000000 500000000 50% /share/ZFS530_DATA
/dev/md0 2000000000 1000000000 1000000000 50% /share/MD0_DATA
/dev/sdc1 976762584 1000 976761584 1% /share/external/DEV3302_1
/dev/x 1000 1 999 1% /share/external/.nd
"""


def test_volumes_tous_types_et_lignes_repliees(fake_ssh):
    vols = system.get_volumes(fake_ssh({"df -kP": DF}))
    mounts = [v["mount"] for v in vols]
    assert mounts == ["/share/CACHEDEV1_DATA", "/share/CACHEDEV2_DATA", "/share/ZFS530_DATA",
                      "/share/MD0_DATA", "/share/external/DEV3302_1"]
    assert vols[0]["fs"] == "/dev/mapper/cachedev1" and vols[0]["pct"] == 95


def test_partages(fake_ssh):
    conf = ("[global]\nworkgroup = W\n[Public]\npath = /share/CACHEDEV1_DATA/Public\n"
            "comment = System default share\nbrowsable = yes\n[Video]\n"
            "path = /share/ZFS530_DATA/Video\nbrowseable = no\n")
    shares = system.get_shares(fake_ssh({"smb.conf": conf}))
    assert [s["name"] for s in shares] == ["Public", "Video"]
    assert shares[1] == {"name": "Video", "path": "/share/ZFS530_DATA/Video", "comment": "",
                         "browsable": False}


NETSTAT = """Proto Recv-Q Send-Q Local Address Foreign Address State PID/Program name
tcp 0 0 0.0.0.0:22 0.0.0.0:* LISTEN 1234/sshd
tcp 0 0 :::22 :::* LISTEN 1234/sshd
tcp 0 0 127.0.0.1:3306 0.0.0.0:* LISTEN 99/mysqld
tcp 0 0 0.0.0.0:445 0.0.0.0:* LISTEN 77/smbd
tcp 0 0 192.168.0.2:22 192.168.0.9:51234 ESTABLISHED 4321/sshd
udp 0 0 0.0.0.0:137 0.0.0.0:* 88/nmbd
"""


def test_ports_en_ecoute(fake_ssh):
    ports = system.get_listening_ports(fake_ssh({"netstat -tulnp": NETSTAT}))
    assert [(p["proto"], p["port"], p["process"]) for p in ports] == [
        ("tcp", 22, "sshd"), ("udp", 137, "nmbd"), ("tcp", 445, "smbd"),
        ("tcp", 3306, "mysqld")]


def test_interfaces_filtre_les_virtuelles(fake_ssh):
    links = ("1: lo: <LOOPBACK> link/loopback 00:00:00:00:00:00\n"
             "2: eth0: <BROADCAST> link/ether 24:5e:be:aa:bb:cc brd ff:ff:ff:ff:ff:ff\n"
             "5: docker0: <BROADCAST> link/ether 02:42:aa:bb:cc:dd brd ff:ff:ff:ff:ff:ff\n")
    addrs = "2: eth0    inet 192.168.0.2/24 brd 192.168.0.255 scope global eth0\n"
    ifaces = system.get_network_interfaces(fake_ssh({"ip -o link show": joined(links, addrs)}))
    assert ifaces == [{"name": "eth0", "mac": "24:5e:be:aa:bb:cc", "ip": "192.168.0.2"}]


@pytest.mark.parametrize("out, expected", [
    ("/share/ZFS530_DATA/Container", "/share/ZFS530_DATA/Container"),
    ("", ""),
    ("Container", ""),                      # valeur incohérente : ignorée
])
def test_share_path(fake_ssh, out, expected):
    assert system.share_path(fake_ssh({"getcfg Container path": out}), "Container") == expected


# ---- Chemins dérivés du NAS (plus de CACHEDEV1 en dur) ----
def test_dossier_de_depot_suit_le_partage_public(fake_ssh):
    ssh = fake_ssh({"getcfg Public path": "/share/CACHEDEV3_DATA/Public"})
    assert qpkg.find_upload_dir(ssh) == "/share/CACHEDEV3_DATA/Public"


def test_dossier_de_depot_absent(fake_ssh):
    with pytest.raises(RuntimeError):
        qpkg.find_upload_dir(fake_ssh())


def test_dossier_des_stacks(fake_ssh):
    assert docker.stacks_dir(fake_ssh({"getcfg Container path": "/share/ZFS1_DATA/Container"})
                             ) == "/share/ZFS1_DATA/Container"
    with pytest.raises(RuntimeError):
        docker.stacks_dir(fake_ssh())


def test_racines_d_analyse_sans_repli_arbitraire(fake_ssh):
    assert diskusage.list_volumes_roots(fake_ssh()) == []
    ssh = fake_ssh({"ls -d /share/CACHEDEV": "/share/ZFS530_DATA\n"})
    assert diskusage.list_volumes_roots(ssh) == ["/share/ZFS530_DATA"]


# ---- Architecture du paquet Plex ----
@pytest.mark.parametrize("machine, neon, build", [
    ("x86_64", "", "linux-x86_64"),
    ("aarch64", "", "linux-aarch64"),
    ("armv7l", "4", "linux-armv7neon"),
    ("armv7l", "0", "linux-armv7hf"),
])
def test_variante_plex_selon_le_nas(fake_ssh, machine, neon, build):
    assert plex.nas_build(fake_ssh({"uname -m": machine, "neon": neon})) == build


def test_variante_plex_inconnue(fake_ssh):
    with pytest.raises(RuntimeError):
        plex.nas_build(fake_ssh({"uname -m": "mips"}))


def _plex_api(monkeypatch):
    payload = {"nas": {"QNAP": {"version": "1.43.4.1-abc", "releases": [
        {"build": "linux-x86_64", "url": "https://downloads.plex.tv/x86.qpkg", "checksum": "AA"},
        {"build": "linux-aarch64", "url": "https://downloads.plex.tv/arm64.qpkg",
         "checksum": "BB"}]}}}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(plex.urllib.request, "urlopen",
                        lambda *a, **k: Resp(json.dumps(payload).encode()))


def test_paquet_plex_choisi_par_architecture(monkeypatch):
    _plex_api(monkeypatch)
    latest = plex.fetch_latest_plex("linux-aarch64")
    assert latest["url"].endswith("arm64.qpkg") and latest["checksum"] == "bb"


def test_jamais_de_repli_sur_une_autre_architecture(monkeypatch):
    _plex_api(monkeypatch)
    with pytest.raises(RuntimeError):
        plex.fetch_latest_plex("linux-armv7hf")


# ---- Audit de sécurité ----
def test_audit_ssh(fake_ssh):
    cfg = "# commentaire\nPermitRootLogin yes\nPasswordAuthentication no\n"
    findings = security.audit_ssh(fake_ssh({"sshd_config": cfg}))
    assert [f["severity"] for f in findings] == ["crit", "ok"]


def test_audit_ports_exposes(fake_ssh):
    findings = security.audit_exposed_ports(fake_ssh({"netstat -tlnp": NETSTAT}))
    exposed = {f["title"] for f in findings if f["severity"] == "warn"}
    assert any("445" in t for t in exposed)                 # SMB exposé
    assert not any("3306" in t for t in exposed)            # MySQL local uniquement
