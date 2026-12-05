"""Audit de sécurité : score, constats par sévérité, recommandations."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...qnap import security
from ...workers import run_async
from .. import style
from ..widgets import dim_label, fit_columns, setup_table, show_error, status_item
from . import BasePage

# Teintes résolues au dessin : suivent le thème (audit QUA-21)
SEVERITY = {
    "crit": ("Critique", "error"),
    "warn": ("À corriger", "warn"),
    "info": ("Information", "accent"),
    "ok": ("Conforme", "ok"),
}


def score_tone(score: int) -> str:
    return "ok" if score >= 80 else "warn" if score >= 50 else "error"


class SecurityPage(BasePage):
    title = "Sécurité"
    subtitle = ("Ports exposés, configuration SSH et conteneurs à risque, avec une "
                "recommandation pour chaque constat.")

    def build_ui(self):
        self.run_btn = self.action("Lancer l'audit", self.refresh, kind="primary")

        head = QFrame()
        head.setObjectName("card")
        row = QHBoxLayout(head)
        row.setContentsMargins(20, 16, 20, 16)
        row.setSpacing(18)
        score_box = QVBoxLayout()
        score_box.setSpacing(0)
        caption = QLabel("Score")
        caption.setObjectName("cardTitle")
        self.score_label = QLabel("—")
        self.score_label.setFont(style.numeric_font(40))
        score_box.addWidget(caption)
        score_box.addWidget(self.score_label)
        row.addLayout(score_box)
        self.summary = dim_label("L'audit lit la configuration du NAS sans rien modifier. "
                                 "Comptez une dizaine de secondes.")
        row.addWidget(self.summary, 1, Qt.AlignVCenter)
        self.layout_root.addWidget(head)

        self.findings: list[dict] = []
        self.table = QTableWidget()
        setup_table(self.table, ["Sévérité", "Domaine", "Constat", "Recommandation"],
                    status_cols=(0,))
        self.table.setWordWrap(True)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.layout_root.addWidget(self.table, 1)

        # Détail du constat sélectionné : lisible au clavier et sans survol (le détail
        # n'était auparavant disponible qu'en infobulle).
        self.detail = QFrame()
        self.detail.setObjectName("card")
        box = QVBoxLayout(self.detail)
        box.setContentsMargins(18, 14, 18, 14)
        box.setSpacing(6)
        self.detail_title = QLabel("")
        self.detail_title.setObjectName("sectionTitle")
        self.detail_title.setWordWrap(True)
        self.detail_text = dim_label("")
        self.detail_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail_reco = QLabel("")
        self.detail_reco.setWordWrap(True)
        self.detail_reco.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.detail_title)
        box.addWidget(self.detail_text)
        box.addWidget(self.detail_reco)
        self.detail.setVisible(False)
        self.layout_root.addWidget(self.detail)

    def refresh(self):
        if not self.app.is_connected:
            return
        self.run_btn.setEnabled(False)
        self.run_btn.setText("Audit en cours…")
        run_async(lambda ssh=self.ssh: security.run_audit(ssh),
                  on_done=self._show, on_error=self._on_err, label="audit de sécurité")

    def _reset(self):
        self.run_btn.setEnabled(True)
        self.run_btn.setText("Relancer l'audit")

    def _show(self, result):
        self._reset()
        score = result["score"]
        self.score_label.setText(f"{score}")
        style.set_tone(self.score_label, score_tone(score))
        c = result["counts"]
        parts = []
        if c["crit"]:
            parts.append(f"{c['crit']} critique{'s' if c['crit'] > 1 else ''}")
        if c["warn"]:
            parts.append(f"{c['warn']} à corriger")
        parts.append(f"{c['ok']} conforme{'s' if c['ok'] > 1 else ''}")
        self.summary.setText(" · ".join(parts) + " sur 100 points. Sélectionnez un constat "
                             "pour lire son détail.")

        findings = result["findings"]
        self.findings = findings
        self.detail.setVisible(False)
        self.table.setRowCount(len(findings))
        for r, f in enumerate(findings):
            label, tone = SEVERITY.get(f["severity"], (f["severity"], "neutral"))
            self.table.setItem(r, 0, status_item(label, tone))
            self.table.setItem(r, 1, QTableWidgetItem(f["category"]))
            title_item = QTableWidgetItem(f["title"])
            if f["detail"]:
                title_item.setToolTip(f["detail"])
            self.table.setItem(r, 2, title_item)
            reco_item = QTableWidgetItem(f["reco"] or "—")
            reco_item.setToolTip(f["reco"])
            self.table.setItem(r, 3, reco_item)
        fit_columns(self.table, 420)
        self.table.resizeRowsToContents()

    def _show_detail(self):
        model = self.table.selectionModel()
        rows = model.selectedRows() if model else []
        row = rows[0].row() if rows else -1
        if not (0 <= row < len(self.findings)):
            self.detail.setVisible(False)
            return
        f = self.findings[row]
        label, _tone = SEVERITY.get(f["severity"], (f["severity"], "neutral"))
        self.detail_title.setText(f"{label} · {f['category']} — {f['title']}")
        self.detail_text.setText(f["detail"] or "")
        self.detail_text.setVisible(bool(f["detail"]))
        self.detail_reco.setText(f"Recommandation : {f['reco']}" if f["reco"] else "")
        self.detail_reco.setVisible(bool(f["reco"]))
        self.detail.setVisible(True)

    def _on_err(self, message):
        self._reset()
        show_error(self, message, "Audit impossible")
