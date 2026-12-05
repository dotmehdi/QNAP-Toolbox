"""Container Station (Docker) : liste, actions, mise à jour, recréation."""

import json
import posixpath
import re
import shlex
import time
import urllib.parse
from datetime import datetime

from ..logging_setup import get_logger

log = get_logger("docker")

DOCKER_SOCK = "/var/run/docker.sock"
ALLOWED_ACTIONS = {"start", "stop", "restart", "pause", "unpause", "kill"}
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
API_RETRY_S = 60            # un échec de sondage de l'API est réessayé après ce délai


def _cache(ssh) -> dict:
    """Mémoire liée à la session SSH (vidée à chaque connexion : audit REL-26). Les anciens
    caches par hôte survivaient à une reconnexion : Container Station arrêté au premier
    sondage condamnait toute la session au repli CLI (22 s par liste)."""
    cache = getattr(ssh, "session_cache", None)
    if cache is None:
        cache = ssh.session_cache = {}
    return cache


class DockerAPIError(RuntimeError):
    pass


def _check_id(container_id: str) -> str:
    """Identifiant ou nom de conteneur valide (défense en profondeur avant quotage)."""
    if not _ID_RE.match(container_id or ""):
        raise RuntimeError(f"Identifiant de conteneur invalide : {container_id!r}")
    return container_id


def find_docker(ssh) -> str:
    cache = _cache(ssh)
    if "docker_bin" in cache:
        return cache["docker_bin"]
    # Un seul parcours des emplacements connus : `ls … | head -1` renvoyait 0 même sans
    # résultat et masquait le dernier repli (audit REL-33).
    res = ssh.run(
        "command -v docker || for p in /share/*/.qpkg/container-station/bin/docker "
        "/usr/local/bin/docker; do [ -x \"$p\" ] && echo \"$p\" && break; done", timeout=20)
    path = res.out.strip().splitlines()[0].strip() if res.out.strip() else ""
    if not path:
        raise RuntimeError("Docker introuvable — Container Station est-il installé et démarré ?")
    cache["docker_bin"] = path
    return path


# ---------------------------------------------------------------- API Docker Engine
#
# Mesure sur un NAS de test (audit PERF-01) : `docker ps -a` = 22,4 s, alors que la même
# requête sur l'API du démon (socket Unix, accessible au groupe administrators) répond
# en 0,03 s. Toutes les lectures passent par l'API ; la CLI reste un repli.

def _api(ssh, path: str, method: str = "GET", timeout: int = 30, data=None):
    """Appel de l'API du démon. `data` (dict) est envoyé en JSON (POST de création…)."""
    url = shlex.quote("http://localhost" + path)
    body = ""
    if data is not None:
        body = (" -H 'Content-Type: application/json' --data-binary "
                f"{shlex.quote(json.dumps(data, separators=(',', ':')))}")
    cmd = (f"curl -s --max-time {int(timeout)} -X {method} -w '\\n%{{http_code}}' "
           f"--unix-socket {DOCKER_SOCK}{body} {url}")
    res = ssh.run(cmd, timeout=timeout + 10)
    if not res.ok:
        raise DockerAPIError(f"API Docker injoignable (curl rc={res.rc}) : {res.err.strip()[:200]}")
    body, _, code = res.out.rpartition("\n")
    try:
        status = int(code.strip())
    except ValueError as e:
        raise DockerAPIError("Réponse de l'API Docker illisible.") from e
    if status >= 400:
        raise DockerAPIError(f"API Docker : HTTP {status} {body.strip()[:200]}")
    return json.loads(body) if body.strip() else None


def api_available(ssh) -> bool:
    """L'API du démon répond-elle ? Un succès est mémorisé pour la session ; un échec
    (Container Station en cours de démarrage) est réessayé après `API_RETRY_S`."""
    cache = _cache(ssh)
    entry = cache.get("api")
    if entry and (entry[0] or time.monotonic() - entry[1] < API_RETRY_S):
        return entry[0]
    try:
        res = ssh.run(f"curl -s --max-time 5 --unix-socket {DOCKER_SOCK} "
                      "http://localhost/_ping", timeout=15)
        ok = res.ok and res.out.strip() == "OK"
    except Exception:
        ok = False
    cache["api"] = (ok, time.monotonic())
    log.info("API Docker via socket : %s", "disponible" if ok else "indisponible")
    return ok


def api_known_available(ssh) -> bool | None:
    """Dernier résultat du sondage de l'API, sans appel réseau (None : jamais sondée)."""
    entry = _cache(ssh).get("api")
    return entry[0] if entry else None


