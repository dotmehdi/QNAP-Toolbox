"""Analyse de l'espace disque : tailles par dossier, corbeilles, nettoyage.

`du -d 1` est indisponible (busybox/GNU selon le PATH sudo) ; on énumère donc
les enfants directs avec `du -sk <dir>/*` (visibles + cachés), exécuté en root
pour des tailles exactes. Le scan d'un volume complet (~10 To) prend ~15-20 s.
"""

import posixpath
import shlex


def _q(path: str) -> str:
    return shlex.quote(path)


def scan(ssh, path: str) -> dict:
    """Tailles des enfants directs de `path`. Renvoie {path, total, items[]}."""
    path = path.rstrip("/") or "/"
    qp = _q(path)
    # du -sk sur chaque enfant (glob visibles + cachés), trié par taille
    cmd = f"du -sk {qp}/* {qp}/.[!.]* 2>/dev/null | sort -rn"
    res = ssh.run_root(cmd, timeout=600)

    # Ensemble des sous-dossiers (pour autoriser le drill-down)
    dirs_res = ssh.run_root(
        f"find {qp} -maxdepth 1 -mindepth 1 -type d 2>/dev/null", timeout=120)
    dir_set = {line.strip() for line in dirs_res.out.splitlines() if line.strip()}

    items = []
    total = 0
    for line in res.out.splitlines():
        line = line.rstrip("\n")
        if "\t" in line:
            kb, _, p = line.partition("\t")
        else:
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            kb, p = parts
        p = p.strip()
        try:
            size = int(kb) * 1024
        except ValueError:
            continue
        if p == path:
            continue
        total += size
        items.append({
            "path": p,
            "name": posixpath.basename(p) or p,
            "size": size,
            "is_dir": p in dir_set,
        })
    items.sort(key=lambda i: i["size"], reverse=True)
    return {"path": path, "total": total, "items": items}


def list_volumes_roots(ssh) -> list[str]:
    """Racines analysables (volumes de données montés)."""
    res = ssh.run("ls -d /share/CACHEDEV*_DATA /share/ZFS*_DATA /share/MD*_DATA "
                  "/share/HD*_DATA 2>/dev/null", timeout=15)
    return [line.strip() for line in res.out.splitlines() if line.strip()]


def recycle_bins(ssh) -> list[dict]:
    """Corbeilles @Recycle de chaque partage, avec leur taille."""
    res = ssh.run_root("du -sk /share/*/@Recycle 2>/dev/null", timeout=300)
    bins = []
    for line in res.out.splitlines():
        if "\t" in line:
            kb, _, p = line.partition("\t")
        else:
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            kb, p = parts
        try:
            size = int(kb) * 1024
        except ValueError:
            continue
        p = p.strip()
        share = p.split("/share/", 1)[-1].split("/@Recycle")[0]
        bins.append({"path": p, "share": share, "size": size})
    bins.sort(key=lambda b: b["size"], reverse=True)
    return bins


def empty_recycle(ssh, path: str, on_line) -> bool:
    """Vide une corbeille @Recycle (contenu uniquement, on garde le dossier)."""
    # `rm -rf` exécuté en root : validation stricte du chemin (audit SEC-09).
    invalid = (not path.startswith("/share/") or not path.endswith("/@Recycle")
               or ".." in path or any(ch in path for ch in "*?$`\n;&|<>"))
    if invalid:
        on_line(f"✖ Chemin de corbeille refusé (hors /share/ ou malformé) : {path}")
        return False
    qp = _q(path)
    on_line(f"$ rm -rf {path}/* {path}/.[!.]*")
    # Le succès est la postcondition réelle (dossier vide), pas un `echo done` qui forçait
    # le code retour à 0 (audit REL-25) ; `rm` seul renverrait 1 sur une corbeille déjà vide.
    rc = ssh.run_stream(f"rm -rf {qp}/* {qp}/.[!.]* 2>/dev/null; [ -z \"$(ls -A {qp})\" ]",
                        on_line, timeout=600, root=True)
    ok = rc == 0
    on_line("✔ Corbeille vidée." if ok else
            f"✖ Des fichiers n'ont pas pu être supprimés (code {rc}).")
    return ok


def human_size(n: float) -> str:
    """Taille lisible (octets → Ko, Mo, Go, To), virgule décimale française."""
    for unit in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unit == "To":
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024
    return ""
