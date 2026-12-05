"""Terminal SSH intégré (shell interactif, sortie nettoyée des codes ANSI)."""

import re
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit

from .. import style
from . import NOT_CONNECTED, BasePage

ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[a-zA-Z]"      # séquences CSI
    r"|\x1b\][^\x07\x1b]*(\x07|\x1b\\)"  # séquences OSC (titre…)
    r"|\x1b[=>]"
    r"|\x0f|\x0e")
MAX_LINES = 5000                    # tampon borné (tail -f, journaux bavards)


class TerminalPage(BasePage):
    title = "Terminal"
    subtitle = "Un shell sur le NAS, sans quitter l'application. Les commandes s'exécutent " \
               "avec le compte connecté."

    output_received = Signal(str)
    shell_closed = Signal()

    def build_ui(self):
        self.channel = None
        self._reader = None
        self.open_btn = self.action("Ouvrir le shell", self._open_shell, kind="primary")
        self.action("Ctrl+C", lambda: self._send_raw("\x03"),
                    tip="Interrompt la commande en cours")
        self.action("Effacer", lambda: self.output.clear())

        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(style.mono_font(10))
        self.output.setMaximumBlockCount(MAX_LINES)
        self.output.setPlaceholderText("Ouvrez le shell pour commencer.")
        self.layout_root.addWidget(self.output)

        row = QHBoxLayout()
        row.setSpacing(8)
        prompt = QLabel("$")
        prompt.setFont(style.mono_font(10))
        prompt.setObjectName("dim")
        row.addWidget(prompt)
        self.input = QLineEdit()
        self.input.setFont(style.mono_font(10))
        self.input.setAccessibleName("Commande")
        self.input.setPlaceholderText("Commande — Entrée pour envoyer, ↑ ↓ pour l'historique")
        self.input.returnPressed.connect(self._send)
        self.input.installEventFilter(self)
        row.addWidget(self.input)
        self.layout_root.addLayout(row)

        self.history: list[str] = []
        self.history_pos = 0

        self.output_received.connect(self._append)
        self.shell_closed.connect(self._on_closed)

    def eventFilter(self, obj, event):
        if obj is self.input and event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key_Up and self.history:
                self.history_pos = max(self.history_pos - 1, 0)
                self.input.setText(self.history[self.history_pos])
                return True
            if event.key() == Qt.Key_Down and self.history:
                self.history_pos = min(self.history_pos + 1, len(self.history))
                self.input.setText(
                    self.history[self.history_pos] if self.history_pos < len(self.history) else "")
                return True
        return super().eventFilter(obj, event)

    def _open_shell(self):
        if not self.app.is_connected:
            self._append(NOT_CONNECTED + "\n")
            return
        self._close_shell()
        try:
            self.channel = self.ssh.invoke_shell()
        except Exception as e:
            self._append(f"Impossible d'ouvrir le shell : {e}\n")
            return
        self.open_btn.setText("Relancer le shell")
        style.set_kind(self.open_btn, "")
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self.input.setFocus()

    def _read_loop(self):
        channel = self.channel
        try:
            while channel is not None and not channel.closed:
                if channel.recv_ready():
                    data = channel.recv(8192).decode("utf-8", errors="replace")
                    self.output_received.emit(ANSI_RE.sub("", data))
                elif channel.exit_status_ready():
                    break
                else:
                    channel.status_event.wait(0.05) if hasattr(channel, "status_event") \
                        else threading.Event().wait(0.05)
        except Exception:
            pass
        self.shell_closed.emit()

    def _append(self, text: str):
        cursor = self.output.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(text)
        self.output.setTextCursor(cursor)
        self.output.ensureCursorVisible()

    def _send(self):
        cmd = self.input.text()
        if cmd.strip():
            self.history.append(cmd)
        self.history_pos = len(self.history)
        self.input.clear()
        self._send_raw(cmd + "\n")

    def _send_raw(self, data: str):
        if self.channel is None or self.channel.closed:
            self._append("Le shell est fermé : cliquez sur « Ouvrir le shell ».\n")
            return
        try:
            self.channel.send(data.encode("utf-8"))
        except Exception as e:
            self._append(f"Envoi impossible : {e}\n")

    def _on_closed(self):
        if self.channel is not None:
            self._append("\n— Session terminée —\n")
        self.channel = None
        self.open_btn.setText("Ouvrir le shell")
        style.set_kind(self.open_btn, "primary")

    def _close_shell(self):
        if self.channel is not None:
            try:
                self.channel.close()
            except Exception:
                pass
            self.channel = None

    def on_disconnected(self):
        self._close_shell()
        super().on_disconnected()