def _format_ports(ports: list) -> str:
    seen, out = set(), []
    for p in sorted(ports or [], key=lambda x: (x.get("PrivatePort", 0), x.get("IP", ""))):
        private, proto = p.get("PrivatePort"), p.get("Type", "tcp")
        public, ip = p.get("PublicPort"), p.get("IP", "")
        text = f"{ip or '0.0.0.0'}:{public}->{private}/{proto}" if public else f"{private}/{proto}"  # nosec B104 # texte affiché, aucune écoute réseau
        key = (public, private, proto)          # IPv4/IPv6 en double : une seule entrée
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    return ", ".join(out)


def _health(status: str) -> str:
    low = (status or "").lower()
    if "(unhealthy)" in low:
        return "unhealthy"
    if "(healthy)" in low:
        return "healthy"
    if "health: starting" in low:
        return "starting"
    return ""


def container_from_api(c: dict) -> dict:
    """Convertit une entrée de `/containers/json` au format interne de l'application."""
    names = c.get("Names") or [""]
    created = c.get("Created")
    return {
        "id": c.get("Id", ""),
        "name": names[0].lstrip("/"),
        "image": c.get("Image", ""),
        "state": c.get("State", ""),
        "status": c.get("Status", ""),
        "health": _health(c.get("Status", "")),
        "ports": _format_ports(c.get("Ports")),
        "created": datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M") if created else "",
    }


def list_containers(ssh) -> list[dict]:
    if api_available(ssh):
        try:
            data = _api(ssh, "/containers/json?all=1")
            containers = [container_from_api(c) for c in data or []]
            containers.sort(key=lambda c: (c["state"] != "running", c["name"].lower()))
            return containers
        except (DockerAPIError, ValueError) as e:
            log.warning("Liste via API impossible, repli CLI : %s", e)
    return _list_containers_cli(ssh)


def _list_containers_cli(ssh) -> list[dict]:
    # Le démon Container Station peut mettre 30 s et plus à répondre :
    # timeouts larges sur toutes les commandes docker.
    docker = find_docker(ssh)
    res = ssh.run(f"{docker} ps -a --no-trunc --format '{{{{json .}}}}'", timeout=180)
    if not res.ok:
        raise RuntimeError(f"docker ps a échoué : {res.text}")
    containers = []
    for line in res.out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            c = json.loads(line)
        except json.JSONDecodeError:
            continue
        containers.append({
            "id": c.get("ID", ""),
            "name": c.get("Names", ""),
            "image": c.get("Image", ""),
            "state": c.get("State", ""),
            "status": c.get("Status", ""),
            "health": _health(c.get("Status", "")),
            "ports": c.get("Ports", ""),
            "created": c.get("CreatedAt", ""),
        })
    containers.sort(key=lambda c: (c["state"] != "running", c["name"].lower()))
    return containers


def container_action(ssh, container_id: str, action: str):
    """action : start | stop | restart | pause | unpause | kill"""
    if action not in ALLOWED_ACTIONS:
        raise RuntimeError(f"Action Docker non autorisée : {action}")
    docker = find_docker(ssh)
    res = ssh.run(f"{docker} {action} {shlex.quote(_check_id(container_id))}", timeout=300)
    if not res.ok:
        raise RuntimeError(f"docker {action} a échoué : {res.text}")
    return res


def remove_container(ssh, container_id: str, force: bool = True):
    docker = find_docker(ssh)
    flag = "-f" if force else ""
    res = ssh.run(f"{docker} rm {flag} {shlex.quote(_check_id(container_id))}", timeout=180)
    if not res.ok:
        raise RuntimeError(f"docker rm a échoué : {res.text}")
    return res


def container_logs(ssh, container_id: str, tail: int = 300) -> str:
    docker = find_docker(ssh)
    lines = max(1, min(int(tail), 5000))     # borne : évite de saturer la mémoire
    res = ssh.run(f"{docker} logs --tail {lines} {shlex.quote(_check_id(container_id))} 2>&1",
                  timeout=120)
    return res.out or res.err


def inspect_container(ssh, container_id: str) -> dict:
    cid = _check_id(container_id)
    if api_available(ssh):
        try:
            data = _api(ssh, f"/containers/{urllib.parse.quote(cid)}/json")
            if data:
                return data
        except (DockerAPIError, ValueError) as e:
            log.warning("Inspection via API impossible, repli CLI : %s", e)
    docker = find_docker(ssh)
    res = ssh.run(f"{docker} inspect {shlex.quote(cid)}", timeout=120)
    if not res.ok:
        raise RuntimeError(f"docker inspect a échoué : {res.text}")
    data = json.loads(res.out)
    if not data:
        raise RuntimeError("Conteneur introuvable.")
    return data[0]


