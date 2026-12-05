"""Configuration commune : aucun test ne touche la configuration réelle de l'utilisateur."""

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QNAP_TOOLBOX_CONFIG_DIR"] = tempfile.mkdtemp(prefix="qnap-toolbox-tests-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


class FakeResult:
    def __init__(self, out="", rc=0, err=""):
        self.out, self.rc, self.err = out, rc, err

    @property
    def ok(self):
        return self.rc == 0

    @property
    def text(self):
        return self.out if self.out.strip() else self.err


class FakeSSH:
    """SSH simulé : renvoie des sorties prédéfinies selon un motif de commande."""

    host, port = "nas-test", 22

    def __init__(self, responses=None):
        self.responses = responses or {}
        self.commands = []
        self.stdin = []

    def _answer(self, cmd):
        self.commands.append(cmd)
        for pattern, out in self.responses.items():
            if pattern in cmd:
                return out if isinstance(out, FakeResult) else FakeResult(out)
        return FakeResult("")

    def run(self, cmd, timeout=30, use_path=True, stdin_data=""):
        return self._answer(cmd)

    def run_root(self, cmd, timeout=30, feed_password=False, stdin_data=""):
        self.stdin.append(stdin_data)
        return self._answer(cmd)

    def run_stream(self, cmd, on_line, timeout=1800, root=False):
        self.commands.append(cmd)
        return 0

    def upload(self, local_path, remote_path, progress=None):
        self.commands.append(f"<upload> {remote_path}")


@pytest.fixture
def fake_ssh():
    return FakeSSH
