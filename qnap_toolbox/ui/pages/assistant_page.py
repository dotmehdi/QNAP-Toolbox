"""Assistant IA : questions en langage naturel sur l'état du NAS (lecture seule).

Deux fournisseurs au choix : Claude (Anthropic) ou Gemini (Google AI Studio).
"""

import html

from PySide6.QtCore import Signal
from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QWidget,
)

from ...assistant import make_assistant
from ...workers import run_async
from .. import style
from ..dialogs import ai_consent
from ..widgets import StatusDot, dim_label, show_info
from . import NOT_CONNECTED, BasePage

SUGGESTIONS = [
    "Qu'est-ce qui remplit mon volume principal ?",
    "Quels conteneurs ont une mise à jour disponible ?",
    "Quel conteneur consomme le plus de mémoire ?",
    "Fais un point sécurité de mon NAS.",
]

PROVIDERS = [("Claude (Anthropic)", "claude"), ("Gemini (Google)", "gemini")]
MODEL_KEY = {"claude": "assistant_model", "gemini": "gemini_model"}
# Modèles proposés (la saisie libre reste possible) — audit QUA-24
MODELS = {
    "claude": ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro"],
}
KEY_HINT = {"claude": "Collez votre clé API Anthropic (sk-ant-…).",
            "gemini": "Collez votre clé API Google AI Studio (AIza…)."}