def inspect_all(ssh, running_only: bool = False) -> list[dict] | None:
    """`docker inspect` de tous les conteneurs par l'API (audit PERF-22 : la CLI mettait
    plus de 20 s). Renvoie None si l'API est indisponible, pour laisser l'appelant se
    replier sur la CLI."""
    if not api_available(ssh):
        return None
    try:
        listing = _api(ssh, "/containers/json" + ("" if running_only else "?all=1")) or []
        return [_api(ssh, f"/containers/{urllib.parse.quote(c['Id'])}/json")
                for c in listing if c.get("Id")]
    except (DockerAPIError, ValueError, KeyError) as e:
        log.warning("Inspection via API impossible, repli CLI : %s", e)
        return None


def update_container_settings(ssh, container_id: str, new_name: str = "",
                              restart_policy: str = "", memory_mb: int = 0,
                              cpus: float = 0.0):
    docker = find_docker(ssh)
    cid = shlex.quote(_check_id(container_id))
    results = []
    flags = []
    if restart_policy:
        if restart_policy not in ("no", "always", "unless-stopped", "on-failure"):
            raise RuntimeError(f"Politique de redémarrage invalide : {restart_policy}")
        flags.append(f"--restart={restart_policy}")
    if memory_mb > 0:
        flags.append(f"--memory={int(memory_mb)}m --memory-swap=-1")
    if cpus > 0:
        flags.append(f"--cpus={float(cpus):g}")
    if flags:
        res = ssh.run(f"{docker} update {' '.join(flags)} {cid}", timeout=120)
        if not res.ok:
            raise RuntimeError(f"docker update a échoué : {res.text}")
        results.append(res)
    if new_name:
        res = ssh.run(f"{docker} rename {cid} {shlex.quote(new_name)}", timeout=60)
        if not res.ok:
            raise RuntimeError(f"docker rename a échoué : {res.text}")
        results.append(res)
    return results


def compose_info(inspect: dict) -> dict | None:
    labels = (inspect.get("Config") or {}).get("Labels") or {}
    project = labels.get("com.docker.compose.project")
    if not project:
        return None
    return {
        "project": project,
        "service": labels.get("com.docker.compose.service", ""),
        "workdir": labels.get("com.docker.compose.project.working_dir", ""),
        "config_files": labels.get("com.docker.compose.project.config_files", ""),
    }


def build_run_command(inspect: dict) -> str:
    """Reconstruit une commande `docker run` à partir de docker inspect."""
    config = inspect.get("Config") or {}
    host = inspect.get("HostConfig") or {}
    parts = ["docker run -d"]
    name = (inspect.get("Name") or "").lstrip("/")
    if name:
        parts.append(f"--name {shlex.quote(name)}")

    policy = (host.get("RestartPolicy") or {}).get("Name") or ""
    if policy and policy != "no":
        retries = (host.get("RestartPolicy") or {}).get("MaximumRetryCount") or 0
        parts.append(f"--restart={shlex.quote(policy)}"
                     + (f":{int(retries)}" if policy == "on-failure" and retries else ""))

    network = host.get("NetworkMode") or ""
    if network and network not in ("default", "bridge"):
        parts.append(f"--network={shlex.quote(network)}")

    if host.get("Privileged"):
        parts.append("--privileged")
    for cap in host.get("CapAdd") or []:
        parts.append(f"--cap-add={shlex.quote(cap)}")
    for dev in host.get("Devices") or []:
        src = dev.get("PathOnHost", "")
        dst = dev.get("PathInContainer", src)
        if src:
            parts.append(f"--device={shlex.quote(src + ':' + dst)}")

    for port, bindings in (host.get("PortBindings") or {}).items():
        for b in bindings or []:
            hp = b.get("HostPort", "")
            hip = b.get("HostIp", "")
            prefix = f"{hip}:" if hip and hip not in ("0.0.0.0", "::") else ""  # nosec B104 # simple comparaison, aucune écoute réseau
            if hp:
                parts.append(f"-p {shlex.quote(prefix + hp + ':' + port)}")

    for m in inspect.get("Mounts") or []:
        dst = m.get("Destination", "")
        ro = ":ro" if not m.get("RW", True) else ""
        if m.get("Type") == "bind":
            parts.append(f"-v {shlex.quote(m.get('Source', ''))}:{shlex.quote(dst)}{ro}")
        elif m.get("Type") == "volume" and m.get("Name"):
            parts.append(f"-v {shlex.quote(m['Name'])}:{shlex.quote(dst)}{ro}")

    for env in config.get("Env") or []:
        if env.startswith(("PATH=", "HOME=", "LANG=", "HOSTNAME=")):
            continue
        parts.append(f"-e {shlex.quote(env)}")

    image = config.get("Image", "")
    parts.append(shlex.quote(image))

    cmd = config.get("Cmd")
    if cmd:
        parts.append(" ".join(shlex.quote(str(c)) for c in cmd))
    return " \\\n  ".join(parts)


