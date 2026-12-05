"""Garde-fous de sécurité (audit 2026-09)."""

import shlex

import pytest

from qnap_toolbox.assistant import is_readonly_command
from qnap_toolbox.qnap import diskusage, docker, plex, qpkg, registry


# ---- SEC-02 : nom de fichier QPKG injecté dans une commande root ----
@pytest.mark.parametrize("name, expected", [
    ("Plex-1.40.0_x86_64.qpkg", "Plex-1.40.0_x86_64.qpkg"),
    (r"C:\Users\x\Downloads\a$(reboot).qpkg", "areboot.qpkg"),
    ("evil;rm -rf ~.qpkg", "evilrm-rf.qpkg"),
    ("../../etc/passwd", "passwd.qpkg"),
    ("$(id)", "id.qpkg"),
    ("", "package.qpkg"),
])
def test_sanitize_filename(name, expected):
    assert qpkg.sanitize_filename(name) == expected


# ---- SEC-06 : outil shell de l'assistant ----
@pytest.mark.parametrize("cmd", [
    "free -h", "df -h", "getsysinfo sysfan 1", "cat /proc/meminfo | head -5",
    "ps aux | grep plex", "ls -la /share 2>/dev/null", "ip addr show", "ifconfig eth0",
    "smartctl -a /dev/sda", "nvme smart-log /dev/nvme0", "hdparm -I /dev/sda",
    "date +%F", "mount", "top -b -n 1 | head -20", "find /share -name '*.log' -size +100M",
])
def test_readonly_allowed(cmd):
    assert is_readonly_command(cmd)


@pytest.mark.parametrize("cmd", [
    "rm -rf /", "/bin/rm -rf /share", "reboot", "echo x > /etc/passwd", "ls; reboot",
    "ls && reboot", "cat `reboot`", "cat $(reboot)", "cat ${HOME}",
    "find / -delete", "find / -exec rm {} ;", "find / -fls /tmp/x",
    "env rm -rf /", "awk 'BEGIN{system(\"reboot\")}'", "sed -i s/a/b/ /etc/x",
    "xargs rm", "python -c 'import os'", "ip link set eth0 down", "ip addr flush dev eth0",
    "ifconfig eth0 down", "route del default", "hostname pirate", "date -s 2020-01-01",
    "mount -o remount,rw /", "hdparm --security-erase x /dev/sda", "hdparm -B 1 /dev/sda",
    "nvme format /dev/nvme0", "smartctl -t long /dev/sda", "top", "cat 'unterminated",
    "", "   ",
])
def test_readonly_refused(cmd):
    assert not is_readonly_command(cmd)


# ---- SEC-09 : vidage de corbeille en root ----
@pytest.mark.parametrize("path", [
    "/", "/share", "/share/Public", "/share/../etc/@Recycle", "/etc/@Recycle",
    "/share/Public/@Recycle;reboot", "/share/*/@Recycle", "/share/$(x)/@Recycle",
])
def test_empty_recycle_refuses_bad_paths(path, fake_ssh):
    ssh = fake_ssh()
    lines = []
    assert diskusage.empty_recycle(ssh, path, lines.append) is False
    assert ssh.commands == []


def test_empty_recycle_quotes_path(fake_ssh):
    ssh = fake_ssh()
    assert diskusage.empty_recycle(ssh, "/share/Mes Films/@Recycle", lambda _: None)
    assert "'/share/Mes Films/@Recycle'" in ssh.commands[0]


# ---- SEC-03 : relocalisation d'une application (incident Plex) ----
def test_relocation_risk_detected(fake_ssh):
    ssh = fake_ssh({"Install_Path": "/share/CACHEDEV2_DATA/.qpkg/PlexMediaServer",
                    "defVolMP": "/share/CACHEDEV1_DATA"})
    assert qpkg.relocation_risk(ssh, "PlexMediaServer") == (
        "/share/CACHEDEV2_DATA/.qpkg/PlexMediaServer", "/share/CACHEDEV1_DATA")


def test_no_relocation_on_default_volume(fake_ssh):
    ssh = fake_ssh({"Install_Path": "/share/CACHEDEV1_DATA/.qpkg/Foo",
                    "defVolMP": "/share/CACHEDEV1_DATA"})
    assert qpkg.relocation_risk(ssh, "Foo") == ("", "")


def test_install_blocked_before_upload(fake_ssh, tmp_path):
    ssh = fake_ssh({"Install_Path": "/share/CACHEDEV2_DATA/.qpkg/PlexMediaServer",
                    "defVolMP": "/share/CACHEDEV1_DATA"})
    pkg = tmp_path / "PlexMediaServer-1.0.qpkg"
    pkg.write_bytes(b"x")
    lines = []
    with pytest.raises(qpkg.RelocationRisk):
        qpkg.install_qpkg_file(ssh, str(pkg), lines.append, wait_name="PlexMediaServer")
    assert any("BLOQUÉE" in line for line in lines)
    assert not any("qpkg_cli" in c for c in ssh.commands)


