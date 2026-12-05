"""Santé des disques : températures, statut, rapport S.M.A.R.T. détaillé."""

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...qnap import smart
from ...workers import run_async
from .. import style
from ..widgets import dim_label, fit_columns, mono_item, setup_table, show_error, status_item
from . import BasePage

# Correspondance EXACTE (audit REL-20) : « Abnormal » contient « normal » et « broken »
# contient « ok » — un test d'inclusion affichait ces disques en vert.
_SMART_OK = {"good", "normal", "ok", "passed", "healthy"}
_SMART_BAD = {"abnormal", "bad", "failed", "failing", "error", "critical"}


def smart_tone(value: str) -> str:
    """Teinte d'un état S.M.A.R.T. renvoyé par QTS."""
    word = (value or "").strip().lower()
    if word in ("", "—", "--"):
        return "neutral"
    if word in _SMART_OK:
        return "ok"
    if word in _SMART_BAD:
        return "error"
    return "warn"


def status_tone(value: str) -> str:
    if value == "Prêt":
        return "ok"
    if value in ("—", ""):
        return "neutral"
    return "error" if value in ("Erreur E/S", "Lecture seule") else "warn"


def temp_tone(value: str) -> str:
    m = re.search(r"(-?\d+)", value or "")
    if not m:
        return ""
    t = int(m.group(1))
    return "error" if t >= 60 else "warn" if t >= 50 else ""


class SmartReportDialog(QDialog):
    def __init__(self, devices: list[str], page, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.page = page
        self.setWindowTitle("Rapport S.M.A.R.T. détaillé")
        self.resize(880, 600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        row = QHBoxLayout()
        row.addWidget(QLabel("Disque"))
        self.device_combo = QComboBox()
        self.device_combo.addItems(devices)
        self.device_combo.currentIndexChanged.connect(self._load)
        row.addWidget(self.device_combo)
        row.addStretch()
        layout.addLayout(row)

        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(style.mono_font(9.5))
        layout.addWidget(self.output)

        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addWidget(dim_label("smartctl s'il est installé, sinon les outils natifs "
                                   "de QTS (nvme, hdparm, qcli_storage)."), 1)
        footer.addWidget(close)
        layout.addLayout(footer)
        if devices:
            self._load()

    def _load(self, *_):
        device = self.device_combo.currentText()
        if not device:
            return
        self.output.setPlainText(f"Lecture du rapport de {device}…")
        run_async(lambda ssh=self.page.ssh: smart.smartctl_report(ssh, device),
                  on_done=self.output.setPlainText,
                  on_error=lambda e: self.output.setPlainText(f"Erreur : {e}"),
                  label=f"S.M.A.R.T. {device}")


class SmartPage(BasePage):
    title = "Disques"
    subtitle = "État, température et diagnostic S.M.A.R.T. de chaque disque, M.2 compris."

    def build_ui(self):
        self.action("Actualiser", self.refresh)
        self.action("Rapport détaillé…", self._open_report)

        self.summary = dim_label("")
        self.layout_root.addWidget(self.summary)
        self.table = QTableWidget()
        setup_table(self.table, ["Emplacement", "Modèle", "Capacité", "Température",
                                 "Statut", "S.M.A.R.T."], status_cols=(4, 5))
        self.layout_root.addWidget(self.table)

    def refresh(self):
        if not self.app.is_connected:
            return
        self.summary.setText("Lecture des disques…")
        run_async(lambda ssh=self.ssh: smart.list_disks(ssh),
                  on_done=self._fill, on_error=lambda e: show_error(self, e, "Disques"),
                  label="disques")

    def _fill(self, disks: list[dict]):
        self.table.setRowCount(len(disks))
        alerts = 0
        for row, d in enumerate(disks):
            self.table.setItem(row, 0, QTableWidgetItem(d["slot"]))
            self.table.setItem(row, 1, mono_item(d["model"]))
            self.table.setItem(row, 2, QTableWidgetItem(d["capacity"]))
            temp = QTableWidgetItem(d["temp"])
            tone = temp_tone(d["temp"])
            if tone:
                temp.setForeground(QColor(style.tone_colors(tone)[0]))
            self.table.setItem(row, 3, temp)
            s_tone, m_tone = status_tone(d["status"]), smart_tone(d["smart"])
            alerts += s_tone in ("warn", "error") or m_tone in ("warn", "error")
            self.table.setItem(row, 4, status_item(d["status"], s_tone))
            self.table.setItem(row, 5, status_item(d["smart"], m_tone))
        fit_columns(self.table)
        n = len(disks)
        self.summary.setText(
            f"{n} disque{'s' if n > 1 else ''} · "
            + ("aucune alerte" if not alerts else f"{alerts} à surveiller"))
        style.set_tone(self.summary, "warn" if alerts else "")

    def _open_report(self):
        if not self.ensure_connected():
            return
        run_async(lambda ssh=self.ssh: smart.list_block_devices(ssh),
                  on_done=lambda devs: SmartReportDialog(devs, self, self).exec(),
                  on_error=lambda e: show_error(self, e), label="liste des disques")
