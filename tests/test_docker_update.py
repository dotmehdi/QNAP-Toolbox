"""Mise à jour d'un conteneur compose : le label de service, contrôlé par l'image, ne
doit jamais atteindre le shell sans échappement (audit 2026-11, SEC-20)."""

import json

import pytest

from qnap_toolbox.qnap import docker


def _inspect(service: str) -> str:
    return json.dumps([{
        "Name": "/app", "State": {"Running": True},
        "Config": {"Image": "evil/app:latest", "Labels": {
            "com.docker.compose.project": "stack",
            "com.docker.compose.project.working_dir": "/share/Container/stack",
            "com.docker.compose.service": service}},
        "HostConfig": {},
    }])


@pytest.fixture
def nas(fake_ssh, monkeypatch):
    monkeypatch.setattr(docker, "api_available", lambda ssh: False)
    monkeypatch.setattr(docker, "find_docker", lambda ssh: "/usr/bin/docker")
    return fake_ssh


def test_service_malveillant_refuse(nas):
    ssh = nas({"inspect": _inspect("app; reboot")})
    with pytest.raises(RuntimeError, match="invalide"):
        docker.update_container(ssh, "app", lambda _line: None)
    assert not any("reboot" in c for c in ssh.commands if "compose" in c)


def test_service_legitime_echappe(nas):
    ssh = nas({"inspect": _inspect("web")})
    assert docker.update_container(ssh, "app", lambda _line: None) is True
    compose = next(c for c in ssh.commands if "up -d" in c)
    assert compose.endswith("up -d web") and "cd /share/Container/stack" in compose


class _ComposeFails:
    """NAS où `docker compose` existe mais où `up -d` échoue (port déjà pris…)."""

    def __init__(self, fake):
        self.fake = fake

    def __call__(self, responses):
        ssh = self.fake(responses)
        ssh.run_stream = lambda cmd, on_line, timeout=1800, root=False: (
            ssh.commands.append(cmd) or (1 if "up -d" in cmd else 0))
        return ssh


def test_echec_compose_ni_relance_ni_recreation_manuelle(nas, monkeypatch):
    """Constaté sous Windows : un vrai échec de `docker compose up` relançait avec
    docker-compose v1 (absent) puis, pour une mise à jour, recréait le conteneur par
    l'API, hors de son projet compose."""
    monkeypatch.setattr(docker, "api_available", lambda ssh: True)
    ssh = _ComposeFails(nas)({"inspect": _inspect("web")})
    lines = []
    assert docker.update_container(ssh, "app", lines.append) is False
    assert sum("up -d" in c for c in ssh.commands) == 1
    assert not any("/containers/create" in c for c in ssh.commands)


def test_deploiement_compose_un_seul_up(nas, monkeypatch):
    import contextlib
    import io
    monkeypatch.setattr(docker, "stacks_dir", lambda ssh: "/share/Container")
    ssh = _ComposeFails(nas)({})
    ssh.sftp = lambda: type("S", (), {"open": lambda *a: contextlib.nullcontext(io.StringIO()),
                                      "close": lambda self: None})()
    lines = []
    assert docker.deploy_compose(ssh, "qtb-test", "services: {}", lines.append) is False
    assert sum("up -d" in c for c in ssh.commands) == 1
    assert lines[-1] == "✖ Échec du déploiement compose."


# ---- Audit 2026-11, REL-22 : recréation intégrale par l'API Docker ----
INSPECT_FULL = {
    "Id": "abcdef123456789", "Name": "/vault", "Image": "sha256:old",
    "State": {"Running": True},
    "Config": {"Hostname": "abcdef123456", "User": "1000:1000", "WorkingDir": "/data",
               "Entrypoint": ["/start.sh"], "Cmd": ["serve"], "Env": ["A=1"],
               "Labels": {"org.opencontainers.image.title": "vault"},
               "Healthcheck": {"Test": ["CMD", "true"]}, "Image": "vaultwarden/server:latest",
               "ExposedPorts": {"80/tcp": {}}, "Tty": False, "OpenStdin": False},
    "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "Memory": 268435456,
                   "Binds": ["/share/Container/vault:/data"], "ContainerIDFile": "",
                   "PortBindings": {"80/tcp": [{"HostIp": "", "HostPort": "8222"}]},
                   "LogConfig": {"Type": "json-file"}, "NetworkMode": "bridge"},
    "NetworkSettings": {"Networks": {
        "bridge": {"Aliases": ["abcdef123456", "vault"], "IPAMConfig": None},
        "backend": {"Aliases": ["vault-b"], "IPAMConfig": {"IPv4Address": "10.0.0.5"}}}},
}
OLD_IMAGE = {"Config": {"Cmd": ["serve"], "Entrypoint": ["/old-start.sh"]}}


