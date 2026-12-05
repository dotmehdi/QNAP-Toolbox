"""Santé des disques : getsysinfo (QTS) + smartctl en repli/détails."""

import re

from .system import multi_run


def list_disks(ssh) -> list[dict]:
    disks = []

    res = ssh.run("getsysinfo hdnum", timeout=15)
    try:
        count = int(res.out.strip())
    except ValueError:
        count = 0

    if count > 0:
        cmds = []
        for i in range(1, count + 1):
            cmds += [
                f"getsysinfo hdmodel {i}",
                f"getsysinfo hdcapacity {i}",
                f"getsysinfo hdtmp {i}",
                f"getsysinfo hdstatus {i}",
                f"getsysinfo hdsmart {i}",
            ]
        parts = multi_run(ssh, cmds, timeout=60, root=True)  # hdtmp/hdsmart : root requis
        for i in range(count):
            model, capacity, temp, status, smart = (
                p.strip() for p in parts[i * 5:(i + 1) * 5])
            if not model or model in ("--", "(null)", "N/A"):
                continue
            disks.append({
                "slot": f"Baie {i + 1}",
                "device": "",
                "model": model,
                "capacity": capacity if capacity not in ("--", "") else "—",
                "temp": temp if temp not in ("--", "") else "—",
                "status": _hdstatus_label(status),
                "smart": smart if smart not in ("--", "") else "—",
            })

    # Disques NVMe absents de l'énumération getsysinfo (sur certains modèles
    # en QTS 5.2, les M.2 sont déjà inclus dans hdnum : on déduplique par modèle).
    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())

    known_models = {norm(d["model"]) for d in disks}
    res = ssh.run("ls /sys/block 2>/dev/null", timeout=15)
    nvme_devs = [d for d in res.out.split() if re.match(r"nvme\d+n\d+$", d)]
    for dev in nvme_devs:
        parts = multi_run(ssh, [
            f"cat /sys/block/{dev}/device/model",
            f"cat /sys/block/{dev}/size",
        ], timeout=15)
        model = parts[0].strip() or dev
        nm = norm(model)
        if nm and any(nm in k or k in nm for k in known_models):
            continue
        try:
            size_gb = int(parts[1].strip()) * 512 / 1e9
            capacity = f"{size_gb:.0f} Go"
        except ValueError:
            capacity = "—"
        disks.append({
            "slot": f"M.2 ({dev})",
            "device": f"/dev/{dev}",
            "model": model,
            "capacity": capacity,
            "temp": "—",
            "status": "—",
            "smart": "—",
        })
    return disks


def _hdstatus_label(status: str) -> str:
    mapping = {"0": "Prêt", "-5": "Absent", "-6": "Non initialisé",
               "-9": "Lecture seule", "-4": "Erreur E/S"}
    return mapping.get(status.strip(), status.strip() or "—")


def find_smartctl(ssh) -> str:
    res = ssh.run(
        "command -v smartctl || ls /sbin/smartctl /usr/sbin/smartctl "
        "/usr/local/sbin/smartctl /opt/sbin/smartctl 2>/dev/null | head -1",
        timeout=15)
    return res.out.strip().splitlines()[0].strip() if res.out.strip() else ""


def list_block_devices(ssh) -> list[str]:
    res = ssh.run("ls /sys/block 2>/dev/null", timeout=15)
    devs = []
    for d in res.out.split():
        if re.match(r"(sd[a-z]+|sata[a-z\d]+|nvme\d+n\d+|hd[a-z]+)$", d):
            devs.append(f"/dev/{d}")
    return devs


def smartctl_report(ssh, device: str) -> str:
    """Rapport détaillé : smartctl si présent, sinon outils natifs QTS
    (nvme smart-log, hdparm -I, qcli_storage)."""
    smartctl = find_smartctl(ssh)
    if smartctl:
        for flags in ("-a", "-a -d sat", "-a -d auto"):
            res = ssh.run_root(f"{smartctl} {flags} {device}", timeout=60)
            if res.out.strip() and "Unknown USB bridge" not in res.out:
                return f"$ smartctl {flags} {device}\n{'=' * 60}\n" + res.out

    sections = []
    if "nvme" in device:
        controller = re.sub(r"n\d+$", "", device)
        for cmd in (f"nvme smart-log {device}", f"nvme smart-log {controller}",
                    f"/sbin/nvme smart-log {controller}"):
            res = ssh.run_root(cmd, timeout=30)
            if res.ok and res.out.strip():
                sections.append(f"$ {cmd}\n{'=' * 60}\n{res.out}")
                break
    else:
        res = ssh.run_root(f"hdparm -I {device}", timeout=30)
        if res.ok and res.out.strip():
            sections.append(f"$ hdparm -I {device}\n{'=' * 60}\n{res.out}")

    res = ssh.run("qcli_storage -d", timeout=40)
    if res.ok and res.out.strip():
        sections.append(f"$ qcli_storage -d (vue d'ensemble du stockage)\n{'=' * 60}\n{res.out}")

    if sections:
        return "\n\n".join(sections)
    return (f"Aucun outil de rapport détaillé disponible pour {device} "
            "(smartctl absent, nvme/hdparm/qcli_storage sans sortie).\n"
            "Les informations de base de la page proviennent de getsysinfo.\n"
            "Astuce : installer Entware fournit smartctl.")
