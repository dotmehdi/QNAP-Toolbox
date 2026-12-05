"""Modules cœur : applications QPKG, Docker, disques, espace disque, réveil réseau,
mises à jour de l'application, outils de l'assistant (sorties de référence)."""

import io
import json
import socket

import pytest

from qnap_toolbox import assistant, updates, wol
from qnap_toolbox.qnap import diskusage, docker, qpkg, smart, system

DOCKER = {"command -v docker": "/bin/docker"}


# ---- Applications QPKG ----
QPKG_CONF = """[Plex]
Name = PlexMediaServer
Display_Name = Plex Media Server
Version = 1.43.3
Enable = TRUE
Install_Path = /share/CACHEDEV2_DATA/.qpkg/PlexMediaServer
[container-station]
Display_Name = Container Station
Version = 3.0.9
Enable = FALSE
"""


def test_liste_des_applications(fake_ssh):
    apps = qpkg.list_qpkgs(fake_ssh({"cat /etc/config/qpkg.conf": QPKG_CONF}))
    assert [a["display_name"] for a in apps] == ["Container Station", "Plex Media Server"]
    assert apps[1]["enabled"] and not apps[0]["enabled"]


STORE = """<?xml version="1.0"?><docRoot><item><internalName>Plex</internalName>
<version>1.43.10</version></item><item><internalName>container-station</internalName>
<version>3.0.9</version></item></docRoot>"""


def test_mises_a_jour_app_center(fake_ssh):
    ssh = fake_ssh({"ls /home/httpd": "/home/httpd/RSS/rssdoc/qpkgcenter_eng.xml",
                    "cat /home/httpd": STORE})
    installed = [{"name": "Plex", "display_name": "Plex", "version": "1.43.3"},
                 {"name": "container-station", "display_name": "CS", "version": "3.0.9"}]
    assert qpkg.check_store_updates(ssh, installed) == {"Plex": "1.43.10"}


def test_cache_app_center_absent(fake_ssh):
    with pytest.raises(RuntimeError):
        qpkg.check_store_updates(fake_ssh(), [])


def test_action_qpkg_detachee(fake_ssh):
    ssh = fake_ssh()
    qpkg.qpkg_action(ssh, {"name": "Plex", "shell": ""}, "restart")
    assert ssh.commands[0] == "qpkg_service restart Plex" + qpkg.DETACH


# ---- Docker ----
def test_liste_cli_de_repli(fake_ssh):
    line = json.dumps({"ID": "abc", "Names": "web", "Image": "nginx", "State": "running",
                       "Status": "Up 2 hours (healthy)", "Ports": "80/tcp"})
    stopped = json.dumps({"ID": "def", "Names": "old", "Image": "x", "State": "exited",
                          "Status": "Exited (0)"})
    out = docker._list_containers_cli(fake_ssh({**DOCKER, "ps -a": f"{stopped}\n{line}\n"}))
    assert [c["name"] for c in out] == ["web", "old"] and out[0]["health"] == "healthy"


def test_statistiques_docker(fake_ssh):
    line = json.dumps({"Name": "web", "CPUPerc": "12.5%", "MemPerc": "3.2%",
                       "MemUsage": "460.8MiB / 15.4GiB", "NetIO": "1.2MB / 3.4MB",
                       "BlockIO": "0B / 8.19kB", "PIDs": "7"})
    stats = docker.docker_stats(fake_ssh({**DOCKER, "stats --no-stream": line}))
    assert stats[0]["cpu_pct"] == 12.5 and stats[0]["net_tx"] == 3.4e6
    assert round(stats[0]["mem_bytes"] / 2**20, 1) == 460.8


def test_modification_conteneur_echappee(fake_ssh):
    ssh = fake_ssh(DOCKER)
    docker.update_container_settings(ssh, "web", new_name="mon site", restart_policy="always",
                                     memory_mb=512, cpus=1.5)
    assert ssh.commands[-2] == "/bin/docker update --restart=always --memory=512m " \
                               "--memory-swap=-1 --cpus=1.5 web"
    assert ssh.commands[-1] == "/bin/docker rename web 'mon site'"


@pytest.mark.parametrize("kwargs", [{"restart_policy": "always; reboot"},
                                    {"container_id": "x;reboot"}])
def test_modification_conteneur_refuse_l_injection(fake_ssh, kwargs):
    args = {"container_id": "web", **kwargs}
    with pytest.raises(RuntimeError):
        docker.update_container_settings(fake_ssh(DOCKER), args.pop("container_id"), **args)


