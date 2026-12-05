"""Wake-on-LAN : envoi du paquet magique depuis le PC."""

import re
import socket


def normalize_mac(mac: str) -> str:
    cleaned = re.sub(r"[^0-9a-fA-F]", "", mac)
    if len(cleaned) != 12:
        raise ValueError(f"Adresse MAC invalide : {mac!r}")
    return ":".join(cleaned[i:i + 2] for i in range(0, 12, 2)).lower()


def send_magic_packet(mac: str, broadcast: str = "255.255.255.255", port: int = 9):
    mac = normalize_mac(mac)
    payload = bytes.fromhex("FF" * 6) + bytes.fromhex(mac.replace(":", "")) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for p in (port, 7):
            sock.sendto(payload, (broadcast, p))
