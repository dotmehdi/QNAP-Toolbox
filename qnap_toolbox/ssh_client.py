"""Client SSH (paramiko) avec exécution de commandes, flux temps réel et SFTP.

Sécurité (audit 2026-09, SEC-01) : l'identité du NAS est vérifiée selon le modèle
**TOFU** (Trust On First Use), comme OpenSSH. La clé d'hôte est mémorisée à la première
connexion dans un fichier `known_hosts` propre à l'application, puis vérifiée à chaque
connexion. Auparavant (`AutoAddPolicy`), n'importe quel équipement du réseau pouvait se
faire passer pour le NAS et recevoir le mot de passe administrateur **et** celui de sudo.
"""

import base64
import hashlib
import select
import threading
import time

import paramiko

from .config import known_hosts_path
from .logging_setup import get_logger, register_secret

log = get_logger("ssh")

# Le shell non-login de QTS n'a pas toujours le PATH complet
PATH_PREFIX = (
    "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:"
    "/sbin:/bin:/opt/sbin:/opt/bin:$PATH; "
)


# Plafond de lecture d'une commande (par flux). Au-delà, la sortie est tronquée et le canal
# fermé : `cat /dev/sda` demandé à l'assistant ne remplit plus la mémoire du PC (SEC-21).
MAX_OUTPUT = 1_000_000
TRUNCATED = "\n…(sortie tronquée : plafond de 1 Mo atteint)"


class SSHError(Exception):
    pass


class HostKeyChanged(SSHError):
    """La clé présentée par le serveur diffère de celle mémorisée (usurpation possible)."""

    def __init__(self, host: str, port: int, expected: str, presented: str):
        self.host, self.port = host, port
        self.expected, self.presented = expected, presented
        super().__init__(
            f"⚠️ L'identité SSH de {host}:{port} a changé — connexion refusée.\n\n"
            f"Attendue  : {expected}\nPrésentée : {presented}\n\n"
            "Cela peut être légitime (NAS réinstallé, firmware réinitialisé) ou signaler "
            "une interception du réseau. Si le changement est attendu, utilisez "
            "« Oublier la clé d'hôte » dans la fenêtre de connexion.")


class SSHResult:
    def __init__(self, cmd: str, rc: int, out: str, err: str):
        self.cmd = cmd
        self.rc = rc
        self.out = out
        self.err = err

    @property
    def ok(self) -> bool:
        return self.rc == 0

    @property
    def text(self) -> str:
        return self.out if self.out.strip() else self.err

    def __repr__(self):
        return f"<SSHResult rc={self.rc} cmd={self.cmd[:60]!r}>"


# ---------------------------------------------------------------- clés d'hôte (TOFU)

def fingerprint(key: paramiko.PKey) -> str:
    """Empreinte au format OpenSSH (`SHA256:…`)."""
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def _host_entry(host: str, port: int) -> str:
    return host if port == 22 else f"[{host}]:{port}"


def forget_host_key(host: str, port: int) -> bool:
    """Supprime la clé mémorisée d'un hôte (après une réinstallation légitime du NAS)."""
    path = known_hosts_path()
    if not path.exists():
        return False
    keys = paramiko.HostKeys(str(path))
    entry = _host_entry(host, port)
    if entry not in keys:
        return False
    del keys[entry]
    keys.save(str(path))
    log.warning("Clé d'hôte oubliée pour %s", entry)
    return True


def known_fingerprint(host: str, port: int) -> str:
    path = known_hosts_path()
    if not path.exists():
        return ""
    keys = paramiko.HostKeys(str(path)).lookup(_host_entry(host, port))
    if not keys:
        return ""
    return fingerprint(next(iter(keys.values())))


class _TrustOnFirstUse(paramiko.MissingHostKeyPolicy):
    """Première connexion : on mémorise la clé. Les suivantes sont vérifiées par paramiko
    (qui lève `BadHostKeyException` si la clé diffère)."""

    def __init__(self):
        self.learned_fingerprint = ""

    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)
        path = known_hosts_path()
        client.save_host_keys(str(path))
        self.learned_fingerprint = fingerprint(key)
        log.info("Nouvelle clé d'hôte mémorisée pour %s : %s", hostname, self.learned_fingerprint)


