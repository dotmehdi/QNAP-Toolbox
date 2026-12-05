"""Vue d'ensemble : synthèse de santé, mesures en direct, volumes, système, services.

Fusionne l'ancien « Tableau de bord » et l'ancien « Moniteur temps réel » :
- les mesures en direct (CPU, mémoire, réseau, température) sont échantillonnées tant
  que la page est affichée, par la commande non privilégiée du moniteur ;
- les informations statiques (modèle, firmware, partages, ports…), qui exigent sudo,
  ne sont lues qu'à la connexion ou sur demande (audit SEC-25 / PERF-23) ;
- les volumes sont relus toutes les minutes.
"""

import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...qnap import system
from ...workers import run_async
from .. import style
from ..widgets import (
    Banner,
    KeyValueList,
    Meter,
    MetricTile,
    SectionTitle,
    fit_columns,
    mono_item,
    number_item,
    setup_table,
    show_error,
    status_item,
    tone_for,
)
from . import BasePage

VOLUME_REFRESH_MS = 60_000


def _gb(value: float) -> str:
    if value >= 1000:
        return f"{value / 1024:.2f} To".replace(".", ",")
    return f"{value:.0f} Go" if value >= 10 else f"{value:.1f} Go".replace(".", ",")


def _rate(kbs: float) -> tuple[str, str]:
    if kbs >= 1024:
        return f"{kbs / 1024:.1f}".replace(".", ","), "Mo/s"
    return f"{kbs:.0f}", "Ko/s"


def assess(volumes: list[dict], cpu_temp=None, mem_pct=None) -> tuple[str, str, list[str]]:
    """Synthèse de santé : (teinte, titre, constats). Fonction pure, testée."""
    issues: list[tuple[str, str]] = []
    for v in volumes:
        tone = tone_for(v["pct"], 80, 90)
        if tone != "ok":
            issues.append((tone, f"{v['mount'].rsplit('/', 1)[-1]} rempli à {v['pct']} %"))
    if cpu_temp is not None:
        tone = tone_for(cpu_temp, 70, 80)
        if tone != "ok":
            issues.append((tone, f"processeur à {cpu_temp} °C"))
    if mem_pct is not None:
        tone = tone_for(mem_pct, 90, 97)
        if tone != "ok":
            issues.append((tone, f"mémoire utilisée à {mem_pct:.0f} %"))
    if not issues:
        return "ok", "Tout fonctionne normalement", []
    errors = sum(1 for t, _ in issues if t == "error")
    if errors:
        title = f"{errors} problème{'s' if errors > 1 else ''} à traiter"
        tone = "error"
    else:
        title = f"{len(issues)} point{'s' if len(issues) > 1 else ''} d'attention"
        tone = "warn"
    issues.sort(key=lambda i: i[0] != "error")
    return tone, title, [text for _, text in issues]


