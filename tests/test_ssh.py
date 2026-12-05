"""Client SSH sans serveur : identité des hôtes (TOFU), sudo, erreurs de connexion."""

import paramiko
import pytest

from qnap_toolbox import ssh_client
from qnap_toolbox.config import known_hosts_path


@pytest.fixture(scope="module")
def key():
    return paramiko.RSAKey.generate(1024)


def test_empreinte_format_openssh(key):
    fp = ssh_client.fingerprint(key)
    assert fp.startswith("SHA256:") and not fp.endswith("=")


def test_entree_known_hosts_selon_le_port():
    assert ssh_client._host_entry("nas", 22) == "nas"
    assert ssh_client._host_entry("nas", 2222) == "[nas]:2222"


def test_cle_memorisee_puis_oubliee(key):
    path = known_hosts_path()
    keys = paramiko.HostKeys()
    keys.add("[nas.local]:2222", key.get_name(), key)
    keys.save(str(path))
    assert ssh_client.known_fingerprint("nas.local", 2222) == ssh_client.fingerprint(key)
    assert ssh_client.forget_host_key("nas.local", 2222) is True
    assert ssh_client.known_fingerprint("nas.local", 2222) == ""
    assert ssh_client.forget_host_key("nas.local", 2222) is False


def test_message_cle_changee():
    err = ssh_client.HostKeyChanged("nas", 22, "SHA256:a", "SHA256:b")
    assert "SHA256:a" in str(err) and "Oublier la clé d'hôte" in str(err)


def test_sudo_echappe_les_guillemets():
    client = ssh_client.SSHClient()
    wrapped = client._sudo_wrap("echo 'a b'")
    assert wrapped.startswith("sudo -S -k -p '' sh -c '")
    assert "'\\''a b'\\''" in wrapped          # guillemet simple neutralisé


def test_commande_sans_connexion():
    client = ssh_client.SSHClient()
    assert not client.connected and not client.has_credentials
    with pytest.raises(ssh_client.SSHError):
        client.run("true")


def test_connexion_refusee_sans_fuite_d_identifiants():
    client = ssh_client.SSHClient()
    with pytest.raises(ssh_client.SSHError) as exc:
        client.connect("127.0.0.1", 1, "admin", password="secret", timeout=3)
    assert "secret" not in str(exc.value)
    assert not client.connected


def test_resultat_de_commande():
    ok = ssh_client.SSHResult("ls", 0, "a\n", "")
    ko = ssh_client.SSHResult("ls", 2, "", "erreur")
    assert ok.ok and ok.text == "a\n" and not ko.ok and ko.text == "erreur"


# ---- Audit 2026-11 : SEC-21 (sortie bornée), REL-23 (canal fermé), SEC-23 (passphrase) ----
class FakeChannel:
    """Canal paramiko simulé : file de morceaux stdout / stderr, puis code de sortie."""

    def __init__(self, out=(), err=(), rc=0, never_ends=False):
        self._out, self._err, self._rc = list(out), list(err), rc
        self.never_ends = never_ends
        self.closed = False

    def recv_ready(self):
        return bool(self._out)

    def recv_stderr_ready(self):
        return bool(self._err)

    def recv(self, n):
        return self._out.pop(0)

    def recv_stderr(self, n):
        return self._err.pop(0)

    def exit_status_ready(self):
        return not self.never_ends and not self._out and not self._err

    def recv_exit_status(self):
        return self._rc

    def close(self):
        self.closed = True


def test_lecture_normale_puis_canal_ferme():
    ch = FakeChannel(out=[b"ok\n"], err=[b"avertissement\n"], rc=3)
    rc, out, err = ssh_client.SSHClient._collect(ch, timeout=5)
    assert (rc, out, err) == (3, "ok\n", "avertissement\n") and ch.closed


def test_sortie_bornee_a_un_mega():
    """`cat /dev/sda` : la lecture s'arrête au plafond, le canal est fermé (SEC-21)."""
    chunk = b"x" * 65536
    ch = FakeChannel(out=[chunk] * 64, never_ends=True)       # 4 Mo disponibles
    rc, out, _err = ssh_client.SSHClient._collect(ch, timeout=5)
    assert ch.closed and out.endswith(ssh_client.TRUNCATED)
    assert len(out) <= ssh_client.MAX_OUTPUT + len(ssh_client.TRUNCATED)
    assert ch._out                                             # tout n'a pas été lu


def test_delai_depasse_ferme_le_canal():
    ch = FakeChannel(never_ends=True)
    with pytest.raises(TimeoutError):
        ssh_client.SSHClient._collect(ch, timeout=0.2)
    assert ch.closed


def test_passphrase_dechiffre_la_cle_sans_servir_a_sudo(monkeypatch):
    """SEC-23 : la phrase secrète va à paramiko (localement) et jamais dans `_password`,
    donc jamais sur l'entrée de sudo."""
    seen = {}

    class FakeParamikoClient:
        def load_host_keys(self, path): pass
        def set_missing_host_key_policy(self, policy): pass
        def connect(self, **kwargs):
            seen.update(kwargs)
            raise paramiko.AuthenticationException("refusé (test)")

    monkeypatch.setattr(ssh_client.paramiko, "SSHClient", FakeParamikoClient)
    client = ssh_client.SSHClient()
    with pytest.raises(ssh_client.SSHError):
        client.connect("nas", 22, "admin", password="", key_path="/tmp/id_ed25519",
                       passphrase="phrase-locale")
    assert seen["passphrase"] == "phrase-locale" and "password" not in seen
    assert client._password == "" and not client.sudo_available


def test_mot_de_passe_de_compte_distinct_de_la_passphrase(monkeypatch):
    seen = {}

    class FakeParamikoClient:
        def load_host_keys(self, path): pass
        def set_missing_host_key_policy(self, policy): pass
        def connect(self, **kwargs):
            seen.update(kwargs)
            raise paramiko.AuthenticationException("refusé (test)")

    monkeypatch.setattr(ssh_client.paramiko, "SSHClient", FakeParamikoClient)
    client = ssh_client.SSHClient()
    with pytest.raises(ssh_client.SSHError):
        client.connect("nas", 22, "admin", password="compte", key_path="/tmp/k",
                       passphrase="cle")
    assert seen["passphrase"] == "cle" and "password" not in seen   # clé : pas d'auth par mot de passe