# Champs de `Config` repris tels quels à la recréation par l'API. La commande `docker run`
# reconstruite (`build_run_command`) ne couvrait ni Entrypoint, User, WorkingDir, Labels,
# Hostname, Healthcheck, StopSignal… ni les limites et réglages de HostConfig (audit REL-22).
_CONFIG_KEYS = (
    "Hostname", "Domainname", "User", "AttachStdin", "AttachStdout", "AttachStderr",
    "ExposedPorts", "Tty", "OpenStdin", "StdinOnce", "Env", "Cmd", "Healthcheck",
    "ArgsEscaped", "Volumes", "WorkingDir", "Entrypoint", "MacAddress", "Labels",
    "StopSignal", "StopTimeout", "Shell",
)
# Champs de HostConfig non conservés par la recréation « docker run » (affichés à
# l'utilisateur quand l'API est indisponible).
_RUN_FALLBACK_LOSSES = ("entrypoint", "utilisateur", "dossier de travail", "labels",
                        "nom d'hôte", "healthcheck", "limites mémoire / processeur",
                        "journalisation", "tmpfs, ulimits, sysctls", "alias et réseaux "
                        "secondaires")


def create_spec(inspect: dict, image: str, old_image: dict | None = None) -> dict:
    """Corps de `POST /containers/create` reproduisant un conteneur existant avec une
    nouvelle image — la méthode de Watchtower. Fonction pure, testée.

    - `Config` et `HostConfig` sont repris intégralement (filtrés aux champs de création) ;
    - `Cmd`, `Entrypoint`, `User`, `WorkingDir`, `Healthcheck`… identiques à ceux de
      l'**ancienne** image sont omis, de même que les variables et labels qu'elle
      définissait : la nouvelle image fournit alors les siens (sinon, une commande ou un
      `NGINX_VERSION` figés survivraient à la mise à jour) ;
    - chaque réseau attaché est reporté avec ses alias, liens et adresse IP fixe.
    Renvoie {"config", "host", "endpoints"}.
    """
    config = {k: v for k, v in (inspect.get("Config") or {}).items()
              if k in _CONFIG_KEYS and v not in (None, "", [], {})}
    config["Image"] = image
    short_id = (inspect.get("Id") or "")[:12]
    if config.get("Hostname") == short_id:        # nom d'hôte par défaut = identifiant
        config.pop("Hostname", None)
    if old_image:
        # Ce qui vient de l'ancienne image n'est pas figé : la nouvelle fournit le sien
        # (constaté sous Windows avec nginx : PATH, NGINX_VERSION… et le label
        # « maintainer » étaient recopiés et auraient survécu à la mise à jour).
        old = old_image.get("Config") or {}
        for key in ("Cmd", "Entrypoint", "User", "WorkingDir", "Healthcheck",
                    "StopSignal", "Shell"):
            if config.get(key) == old.get(key):
                config.pop(key, None)
        old_env = set(old.get("Env") or [])
        env = [e for e in config.get("Env", []) if e not in old_env]
        old_labels = old.get("Labels") or {}
        labels = {k: v for k, v in config.get("Labels", {}).items()
                  if old_labels.get(k) != v}
        for key, value in (("Env", env), ("Labels", labels)):
            if value:
                config[key] = value
            else:
                config.pop(key, None)
    host = {k: v for k, v in (inspect.get("HostConfig") or {}).items()
            if k != "ContainerIDFile" and v is not None}
    endpoints = {}
    for net, ep in ((inspect.get("NetworkSettings") or {}).get("Networks") or {}).items():
        cfg = {k: ep[k] for k in ("IPAMConfig", "Links", "DriverOpts") if ep.get(k)}
        aliases = [a for a in (ep.get("Aliases") or []) if a != short_id]
        if aliases:
            cfg["Aliases"] = aliases
        endpoints[net] = cfg
    return {"config": config, "host": host, "endpoints": endpoints}