def test_create_spec_reprend_toute_la_configuration():
    spec = docker.create_spec(INSPECT_FULL, "vaultwarden/server:latest", OLD_IMAGE)
    cfg, host, nets = spec["config"], spec["host"], spec["endpoints"]
    assert cfg["Image"] == "vaultwarden/server:latest"
    assert "Hostname" not in cfg                                  # nom par défaut = id
    assert cfg["Entrypoint"] == ["/start.sh"]                      # explicite : conservé
    assert "Cmd" not in cfg                                        # celui de l'image : la nouvelle décide
    for key in ("User", "WorkingDir", "Env", "Labels", "Healthcheck", "ExposedPorts"):
        assert key in cfg, key
    assert host["Memory"] == 268435456 and host["LogConfig"] == {"Type": "json-file"}
    assert "ContainerIDFile" not in host
    assert nets["bridge"] == {"Aliases": ["vault"]}
    assert nets["backend"] == {"Aliases": ["vault-b"], "IPAMConfig": {"IPv4Address": "10.0.0.5"}}
    kept = docker.describe_spec(spec)
    assert "entrypoint" in kept and "healthcheck" in kept and "2 réseau(x)" in kept


def test_create_spec_ne_fige_pas_ce_qui_vient_de_l_image():
    """Constaté sous Windows (qtb-test, nginx:stable) : « 9 variable(s), 2 label(s) » au lieu
    de 2 et 1 — PATH, NGINX_VERSION et le label maintainer de l'image étaient recopiés."""
    inspect = {"Id": "x" * 64, "Config": {
        "User": "101:101", "WorkingDir": "/",
        "Env": ["TZ=Europe/Paris", "DEMO_PASSWORD=secret123", "PATH=/usr/bin",
                "NGINX_VERSION=1.28.0"],
        "Labels": {"qtb.test": "1", "maintainer": "NGINX", "version": "local"},
        "StopSignal": "SIGQUIT", "Cmd": ["nginx", "-g", "daemon off;"]}}
    old_image = {"Config": {
        "User": "", "WorkingDir": "/", "Env": ["PATH=/usr/bin", "NGINX_VERSION=1.28.0"],
        "Labels": {"maintainer": "NGINX", "version": "image"}, "StopSignal": "SIGQUIT",
        "Cmd": ["nginx", "-g", "daemon off;"]}}
    cfg = docker.create_spec(inspect, "nginx:stable", old_image)["config"]
    assert cfg["Env"] == ["TZ=Europe/Paris", "DEMO_PASSWORD=secret123"]
    assert cfg["Labels"] == {"qtb.test": "1", "version": "local"}   # valeur modifiée : gardée
    assert cfg["User"] == "101:101"                                 # explicite : gardé
    for key in ("WorkingDir", "StopSignal", "Cmd"):
        assert key not in cfg, key
    kept = docker.describe_spec({"config": cfg, "host": {}, "endpoints": {}})
    assert "2 variable(s)" in kept and "2 label(s)" in kept


def _api_nas(fake_ssh, create_rc="201"):
    return fake_ssh({
        "_ping": "OK",
        "pull": "",
        "/containers/create": '{"Id": "new1"}\n' + create_rc,
        "/stop": "\n204", "/rename": "\n204", "/start": "\n204", "-X DELETE": "\n204",
        "/networks/": "\n200",
        "/images/": json.dumps(OLD_IMAGE) + "\n200",
        "/containers/vault/json": json.dumps(INSPECT_FULL) + "\n200",
    })


def test_mise_a_jour_par_api(fake_ssh, monkeypatch):
    monkeypatch.setattr(docker, "find_docker", lambda ssh: "/usr/bin/docker")
    ssh = _api_nas(fake_ssh)
    lines = []
    assert docker.update_container(ssh, "vault", lines.append) is True
    create = next(c for c in ssh.commands if "/containers/create" in c)
    assert "HostConfig" in create and "NetworkingConfig" in create and "name=vault" in create
    assert any("/networks/backend/connect" in c for c in ssh.commands)   # 2ᵉ réseau rattaché
    assert any("-X DELETE" in c and "vault-old-qtb" in c for c in ssh.commands)
    assert any("configuration reprise intégralement" in line for line in lines)


def test_mise_a_jour_par_api_restaure_en_cas_d_echec(fake_ssh, monkeypatch):
    monkeypatch.setattr(docker, "find_docker", lambda ssh: "/usr/bin/docker")
    ssh = _api_nas(fake_ssh, create_rc="400")
    lines = []
    assert docker.update_container(ssh, "vault", lines.append) is False
    renames = [c for c in ssh.commands if "/rename" in c]
    assert "name=vault-old-qtb" in renames[0] and "name=vault" in renames[-1]
    assert any("/containers/vault/start" in c for c in ssh.commands)      # relancé
    assert not any("-X DELETE" in c for c in ssh.commands)


def test_repli_docker_run_annonce_les_pertes(nas):
    from conftest import FakeResult
    ssh = nas({"inspect": json.dumps([{**INSPECT_FULL, "Config": {
        **INSPECT_FULL["Config"], "Labels": {}}}]), "stop": FakeResult("", rc=1, err="busy")})
    lines = []
    assert docker.update_container(ssh, "vault", lines.append) is False
    assert any("Non conservés" in line for line in lines)
    assert not any("rename" in c for c in ssh.commands)        # arrêt refusé : rien modifié
