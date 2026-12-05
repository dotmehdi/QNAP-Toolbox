"""Informations système : modèle, firmware, volumes, partages, services, réseau."""

import re
import shlex
import time

SEP = "@@QTB-SEP@@"

KNOWN_PORTS = {
    "22": "SSH", "21": "FTP", "80": "Administration Web (HTTP)",
    "8080": "Administration Web (HTTP)", "443": "HTTPS",
    "5000": "Administration Web (HTTP)", "5001": "Administration Web (HTTPS)",
    "139": "SMB (NetBIOS)", "445": "SMB / Partage Windows",
    "548": "AFP (Mac)", "2049": "NFS", "111": "RPC (NFS)",
    "32400": "Plex Media Server", "8200": "DLNA (MiniDLNA)",
    "3493": "UPS (NUT)", "8089": "Recherche QTS", "631": "CUPS (impression)",
    "873": "Rsync", "6600": "Container Station", "3306": "MySQL/MariaDB",
    "1900": "UPnP/SSDP", "5353": "mDNS (Bonjour)", "8443": "HTTPS alternatif",
    "9000": "Portainer", "51413": "BitTorrent", "1883": "MQTT",
    "6881": "BitTorrent (Download Station)", "49152": "UPnP (QNAP)",
    "801": "Administration Web (interne)",
}


def share_path(ssh, name: str) -> str:
    """Chemin réel d'un dossier partagé (ex. « Public », « Container »), quel que soit
    son volume (CACHEDEVx, ZFS sur QuTS hero…). Vide si le partage n'existe pas."""
    res = ssh.run(f"getcfg {shlex.quote(name)} path -f /etc/config/smb.conf", timeout=15)
    path = res.out.strip()
    return path if path.startswith("/share/") else ""


def multi_run(ssh, commands: list[str], timeout: float = 30,
              root: bool = False) -> list[str]:
    """Exécute plusieurs commandes en un seul appel SSH, renvoie leurs sorties."""
    script = f" ; echo '{SEP}' ; ".join(f"({c}) 2>/dev/null" for c in commands)
    res = ssh.run_root(script, timeout=timeout) if root else ssh.run(script, timeout=timeout)
    parts = res.out.split(SEP)
    parts = [p.strip("\n") for p in parts]
    while len(parts) < len(commands):
        parts.append("")
    return parts[:len(commands)]


def _fmt_uptime(proc_uptime: str) -> str:
    try:
        secs = float(proc_uptime.split()[0])
    except (ValueError, IndexError):
        return "—"
    days, rem = divmod(int(secs), 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days} j {hours} h {minutes} min"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min"


def get_overview(ssh) -> dict:
    cmds = [
        "getsysinfo model",
        "/bin/hostname",
        "getcfg System Version",
        "getcfg System 'Build Number'",
        "cat /proc/uptime",
        "uname -r",
        "grep -m1 'model name' /proc/cpuinfo | cut -d: -f2",
        "getsysinfo cputmp",
        "getsysinfo systmp",
        "cat /proc/meminfo",
        "cat /proc/loadavg",
        "getsysinfo sysfannum",
        "getsysinfo sysfan 1",
        "nproc",
        "cat /sys/class/hwmon/hwmon0/temp1_input",  # repli coretemp sans root
    ]
    # getsysinfo cputmp/systmp/sysfan exigent root : sudo transparent si besoin
    (model, hostname, version, build, uptime, kernel, cpu_model,
     cputmp, systmp, meminfo, loadavg, fannum, fan1, ncpu,
     coretemp) = multi_run(ssh, cmds, root=True)
    # Sans root ni sudo (connexion par clé sans mot de passe), getsysinfo ne refuse pas :
    # il répond « 0 C/32 F » et « 0 RPM », affichés comme des mesures (constaté sous
    # Windows). Ces valeurs sont alors écartées : « — » plutôt qu'un faux ventilateur arrêté.
    if not (getattr(ssh, "is_root", False) or getattr(ssh, "sudo_available", True)):
        cputmp = systmp = fan1 = ""

    if not cputmp.strip() and coretemp.strip().isdigit():
        cputmp = f"{int(coretemp.strip()) // 1000} °C (coretemp)"

    mem = parse_meminfo(meminfo)
    fw = version.strip()
    if build.strip():
        fw = f"{fw} build {build.strip()}"

    return {
        "model": model.strip() or "QNAP",
        "hostname": hostname.strip() or "—",
        "firmware": fw or "—",
        "uptime": _fmt_uptime(uptime),
        "kernel": kernel.strip() or "—",
        "cpu_model": cpu_model.strip() or "—",
        "cpu_count": ncpu.strip() or "?",
        "cpu_temp": cputmp.strip() or "—",
        "sys_temp": systmp.strip() or "—",
        "fan": fan1.strip() or "—",
        "loadavg": " ".join(loadavg.split()[:3]) if loadavg.strip() else "—",
        "mem_total_mb": mem.get("total_mb", 0),
        "mem_used_mb": mem.get("used_mb", 0),
        "mem_pct": mem.get("pct", 0.0),
    }