def describe_spec(spec: dict) -> list[str]:
    """Ce que la recréation conserve, en clair pour le journal de l'opération."""
    config, host, endpoints = spec["config"], spec["host"], spec["endpoints"]
    kept = []
    if config.get("Entrypoint"):
        kept.append("entrypoint")
    if config.get("Cmd"):
        kept.append("commande")
    if config.get("User"):
        kept.append(f"utilisateur {config['User']}")
    if config.get("WorkingDir"):
        kept.append("dossier de travail")
    if config.get("Healthcheck"):
        kept.append("healthcheck")
    if config.get("Env"):
        kept.append(f"{len(config['Env'])} variable(s)")
    if config.get("Labels"):
        kept.append(f"{len(config['Labels'])} label(s)")
    ports = sum(len(b or []) for b in (host.get("PortBindings") or {}).values())
    if ports:
        kept.append(f"{ports} port(s)")
    mounts = len(host.get("Binds") or []) + len(host.get("Mounts") or [])
    if mounts:
        kept.append(f"{mounts} volume(s)")
    if host.get("Devices"):
        kept.append(f"{len(host['Devices'])} périphérique(s)")
    if host.get("CapAdd"):
        kept.append("capacités")
    if host.get("Memory") or host.get("NanoCpus") or host.get("CpuQuota"):
        kept.append("limites de ressources")
    if (host.get("RestartPolicy") or {}).get("Name") not in (None, "", "no"):
        kept.append(f"redémarrage {host['RestartPolicy']['Name']}")
    if host.get("Privileged"):
        kept.append("mode privilégié")
    if endpoints:
        kept.append(f"{len(endpoints)} réseau(x)")
    return kept


def _recreate_via_api(ssh, info: dict, image: str, name: str, was_running: bool,
                      on_line) -> bool:
    q = urllib.parse.quote
    cid = info.get("Id") or name
    old_image = None
    try:
        old_image = _api(ssh, f"/images/{q(info.get('Image', ''), safe='')}/json")
    except (DockerAPIError, ValueError):
        pass                                     # ancienne image déjà purgée : Cmd conservé
    spec = create_spec(info, image, old_image)
    body = {**spec["config"], "HostConfig": spec["host"]}
    networks = list(spec["endpoints"].items())
    if networks:
        body["NetworkingConfig"] = {"EndpointsConfig": dict(networks[:1])}
    on_line("♻ Recréation par l'API Docker, configuration reprise intégralement : "
            + (", ".join(describe_spec(spec)) or "configuration par défaut"))
    backup = f"{name}-old-qtb"
    on_line("⏸ Arrêt et sauvegarde de l'ancien conteneur…")
    try:
        _api(ssh, f"/containers/{q(cid)}/stop?t=30", "POST", timeout=90)
        _api(ssh, f"/containers/{q(cid)}/rename?name={q(backup)}", "POST")
    except (DockerAPIError, ValueError) as e:
        on_line(f"✖ Impossible d'arrêter ou de renommer l'ancien conteneur : {e}")
        if was_running:
            _start_quietly(ssh, cid)
        return False
    new_id = ""
    try:
        created = _api(ssh, f"/containers/create?name={q(name)}", "POST", timeout=120,
                       data=body)
        new_id = (created or {}).get("Id", "")
        for net, cfg in networks[1:]:
            _api(ssh, f"/networks/{q(net, safe='')}/connect", "POST",
                 data={"Container": new_id, "EndpointConfig": cfg})
        if was_running:
            _api(ssh, f"/containers/{q(new_id)}/start", "POST", timeout=120)
    except (DockerAPIError, ValueError) as e:
        on_line(f"✖ La recréation a échoué : {e}")
        on_line("↩ Restauration de l'ancien conteneur…")
        if new_id:
            try:
                _api(ssh, f"/containers/{q(new_id)}?force=1", "DELETE", timeout=120)
            except (DockerAPIError, ValueError):
                pass
        try:
            _api(ssh, f"/containers/{q(backup)}/rename?name={q(name)}", "POST")
        except (DockerAPIError, ValueError) as e2:
            on_line(f"⚠ Renommage impossible : l'ancien conteneur s'appelle {backup} ({e2})")
        if was_running:
            _start_quietly(ssh, name)
        on_line("↩ Ancien conteneur restauré" + (" et redémarré." if was_running else "."))
        return False
    on_line("✔ Nouveau conteneur créé" + (" et démarré." if was_running else "."))
    try:
        _api(ssh, f"/containers/{q(backup)}?force=1", "DELETE", timeout=120)
        on_line(f"🗑 Ancien conteneur supprimé ({backup}).")
    except (DockerAPIError, ValueError) as e:
        on_line(f"⚠ Ancien conteneur conservé sous le nom {backup} : {e}")
    return True


