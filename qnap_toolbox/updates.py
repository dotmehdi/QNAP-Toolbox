"""Vérification des nouvelles versions publiées (GitHub Releases), sur demande ou au
démarrage. Désactivée tant que `UPDATE_REPO` n'est pas renseigné (avant publication).
Aucune donnée n'est envoyée : simple lecture de la page publique des versions."""

import json
import urllib.error
import urllib.request

from . import UPDATE_REPO, __version__
from .qnap.qpkg import parse_version


def enabled() -> bool:
    return bool(UPDATE_REPO)


def check_latest(timeout: int = 8) -> dict:
    """{'version', 'url', 'newer'} de la dernière version publiée. Tant qu'aucune
    Release n'existe sur le dépôt (HTTP 404), la version courante est considérée à jour."""
    if not enabled():
        raise RuntimeError("Vérification des mises à jour non configurée.")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json",
                 "User-Agent": f"QNAP-Toolbox/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 # URL HTTPS constante
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"version": __version__, "url": f"https://github.com/{UPDATE_REPO}/releases",
                    "newer": False}
        raise
    version = str(data.get("tag_name", "")).lstrip("vV")
    return {"version": version, "url": data.get("html_url", ""),
            "newer": parse_version(version) > parse_version(__version__)}