def parse_meminfo(text: str) -> dict:
    values = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            values[m.group(1)] = int(m.group(2))  # kB
    total = values.get("MemTotal", 0)
    avail = values.get("MemAvailable", values.get("MemFree", 0))
    used = max(total - avail, 0)
    return {
        "total_mb": total // 1024,
        "used_mb": used // 1024,
        "pct": (used / total * 100.0) if total else 0.0,
    }


def get_volumes(ssh) -> list[dict]:
    res = ssh.run("df -kP 2>/dev/null", timeout=30)
    if not res.out.strip():
        res = ssh.run("df -k", timeout=30)
    volumes = []
    pending_fs = None  # df QTS replie les longs noms de périphériques sur 2 lignes
    for line in res.out.splitlines()[1:]:
        parts = line.split()
        if len(parts) == 1:
            pending_fs = parts[0]
            continue
        if pending_fs is not None and len(parts) == 5:
            parts = [pending_fs] + parts
        pending_fs = None
        if len(parts) < 6:
            continue
        fs, size_k, used_k, avail_k, pct, mount = (
            parts[0], parts[1], parts[2], parts[3], parts[4], " ".join(parts[5:]))
        if fs in ("tmpfs", "none", "devtmpfs", "cgroup_root"):
            continue
        # external/.nd, external/.cm… sont des montages internes (HybridMount)
        interesting = (
            re.match(r"^/share/(CACHEDEV\d+_DATA|CE_CACHEDEV\d+_DATA|ZFS\w*|MD\d+_DATA|"
                     r"HD[A-Z]_DATA|external/(?!\.).+)$", mount)
            or mount in ("/share/Public",)
        )
        if not interesting:
            continue
        try:
            volumes.append({
                "mount": mount,
                "fs": fs,
                "size_gb": int(size_k) / 1024 / 1024,
                "used_gb": int(used_k) / 1024 / 1024,
                "avail_gb": int(avail_k) / 1024 / 1024,
                "pct": int(pct.rstrip("%")),
            })
        except ValueError:
            continue
    return volumes


def get_shares(ssh) -> list[dict]:
    res = ssh.run("cat /etc/config/smb.conf", timeout=20)
    shares = []
    current = None
    for raw in res.out.splitlines():
        line = raw.strip()
        m = re.match(r"^\[(.+)\]$", line)
        if m:
            name = m.group(1)
            current = None
            if name.lower() not in ("global", "printers", "homes"):
                current = {"name": name, "path": "", "comment": "", "browsable": True}
                shares.append(current)
            continue
        if current is None or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lower()
        value = value.strip()
        if key == "path":
            current["path"] = value
        elif key == "comment":
            current["comment"] = value
        elif key in ("browsable", "browseable"):
            current["browsable"] = value.lower() == "yes"
    return shares


def get_listening_ports(ssh) -> list[dict]:
    # Les noms de processus (-p) exigent root
    res = ssh.run_root("netstat -tulnp 2>/dev/null", timeout=25)
    if not res.out.strip():
        res = ssh.run_first([
            "netstat -tulnp",
            "netstat -tuln",
            "ss -tulnp",
        ], timeout=25)
    entries = {}
    for line in res.out.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0] not in ("tcp", "tcp6", "udp", "udp6"):
            continue
        proto = "tcp" if parts[0].startswith("tcp") else "udp"
        local = parts[3]
        if proto == "tcp" and "LISTEN" not in line:
            continue
        m = re.search(r":(\d+)$", local)
        if not m:
            continue
        port = m.group(1)
        prog = ""
        pm = re.search(r"\d+/([^\s]+)\s*$", line)
        if pm:
            prog = pm.group(1)
        key = (proto, port)
        if key in entries:
            if prog and not entries[key]["process"]:
                entries[key]["process"] = prog
            continue
        entries[key] = {
            "proto": proto,
            "port": int(port),
            "process": prog,
            "service": KNOWN_PORTS.get(port, ""),
        }
    return sorted(entries.values(), key=lambda e: (e["port"], e["proto"]))