def _start_quietly(ssh, ref: str):
    try:
        _api(ssh, f"/containers/{urllib.parse.quote(ref)}/start", "POST", timeout=120)
    except (DockerAPIError, ValueError):
        pass


def update_container(ssh, container_id: str, on_line) -> bool:
    """Pull de l'image puis recréation : compose si le conteneur en provient, sinon par
    l'API Docker (configuration intégrale), et en dernier recours par `docker run`."""
    docker = find_docker(ssh)
    info = inspect_container(ssh, container_id)
    image = (info.get("Config") or {}).get("Image", "")
    name = (info.get("Name") or "").lstrip("/")
    was_running = (info.get("State") or {}).get("Running", False)

    on_line(f"⬇ Téléchargement de la dernière image : {image}")
    rc = ssh.run_stream(f"{docker} pull {shlex.quote(image)}", on_line, timeout=1800)
    if rc != 0:
        on_line("✖ Échec du pull de l'image.")
        return False

    comp = compose_info(info)
    if comp and comp["workdir"]:
        on_line(f"♻ Projet docker-compose détecté : {comp['project']}")
        files = ""
        if comp["config_files"]:
            files = " ".join(f"-f {shlex.quote(f)}" for f in comp["config_files"].split(","))
        # Le nom de service vient d'un label d'image, donc d'un tiers : échappé et validé
        # comme un nom de conteneur (audit SEC-20 : injection via `LABEL` du Dockerfile).
        service = shlex.quote(_check_id(comp["service"])) if comp["service"] else ""
        workdir = shlex.quote(comp["workdir"])
        compose = compose_command(ssh, docker)
        if compose:
            cmd = f"cd {workdir} && {compose} {files} up -d {service}".strip()
            on_line(f"$ {cmd}")
            if ssh.run_stream(cmd, on_line, timeout=900) == 0:
                on_line("✔ Conteneur recréé via docker compose.")
                return True
            # Un vrai échec (port pris…) ne doit pas finir en recréation hors du projet.
            on_line("✖ docker compose a échoué (voir ci-dessus) : conteneur laissé au projet "
                    "compose, aucune recréation manuelle.")
            return False
        on_line("⚠ docker compose indisponible, recréation manuelle…")

    if name and api_available(ssh):
        return _recreate_via_api(ssh, info, image, name, was_running, on_line)

    on_line("⚠ API Docker indisponible : recréation par une commande docker run "
            "reconstruite. Non conservés : " + ", ".join(_RUN_FALLBACK_LOSSES) + ".")
    run_cmd = build_run_command(info).replace("docker run", f"{docker} run", 1)
    backup = f"{name}-old-qtb" if name else ""
    on_line("⏸ Arrêt et sauvegarde de l'ancien conteneur…")
    qid = shlex.quote(_check_id(container_id))
    res = ssh.run(f"{docker} stop {qid}", timeout=180)
    if not res.ok:
        on_line(f"✖ Arrêt impossible, rien n'a été modifié : {res.text.strip()[:200]}")
        return False
    if backup:
        res = ssh.run(f"{docker} rename {qid} {shlex.quote(backup)}", timeout=30)
        if not res.ok:
            on_line(f"✖ Renommage impossible, rien n'a été modifié : {res.text.strip()[:200]}")
            if was_running:
                ssh.run(f"{docker} start {qid}", timeout=180)
            return False
    on_line("▶ Recréation du conteneur :")
    for line in run_cmd.splitlines():
        on_line("  " + line)
    rc = ssh.run_stream(run_cmd.replace(" \\\n  ", " "), on_line, timeout=600)
    if rc == 0:
        on_line("✔ Nouveau conteneur démarré.")
        if backup:
            ssh.run(f"{docker} rm {shlex.quote(backup)}", timeout=120)
            on_line(f"🗑 Ancien conteneur supprimé ({backup}).")
        return True
    on_line("✖ La recréation a échoué — restauration de l'ancien conteneur…")
    if backup:
        ssh.run(f"{docker} rename {shlex.quote(backup)} {shlex.quote(name)}", timeout=30)
        if was_running:
            ssh.run(f"{docker} start {shlex.quote(name)}", timeout=180)
        on_line("↩ Ancien conteneur restauré" + (" et redémarré." if was_running else "."))
    return False


def prune_images(ssh, on_line):
    docker = find_docker(ssh)
    on_line("$ docker image prune -f")
    rc = ssh.run_stream(f"{docker} image prune -f", on_line, timeout=300)
    on_line("✔ Terminé." if rc == 0 else f"✖ Code retour {rc}.")
    return rc == 0


# ---- Moniteur de ressources (docker stats) ----

