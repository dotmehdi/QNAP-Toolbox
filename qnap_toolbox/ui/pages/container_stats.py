"""Ressources consommées par chaque conteneur (docker stats, en direct)."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QTableWidget, QTableWidgetItem

from ...qnap import docker
from ...workers import run_async
from .. import style
from ..widgets import (
    dim_label,
    fit_columns,
    human_size,
    meter_item,
    number_item,
    setup_table,
)
from . import BasePage


class ContainerStatsPage(BasePage):
    title = "Ressources"
    subtitle = "Processeur, mémoire, réseau et disque consommés par chaque conteneur actif."

    def build_ui(self):
        row = QHBoxLayout()
        self.summary = dim_label("", wrap=False)
        self.state = dim_label("Mesure en direct lorsque cet onglet est affiché.",
                               wrap=False, name="faint")
        row.addWidget(self.summary)
        row.addStretch()
        row.addWidget(self.state)
        self.layout_root.addLayout(row)

        self.table = QTableWidget()
        # Processeur : 100 % = un cœur ; au-delà, le conteneur occupe plusieurs cœurs.
        setup_table(self.table, ["Conteneur", "Processeur", "Mémoire", "Mémoire utilisée",
                                 "Réseau reçu / émis", "Disque lu / écrit", "Processus"],
                    meter_cols={1: (80, 150), 2: (70, 90)})
        self.layout_root.addWidget(self.table)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._busy = False

    def on_show(self):
        if self.app.is_connected:
            interval = max(int(self.app.config.get("refresh_interval", 3)), 2)
            self.timer.start(interval * 1000)
            self._tick()

    def on_hide(self):
        self.timer.stop()

    def on_connected(self):
        if self.isVisible():
            self.on_show()

    def on_disconnected(self):
        self.timer.stop()
        self.table.setRowCount(0)

    def _tick(self):
        if self._busy or not self.app.is_connected:
            return
        self._busy = True
        run_async(lambda ssh=self.ssh: docker.docker_stats(ssh),
                  on_done=self._fill, on_error=self._on_error)

    def _fill(self, stats: list[dict]):
        self._busy = False
        style.set_tone(self.state, "")
        self.state.setText("Mesure en direct")
        self.table.setRowCount(len(stats))
        total_cpu = total_mem = 0.0
        for row, s in enumerate(stats):
            total_cpu += s["cpu_pct"]
            total_mem += s["mem_bytes"]
            self.table.setItem(row, 0, QTableWidgetItem(s["name"]))
            self.table.setItem(row, 1, meter_item(s["cpu_pct"], f"{s['cpu_pct']:.1f} %"))
            self.table.setItem(row, 2, meter_item(s["mem_pct"], f"{s['mem_pct']:.1f} %"))
            self.table.setItem(row, 3, number_item(human_size(s["mem_bytes"])))
            self.table.setItem(row, 4, number_item(
                f"{human_size(s['net_rx'])} / {human_size(s['net_tx'])}"))
            self.table.setItem(row, 5, number_item(
                f"{human_size(s['blk_read'])} / {human_size(s['blk_write'])}"))
            self.table.setItem(row, 6, number_item(str(s["pids"])))
        fit_columns(self.table)
        self.summary.setText(
            f"{len(stats)} conteneur(s) actif(s) · processeur cumulé {total_cpu:.0f} % · "
            f"mémoire cumulée {human_size(total_mem)}")

    def _on_error(self, message: str):
        self._busy = False
        self.state.setText(f"Mesure interrompue : {message.splitlines()[0][:120]}")
        style.set_tone(self.state, "error")
        self.timer.stop()
