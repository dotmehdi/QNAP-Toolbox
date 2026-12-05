"""Journalisation : fichier rotatif local, avec masquage systématique des secrets.

Avant cette mise à niveau, ~40 blocs `except Exception` avalaient les erreurs sans
laisser de trace, rendant toute panne invisible. Chaque exception de worker, chaque
échec SSH et chaque tâche sont désormais journalisés dans
`%APPDATA%\\QNAP-Toolbox\\logs\\qnap-toolbox.log` (1 Mo × 3 fichiers).
"""

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "qnap_toolbox"

# Motifs de secrets connus : clés Anthropic / Google, jetons, en-têtes d'autorisation.
_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)(authorization|x-api-key|x-goog-api-key|token|password|passwd)"
               r"(\s*[:=]\s*)([^\s,;'\"]+)"),
]

_runtime_secrets: set[str] = set()


def register_secret(value: str):
    """Déclare une valeur sensible (mot de passe, clé) à masquer dans les journaux."""
    if value and len(value) >= 4:
        _runtime_secrets.add(value)


def redact(text: str) -> str:
    for secret in sorted(_runtime_secrets, key=len, reverse=True):
        text = text.replace(secret, "***")
    for pattern in _PATTERNS:
        if pattern.groups >= 3:
            text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
        else:
            text = pattern.sub("***", text)
    return text


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        record.msg = redact(message)
        record.args = ()
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def log_dir() -> Path:
    from .config import config_dir
    d = config_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def setup_logging(level: int = logging.INFO) -> Path:
    """Configure le journal applicatif (idempotent). Renvoie le chemin du fichier."""
    logger = logging.getLogger(LOGGER_NAME)
    path = log_dir() / "qnap-toolbox.log"
    if any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        return path
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s — %(message)s", "%Y-%m-%d %H:%M:%S"))
    handler.addFilter(_RedactingFilter())
    logger.addHandler(handler)
    logger.setLevel(level)
    # paramiko est très bavard : on ne garde que ses avertissements.
    logging.getLogger("paramiko").setLevel(logging.WARNING)
    return path


def get_logger(name: str = "") -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.{name}" if name else LOGGER_NAME)