def _parse_size(text: str) -> float:
    """« 460.8MiB », « 1.84GB »… -> octets."""
    text = text.strip()
    units = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12,
             "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3, "TIB": 1024**4}
    num = ""
    for ch in text:
        if ch.isdigit() or ch == ".":
            num += ch
        else:
            break
    unit = text[len(num):].strip().upper()
    try:
        return float(num) * units.get(unit, 1)
    except ValueError:
        return 0.0


def docker_stats(ssh) -> list[dict]:
    """Instantané des ressources par conteneur (docker stats --no-stream)."""
    docker = find_docker(ssh)
    res = ssh.run(f"{docker} stats --no-stream --format '{{{{json .}}}}'", timeout=120)
    if not res.ok:
        raise RuntimeError(f"docker stats a échoué : {res.text}")
    stats = []
    for line in res.out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            s = json.loads(line)
        except json.JSONDecodeError:
            continue
        mem_use = s.get("MemUsage", "").split("/")
        net = s.get("NetIO", "").split("/")
        blk = s.get("BlockIO", "").split("/")
        stats.append({
            "name": s.get("Name", ""),
            "cpu_pct": _pct(s.get("CPUPerc", "")),
            "mem_pct": _pct(s.get("MemPerc", "")),
            "mem_bytes": _parse_size(mem_use[0]) if mem_use else 0,
            "mem_text": s.get("MemUsage", ""),
            "net_rx": _parse_size(net[0]) if len(net) > 0 else 0,
            "net_tx": _parse_size(net[1]) if len(net) > 1 else 0,
            "blk_read": _parse_size(blk[0]) if len(blk) > 0 else 0,
            "blk_write": _parse_size(blk[1]) if len(blk) > 1 else 0,
            "pids": s.get("PIDs", ""),
        })
    stats.sort(key=lambda x: x["cpu_pct"], reverse=True)
    return stats


def _pct(text: str) -> float:
    try:
        return float(text.replace("%", "").strip())
    except ValueError:
        return 0.0


# ---- Détecteur de mises à jour (digests) ----

def _normalize_ref(ref: str) -> str:
    """`docker.io/library/mongo:4.4`, `library/mongo:4.4` et `mongo:4.4` → même clé."""
    ref = ref.split("@", 1)[0]
    for prefix in ("docker.io/", "index.docker.io/"):
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
    if ref.startswith("library/"):
        ref = ref[len("library/"):]
    if ":" not in ref.rsplit("/", 1)[-1]:
        ref += ":latest"
    return ref


def digests_from_api(images_json: list, wanted: list[str]) -> dict[str, str]:
    """Associe chaque image demandée à son digest local, depuis `/images/json`."""
    by_ref: dict[str, str] = {}
    by_repo: dict[str, str] = {}
    for img in images_json or []:
        repo_digests = img.get("RepoDigests") or []
        if not repo_digests:
            continue
        sha = repo_digests[0].split("@", 1)[1] if "@" in repo_digests[0] else ""
        for tag in img.get("RepoTags") or []:
            if tag and tag != "<none>:<none>":
                by_ref[_normalize_ref(tag)] = sha
        for rd in repo_digests:
            by_repo[_normalize_ref(rd.split("@", 1)[0]).rsplit(":", 1)[0]] = sha
    out = {}
    for image in wanted:
        if not image:
            continue
        if "@sha256:" in image:                 # image épinglée par digest
            out[image] = image.split("@", 1)[1]
            continue
        key = _normalize_ref(image)
        out[image] = by_ref.get(key) or by_repo.get(key.rsplit(":", 1)[0], "")
    return out


def get_image_digests(ssh, images: list[str]) -> dict[str, str]:
    """Mappe chaque image -> son RepoDigest local (sha de l'index pulled).

    Via l'API : un seul appel `/images/json` (0,04 s pour 32 images, audit PERF-02).
    """
    if api_available(ssh):
        try:
            return digests_from_api(_api(ssh, "/images/json"), images)
        except (DockerAPIError, ValueError) as e:
            log.warning("Digests via API impossibles, repli CLI : %s", e)
    docker = find_docker(ssh)
    uniq = sorted({img for img in images if img})
    if not uniq:
        return {}
    quoted = " ".join(shlex.quote(i) for i in uniq)
    script = (
        f'for img in {quoted}; do '
        f'd=$({docker} image inspect "$img" --format '
        f"'{{{{if .RepoDigests}}}}{{{{index .RepoDigests 0}}}}{{{{end}}}}' 2>/dev/null); "
        f'echo "$img|$d"; done')
    res = ssh.run(script, timeout=120)
    digests = {}
    for line in res.out.splitlines():
        if "|" not in line:
            continue
        img, _, repo_digest = line.partition("|")
        sha = repo_digest.split("@", 1)[1] if "@" in repo_digest else ""
        digests[img.strip()] = sha.strip()
    return digests