def get_network_interfaces(ssh) -> list[dict]:
    parts = multi_run(ssh, [
        "ip -o link show",
        "ip -o -4 addr show",
    ])
    links, addrs = parts[0], parts[1]
    ifaces = {}
    for line in links.splitlines():
        m = re.match(r"\d+:\s+([^:@]+).*link/ether\s+([0-9a-f:]{17})", line)
        if m:
            name = m.group(1).strip()
            if name.startswith(("docker", "veth", "br-", "lxc", "lxd", "qvs",
                                "lo", "dummy", "tap", "tun")):
                continue
            ifaces[name] = {"name": name, "mac": m.group(2), "ip": ""}
    for line in addrs.splitlines():
        m = re.match(r"\d+:\s+(\S+)\s+inet\s+([\d.]+)", line)
        if m and m.group(1) in ifaces:
            ifaces[m.group(1)]["ip"] = m.group(2)
    result = list(ifaces.values())
    # Repli ifconfig si ip(8) absent
    if not result:
        res = ssh.run("ifconfig", timeout=20)
        current = None
        for line in res.out.splitlines():
            m = re.match(r"^(\w[\w.\-]*)\s+Link encap.*HWaddr\s+([0-9A-Fa-f:]{17})", line)
            if m:
                current = {"name": m.group(1), "mac": m.group(2).lower(), "ip": ""}
                if not m.group(1).startswith(("docker", "veth", "br-", "lo")):
                    result.append(current)
                continue
            m = re.search(r"inet addr:([\d.]+)", line)
            if m and current is not None:
                current["ip"] = m.group(1)
    return result


_sample_tick = 0


def sample_stats(ssh) -> dict:
    """Échantillon brut pour le moniteur (une seule commande SSH).

    Les températures QTS exigent sudo : les demander à chaque échantillon (3 s)
    remplissait le journal d'authentification du NAS. Elles ne sont lues en root
    qu'un échantillon sur cinq ; entre-temps, la sonde coretemp (sans privilège)
    fournit la température CPU (audit SEC-14).
    """
    global _sample_tick
    _sample_tick += 1
    with_root = _sample_tick % 5 == 1
    parts = multi_run(ssh, [
        "head -n1 /proc/stat",
        "cat /proc/meminfo",
        "cat /proc/net/dev",
        "getsysinfo cputmp" if with_root else "true",
        "getsysinfo systmp" if with_root else "true",
        "cat /sys/class/hwmon/hwmon0/temp1_input",  # coretemp, lisible sans root
    ], timeout=15, root=with_root)
    cpu_line, meminfo, netdev, cputmp, systmp, coretemp = parts
    if not cputmp.strip() and coretemp.strip().isdigit():
        cputmp = f"{int(coretemp.strip()) // 1000} C"

    cpu_fields = cpu_line.split()
    cpu_total = cpu_idle = 0
    if len(cpu_fields) >= 5 and cpu_fields[0] == "cpu":
        nums = [int(x) for x in cpu_fields[1:]]
        cpu_total = sum(nums)
        cpu_idle = nums[3] + (nums[4] if len(nums) > 4 else 0)  # idle + iowait

    rx = tx = 0
    for line in netdev.splitlines():
        if ":" not in line:
            continue
        name, _, data = line.partition(":")
        name = name.strip()
        if name == "lo" or name.startswith(("docker", "veth", "br-", "lxc")):
            continue
        fields = data.split()
        if len(fields) >= 9:
            rx += int(fields[0])
            tx += int(fields[8])

    def temp_of(text):
        m = re.search(r"(-?\d+)\s*C", text)
        return int(m.group(1)) if m else None

    return {
        "ts": time.time(),
        "cpu_total": cpu_total,
        "cpu_idle": cpu_idle,
        "mem": parse_meminfo(meminfo),
        "net_rx": rx,
        "net_tx": tx,
        "cpu_temp": temp_of(cputmp),
        "sys_temp": temp_of(systmp),
    }


def shutdown(ssh):
    return ssh.run_root("/sbin/poweroff", timeout=15)


def reboot(ssh):
    return ssh.run_root("/sbin/reboot", timeout=15)
