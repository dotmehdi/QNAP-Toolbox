"""Configuration persistante et stockage sécurisé des identifiants.

Règles de sécurité (audit 2026-09, SEC-05 / REL-07 / REL-08) :
- les secrets (mot de passe SSH, clés API) ne sont stockés **que** dans le coffre
  d'identifiants Windows (keyring). L'ancien repli « base64 dans config.json » —
  équivalent à un stockage en clair — est supprimé ; les valeurs héritées sont
  migrées vers le coffre au premier chargement puis effacées du fichier ;
- si le coffre est indisponible, le secret reste en mémoire pour la session
  uniquement (jamais écrit sur disque) et l'interface l'indique ;
- `config.json` est écrit de façon atomique (fichier temporaire + remplacement) ;
- le répertoire est surchargeable via `QNAP_TOOLBOX_CONFIG_DIR` (tests, portable).
"""

import base64
import json
import os
import tempfile
from pathlib import Path

try:
    import keyring
    from keyring.errors import KeyringError
except Exception:
    keyring = None
    KeyringError = Exception

APP_NAME = "QNAP-Toolbox"
KEYRING_SERVICE = "QNAP-Toolbox"

DEFAULTS = {
    "host": "",
    "port": 22,
    "username": "admin",
    "use_key_auth": False,
    "key_path": "",
    "remember_password": True,
    "auto_connect": False,
    "auto_reconnect": True,
    "mac_address": "",
    "mac_host": "",                  # hôte auquel appartient mac_address
    "wol_broadcast": "255.255.255.255",
    "refresh_interval": 3,
    "theme": "system",               # system | dark | light
    "notify_on_finish": True,        # notification Windows en fin de tâche longue
    "check_updates": True,           # recherche de nouvelles versions au démarrage
    "ai_consent": [],                # fournisseurs d'IA acceptés (envoi de données)
    "window_geometry": "",           # taille / position de la fenêtre (base64)
    "last_page": 0,
    "assistant_provider": "claude",       # claude | gemini
    "assistant_model": "claude-haiku-5-5",  # modèle Claude
    "gemini_model": "gemini-2.5-flash",     # modèle Gemini
    "explorer": {},                  # réglages de l'explorateur (voir ui/file_dialogs.py)
    # Champs hérités (v1–v3) : lus uniquement pour migration, jamais réécrits.
    "password_obf": "",
    "api_key_obf": "",
    "gemini_api_key_obf": "",
}

# Par fournisseur : (service keyring, champ hérité à migrer)
PROVIDER_SECRETS = {
    "claude": ("QNAP-Toolbox-Anthropic", "api_key_obf"),
    "gemini": ("QNAP-Toolbox-Gemini", "gemini_api_key_obf"),
}


def config_dir() -> Path:
    override = os.environ.get("QNAP_TOOLBOX_CONFIG_DIR")
    if override:
        d = Path(override)
    else:
        base = os.environ.get("APPDATA") or str(Path.home())
        d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def known_hosts_path() -> Path:
    """Fichier des clés d'hôte SSH mémorisées (TOFU), propre à l'application."""
    return config_dir() / "known_hosts"


def _decode_legacy(value: str) -> str:
    try:
        return base64.b64decode(value.encode()).decode("utf-8")
    except Exception:
        return ""