class VolumeRow(QWidget):
    """Volume : nom, pourcentage, jauge, espace libre."""

    def __init__(self, volume: dict, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        head = QHBoxLayout()
        name = QLabel(volume["mount"].rsplit("/", 1)[-1])
        name.setFont(style.mono_font(9.5))
        fs = QLabel(volume["fs"].rsplit("/", 1)[-1])
        fs.setObjectName("faint")
        pct = QLabel(f"{volume['pct']} %")
        pct.setFont(style.numeric_font(16))
        tone = tone_for(volume["pct"], 80, 90)
        style.set_tone(pct, tone if tone != "ok" else "")
        head.addWidget(name)
        head.addWidget(fs)
        head.addStretch()
        head.addWidget(pct)
        layout.addLayout(head)
        meter = Meter()
        meter.set_value(volume["pct"])
        layout.addWidget(meter)
        free = QLabel(f"{_gb(volume['avail_gb'])} libres sur {_gb(volume['size_gb'])}")
        free.setObjectName("faint")
        layout.addWidget(free)


def _panel(title: str, body: QWidget, extra: QWidget | None = None,
           fill: bool = True) -> QFrame:
    """Carte à en-tête ; `fill=False` aligne le contenu en haut au lieu de l'étirer."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 18)
    layout.setSpacing(14)
    head = QHBoxLayout()
    head.addWidget(SectionTitle(title))
    head.addStretch()
    if extra is not None:
        head.addWidget(extra)
    layout.addLayout(head)
    layout.addWidget(body, 1 if fill else 0)
    if not fill:
        layout.addStretch()
    return frame


class DashboardPage(BasePage):
    title = "Vue d'ensemble"
    subtitle = "L'état de votre NAS en direct : santé, ressources, volumes et services."

    def build_ui(self):
        self._busy = False
        self._sample_busy = False
        self._prev = None
        self._volumes: list[dict] = []
        self._last_sample: dict = {}
        self._overview: dict = {}
        self.action("Actualiser", self.refresh, tip="Relire toutes les informations (F5)")

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body_widget = QWidget()
        body_widget.setObjectName("scrollBody")
        scroll.setWidget(body_widget)
        body = QVBoxLayout(body_widget)
        body.setContentsMargins(0, 0, 4, 0)
        body.setSpacing(16)
        self.layout_root.addWidget(scroll)

        self.banner = Banner()
        self.banner.set_state("neutral", "Lecture de l'état du NAS…")
        body.addWidget(self.banner)

        tiles = QGridLayout()
        tiles.setSpacing(12)
        self.cpu = MetricTile("Processeur", "%", 100)
        self.ram = MetricTile("Mémoire", "%", 100)
        self.net = MetricTile("Réseau — réception", "Ko/s", None)
        # Courbe neutre : une température normale ne doit pas « avoir l'air » orange ;
        # seule la valeur se teinte au-delà des seuils.
        self.temp = MetricTile("Température processeur", "°C", 100, color="TEXT_2")
        for i, tile in enumerate((self.cpu, self.ram, self.net, self.temp)):
            tiles.addWidget(tile, 0, i)
        body.addLayout(tiles)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.volumes_box = QVBoxLayout()
        self.volumes_box.setSpacing(18)
        volumes_widget = QWidget()
        volumes_widget.setLayout(self.volumes_box)
        self.facts = KeyValueList([
            ("model", "Modèle"), ("hostname", "Nom"), ("firmware", "Firmware"),
            ("uptime", "En marche depuis"), ("cpu_model", "Processeur"),
            ("loadavg", "Charge 1 / 5 / 15 min"), ("sys_temp", "Température système"),
            ("fan", "Ventilateur"), ("ip", "Adresses"), ("kernel", "Noyau"),
        ])
        row.addWidget(_panel("Volumes", volumes_widget, fill=False), 3)
        row.addWidget(_panel("Système", self.facts, fill=False), 2)
        body.addLayout(row)

        # Services et partages : une seule table visible à la fois
        switch = QWidget()
        sw = QHBoxLayout(switch)
        sw.setContentsMargins(0, 0, 0, 0)
        sw.setSpacing(2)
        self._switch = QButtonGroup(self)
        self.tables = QStackedWidget()
        self.services_table = QTableWidget()
        setup_table(self.services_table, ["Port", "Protocole", "Service", "Processus"])
        self.shares_table = QTableWidget()
        setup_table(self.shares_table, ["Partage", "Chemin", "Description", "Visibilité"],
                    status_cols=(3,))
        self.segments = []
        for i, (label, table) in enumerate((("Services à l'écoute", self.services_table),
                                             ("Dossiers partagés", self.shares_table))):
            btn = QPushButton(label)
            btn.setObjectName("segment")
            btn.setCheckable(True)
            btn.setChecked(i == 0)
            self._switch.addButton(btn, i)
            sw.addWidget(btn)
            table.setMinimumHeight(300)
            self.tables.addWidget(table)
            self.segments.append((btn, label))
        self._switch.idClicked.connect(self.tables.setCurrentIndex)
        body.addWidget(_panel("Réseau", self.tables, switch))
        body.addStretch()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.volume_timer = QTimer(self)
        self.volume_timer.timeout.connect(self._refresh_volumes)

    # ---- Cycle de vie ----
    def _start(self):
        interval = max(int(self.app.config.get("refresh_interval", 3)), 1)
        self.timer.start(interval * 1000)
        self.volume_timer.start(VOLUME_REFRESH_MS)
        self._tick()

    def on_show(self):
        super().on_show()
        if self.app.is_connected:
            self._start()

    def on_hide(self):
        self.timer.stop()
        self.volume_timer.stop()

    def on_connected(self):
        self._prev = None
        for tile in (self.cpu, self.ram, self.net, self.temp):
            tile.clear()
        super().on_connected()
        if self.isVisible():
            self._start()

    def on_disconnected(self):
        self.on_hide()
        self._prev = None
        super().on_disconnected()

    # ---- Informations (sudo : à la connexion ou sur demande) ----
    def refresh(self):
        if not self.app.is_connected or self._busy:
            return
        self._busy = True

        def fetch(ssh=self.ssh):
            return {
                "overview": system.get_overview(ssh),
                "volumes": system.get_volumes(ssh),
                "shares": system.get_shares(ssh),
                "ports": system.get_listening_ports(ssh),
                "ifaces": system.get_network_interfaces(ssh),
            }

        run_async(fetch, on_done=self._fill, on_error=self._on_error, label="état du NAS")

    def _on_error(self, message):
        self._busy = False
        show_error(self, message, "Vue d'ensemble")

    def _refresh_volumes(self):
        if self.app.is_connected:
            run_async(lambda ssh=self.ssh: system.get_volumes(ssh),
                      on_done=self._fill_volumes, on_error=lambda _e: None)

    def _fill(self, data: dict):
        self._busy = False
        ov = data["overview"]
        self._overview = ov
        self.app.set_nas_identity(ov.get("hostname", ""), ov.get("model", ""))
        for key in ("model", "hostname", "firmware", "uptime", "loadavg", "sys_temp",
                    "fan", "kernel"):
            self.facts.set(key, ov.get(key, "—"))
        cpu = ov.get("cpu_model", "—")
        self.facts.set("cpu_model", f"{cpu} · {ov.get('cpu_count')} cœurs"
                       if ov.get("cpu_count") not in (None, "?") else cpu)
        ifaces = [i for i in data["ifaces"] if i["ip"]]
        self.facts.set("ip", "\n".join(f"{i['ip']}  ({i['name']})" for i in ifaces) or "—")
        self.cpu.badge.setText(f"charge {ov.get('loadavg', '—').split(' ')[0]}")
        self._fill_volumes(data["volumes"])
        self._fill_services(data["ports"], data["shares"])
        self._remember_mac(data["ifaces"])

    def _fill_volumes(self, volumes: list[dict]):
        self._volumes = volumes
        while self.volumes_box.count():
            item = self.volumes_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not volumes:
            empty = QLabel("Aucun volume de données détecté.")
            empty.setObjectName("dim")
            self.volumes_box.addWidget(empty)
        for v in sorted(volumes, key=lambda v: -v["pct"]):
            self.volumes_box.addWidget(VolumeRow(v))
        self._update_health()

    def _fill_services(self, ports: list[dict], shares: list[dict]):
        t = self.services_table
        t.setRowCount(len(ports))
        for row, p in enumerate(ports):
            t.setItem(row, 0, number_item(str(p["port"])))
            t.setItem(row, 1, QTableWidgetItem(p["proto"].upper()))
            t.setItem(row, 2, QTableWidgetItem(p["service"] or "—"))
            t.setItem(row, 3, mono_item(p["process"] or "—"))
        fit_columns(t)
        s = self.shares_table
        s.setRowCount(len(shares))
        for row, share in enumerate(shares):
            s.setItem(row, 0, QTableWidgetItem(share["name"]))
            s.setItem(row, 1, mono_item(share["path"]))
            s.setItem(row, 2, QTableWidgetItem(share["comment"]))
            s.setItem(row, 3, status_item("Visible" if share["browsable"] else "Masqué",
                                          "neutral"))
        fit_columns(s)
        counts = (len(ports), len(shares))
        for (btn, label), n in zip(self.segments, counts, strict=True):
            btn.setText(f"{label}  {n}")

    def _remember_mac(self, ifaces: list[dict]):
        """MAC du NAS pour le Wake-on-LAN, mémorisée par hôte (audit REL-32)."""
        cfg = self.app.config
        host = self.ssh.host
        for iface in ifaces:
            if iface["ip"] and iface["mac"]:
                if not cfg.get("mac_address") or cfg.get("mac_host") != host:
                    cfg.set("mac_address", iface["mac"])
                    cfg.set("mac_host", host)
                    cfg.save()
                break

    # ---- Mesures en direct (sans privilège) ----
    def _tick(self):
        if self._sample_busy or not self.app.is_connected:
            return
        self._sample_busy = True
        run_async(lambda ssh=self.ssh: system.sample_stats(ssh),
                  on_done=self._on_sample, on_error=self._on_sample_error)

    def _on_sample_error(self, _message):
        self._sample_busy = False

    def _on_sample(self, sample: dict):
        self._sample_busy = False
        prev, self._prev = self._prev, sample
        self._last_sample = sample
        mem = sample["mem"]
        used_gb, total_gb = mem["used_mb"] / 1024, mem["total_mb"] / 1024
        self.ram.set(f"{mem['pct']:.0f}", f"{used_gb:.1f} Go sur {total_gb:.1f} Go".replace(".", ","),
                     tone_for(mem["pct"], 90, 97))
        self.ram.chart.add(mem["pct"])

        cpu_t, sys_t = sample["cpu_temp"], sample["sys_temp"]
        if cpu_t is not None:
            sub = f"Système {sys_t} °C" if sys_t is not None else "Sonde du processeur"
            self.temp.set(str(cpu_t), sub, tone_for(cpu_t, 70, 80))
            self.temp.chart.add(cpu_t)

        if prev is not None:
            dt = max(sample["ts"] - prev["ts"], 0.1)
            d_total = sample["cpu_total"] - prev["cpu_total"]
            d_idle = sample["cpu_idle"] - prev["cpu_idle"]
            if d_total > 0:
                cpu_pct = max(0.0, min(100.0, (d_total - d_idle) / d_total * 100.0))
                cores = self._overview.get("cpu_count", "")
                self.cpu.set(f"{cpu_pct:.0f}", f"{cores} cœurs" if cores not in ("", "?") else "",
                             tone_for(cpu_pct, 85, 95))
                self.cpu.chart.add(cpu_pct)
            rx = max(sample["net_rx"] - prev["net_rx"], 0) / dt / 1024
            tx = max(sample["net_tx"] - prev["net_tx"], 0) / dt / 1024
            value, unit = _rate(rx)
            tx_value, tx_unit = _rate(tx)
            self.net.set(value, f"Émission {tx_value} {tx_unit} (pointillés)")
            self.net.unit.setText(unit)
            self.net.chart.add(rx, tx)
        self._update_health()

    def _update_health(self):
        mem = (self._last_sample.get("mem") or {}).get("pct")
        tone, title, issues = assess(self._volumes, self._last_sample.get("cpu_temp"), mem)
        detail = ("Volumes, températures et mémoire dans les seuils habituels."
                  if not issues else " · ".join(i[:1].upper() + i[1:] for i in issues))
        self.banner.set_state(tone, title, detail, f"Mis à jour à {time.strftime('%H:%M:%S')}")