def test_qpkg_action_allowlist():
    with pytest.raises(RuntimeError):
        qpkg.qpkg_action(None, {"name": "x"}, "rm -rf")


# ---- SEC-04 : intégrité du téléchargement Plex ----
@pytest.mark.parametrize("url", [
    "http://downloads.plex.tv/x.qpkg", "https://evil.example/x.qpkg",
    "https://plex.tv.evil.example/x.qpkg", "file:///etc/passwd",
])
def test_plex_download_url_rejected(url):
    with pytest.raises(plex.IntegrityError):
        plex._check_download_url(url)


def test_plex_download_url_accepted():
    plex._check_download_url("https://downloads.plex.tv/plex-media-server-new/x.qpkg")


def test_plex_download_requires_checksum(tmp_path):
    with pytest.raises(plex.IntegrityError):
        plex.download_plex("https://downloads.plex.tv/x.qpkg", str(tmp_path / "x"), checksum="")


# ---- SEC-10 : registres en HTTPS uniquement ----
def test_registry_rejects_non_https():
    with pytest.raises(ValueError):
        registry._request("http://registry.example/v2/", {})


# ---- SEC-07 : identifiants de conteneur ----
@pytest.mark.parametrize("bad", ["", "a b", "x;reboot", "$(id)", "../x"])
def test_container_id_rejected(bad):
    with pytest.raises(RuntimeError):
        docker._check_id(bad)


def test_container_action_allowlist():
    with pytest.raises(RuntimeError):
        docker.container_action(None, "abc123", "rm")


def test_build_run_command_quotes_everything():
    inspect = {
        "Name": "/web; reboot",
        "Config": {"Image": "nginx:latest", "Env": ["A=1 $(id)", "PATH=/bin"],
                   "Cmd": ["sh", "-c", "echo hi; ls"]},
        "HostConfig": {"RestartPolicy": {"Name": "on-failure", "MaximumRetryCount": 3},
                       "CapAdd": ["NET_ADMIN;reboot"],
                       "Devices": [{"PathOnHost": "/dev/dri", "PathInContainer": "/dev/dri"}],
                       "PortBindings": {"80/tcp": [{"HostPort": "8080", "HostIp": ""}]}},
        "Mounts": [{"Type": "bind", "Source": "/share/My Data", "Destination": "/data",
                    "RW": False}],
    }
    cmd = docker.build_run_command(inspect).replace(" \\\n  ", " ")
    tokens = shlex.split(cmd)
    assert "--name" in tokens and tokens[tokens.index("--name") + 1] == "web; reboot"
    assert "--cap-add=NET_ADMIN;reboot" in tokens
    assert "--restart=on-failure:3" in tokens
    assert "A=1 $(id)" in tokens
    assert "/share/My Data:/data:ro" in tokens
    assert "8080:80/tcp" in tokens
    assert tokens[-3:] == ["sh", "-c", "echo hi; ls"]
    assert "PATH=/bin" not in tokens


# ---- Audit 2026-11 : SEC-21, SEC-22, SEC-24 (assistant) ----
@pytest.mark.parametrize("cmd", [
    "cat /dev/sda", "head -c 100 /dev/urandom", "strings /dev/nvme0n1", "tail -f /var/log/x",
    "top -b", "grep -r PASSWORD /share", "grep -rn secret /share/Container",
    "cat /etc/config/qpkg.conf", "cat /etc/shadow", "cat /share/Container/app/docker-compose.yml",
    "cat /share/Container/app/.env", "cat /root/.ssh/id_rsa", "getcfg x y -f /etc/config/uLinux.conf",
    "ip -batch /tmp/x", "ip -force link show", "ip netns list", "ip addr add 1.2.3.4 dev eth0",
])
def test_readonly_refused_v2(cmd):
    assert not is_readonly_command(cmd)


@pytest.mark.parametrize("cmd", [
    "ip -4 addr show", "ip route", "ip -br link", "ip link", "ip neigh show dev eth0", "top -b -n 1",
    "cat /proc/cpuinfo", "grep -i model /proc/cpuinfo", "ls /etc/config", "tail -n 50 /var/log/messages",
    "smartctl -a /dev/sda", "cat /dev/null",
])
def test_readonly_allowed_v2(cmd):
    assert is_readonly_command(cmd)


def test_commande_assistant_encadree_par_timeout(fake_ssh):
    from conftest import FakeResult

    from qnap_toolbox import assistant
    ssh = fake_ssh({"command -v timeout": "/bin/timeout"})
    assert assistant.guarded_command(ssh, "du -sh /share").startswith("timeout 25 sh -c ")
    assert "has_timeout" in ssh.session_cache
    sans = fake_ssh({"command -v timeout": FakeResult("", rc=1)})
    assert assistant.guarded_command(sans, "du -sh /share") == "du -sh /share"