# ---------------------------------------------------------------- client

class SSHClient:
    """Enveloppe paramiko ; thread-safe pour l'ouverture de canaux."""

    def __init__(self):
        self._client: paramiko.SSHClient | None = None
        self._lock = threading.RLock()
        self.host = ""
        self.port = 22
        self.username = ""
        self.is_root = False
        self.host_fingerprint = ""
        self.first_trust = False
        self._key_path = ""
        self._password = ""          # mot de passe du compte (authentification, sudo)
        self._passphrase = ""        # phrase secrète de la clé privée : ne quitte jamais le PC
        self._sudo_ok: bool | None = None
        # Mémoires propres à une session (binaire docker, API disponible…) : le dictionnaire
        # est remplacé à chaque connexion, rien ne survit à une reconnexion (audit REL-26).
        self.session_cache: dict = {}

    @property
    def connected(self) -> bool:
        with self._lock:
            client = self._client
        if client is None:
            return False
        transport = client.get_transport()
        return transport is not None and transport.is_active()

    @property
    def has_credentials(self) -> bool:
        """Des identifiants sont en mémoire : une reconnexion automatique est possible."""
        return bool(self.host and (self._password or self._key_path))

    def connect(self, host: str, port: int, username: str,
                password: str = "", key_path: str = "", timeout: int = 12,
                passphrase: str = ""):
        """Ouvre la session.

        - `password` : mot de passe du compte. Sert à l'authentification quand aucune clé
          n'est fournie, et à `sudo` dans tous les cas.
        - `passphrase` : phrase secrète de la clé privée `key_path`. Elle déchiffre la clé
          **localement** et n'est jamais envoyée au NAS (audit SEC-23 : elle servait
          auparavant de mot de passe sudo, donc partait sur le réseau).
        """
        # drop() et non close() : en cas d'échec (réseau coupé pendant une reconnexion
        # automatique), les identifiants restent disponibles pour la tentative suivante.
        self.drop()
        register_secret(password)
        register_secret(passphrase)
        client = paramiko.SSHClient()
        path = known_hosts_path()
        if not path.exists():
            path.touch()
        client.load_host_keys(str(path))
        policy = _TrustOnFirstUse()
        client.set_missing_host_key_policy(policy)
        kwargs = dict(
            hostname=host, port=port, username=username,
            timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
            allow_agent=False, look_for_keys=False,
        )
        if key_path:
            kwargs["key_filename"] = key_path
            if passphrase:
                kwargs["passphrase"] = passphrase
        else:
            kwargs["password"] = password
        try:
            client.connect(**kwargs)
        except paramiko.BadHostKeyException as e:
            log.error("Clé d'hôte différente pour %s:%s", host, port)
            raise HostKeyChanged(host, port, fingerprint(e.expected_key),
                                 fingerprint(e.key)) from None
        except paramiko.AuthenticationException:
            log.warning("Authentification refusée pour %s@%s:%s", username, host, port)
            raise SSHError("Authentification refusée : identifiants invalides.") from None
        except Exception as e:
            log.warning("Connexion impossible à %s:%s — %s", host, port, e)
            raise SSHError(f"Connexion impossible à {host}:{port} — {e}") from e
        transport = client.get_transport()
        if transport:
            transport.set_keepalive(15)
            server_key = transport.get_remote_server_key()
            self.host_fingerprint = fingerprint(server_key) if server_key else ""
        self.first_trust = bool(policy.learned_fingerprint)
        with self._lock:
            self._client = client
            self.host, self.port, self.username = host, port, username
            self._password = password
            self._passphrase = passphrase
            self._key_path = key_path
            self._sudo_ok = None
            self.session_cache = {}
        try:
            self.is_root = self.run("id -u", timeout=10).out.strip() == "0"
        except SSHError:
            self.is_root = False
        log.info("Connecté à %s@%s:%s (root=%s)", username, host, port, self.is_root)

    def reconnect(self, timeout: int = 12):
        """Rétablit la session avec les identifiants de la connexion précédente."""
        if not self.has_credentials:
            raise SSHError("Aucun identifiant en mémoire pour se reconnecter.")
        host, port, user = self.host, self.port, self.username
        password, key_path, passphrase = self._password, self._key_path, self._passphrase
        self.connect(host, port, user, password=password, key_path=key_path, timeout=timeout,
                     passphrase=passphrase)

    def _exec(self, cmd: str, timeout: float):
        with self._lock:
            if not self.connected:
                raise SSHError("Non connecté au serveur.")
            return self._client.exec_command(cmd, timeout=timeout)  # nosec B601 # exécuter des commandes SSH est la fonction de l'outil (entrées échappées)

    @staticmethod
    def _collect(channel, timeout: float, limit: int = MAX_OUTPUT) -> tuple[int, str, str]:
        """Lit stdout et stderr jusqu'à la fin de la commande, avec un plafond par flux et
        un délai global. Le canal est **toujours** fermé en sortie : une commande qui
        dépasse le délai ou le plafond ne continue pas à tourner sur le NAS (REL-23).
        """
        out, err = bytearray(), bytearray()
        truncated = False
        deadline = time.monotonic() + timeout
        try:
            while True:
                got = False
                if channel.recv_ready():            # un morceau par passage : le plafond
                    out += channel.recv(65536)      # est vérifié entre deux lectures
                    got = True
                if channel.recv_stderr_ready():
                    err += channel.recv_stderr(65536)
                    got = True
                if len(out) > limit or len(err) > limit:
                    truncated = True
                    break
                if channel.exit_status_ready() or channel.closed:
                    if not got and not channel.recv_ready() and not channel.recv_stderr_ready():
                        break
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"délai de {timeout:g} s dépassé")
                if not got:
                    try:
                        select.select([channel], [], [], min(remaining, 0.5))
                    except (OSError, ValueError, TypeError):
                        time.sleep(0.05)
            rc = channel.recv_exit_status() if channel.exit_status_ready() else -1
        finally:
            channel.close()
        text_out = bytes(out[:limit]).decode("utf-8", errors="replace")
        text_err = bytes(err[:limit]).decode("utf-8", errors="replace")
        if truncated:
            text_out += TRUNCATED
        return rc, text_out, text_err

    def run(self, cmd: str, timeout: float = 30, use_path: bool = True,
            stdin_data: str = "") -> SSHResult:
        full = (PATH_PREFIX + cmd) if use_path else cmd
        try:
            stdin, stdout, _stderr = self._exec(full, timeout)
            if stdin_data:
                self._feed(stdin, stdin_data)
            rc, out, err = self._collect(stdout.channel, timeout)
        except SSHError:
            raise
        except Exception as e:
            log.warning("Échec de « %s » : %s", cmd[:120], e)
            raise SSHError(f"Échec de la commande « {cmd[:80]} » — {e}") from e
        if rc != 0:
            log.debug("rc=%s pour « %s » : %s", rc, cmd[:120], err.strip()[:200])
        return SSHResult(cmd, rc, out, err)

    # ---- Élévation de privilèges (autorisée par l'utilisateur) ----
    @property
    def sudo_available(self) -> bool:
        """sudo fonctionnel pour ce compte (sondé une fois par connexion)."""
        if self.is_root:
            return False
        if self._sudo_ok is None:
            if not self._password:
                # Clé sans mot de passe de compte : pas de sudo. La phrase secrète de la
                # clé n'est jamais utilisée ici (audit SEC-23).
                self._sudo_ok = False
            else:
                try:
                    res = self._run_sudo("id -u", timeout=15)
                    self._sudo_ok = res.ok and res.out.strip() == "0"
                except SSHError:
                    self._sudo_ok = False
        return self._sudo_ok

    def run_root(self, cmd: str, timeout: float = 30,
                 feed_password: bool = False, stdin_data: str = "") -> SSHResult:
        """Exécute avec les droits root : direct si root, via sudo sinon,
        et en dernier recours sans privilèges (sortie possiblement vide).

        `feed_password` : le mot de passe du compte est aussi fourni sur l'entrée
        standard de la commande (lu par `read -r`), jamais en ligne de commande ni
        dans le journal (connexion `qcli`). `stdin_data` suit, lu de la même façon
        (mot de passe d'un autre compte)."""
        extra = (self._password + "\n" if feed_password else "") + stdin_data
        if self.is_root:
            return self.run(cmd, timeout=timeout, stdin_data=extra)
        if self.sudo_available:
            return self._run_sudo(cmd, timeout=timeout, stdin_data=extra)
        return self.run(cmd, timeout=timeout, stdin_data=extra)

    def _sudo_wrap(self, cmd: str) -> str:
        # Mot de passe transmis par stdin (-S), jamais en ligne de commande.
        # -k force la demande à chaque appel : la ligne stdin est toujours
        # consommée par sudo et jamais par la commande exécutée.
        quoted = (PATH_PREFIX + cmd).replace("'", "'\\''")
        return f"sudo -S -k -p '' sh -c '{quoted}'"

    @staticmethod
    def _feed(stdin, data: str):
        try:
            stdin.write(data)
            stdin.flush()
        except OSError:
            pass            # commande déjà terminée : le canal sera fermé par _collect

    def _run_sudo(self, cmd: str, timeout: float = 30, stdin_data: str = "") -> SSHResult:
        try:
            stdin, stdout, _stderr = self._exec(self._sudo_wrap(cmd), timeout)
            self._feed(stdin, self._password + "\n" + stdin_data)
            rc, out, err = self._collect(stdout.channel, timeout)
        except SSHError:
            raise
        except Exception as e:
            log.warning("Échec sudo « %s » : %s", cmd[:120], e)
            raise SSHError(f"Échec de la commande sudo « {cmd[:80]} » — {e}") from e
        return SSHResult(cmd, rc, out, err)

    def run_first(self, cmds: list[str], timeout: float = 30) -> SSHResult:
        """Exécute les commandes dans l'ordre, renvoie la première qui réussit."""
        last = None
        for cmd in cmds:
            res = self.run(cmd, timeout=timeout)
            if res.ok and res.out.strip():
                return res
            last = res
        return last if last is not None else SSHResult("", 1, "", "Aucune commande")

    def run_stream(self, cmd: str, on_line, timeout: float = 1800,
                   root: bool = False) -> int:
        """Exécute une commande longue en envoyant chaque ligne à on_line(str).

        stderr est fusionné à stdout **au fil de l'eau** : la progression de
        `docker compose pull`, écrite sur stderr, s'affiche en direct au lieu d'arriver
        d'un bloc à la fin (audit REL-24) ; plus de blocage possible si stderr dépassait
        la fenêtre SSH. Le canal est fermé quoi qu'il arrive (REL-23).
        """
        use_sudo = root and not self.is_root and self.sudo_available
        full = self._sudo_wrap(cmd) if use_sudo else PATH_PREFIX + cmd
        log.info("Opération longue : %s", cmd[:160])
        started = time.monotonic()
        stdin, stdout, _stderr = self._exec(full, timeout)
        channel = stdout.channel
        channel.set_combine_stderr(True)
        try:
            if use_sudo:
                try:
                    stdin.write(self._password + "\n")
                    stdin.flush()
                except OSError:
                    pass
            for line in iter(stdout.readline, ""):
                on_line(line.rstrip("\r\n"))
            rc = channel.recv_exit_status()
        finally:
            channel.close()
        log.info("Fin (rc=%s, %.1f s) : %s", rc, time.monotonic() - started, cmd[:120])
        return rc

    def sftp(self):
        with self._lock:
            if not self.connected:
                raise SSHError("Non connecté au serveur.")
            return self._client.open_sftp()

    def upload(self, local_path: str, remote_path: str, progress=None):
        """Téléverse un fichier ; progress(transferred, total) optionnel."""
        sftp = self.sftp()
        try:
            sftp.put(local_path, remote_path, callback=progress)
        finally:
            sftp.close()

    def invoke_shell(self, cols: int = 140, rows: int = 35):
        with self._lock:
            if not self.connected:
                raise SSHError("Non connecté au serveur.")
            return self._client.invoke_shell(term="xterm", width=cols, height=rows)

    def drop(self):
        """Ferme le transport sans oublier les identifiants (préparation d'une reconnexion)."""
        with self._lock:
            client, self._client = self._client, None
            self._sudo_ok = None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def close(self):
        self.drop()
        with self._lock:
            self._password = ""
            self._passphrase = ""
            self._key_path = ""