# ---- Disques ----
def test_disques_getsysinfo_et_nvme(fake_ssh):
    from qnap_toolbox.qnap.system import SEP
    bays = f"\n{SEP}\n".join(["WDC WD60EFPX", "6 To", "34 C", "0", "GOOD",
                              "--", "", "", "-5", ""])
    nvme = f"\n{SEP}\n".join(["SK hynix BC711", "500118192"])
    ssh = fake_ssh({"getsysinfo hdnum": "2", "getsysinfo hdmodel": bays,
                    "ls /sys/block": "sda nvme0n1 loop0", "device/model": nvme})
    disks = smart.list_disks(ssh)
    assert [d["slot"] for d in disks] == ["Baie 1", "M.2 (nvme0n1)"]
    assert disks[0]["status"] == "Prêt" and disks[1]["capacity"] == "256 Go"


def test_peripheriques_bloc(fake_ssh):
    devs = smart.list_block_devices(fake_ssh({"ls /sys/block": "sda sdb nvme0n1 loop0 md9"}))
    assert devs == ["/dev/sda", "/dev/sdb", "/dev/nvme0n1"]


# ---- Espace disque ----
def test_analyse_espace_disque(fake_ssh):
    ssh = fake_ssh({"du -sk": "4096\t/share/V/Films\n1024\t/share/V/notes.txt\n",
                    "find ": "/share/V/Films\n"})
    result = diskusage.scan(ssh, "/share/V/")
    assert result["total"] == 5120 * 1024
    assert [(i["name"], i["is_dir"]) for i in result["items"]] == [("Films", True),
                                                                     ("notes.txt", False)]


def test_corbeilles(fake_ssh):
    bins = diskusage.recycle_bins(fake_ssh({"@Recycle": "10\t/share/Public/@Recycle\n"
                                                         "2048\t/share/Video/@Recycle\n"}))
    assert [(b["share"], b["size"]) for b in bins] == [("Video", 2048 * 1024),
                                                        ("Public", 10 * 1024)]


def test_taille_lisible():
    assert diskusage.human_size(512) == "512 o"
    assert diskusage.human_size(5 * 1024 ** 3) == "5,0 Go"   # virgule : comme le reste de l'UI


# ---- Réveil réseau ----
def test_mac_normalisee():
    assert wol.normalize_mac("AA-BB-cc:dd.ee ff") == "aa:bb:cc:dd:ee:ff"
    with pytest.raises(ValueError):
        wol.normalize_mac("pas une mac")


def test_paquet_magique(monkeypatch):
    sent = []

    class Sock:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def setsockopt(self, *a):
            pass

        def sendto(self, data, addr):
            sent.append((data, addr))

    monkeypatch.setattr(socket, "socket", Sock)
    wol.send_magic_packet("aa:bb:cc:dd:ee:ff", "192.168.0.255")
    data, addr = sent[0]
    assert data[:6] == b"\xff" * 6 and len(data) == 102 and addr == ("192.168.0.255", 9)


# ---- Mises à jour de l'application ----
def _release(monkeypatch, tag):
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(updates, "UPDATE_REPO", "owner/app")
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda *a, **k: Resp(
        json.dumps({"tag_name": tag, "html_url": "https://x/r"}).encode()))


@pytest.mark.parametrize("tag, newer", [("v99.0.0", True), ("v0.1.0", False)])
def test_verification_des_versions(monkeypatch, tag, newer):
    _release(monkeypatch, tag)
    assert updates.check_latest()["newer"] is newer


def test_verification_desactivee_sans_depot(monkeypatch):
    monkeypatch.setattr(updates, "UPDATE_REPO", "")
    assert not updates.enabled()
    with pytest.raises(RuntimeError):
        updates.check_latest()


# ---- Outils de l'assistant (lecture seule) ----
@pytest.mark.parametrize("tool, module, func, value", [
    ("get_system_overview", system, "get_overview", {"model": "TS-X"}),
    ("list_containers", docker, "list_containers",
     [{"name": "web", "image": "nginx", "state": "running"}]),
    ("list_apps", qpkg, "list_qpkgs", [{"name": "Plex", "version": "1", "enabled": True}]),
    ("get_volumes", system, "get_volumes", [{"mount": "/share/V"}]),
])
def test_outils_assistant(monkeypatch, tool, module, func, value):
    monkeypatch.setattr(module, func, lambda *a, **k: value)
    assert tool in {t["name"] for t in assistant.TOOLS}
    out = assistant._dispatch(object(), tool, {})
    assert any(str(v) in out for v in (["TS-X", "nginx", "Plex", "/share/V"]))


def test_outil_inconnu():
    assert "inconnu" in assistant._dispatch(object(), "rm_everything", {}).lower()


def test_commande_refusee_par_l_assistant(fake_ssh):
    out = assistant._dispatch(fake_ssh(), "run_readonly_command", {"command": "reboot"})
    assert "refusée" in out