class AssistantPage(BasePage):
    title = "Assistant"
    subtitle = ("Posez vos questions sur le NAS en français. L'assistant consulte l'état du "
                "serveur mais ne modifie jamais rien.")
    needs_connection = False      # la clé et le fournisseur se règlent hors connexion

    text_received = Signal(str)
    tool_used = Signal(str)
    turn_done = Signal()
    failed = Signal(str)

    def build_ui(self):
        self.assistant = None
        self._md = []

        self.key_dot = StatusDot(7)
        self.key_state = QLabel("")
        self.key_state.setObjectName("dim")
        self.add_action(self.key_dot)
        self.add_action(self.key_state)
        self.action("Clé API…", self._set_key)
        self.action("Nouvelle conversation", self._reset)

        settings = QHBoxLayout()
        settings.setSpacing(8)
        self.provider_combo = QComboBox()
        self.provider_combo.setAccessibleName("Fournisseur d'IA")
        for label, value in PROVIDERS:
            self.provider_combo.addItem(label, value)
        self.provider_combo.currentIndexChanged.connect(self._provider_changed)
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setAccessibleName("Modèle")
        self.model_combo.setMinimumWidth(200)
        self.model_combo.lineEdit().editingFinished.connect(self._model_changed)
        self.model_combo.activated.connect(lambda *_: self._model_changed())
        settings.addWidget(QLabel("Fournisseur"))
        settings.addWidget(self.provider_combo)
        settings.addSpacing(12)
        settings.addWidget(QLabel("Modèle"))
        settings.addWidget(self.model_combo)
        settings.addStretch()
        self.layout_root.addLayout(settings)

        self.transcript = QTextEdit()
        self.transcript.setObjectName("transcript")
        self.transcript.setReadOnly(True)
        self.layout_root.addWidget(self.transcript, 1)

        # Exemples de questions : visibles tant que la conversation est vide
        self.suggestions = QWidget()
        grid = QGridLayout(self.suggestions)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for i, s in enumerate(SUGGESTIONS):
            b = QPushButton(s)
            b.setObjectName("suggestion")
            b.clicked.connect(lambda _=False, text=s: self._send(text))
            grid.addWidget(b, i // 2, i % 2)
        self.layout_root.addWidget(self.suggestions)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.input = QLineEdit()
        self.input.setAccessibleName("Question")
        self.input.setPlaceholderText("Votre question sur le NAS — Entrée pour envoyer")
        self.input.returnPressed.connect(lambda: self._send(self.input.text()))
        self.send_btn = QPushButton("Envoyer")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(lambda: self._send(self.input.text()))
        row.addWidget(self.input)
        row.addWidget(self.send_btn)
        self.layout_root.addLayout(row)
        self.layout_root.addWidget(dim_label(
            "Vos questions et les données consultées sont envoyées au fournisseur choisi, "
            "avec votre propre clé API.", name="faint"))

        self.text_received.connect(self._append_assistant)
        self.tool_used.connect(self._append_tool)
        self.turn_done.connect(self._on_done)
        self.failed.connect(self._on_failed)

        self._sync_controls()
        self._render()

    # ---- Fournisseur / modèle / clé ----
    def _provider(self) -> str:
        return self.provider_combo.currentData() or "claude"

    def _fill_models(self, provider: str):
        current = self.app.config.get(MODEL_KEY[provider])
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(MODELS[provider])
        if current and current not in MODELS[provider]:
            self.model_combo.addItem(current)
        self.model_combo.setCurrentText(current)
        self.model_combo.blockSignals(False)

    def _sync_controls(self):
        """Aligne les contrôles sur la config (sans déclencher de sauvegarde)."""
        provider = self.app.config.get("assistant_provider", "claude")
        self.provider_combo.blockSignals(True)
        self.provider_combo.setCurrentIndex(max(0, self.provider_combo.findData(provider)))
        self.provider_combo.blockSignals(False)
        self._fill_models(provider)
        self._refresh_key_state()

    def _refresh_key_state(self):
        has_key = bool(self.app.config.get_api_key(self._provider()))
        self.key_state.setText("Clé API enregistrée" if has_key else "Clé API manquante")
        self.key_dot.set_tone("ok" if has_key else "warn")

    def _provider_changed(self):
        provider = self._provider()
        self.app.config.set("assistant_provider", provider)
        self.app.config.save()
        self._fill_models(provider)
        self._refresh_key_state()
        # Nouveau fournisseur = nouvel historique
        self.assistant = make_assistant(self.app.config, self.app.ssh)
        self._md = []
        self._render()

    def _model_changed(self):
        provider = self._provider()
        model = self.model_combo.currentText().strip()
        if model and model != self.app.config.get(MODEL_KEY[provider]):
            self.app.config.set(MODEL_KEY[provider], model)
            self.app.config.save()
            if self.assistant:
                self.assistant = make_assistant(self.app.config, self.app.ssh)

    def _set_key(self):
        provider = self._provider()
        current = self.app.config.get_api_key(provider)
        key, ok = QInputDialog.getText(
            self, "Clé API",
            KEY_HINT[provider] + "\nElle est stockée dans le coffre Windows.",
            QLineEdit.Password, current)
        if ok:
            self.app.config.set_api_key(key.strip(), provider)
            self._refresh_key_state()
            # Force la recréation du client avec la nouvelle clé
            self.assistant = make_assistant(self.app.config, self.app.ssh)
            if key.strip():
                show_info(self, "Clé API enregistrée.")

    # ---- Cycle de vie ----
    def on_connected(self):
        self.assistant = make_assistant(self.app.config, self.app.ssh)
        self._md = []
        self._render()
        self._sync_controls()

    def on_disconnected(self):
        self.assistant = None

    def _reset(self):
        if self.assistant:
            self.assistant.reset()
        self._md = []
        self._render()

    # ---- Rendu ----
    # La conversation est une liste d'entrées (vous / outil / assistant) composée en HTML :
    # le Markdown de l'assistant est converti par Qt, puis sa police « monospace »
    # générique remplacée par la police de console du thème. Chaque entrée est insérée à
    # la fin du document (audit PERF-24 : la conversation n'est plus reconvertie en entier).
    def _render(self):
        self.suggestions.setVisible(not self._md)
        if not self._md:
            self.transcript.setHtml(
                f"<p style='color:{style.TEXT_2}'>Commencez par une question, ou choisissez "
                "un exemple ci-dessous. Chaque consultation du NAS est indiquée dans la "
                "conversation.</p>")
            return
        self.transcript.setHtml("".join(self._md))
        self._scroll_to_end()

    def _scroll_to_end(self):
        sb = self.transcript.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _push(self, fragment: str):
        first = not self._md
        self._md.append(fragment)
        if first:
            self._render()
            return
        cursor = self.transcript.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertHtml(fragment)
        self._scroll_to_end()

    @staticmethod
    def _markdown_html(text: str) -> str:
        doc = QTextDocument()
        doc.setMarkdown(text)
        html = doc.toHtml()
        body = html[html.find(">", html.find("<body")) + 1:html.rfind("</body>")]
        return body.replace("font-family:'monospace';",
                            f"font-family:'{style.MONO_FAMILY}'; font-size:12px;")

    def _append_assistant(self, text):
        self._push(f"<div style='margin-bottom:12px'>{self._markdown_html(text)}</div>")

    def _append_tool(self, brief):
        self._push(f"<p style='color:{style.TEXT_2}; margin-bottom:10px'>Consultation "
                   f"du NAS · <span style=\"font-family:'{style.MONO_FAMILY}'; "
                   f"font-size:12px\">{html.escape(brief)}</span></p>")

    def _send(self, text):
        text = (text or "").strip()
        if not text:
            return
        if not self.app.is_connected:
            show_info(self, NOT_CONNECTED)
            return
        if not self.app.config.get_api_key(self._provider()):
            self._set_key()
            if not self.app.config.get_api_key(self._provider()):
                return
        provider = self._provider()
        accepted = list(self.app.config.get("ai_consent", []) or [])
        if provider not in accepted:
            if not ai_consent(self, provider):
                return
            self.app.config.set("ai_consent", accepted + [provider])
            self.app.config.save()
        if self.assistant is None:
            self.assistant = make_assistant(self.app.config, self.app.ssh)
        self.assistant.ssh = self.app.ssh

        self.input.clear()
        self._push(f"<p style='margin-bottom:10px'><b>Vous</b> — {html.escape(text)}</p>")
        self.send_btn.setEnabled(False)
        self.send_btn.setText("Réflexion…")
        self.input.setEnabled(False)

        def run(text=text):
            self.assistant.send(
                text,
                on_text=lambda t: self.text_received.emit(t),
                on_tool=lambda b: self.tool_used.emit(b))

        run_async(run,
                  on_done=lambda _=None: self.turn_done.emit(),
                  on_error=lambda e: self.failed.emit(e), label="assistant IA")

    def _on_done(self):
        self.send_btn.setEnabled(True)
        self.send_btn.setText("Envoyer")
        self.input.setEnabled(True)
        self.input.setFocus()

    def _on_failed(self, message):
        self._push(f"<p style='color:{style.ERROR}; margin-bottom:10px'><b>Erreur</b> — "
                   f"{html.escape(message)}</p>")
        self._on_done()
