"""Configuration (écriture atomique, migration des secrets) et centre de tâches."""

import base64
import json
import time

import pytest

from qnap_toolbox import config as config_mod
from qnap_toolbox import logging_setup
from qnap_toolbox.ui.palette import matches


@pytest.fixture
def no_keyring(monkeypatch):
    monkeypatch.setattr(config_mod.Config, "keyring_available", property(lambda self: False))


@pytest.fixture
def memory_keyring(monkeypatch):
    store = {}

    class KR:
        @staticmethod
        def get_password(s, a):
            return store.get((s, a))

        @staticmethod
        def set_password(s, a, v):
            store[(s, a)] = v

        @staticmethod
        def delete_password(s, a):
            store.pop((s, a), None)

    monkeypatch.setattr(config_mod, "keyring", KR)
    monkeypatch.setattr(config_mod.Config, "keyring_available", property(lambda self: True))
    return store


def test_save_is_atomic_and_roundtrips(tmp_path):
    cfg = config_mod.Config(tmp_path)
    cfg.set("host", "192.0.2.10")
    cfg.set("port", 2222)
    assert cfg.save()
    assert not list(tmp_path.glob(".config-*.tmp"))
    again = config_mod.Config(tmp_path)
    assert again.get("host") == "192.0.2.10" and again.get("port") == 2222
    assert again.get("theme") == "system"


def test_corrupted_file_is_set_aside(tmp_path):
    (tmp_path / "config.json").write_text("{ pas du json", encoding="utf-8")
    cfg = config_mod.Config(tmp_path)
    assert cfg.load_error
    assert (tmp_path / "config.json.corrompu").exists()
    assert cfg.get("host") == ""


def test_legacy_secrets_migrated_to_keyring(tmp_path, memory_keyring):
    legacy = {"host": "nas", "username": "alice",
              "password_obf": base64.b64encode(b"s3cret").decode(),
              "api_key_obf": base64.b64encode(b"sk-ant-xyz").decode()}
    (tmp_path / "config.json").write_text(json.dumps(legacy), encoding="utf-8")
    cfg = config_mod.Config(tmp_path)
    assert cfg.get_password() == "s3cret"
    assert cfg.get_api_key("claude") == "sk-ant-xyz"
    on_disk = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert on_disk["password_obf"] == "" and on_disk["api_key_obf"] == ""
    assert "s3cret" not in (tmp_path / "config.json").read_text(encoding="utf-8")


def test_legacy_secret_kept_when_no_keyring(tmp_path, no_keyring):
    """Sans coffre, le secret hérité n'est pas effacé (sinon perdu au redémarrage)."""
    obf = base64.b64encode(b"s3cret").decode()
    (tmp_path / "config.json").write_text(json.dumps({"password_obf": obf}), encoding="utf-8")
    cfg = config_mod.Config(tmp_path)
    assert cfg.get_password() == "s3cret"
    cfg.save()
    assert json.loads((tmp_path / "config.json").read_text())["password_obf"] == obf


def test_new_password_never_written_to_disk(tmp_path, no_keyring):
    cfg = config_mod.Config(tmp_path)
    assert cfg.set_password("topsecret") is False     # mémoire seulement
    assert cfg.get_password() == "topsecret"
    cfg.save()
    assert "topsecret" not in (tmp_path / "config.json").read_text(encoding="utf-8")


def test_redaction():
    logging_setup.register_secret("MonMotDePasse!")
    text = logging_setup.redact("pwd=MonMotDePasse! key sk-ant-abcdefghijklmnop")
    assert "MonMotDePasse!" not in text and "sk-ant-abcdefghijklmnop" not in text


def test_palette_matching():
    assert matches("reseau recep", "Réseau — réception")
    assert matches("", "n'importe quoi")
    assert not matches("docker", "Plex Media Server")


# ---- Centre de tâches ----
def _pump(app, seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()


def test_task_lifecycle(qapp):
    from qnap_toolbox import tasks
    mgr = tasks.TaskManager()
    finished = []
    mgr.task_finished.connect(finished.append)
    t = mgr.create("Installation test")
    assert t.running and mgr.running_count == 1
    mgr.append(t, "ligne 1")
    mgr.append(t, "[stderr] bruit")
    mgr.set_progress(t, 3, 10)
    mgr.finish(t, True)
    mgr.finish(t, False)                   # une 2ᵉ fin est ignorée
    _pump(qapp)
    assert t.status == tasks.SUCCESS and finished == [t]
    assert list(t.lines) == ["ligne 1", "[stderr] bruit"] and t.message == "ligne 1"
    assert t.progress == (3, 10)
    mgr.clear_finished()
    assert mgr.tasks == []


def test_task_from_worker_thread(qapp):
    import threading

    from qnap_toolbox import tasks
    mgr = tasks.TaskManager()
    t = mgr.create("Thread")

    def work():
        for i in range(50):
            mgr.append(t, f"l{i}")
        mgr.finish(t, False, "échec simulé")

    th = threading.Thread(target=work)
    th.start()
    th.join()
    _pump(qapp)
    assert len(t.lines) == 50 and t.status == tasks.FAILED and t.message == "échec simulé"


def test_run_async_tracked(qapp):
    from qnap_toolbox import tasks
    from qnap_toolbox.workers import run_async
    run_async(lambda: 42, label="tâche ok", track=True)
    run_async(lambda: False, label="tâche ko", track=True)
    deadline = time.time() + 5
    while time.time() < deadline and tasks.manager.running_count:
        _pump(qapp, 0.05)
    status = {t.title: t.status for t in tasks.manager.tasks}
    assert status["tâche ok"] == tasks.SUCCESS
    assert status["tâche ko"] == tasks.FAILED


def test_tache_retiree_de_l_historique(qapp):
    from qnap_toolbox import tasks
    mgr = tasks.TaskManager()
    removed = []
    mgr.task_removed.connect(removed.append)
    t = mgr.create("A")
    mgr.finish(t, True)
    _pump(qapp)
    mgr.clear_finished()
    assert removed == [t]


def test_passphrase_separee_du_mot_de_passe(tmp_path, no_keyring):
    from qnap_toolbox.config import Config
    cfg = Config()
    cfg.set("username", "admin")
    cfg.set("host", "nas")
    cfg.set("remember_password", True)
    cfg.set_password("compte")
    cfg.set_passphrase("cle")
    assert cfg.get_password() == "compte" and cfg.get_passphrase() == "cle"
    cfg.clear_passphrase()
    assert cfg.get_passphrase() == "" and cfg.get_password() == "compte"