# ---- Export « Infrastructure-as-Code » ----
def test_export_conteneurs_et_compose(fake_ssh, tmp_path):
    from qnap_toolbox.qnap import export_config
    inspect = [{
        "Name": "/web", "Config": {"Image": "nginx:latest", "Env": [], "Labels": {
            "com.docker.compose.project": "site",
            "com.docker.compose.project.working_dir": "/share/Container/site",
            "com.docker.compose.project.config_files": "docker-compose.yml"}},
        "HostConfig": {}, "Mounts": [],
    }]
    ssh = fake_ssh({**DOCKER, "ps -aq": "abc123\n", "inspect": json.dumps(inspect),
                    "cat '/share/Container/site/docker-compose.yml'": "services: {}\n",
                    "cat /share/Container/site/docker-compose.yml": "services: {}\n"})
    bundle = export_config.collect(ssh)
    assert bundle["containers"][0]["compose_project"] == "site"
    assert list(bundle["compose_files"]) == ["/share/Container/site/docker-compose.yml"]
    files = export_config.write_export(bundle, str(tmp_path / "export"), host="nas")
    assert any(f.endswith("docker-run-all.sh") for f in files)
    script = (tmp_path / "export" / "docker-run-all.sh").read_text(encoding="utf-8")
    assert "docker run -d" in script and "nginx:latest" in script


def test_export_sans_conteneur(fake_ssh):
    from qnap_toolbox.qnap import export_config
    assert export_config.collect(fake_ssh(DOCKER)) == {"containers": [], "compose_files": {}}


# ---- Audit 2026-11 : lots de fiabilité ----
def test_sshd_config_premiere_occurrence_et_match():
    from qnap_toolbox.qnap.security import parse_sshd_config
    text = ("PermitRootLogin no\nPasswordAuthentication no\n"
            "PermitRootLogin yes\n"                      # ignorée : la première l'emporte
            "Match User backup\n    PasswordAuthentication yes\n")   # bloc Match : ignoré
    cfg = parse_sshd_config(text)
    assert cfg["permitrootlogin"] == "no" and cfg["passwordauthentication"] == "no"


def test_corbeille_vide_selon_la_postcondition(fake_ssh):
    from qnap_toolbox.qnap import diskusage
    ssh = fake_ssh()
    assert diskusage.empty_recycle(ssh, "/share/Public/@Recycle", lambda _: None)
    assert "ls -A" in ssh.commands[-1] and "echo done" not in ssh.commands[-1]


def test_cache_docker_lie_a_la_session(fake_ssh, monkeypatch):
    from conftest import FakeResult
    ssh = fake_ssh({"_ping": FakeResult("", rc=7)})
    assert docker.api_available(ssh) is False
    assert docker.api_known_available(ssh) is False
    ssh.session_cache["api"] = (False, 0.0)          # échec ancien : nouveau sondage
    ssh.responses["_ping"] = "OK"
    assert docker.api_available(ssh) is True
    ssh.session_cache = {}                           # reconnexion : tout est resondé
    assert docker.api_known_available(ssh) is None


def test_find_docker_un_seul_parcours(fake_ssh):
    ssh = fake_ssh({"command -v docker": "/share/CACHEDEV1_DATA/.qpkg/container-station/bin/docker\n"})
    assert docker.find_docker(ssh).endswith("/bin/docker")
    assert len(ssh.commands) == 1 and "for p in" in ssh.commands[0]
    assert docker.find_docker(ssh) and len(ssh.commands) == 1          # mémorisé


def test_stack_existant_jamais_ecrase(fake_ssh, monkeypatch):
    monkeypatch.setattr(docker, "find_docker", lambda ssh: "/usr/bin/docker")
    monkeypatch.setattr(docker, "stacks_dir", lambda ssh: "/share/Container")
    ssh = fake_ssh({"test -f": "yes"})
    lines = []
    assert docker.deploy_compose(ssh, "kuma", "services: {}", lines.append) is False
    assert any("existe déjà" in line for line in lines)
    assert not any("mkdir" in c for c in ssh.commands)
    assert docker.stack_exists(ssh, "kuma") == "/share/Container/kuma/docker-compose.yml"


def test_installation_sans_nom_attend_une_nouvelle_section(fake_ssh, monkeypatch):
    from qnap_toolbox.qnap import qpkg
    monkeypatch.setattr(qpkg.time, "sleep", lambda s: None)
    conf = "[Plex]\nName = Plex\nVersion = 1\n"
    ssh = fake_ssh({"cat /etc/config/qpkg.conf": conf})
    lines = []
    assert qpkg._wait_install(ssh, lines.append, "", "", timeout=0.01, known={"Plex"}) is False
    ssh.responses["cat /etc/config/qpkg.conf"] = conf + "[Nouvelle]\nName = Nouvelle\nVersion = 2\n"
    assert qpkg._wait_install(ssh, lines.append, "", "", timeout=5, known={"Plex"}) is True
    assert any("Nouvelle" in line for line in lines)