# ---- Console de déploiement ----

def stacks_dir(ssh) -> str:
    """Dossier des stacks compose : le partage « Container » de Container Station."""
    from .system import share_path
    path = share_path(ssh, "Container")
    if path:
        return path
    res = ssh.run("ls -d /share/Container /share/*_DATA/Container 2>/dev/null | head -1",
                  timeout=15)
    if res.out.strip():
        return res.out.strip().splitlines()[0].strip()
    raise RuntimeError("Partage « Container » introuvable : Container Station est-il installé ?")


def deploy_run(ssh, run_command: str, on_line) -> bool:
    """Déploie un conteneur depuis une commande `docker run …` collée."""
    docker = find_docker(ssh)
    cmd = run_command.strip()
    # Normalise : remplace un éventuel « docker » initial par le binaire complet
    if cmd.startswith("docker "):
        cmd = docker + cmd[len("docker"):]
    elif not cmd.startswith(docker):
        cmd = f"{docker} {cmd}"
    cmd = cmd.replace("\\\n", " ").replace("\n", " ")
    on_line(f"$ {cmd}")
    rc = ssh.run_stream(cmd, on_line, timeout=1800)
    if rc == 0:
        on_line("✔ Conteneur déployé.")
        return True
    on_line(f"✖ Échec du déploiement (code {rc}).")
    return False


def stack_name(name: str) -> str:
    return "".join(c for c in name if c.isalnum() or c in "-_") or "stack"


def stack_exists(ssh, name: str) -> str:
    """Chemin du docker-compose.yml déjà présent pour ce stack, ou "" (audit REL-28)."""
    compose_path = posixpath.join(stacks_dir(ssh), stack_name(name), "docker-compose.yml")
    res = ssh.run(f"test -f {shlex.quote(compose_path)} && echo yes", timeout=15)
    return compose_path if res.out.strip() == "yes" else ""


def deploy_compose(ssh, name: str, yaml_text: str, on_line, overwrite: bool = False) -> bool:
    """Écrit un docker-compose.yml dans un dossier dédié puis lance up -d.

    Un fichier déjà présent n'est jamais écrasé sans `overwrite` (audit REL-28)."""
    docker = find_docker(ssh)
    safe = stack_name(name)
    base = stacks_dir(ssh)
    project_dir = posixpath.join(base, safe)
    compose_path = posixpath.join(project_dir, "docker-compose.yml")

    on_line(f"📁 Dossier du stack : {project_dir}")
    if not overwrite and stack_exists(ssh, safe):
        on_line(f"✖ {compose_path} existe déjà : aucun fichier n'a été modifié. "
                "Choisissez un autre nom de stack ou confirmez le remplacement.")
        return False
    mk = ssh.run(f'mkdir -p {shlex.quote(project_dir)}', timeout=30)
    if not mk.ok:
        on_line(f"✖ Impossible de créer le dossier : {mk.text}")
        return False

    # Écrit le YAML via SFTP (évite les soucis d'échappement shell)
    try:
        sftp = ssh.sftp()
        try:
            with sftp.open(compose_path, "w") as f:
                f.write(yaml_text)
        finally:
            sftp.close()
    except Exception as e:
        on_line(f"✖ Écriture du fichier compose impossible : {e}")
        return False
    on_line(f"✔ {compose_path} écrit.")

    compose = compose_command(ssh, docker)
    if not compose:
        on_line("✖ docker compose est introuvable sur le NAS.")
        return False
    cmd = f"cd {shlex.quote(project_dir)} && {compose} -p {safe} up -d"
    on_line(f"$ {cmd}")
    if ssh.run_stream(cmd, on_line, timeout=1800) == 0:
        on_line("✔ Stack déployé.")
        return True
    on_line("✖ Échec du déploiement compose.")
    return False


def compose_command(ssh, docker: str) -> str:
    """Première variante de compose présente sur le NAS (plugin v2, puis binaire v1), ou "".

    On sonde avec `version` au lieu d'enchaîner les `up -d` : un vrai échec (port déjà
    pris…) relançait l'opération avec docker-compose v1, absent, et le message final
    « No such file or directory » masquait la cause (constaté sous Windows)."""
    for candidate in (f"{docker} compose", f"{posixpath.dirname(docker)}/docker-compose",
                      "docker-compose"):
        if ssh.run(f"{candidate} version", timeout=30).ok:
            return candidate
    return ""
