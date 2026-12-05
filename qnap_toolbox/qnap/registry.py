"""Vérification des mises à jour d'images Docker via les registres OCI/v2.

Compare le digest de l'image locale (manifest-list pulled) au digest courant
du tag dans le registre. Fonctionne pour Docker Hub, GHCR, lscr.io, quay…
en suivant le flux d'authentification Bearer générique (images publiques).
Les requêtes partent du PC (urllib), aucune dépendance ni accès root requis.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_REGISTRY = "registry-1.docker.io"
ACCEPT = ", ".join([
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
])
UA = "QNAP-Toolbox/2.0"


def parse_image_ref(image: str) -> dict:
    """Décompose une référence d'image en registre / dépôt / tag / digest."""
    ref = image
    digest = ""
    if "@" in ref:
        ref, digest = ref.split("@", 1)
    tag = "latest"
    # Le ':' du tag est après le dernier '/' (sinon c'est un port de registre)
    if ":" in ref.rsplit("/", 1)[-1]:
        ref, tag = ref.rsplit(":", 1)

    parts = ref.split("/", 1)
    if len(parts) == 2 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        registry, repo = parts[0], parts[1]
    else:
        registry, repo = DEFAULT_REGISTRY, ref
        if "/" not in repo:  # image officielle : library/<nom>
            repo = "library/" + repo
    # docker.io / index.docker.io ne servent pas l'API v2 : endpoint réel
    if registry in ("docker.io", "index.docker.io"):
        registry = DEFAULT_REGISTRY
        if "/" not in repo:
            repo = "library/" + repo
    return {"registry": registry, "repo": repo, "tag": tag, "digest": digest,
            "is_local": False}


def _request(url: str, headers: dict, method: str = "GET", timeout: int = 12):
    # HTTPS uniquement : un `realm` d'authentification pointant vers un autre schéma
    # (http://, file://) est refusé (audit SEC-10).
    if not url.lower().startswith("https://"):
        raise ValueError(f"URL de registre non HTTPS refusée : {url[:80]}")
    req = urllib.request.Request(url, headers=headers, method=method)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec B310 # schéma https vérifié ci-dessus


def _parse_www_authenticate(header: str) -> dict:
    """Bearer realm="...",service="...",scope="..." -> dict."""
    params = {}
    if header.lower().startswith("bearer "):
        header = header[7:]
    for part in header.split(","):
        if "=" in part:
            k, _, v = part.partition("=")
            params[k.strip()] = v.strip().strip('"')
    return params


def _get_token(registry: str, repo: str, challenge: dict, timeout: int) -> str:
    realm = challenge.get("realm")
    if not realm:
        return ""
    service = challenge.get("service", "")
    scope = challenge.get("scope") or f"repository:{repo}:pull"
    query = urllib.parse.urlencode({"service": service, "scope": scope})
    try:
        with _request(f"{realm}?{query}", {"User-Agent": UA}, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        return data.get("token") or data.get("access_token") or ""
    except Exception:
        return ""


def remote_digest(image: str, timeout: int = 12) -> str:
    """Digest courant du tag dans le registre (en-tête Docker-Content-Digest)."""
    ref = parse_image_ref(image)
    base = f"https://{ref['registry']}/v2/{ref['repo']}/manifests/{ref['tag']}"
    headers = {"Accept": ACCEPT, "User-Agent": UA}

    try:
        with _request(base, headers, method="HEAD", timeout=timeout) as resp:
            return resp.headers.get("Docker-Content-Digest", "")
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        challenge = _parse_www_authenticate(e.headers.get("WWW-Authenticate", ""))
        token = _get_token(ref["registry"], ref["repo"], challenge, timeout)
        if not token:
            raise RuntimeError("Authentification au registre impossible") from None
        headers["Authorization"] = f"Bearer {token}"

    # HEAD ne renvoie pas toujours l'en-tête : on tente HEAD puis GET
    for method in ("HEAD", "GET"):
        try:
            with _request(base, headers, method=method, timeout=timeout) as resp:
                digest = resp.headers.get("Docker-Content-Digest", "")
                if digest:
                    return digest
        except urllib.error.HTTPError:
            continue
    return ""


def check_image(image: str, local_digest: str, timeout: int = 12) -> dict:
    """Compare local et distant. status : up_to_date | update | unknown | local."""
    result = {"image": image, "status": "unknown", "local": local_digest,
              "remote": "", "detail": ""}
    if not local_digest or local_digest in ("<none>", "<none>:<none>"):
        result["status"] = "local"
        result["detail"] = "Image construite localement (aucun digest de registre)"
        return result
    # Normalise « sha256:abc » éventuellement préfixé du dépôt
    if "@" in local_digest:
        local_digest = local_digest.split("@", 1)[1]
    try:
        remote = remote_digest(image, timeout=timeout)
    except Exception as e:
        result["detail"] = str(e)
        return result
    result["remote"] = remote
    if not remote:
        result["detail"] = "Digest distant introuvable"
        return result
    result["status"] = "up_to_date" if remote == local_digest else "update"
    return result


def check_many(items, timeout: int = 12, workers: int = 8) -> dict:
    """Vérifie plusieurs images **en parallèle** (audit PERF-03).

    `items` : itérable de (clé, image, digest_local). Renvoie {clé: résultat}.
    Les images identiques ne sont interrogées qu'une fois.
    """
    from concurrent.futures import ThreadPoolExecutor

    groups: dict[tuple[str, str], list] = {}
    for key, image, digest in items:
        groups.setdefault((image, digest), []).append(key)
    results: dict = {}
    if not groups:
        return results
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(groups)))) as pool:
        futures = {pool.submit(check_image, image, digest, timeout): (image, digest)
                   for (image, digest) in groups}
        for future, pair in futures.items():
            result = future.result()
            for key in groups[pair]:
                results[key] = result
    return results