class Config:
    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else config_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "config.json"
        self.data = dict(DEFAULTS)
        self.load_error = ""
        self._session_secrets: dict[tuple[str, str], str] = {}
        self.load()
        self._migrate_legacy_secrets()

    # ---- Persistance ----
    def load(self):
        if not self.path.exists():
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                stored = json.load(f)
            self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError) as e:
            # Fichier illisible : on le met de côté au lieu de l'écraser en silence.
            self.load_error = str(e)
            try:
                self.path.replace(self.path.with_suffix(".json.corrompu"))
            except OSError:
                pass

    def save(self) -> bool:
        """Écriture atomique : un plantage en cours d'écriture ne corrompt rien."""
        # Aucun nouveau secret n'est jamais écrit ici ; un champ hérité non encore migré
        # (coffre indisponible) est seulement conservé tel quel jusqu'à sa migration.
        payload = dict(self.data)
        try:
            fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=self.dir)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            return True
        except OSError:
            try:
                os.unlink(tmp)
            except (OSError, UnboundLocalError):
                pass
            return False

    def get(self, key, default=None):
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key, value):
        self.data[key] = value

    # ---- Coffre d'identifiants ----
    @property
    def keyring_available(self) -> bool:
        if keyring is None:
            return False
        try:
            backend = keyring.get_keyring()
            return "fail" not in type(backend).__module__.lower()
        except Exception:
            return False

    def _kr_get(self, service: str, account: str) -> str:
        if self.keyring_available:
            try:
                value = keyring.get_password(service, account)
                if value:
                    return value
            except KeyringError:
                pass
        return self._session_secrets.get((service, account), "")

    def _kr_set(self, service: str, account: str, value: str) -> bool:
        """Enregistre dans le coffre. Renvoie False si le secret n'est gardé qu'en mémoire."""
        self._session_secrets[(service, account)] = value
        if self.keyring_available:
            try:
                keyring.set_password(service, account, value)
                return True
            except KeyringError:
                pass
        return False

    def _kr_delete(self, service: str, account: str):
        self._session_secrets.pop((service, account), None)
        if self.keyring_available:
            try:
                keyring.delete_password(service, account)
            except KeyringError:
                pass

    def _migrate_legacy_secrets(self):
        """Déplace les secrets base64 hérités vers le coffre et les efface du fichier."""
        changed = False
        legacy_pw = self.data.get("password_obf", "")
        # Le secret hérité n'est effacé du fichier que s'il a bien été écrit dans le coffre :
        # sans coffre (session seulement), l'effacer le ferait perdre au redémarrage.
        if legacy_pw:
            value = _decode_legacy(legacy_pw)
            if not value or self._kr_set(KEYRING_SERVICE, self._keyring_account(), value):
                self.data["password_obf"] = ""
                changed = True
        for service, field in PROVIDER_SECRETS.values():
            legacy = self.data.get(field, "")
            if legacy:
                value = _decode_legacy(legacy)
                if not value or self._kr_set(service, "default", value):
                    self.data[field] = ""
                    changed = True
        if changed:
            self.save()

    # ---- Mot de passe SSH ----
    def _keyring_account(self) -> str:
        return f"{self.get('username')}@{self.get('host')}"

    def get_password(self) -> str:
        return self._kr_get(KEYRING_SERVICE, self._keyring_account())

    def set_password(self, password: str) -> bool:
        if not self.get("remember_password"):
            self.clear_password()
            return True
        return self._kr_set(KEYRING_SERVICE, self._keyring_account(), password)

    def clear_password(self):
        self._kr_delete(KEYRING_SERVICE, self._keyring_account())

    # ---- Phrase secrète de la clé privée (distincte du mot de passe : audit SEC-23) ----
    def get_passphrase(self) -> str:
        return self._kr_get(KEYRING_SERVICE, self._keyring_account() + ":passphrase")

    def set_passphrase(self, passphrase: str) -> bool:
        if not self.get("remember_password") or not passphrase:
            self.clear_passphrase()
            return True
        return self._kr_set(KEYRING_SERVICE, self._keyring_account() + ":passphrase", passphrase)

    def clear_passphrase(self):
        self._kr_delete(KEYRING_SERVICE, self._keyring_account() + ":passphrase")

    # ---- Clés API de l'assistant IA (par fournisseur) ----
    def get_api_key(self, provider: str = "claude") -> str:
        service, _ = PROVIDER_SECRETS.get(provider, PROVIDER_SECRETS["claude"])
        return self._kr_get(service, "default")

    def set_api_key(self, key: str, provider: str = "claude") -> bool:
        service, _ = PROVIDER_SECRETS.get(provider, PROVIDER_SECRETS["claude"])
        if not key:
            self.clear_api_key(provider)
            return True
        return self._kr_set(service, "default", key)

    def clear_api_key(self, provider: str = "claude"):
        service, _ = PROVIDER_SECRETS.get(provider, PROVIDER_SECRETS["claude"])
        self._kr_delete(service, "default")