def test_masquage_des_secrets_a_l_export():
    from qnap_toolbox.qnap.export_config import MASK, mask_secrets
    script = "docker run -d \\\n  -e 'DB_PASSWORD=s3cr3t' \\\n  -e 'API_TOKEN=abc' \\\n  -e TZ=Europe/Paris \\\n  img"
    masked = mask_secrets(script)
    assert "s3cr3t" not in masked and "abc" not in masked and "TZ=Europe/Paris" in masked
    assert f"'DB_PASSWORD={MASK}'" in masked
    compose = "services:\n  db:\n    environment:\n      - POSTGRES_PASSWORD=pg\n      MYSQL_ROOT_PASSWORD: root\n      TZ: UTC\n    image: db\n"
    out = mask_secrets(compose)
    assert "pg" not in out.split("POSTGRES_PASSWORD=")[1].splitlines()[0]
    assert f"MYSQL_ROOT_PASSWORD: {MASK}" in out and "TZ: UTC" in out and "image: db" in out


def test_export_masque_par_defaut(tmp_path):
    from qnap_toolbox.qnap import export_config
    bundle = {"containers": [{"name": "a", "image": "i", "run_cmd": "docker run -e 'PASS=x' i",
                              "compose_project": "", "compose_files": []}],
              "compose_files": {"/share/Container/s/docker-compose.yml": "SECRET_KEY: k\n"}}
    export_config.write_export(bundle, str(tmp_path / "e"), host="nas")
    assert "PASS=x" not in (tmp_path / "e" / "docker-run-all.sh").read_text(encoding="utf-8")
    assert "SECRET_KEY: k" not in (tmp_path / "e" / "compose" / "s" / "docker-compose.yml").read_text(encoding="utf-8")
    export_config.write_export(bundle, str(tmp_path / "f"), host="nas", mask=False)
    assert "PASS=x" in (tmp_path / "f" / "docker-run-all.sh").read_text(encoding="utf-8")


def test_sans_release_la_version_est_a_jour(monkeypatch):
    import urllib.error

    def raise_404(*a, **k):
        raise urllib.error.HTTPError("u", 404, "Not Found", {}, None)

    monkeypatch.setattr(updates, "UPDATE_REPO", "owner/app")
    monkeypatch.setattr(updates.urllib.request, "urlopen", raise_404)
    assert updates.check_latest()["newer"] is False
    assert updates.enabled()                                  # dépôt renseigné (REL-34)


def test_retention_des_sauvegardes_plex(fake_ssh):
    from qnap_toolbox.qnap import plex
    listing = "\n".join(["plex-20260101-000000", "plex-20260201-000000", "plex-20260301-000000",
                         "plex-20260401-000000", "plex-full-20260101-000000",
                         "plex-full-20260401-000000", "autre-dossier", "plex-$(reboot)"])
    ssh = fake_ssh({"ls -1": listing})
    removed = plex.prune_backups(ssh, "/share/CACHEDEV1_DATA", lambda _: None)
    assert removed == ["/share/CACHEDEV1_DATA/.qtb-backup/plex-full-20260101-000000",
                       "/share/CACHEDEV1_DATA/.qtb-backup/plex-20260101-000000"]
    assert not any("reboot" in c or "autre-dossier" in c for c in ssh.commands if "rm -rf" in c)


def test_fenetre_glissante_de_l_assistant():
    cl = assistant.ClaudeAssistant(config=None, ssh=None)
    for i in range(15):
        cl.messages.append({"role": "user", "content": f"question {i}"})
        cl.messages.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}",
                                                               "name": "get_volumes", "input": {}}]})
        cl.messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}",
                                                          "content": "x" * 5000}]})
        cl.messages.append({"role": "assistant", "content": [{"type": "text", "text": "réponse"}]})
    cl.trim_history()
    questions = [m for m in cl.messages if cl._is_question(m)]
    assert len(questions) == assistant.MAX_TURNS and questions[0]["content"] == "question 3"
    results = [b for m in cl.messages if isinstance(m["content"], list) for b in m["content"]
               if b.get("type") == "tool_result"]
    assert results[-1]["content"] == "x" * 5000                 # tours récents : intacts
    assert results[0]["content"] == assistant.OMITTED            # tours anciens : allégés
    assert cl._SYSTEM[0]["cache_control"] and cl._TOOLS[-1]["cache_control"]
    assert "cache_control" not in assistant.TOOLS[-1]
