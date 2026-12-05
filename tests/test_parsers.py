"""Analyse des données du NAS et des registres."""

import pytest

from qnap_toolbox.qnap import docker, plex, qpkg, registry, system


# ---- API Docker (PERF-01) ----
def test_format_ports_dedup_and_order():
    ports = [
        {"IP": "0.0.0.0", "PrivatePort": 443, "PublicPort": 8086, "Type": "tcp"},
        {"IP": "::", "PrivatePort": 443, "PublicPort": 8086, "Type": "tcp"},
        {"PrivatePort": 80, "Type": "tcp"},
    ]
    assert docker._format_ports(ports) == "80/tcp, 0.0.0.0:8086->443/tcp"
    assert docker._format_ports(None) == ""


@pytest.mark.parametrize("status, health", [
    ("Up 3 days (healthy)", "healthy"),
    ("Up 2 hours (unhealthy)", "unhealthy"),
    ("Up 5 seconds (health: starting)", "starting"),
    ("Exited (0) 2 days ago", ""),
    ("", ""),
])
def test_health(status, health):
    assert docker._health(status) == health


def test_container_from_api():
    c = docker.container_from_api({
        "Id": "abc", "Names": ["/qbittorrent"], "Image": "lscr.io/linuxserver/qbittorrent",
        "State": "running", "Status": "Up 1 hour (healthy)", "Created": 1700000000,
        "Ports": [{"IP": "0.0.0.0", "PrivatePort": 6364, "PublicPort": 6364, "Type": "tcp"}],
    })
    assert c["name"] == "qbittorrent" and c["health"] == "healthy"
    assert c["ports"] == "0.0.0.0:6364->6364/tcp"
    assert c["created"].startswith("2023-11-")


def test_digests_from_api():
    images = [
        {"RepoTags": ["mongo:4.4"], "RepoDigests": ["mongo@sha256:aaa"]},
        {"RepoTags": ["lscr.io/linuxserver/plex:latest"],
         "RepoDigests": ["lscr.io/linuxserver/plex@sha256:bbb"]},
        {"RepoTags": ["<none>:<none>"], "RepoDigests": []},
        {"RepoTags": ["local/build:dev"], "RepoDigests": []},
    ]
    wanted = ["docker.io/library/mongo:4.4", "lscr.io/linuxserver/plex",
              "local/build:dev", "nginx@sha256:ccc"]
    assert docker.digests_from_api(images, wanted) == {
        "docker.io/library/mongo:4.4": "sha256:aaa",
        "lscr.io/linuxserver/plex": "sha256:bbb",
        "local/build:dev": "",
        "nginx@sha256:ccc": "sha256:ccc",
    }


# ---- Registres ----
@pytest.mark.parametrize("image, registry_host, repo, tag", [
    ("nginx", "registry-1.docker.io", "library/nginx", "latest"),
    ("nginx:1.27", "registry-1.docker.io", "library/nginx", "1.27"),
    ("linuxserver/plex", "registry-1.docker.io", "linuxserver/plex", "latest"),
    ("docker.io/library/mongo:4.4", "registry-1.docker.io", "library/mongo", "4.4"),
    ("ghcr.io/home-assistant/home-assistant:stable", "ghcr.io",
     "home-assistant/home-assistant", "stable"),
    ("localhost:5000/app:v1", "localhost:5000", "app", "v1"),
])
def test_parse_image_ref(image, registry_host, repo, tag):
    ref = registry.parse_image_ref(image)
    assert (ref["registry"], ref["repo"], ref["tag"]) == (registry_host, repo, tag)


def test_check_image_local_digest():
    assert registry.check_image("x", "")["status"] == "local"


def test_check_many_parallel_and_dedup(monkeypatch):
    calls = []

    def fake_check(image, digest, timeout=12):
        calls.append(image)
        return {"image": image, "status": "update" if image == "a" else "up_to_date"}

    monkeypatch.setattr(registry, "check_image", fake_check)
    out = registry.check_many([("c1", "a", "d1"), ("c2", "a", "d1"), ("c3", "b", "d2")])
    assert sorted(calls) == ["a", "b"]            # image identique interrogée une fois
    assert out["c1"]["status"] == out["c2"]["status"] == "update"
    assert out["c3"]["status"] == "up_to_date"
    assert registry.check_many([]) == {}


# ---- Versions ----
@pytest.mark.parametrize("latest, installed, newer", [
    ("1.41.0.8992-8463ad060", "1.40.5.8921-836b34c27", True),
    ("1.40.5.8921-836b34c27", "1.40.5.8921-836b34c27", False),
    ("1.40.10", "1.40.9", True),
    ("", "1.0", False),
])
def test_plex_version_is_newer(latest, installed, newer):
    assert plex.version_is_newer(latest, installed) is newer


def test_parse_version_numeric_order():
    assert qpkg.parse_version("1.2.10") > qpkg.parse_version("1.2.9")


# ---- Système ----
def test_parse_meminfo():
    info = system.parse_meminfo("MemTotal: 8000000 kB\nMemFree: 1000000 kB\n"
                                "MemAvailable: 2000000 kB\n")
    assert info["total_mb"] == 7812
    assert info["used_mb"] == 5859
    assert round(info["pct"]) == 75
    assert system.parse_meminfo("")["pct"] == 0.0
