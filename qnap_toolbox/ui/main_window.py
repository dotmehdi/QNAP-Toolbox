"""Fenêtre principale : navigation par sections, bloc serveur (connexion, reconnexion
automatique, alimentation), centre de tâches, palette de commandes, notifications."""

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, __version__, tasks, updates
from ..config import Config
from ..logging_setup import get_logger, log_dir
from ..ssh_client import SSHClient
from ..wol import send_magic_packet
from ..workers import activity, run_async
from . import icons, style
from .connection_dialog import ConnectionDialog
from .dialogs import AboutDialog, SettingsDialog
from .pages import NOT_CONNECTED, Section
from .pages.apps import AppsPage
from .pages.assistant_page import AssistantPage
from .pages.config_panel import (
    GroupsPage,
    LogsPage,
    QtsAppsPage,
    ServicesConfigPage,
    SystemConfigPage,
    UsersPage,
)
from .pages.container_stats import ContainerStatsPage
from .pages.containers import ContainersPage
from .pages.dashboard import DashboardPage
from .pages.deploy import DeployPage
from .pages.disk_usage import DiskUsagePage
from .pages.export_page import ExportPage
from .pages.files import FilesPage
from .pages.plex import PlexPage
from .pages.power import PowerPage
from .pages.security_page import SecurityPage
from .pages.shares_page import AccessPage, SharesPage
from .pages.smart_health import SmartPage
from .pages.terminal import TerminalPage
from .palette import CommandPalette
from .task_center import TaskCenter
from .widgets import StatusDot, ToastHost, notify, set_toast_host

log = get_logger("ui")

DIAG_COMMANDS = [
    "getsysinfo model", "getcfg System Version", "getcfg System 'Build Number'",
    "uname -a",
    "qpkg_cli -h 2>&1 | head -20",
    "qpkg_service 2>&1 | head -5",
    "ls /home/httpd/RSS/rssdoc/ 2>/dev/null | head -20",
    "DOCKER=$(command -v docker || ls /share/*/.qpkg/container-station/bin/docker "
    "2>/dev/null | head -1); echo \"docker: $DOCKER\"; "
    "\"$DOCKER\" version 2>&1 | head -6; \"$DOCKER\" compose version 2>&1 | head -2",
    "ls /share/*/.qpkg/container-station/bin/ 2>/dev/null | head -25",
    "curl -s --max-time 5 --unix-socket /var/run/docker.sock http://localhost/version "
    "| head -c 400; echo",
    "which smartctl qcli_storage nvme hdparm 2>/dev/null; "
    "ls /sbin/qcli_storage /sbin/nvme /sbin/hdparm 2>/dev/null",
    "qcli_storage -d 2>&1 | head -15",
    "for d in /dev/nvme[0-9]; do [ -e \"$d\" ] && echo \"== $d\" && "
    "nvme smart-log \"$d\" 2>&1 | head -8; done",
    "for d in /dev/sd[a-z]; do [ -e \"$d\" ] && echo \"== $d\" && "
    "hdparm -I \"$d\" 2>&1 | grep -E 'Model|Serial|Firmware' ; done",
    "getsysinfo hdnum",
    "getsysinfo hdmodel 2; echo; getsysinfo hdtmp 2; echo; "
    "getsysinfo hdstatus 2; echo; getsysinfo hdsmart 2",
    "getcfg SHARE_DEF defVolMP -f /etc/config/def_share.info",
    "curl -s --max-time 5 http://127.0.0.1:32400/identity | head -3",
    "netstat -tlnp 2>/dev/null | tail -20",
    "df -kP 2>/dev/null | head -20 || df -k | head -20",
]

# Destinations de la barre latérale : (titre, icône, pages). Un séparateur visuel suit
# les entrées marquées d'un `None`.
SECTIONS = [
    ("Vue d'ensemble", "home", [DashboardPage]),
    ("Stockage", "drive", [SmartPage, DiskUsagePage]),
    ("Fichiers", "folder", [FilesPage, SharesPage, AccessPage]),
    ("Conteneurs", "container", [ContainersPage, ContainerStatsPage, DeployPage, ExportPage]),
    ("Applications", "apps", [AppsPage, PlexPage]),
    ("Configuration", "tools", [SystemConfigPage, ServicesConfigPage, UsersPage, GroupsPage,
                                LogsPage, QtsAppsPage]),
    None,
    ("Sécurité", "shield", [SecurityPage]),
    ("Assistant", "robot", [AssistantPage]),
    ("Terminal", "terminal", [TerminalPage]),
    ("Alimentation", "power", [PowerPage]),
]

# Reconnexion automatique : délais successifs (secondes)
AZERTY_DIGITS = "&é\"'(-è_ç"          # rangée des chiffres sans Maj, touches 1 à 9
RECONNECT_DELAYS = [5, 10, 20, 40, 60]
PROBE_INTERVAL_MS = 20_000
THEME_LABELS = {"system": "Thème : suivre Windows", "dark": "Thème : sombre",
                "light": "Thème : clair"}


def app_icon() -> QIcon:
    """Icône générée : façade de NAS (deux baies) et sa LED d'activité."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        s = size / 32
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#22211f"))
        p.drawRoundedRect(QRectF(1 * s, 1 * s, 30 * s, 30 * s), 7 * s, 7 * s)
        p.setBrush(QColor("#d9d6cf"))
        for y in (8, 15):
            p.drawRoundedRect(QRectF(7 * s, y * s, 18 * s, 4 * s), 1.5 * s, 1.5 * s)
        p.setBrush(QColor("#5cbdb3"))
        p.drawEllipse(QPointF(9 * s, 24.5 * s), 2.2 * s, 2.2 * s)
        p.setBrush(QColor("#6b6862"))
        p.drawRoundedRect(QRectF(14 * s, 23.5 * s, 11 * s, 2 * s), 1 * s, 1 * s)
        p.end()
        icon.addPixmap(pix)
    return icon


class DiagnosticsDialog(QDialog):
    """Exécute une batterie de commandes de sondage et affiche le rapport."""

    def __init__(self, ssh, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.ssh = ssh
        self.setWindowTitle("Diagnostics du NAS")
        self.resize(900, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        info = QLabel("Ce rapport aide à adapter l'outil à votre NAS. Joignez-le à un "
                      f"signalement. Journaux de l'application : {log_dir()}")
        info.setObjectName("dim")
        info.setWordWrap(True)
        layout.addWidget(info)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(style.mono_font(9))
        self.output.setPlainText("Exécution des sondes en cours…")
        layout.addWidget(self.output)
        buttons = QHBoxLayout()
        logs_btn = QPushButton("Ouvrir les journaux")
        logs_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir()))))
        copy_btn = QPushButton("Copier le rapport")
        copy_btn.setObjectName("primary")
        copy_btn.clicked.connect(self._copy)
        close_btn = QPushButton("Fermer")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(logs_btn)
        buttons.addStretch()
        buttons.addWidget(close_btn)
        buttons.addWidget(copy_btn)
        layout.addLayout(buttons)
        run_async(self._collect, on_done=self.output.setPlainText,
                  on_error=lambda e: self.output.setPlainText(f"Erreur : {e}"),
                  label="diagnostics")

    def _collect(self) -> str:
        lines = [f"=== Rapport Diagnostics {APP_NAME} v{__version__} ===",
                 f"Compte : {self.ssh.username} | root : "
                 f"{'oui' if self.ssh.is_root else 'non'} | sudo : "
                 f"{'oui' if self.ssh.sudo_available else 'non'}",
                 f"Empreinte de l'hôte : {self.ssh.host_fingerprint or '?'}", ""]
        for cmd in DIAG_COMMANDS:
            lines.append(f"$ {cmd}")
            try:
                res = self.ssh.run(cmd, timeout=45)
                text = (res.out or res.err).strip() or f"(vide, rc={res.rc})"
            except Exception as e:
                text = f"(erreur : {e})"
            lines.append(text)
            lines.append("-" * 70)
        return "\n".join(lines)

    def _copy(self):
        QApplication.clipboard().setText(self.output.toPlainText())


class ServerBlock(QFrame):
    """En-tête de la barre latérale : identité du NAS et état de la liaison (cliquable)."""

    def __init__(self, on_click, parent=None):
        super().__init__(parent)
        self.setObjectName("serverBlock")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Connexion, diagnostics et alimentation du NAS")
        # Accessible au clavier comme un bouton : Tab pour l'atteindre, Entrée / Espace /
        # touche Menu pour ouvrir le menu (WCAG 2.1.1) ; anneau de focus dans la QSS.
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Serveur : connexion, diagnostics et alimentation")
        self.on_click = on_click
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 8, 8)
        layout.setSpacing(10)
        self.dot = StatusDot(8)
        layout.addWidget(self.dot, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(1)
        self.name = QLabel("Aucun NAS")
        self.name.setObjectName("serverName")
        # Barre latérale à largeur fixe : « nas-du-salon · TS-464 » était coupé net
        # (« TS-26 ») ; un nom long passe à la ligne au lieu de perdre des caractères.
        self.name.setWordWrap(True)
        self.chip = QLabel("")
        self.chip.setObjectName("chip")
        self.meta = QLabel("")
        self.meta.setObjectName("serverMeta")
        self.meta.setWordWrap(True)
        text.addWidget(self.name)
        text.addWidget(self.chip)
        text.addWidget(self.meta)
        layout.addLayout(text, 1)
        chevron = QLabel()
        icons.set_icon(chevron, "chevron_down", 12)
        layout.addWidget(chevron, 0, Qt.AlignTop)

    def open_menu(self):
        self.on_click(self.mapToGlobal(self.rect().bottomLeft()))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.open_menu()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Menu):
            self.open_menu()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, config: Config | None = None):
        super().__init__()
        self.config = config or Config()
        self.ssh = SSHClient()
        self._want_connected = False       # l'utilisateur souhaite être connecté
        self._reconnecting = False
        self._reconnect_attempt = 0
        self._probe_running = False
        self._long_threshold = 8            # s : notifier les opérations plus longues
        self._nas_name = ""
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1320, 860)
        self.setMinimumSize(980, 640)

        root = QWidget()
        root.setObjectName("content")
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        root_layout.addWidget(self.stack, 1)

        # --- Sections, pages et navigation ---
        self.pages = []
        self.sections: list[Section] = []
        for entry in SECTIONS:
            if entry is None:
                spacer = QListWidgetItem("")
                spacer.setFlags(Qt.NoItemFlags)
                spacer.setSizeHint(QSize(0, 14))
                self.nav.addItem(spacer)
                continue
            title, icon_name, classes = entry
            pages = [cls(self) for cls in classes]
            section = Section(title, icon_name, pages)
            self.pages.extend(pages)
            self.sections.append(section)
            self.stack.addWidget(section)
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, len(self.sections) - 1)
            item.setData(Qt.UserRole + 1, icon_name)
            item.setSizeHint(QSize(0, 34))
            self.nav.addItem(item)
        self.nav.currentItemChanged.connect(self._on_nav_item)
        self._refresh_nav_icons()

        # --- Centre de tâches (panneau latéral droit, masqué par défaut) ---
        self.task_center = TaskCenter(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.task_center)
        self.task_center.hide()
        self._restore_window_state()

        activity.changed.connect(self._on_activity)
        tasks.manager.counts_changed.connect(self._on_task_counts)
        self._on_task_counts(0, 0)
        self._build_shortcuts()

        # --- Notifications ---
        set_toast_host(ToastHost(self))
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip(APP_NAME)
            self.tray.activated.connect(lambda *_: (self.showNormal(), self.activateWindow()))
            self.tray.messageClicked.connect(self._show_tasks)
            # Icône affichée uniquement le temps d'une notification (pas d'icône permanente)
        tasks.manager.task_finished.connect(self._on_task_finished)

        # --- Surveillance de la connexion ---
        self.watchdog = QTimer(self)
        self.watchdog.timeout.connect(self._probe_connection)
        self.watchdog.start(PROBE_INTERVAL_MS)
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._try_reconnect)

        self._update_connection_ui()
        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self._on_system_theme)

        if self.config.get("auto_connect") and self.config.get("host"):
            QTimer.singleShot(0, self._auto_connect)
        QTimer.singleShot(300, self._startup_warnings)
        QTimer.singleShot(4000, self._check_updates_quietly)

    # ------------------------------------------------------------------ UI
    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(236)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(8, 14, 8, 10)
        layout.setSpacing(0)

        self.server = ServerBlock(self._open_server_menu)
        self.conn_chip = self.server.chip       # noms historiques (tests, état)
        self.conn_host = self.server.meta
        layout.addWidget(self.server)
        layout.addSpacing(6)
        self.connect_btn = QPushButton("Se connecter…")
        self.connect_btn.setObjectName("primary")
        self.connect_btn.clicked.connect(self._toggle_connection)
        wrap = QHBoxLayout()
        wrap.setContentsMargins(8, 0, 8, 0)
        wrap.addWidget(self.connect_btn)
        layout.addLayout(wrap)
        layout.addSpacing(14)

        self.nav = QListWidget()
        self.nav.setObjectName("navList")
        self.nav.setIconSize(QSize(16, 16))
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.nav, 1)

        # Activité en cours (remplace l'ancienne barre d'état)
        self.activity_bar = QProgressBar()
        self.activity_bar.setObjectName("thin")
        self.activity_bar.setRange(0, 0)
        self.activity_bar.setTextVisible(False)
        self.activity_bar.setVisible(False)
        self.activity_label = QLabel("")
        self.activity_label.setObjectName("activity")
        self.activity_label.setWordWrap(True)
        act = QVBoxLayout()
        act.setContentsMargins(10, 0, 10, 8)
        act.setSpacing(6)
        act.addWidget(self.activity_bar)
        act.addWidget(self.activity_label)
        layout.addLayout(act)

        tools = QHBoxLayout()
        tools.setContentsMargins(2, 0, 2, 0)
        tools.setSpacing(0)

        def tool(icon_name, tip, slot, text=""):
            b = QPushButton(text)
            b.setObjectName("ghost")
            b.setToolTip(tip)
            b.setAccessibleName(tip.split(" (")[0])
            b.clicked.connect(slot)
            icons.set_icon(b, icon_name, 16)
            return b

        self.tasks_btn = tool("tasks", "Centre de tâches (Ctrl+T)", self._toggle_tasks, "Tâches")
        self.theme_btn = tool("theme", THEME_LABELS.get(self.config.get("theme", "system")),
                              self._cycle_theme)
        tools.addWidget(self.tasks_btn)
        tools.addStretch()
        for b in (tool("search", "Rechercher une page ou une action (Ctrl+K)",
                       self._open_palette),
                  self.theme_btn,
                  tool("settings", "Paramètres (Ctrl+,)", self._open_settings)):
            tools.addWidget(b)
        layout.addLayout(tools)
        return sidebar

    def _build_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._open_palette)
        QShortcut(QKeySequence("Ctrl+T"), self, activated=self._toggle_tasks)
        QShortcut(QKeySequence("F5"), self, activated=self._refresh_current)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self._open_settings)
        # Sur un clavier AZERTY, Ctrl + touche « 1 » arrive comme Ctrl+& (constaté sous
        # Windows) : chaque section accepte aussi le caractère non majuscule de sa touche.
        for i in range(min(9, len(self.sections))):
            shortcut = QShortcut(self)
            shortcut.activated.connect(lambda i=i: self._select_section(i))
            shortcut.setKeys([QKeySequence(f"Ctrl+{i + 1}"),
                              QKeySequence(f"Ctrl+{AZERTY_DIGITS[i]}")])

    def _startup_warnings(self):
        if self.config.load_error:
            notify("Le fichier de configuration était illisible ; il a été mis de côté "
                   "(.corrompu) et les réglages par défaut ont été restaurés.",
                   "Configuration réinitialisée", "warn")
        if not self.config.keyring_available:
            notify("Le coffre Windows est indisponible : les mots de passe et clés API ne "
                   "seront conservés que pendant cette session.", "Coffre indisponible", "warn")

    def _status(self, text: str):
        """Message d'état bref (connexion…), affiché sous la navigation."""
        if not activity._labels:
            self.activity_label.setText(text)

    # ------------------------------------------------------------ activité / tâches
    def _on_activity(self, count: int, label: str):
        if count > 0:
            suffix = f" (+{count - 1})" if count > 1 else ""
            self.activity_label.setText(f"{label[:1].upper()}{label[1:]}{suffix}…")
            self.activity_bar.setVisible(True)
        else:
            self.activity_label.setText("")
            self.activity_bar.setVisible(False)

    def _on_task_counts(self, running: int, total: int):
        self.tasks_btn.setText(f"Tâches · {running}" if running else "Tâches")
        self.tasks_btn.setToolTip(f"Centre de tâches (Ctrl+T) — {total} au total")

    def _toggle_tasks(self):
        self.task_center.setVisible(not self.task_center.isVisible())

    def _show_tasks(self):
        self.showNormal()
        self.activateWindow()
        self.task_center.show()

    def _on_task_finished(self, task):
        ok = task.status == tasks.SUCCESS
        # Les actions rapides réussies ne méritent pas de notification.
        if task.kind == "action" and ok and task.duration < self._long_threshold:
            return
        title = f"{'Terminé' if ok else 'Échec'} — {task.title}"
        body = task.message or (f"Durée : {task.duration_text}")
        if (self.tray is not None and self.config.get("notify_on_finish", True)
                and not self.isActiveWindow() and task.duration >= self._long_threshold):
            icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Critical
            self.tray.show()
            self.tray.showMessage(title, body[:200], icon, 8000)
            QTimer.singleShot(15000, self.tray.hide)
        view_visible = task.view is not None and getattr(task.view, "isVisible", lambda: False)()
        if not view_visible:
            notify(body, title, "success" if ok else "error")

    # ------------------------------------------------------------------ navigation
    def current_page(self):
        section = self.stack.currentWidget()
        return section.current_page() if section is not None else None

    def _section_of(self, page) -> int:
        return next(i for i, s in enumerate(self.sections) if page in s.pages)

    def _select_section(self, index: int):
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item.data(Qt.UserRole) == index:
                self.nav.setCurrentItem(item)
                return

    def show_page(self, page):
        self._select_page(self.pages.index(page))

    def _select_page(self, index: int):
        """Affiche la page n° `index` (ordre de `self.pages`), onglet compris."""
        page = self.pages[index]
        section_index = self._section_of(page)
        section = self.sections[section_index]
        if self.stack.currentWidget() is section:
            section.select(page)
        else:
            section.select(page)
            self._select_section(section_index)

    def _on_nav_item(self, item, _previous=None):
        if item is None:
            return
        index = item.data(Qt.UserRole)
        if index is None:
            return
        current = self.stack.currentWidget()
        section = self.sections[index]
        if current is not None and current is not section:
            current.on_hide()
        self.stack.setCurrentWidget(section)
        section.on_show()

    def _refresh_current(self):
        page = self.current_page()
        if self.is_connected and page is not None:
            page.refresh()

    def _open_palette(self):
        commands = []
        for i, page in enumerate(self.pages):
            section = self.sections[self._section_of(page)]
            label = (f"{section.title} › {page.title}" if len(section.pages) > 1
                     else section.title)
            commands.append((label, "Page", lambda i=i: self._select_page(i), section.icon))
        commands += [
            ("Se connecter / changer de serveur", "Connexion", self.open_connection_dialog,
             "connect"),
            ("Se déconnecter", "Connexion", self.disconnect_ssh, "close"),
            ("Reconnecter maintenant", "Connexion", self._manual_reconnect, "refresh"),
            ("Réveiller le NAS (Wake-on-LAN)", "Alimentation", self.wake_nas, "power"),
            ("Afficher / masquer les tâches", "Tâches", self._toggle_tasks, "tasks"),
            ("Effacer les tâches terminées", "Tâches", tasks.manager.clear_finished, "delete"),
            ("Diagnostics du NAS", "Outils", self._open_diagnostics, "diagnostic"),
            ("Ouvrir le dossier des journaux", "Outils",
             lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir()))), "folder_open"),
            ("Rafraîchir la page", "Outils", self._refresh_current, "refresh"),
            ("Thème : suivre Windows", "Apparence", lambda: self._set_theme("system"), "theme"),
            ("Thème : sombre", "Apparence", lambda: self._set_theme("dark"), "moon"),
            ("Thème : clair", "Apparence", lambda: self._set_theme("light"), "sun"),
            ("Paramètres", "Application", self._open_settings, "settings"),
            ("À propos de QNAP-Toolbox", "Application", self._open_about, "info"),
        ]
        CommandPalette(commands, self).exec()

    # ------------------------------------------------------------------ menu serveur
    def _power_page(self) -> PowerPage:
        return next(p for p in self.pages if isinstance(p, PowerPage))

    def _open_server_menu(self, pos):
        menu = QMenu(self)
        connected = self.is_connected
        if connected:
            menu.addAction("Se déconnecter", self.disconnect_ssh)
        else:
            menu.addAction("Se connecter…", self.open_connection_dialog)
            if self.ssh.has_credentials:
                menu.addAction("Reconnecter maintenant", self._manual_reconnect)
        menu.addAction("Changer de serveur…", self.open_connection_dialog)
        menu.addSeparator()
        diag = menu.addAction("Diagnostics du NAS", self._open_diagnostics)
        diag.setEnabled(connected)
        menu.addSeparator()
        wake = menu.addAction("Réveiller le NAS (Wake-on-LAN)", self.wake_nas)
        wake.setEnabled(bool(self.config.get("mac_address")))
        for text, slot in (("Redémarrer le NAS…", self._power_page().reboot),
                           ("Éteindre le NAS…", self._power_page().shutdown)):
            action = menu.addAction(text, slot)
            action.setEnabled(connected)
        menu.exec(pos)

    def wake_nas(self):
        mac = self.config.get("mac_address")
        if not mac:
            self._select_page(self.pages.index(self._power_page()))
            notify("Renseignez l'adresse MAC du NAS dans la page Alimentation.",
                   "Wake-on-LAN", "warn")
            return
        broadcast = self.config.get("wol_broadcast") or "255.255.255.255"
        try:
            send_magic_packet(mac, broadcast)
        except (ValueError, OSError) as e:          # audit REL-29
            notify(str(e), "Wake-on-LAN impossible", "error")
            return
        notify(f"Paquet magique envoyé à {mac}. Le démarrage prend en général 2 à 5 "
               "minutes.", "NAS réveillé", "success")

    # ------------------------------------------------------------------ fenêtres
    def _open_settings(self):
        # Pas de WA_DeleteOnClose sur une fenêtre dont on lit les valeurs après exec() :
        # Qt la détruisait dès « Enregistrer », avant la lecture (« Internal C++ object
        # already deleted » constaté sous Windows). Destruction différée après usage.
        dialog = SettingsDialog(self.config, self)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            values = dialog.values()
        finally:
            dialog.deleteLater()
        theme = values.pop("theme")
        for key, value in values.items():
            self.config.set(key, value)
        self.config.save()
        if theme != self.config.get("theme", "system"):
            self._set_theme(theme)
        notify("Paramètres enregistrés.", "Paramètres", "success")

    def _open_about(self):
        dialog = AboutDialog(self.windowIcon(), self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.exec()

    def _refresh_nav_icons(self):
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            name = item.data(Qt.UserRole + 1)
            if name:
                item.setIcon(icons.icon(name, style.TEXT_2, 16, selected=style.TEXT))

    def _restore_window_state(self):
        geometry = self.config.get("window_geometry", "")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        last = self.config.get("last_page", 0)
        self._select_page(last if isinstance(last, int) and 0 <= last < len(self.pages) else 0)

    def _save_window_state(self):
        self.config.set("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        page = self.current_page()
        self.config.set("last_page", self.pages.index(page) if page in self.pages else 0)
        self.config.save()

    def _check_updates_quietly(self):
        if not (updates.enabled() and self.config.get("check_updates", True)):
            return

        def done(info):
            if info["newer"]:
                notify(f"La version {info['version']} est disponible (Ctrl+K ▸ À propos).",
                       "Mise à jour disponible", "info")

        run_async(updates.check_latest, on_done=done, on_error=lambda _e: None)

    # ------------------------------------------------------------------ thème
    def _apply_theme_everywhere(self, preference: str):
        style.apply_theme(QApplication.instance(), preference)
        self._update_connection_ui()
        self._refresh_nav_icons()
        icons.refresh_all(QApplication.instance())
        self.task_center.rebuild()

    def _set_theme(self, preference: str):
        self.config.set("theme", preference)
        self.config.save()
        self.theme_btn.setToolTip(THEME_LABELS.get(preference, ""))
        self._apply_theme_everywhere(preference)

    def _cycle_theme(self):
        order = ["system", "dark", "light"]
        current = self.config.get("theme", "system")
        nxt = order[(order.index(current) + 1) % 3] if current in order else "system"
        self._set_theme(nxt)
        notify(THEME_LABELS[nxt], "Apparence", "info")

    def _on_system_theme(self, *_):
        if self.config.get("theme", "system") == "system":
            self._apply_theme_everywhere("system")

    # ------------------------------------------------------------------ connexion
    @property
    def is_connected(self) -> bool:
        return self.ssh.connected

    def set_nas_identity(self, hostname: str, model: str):
        """Nom affiché du NAS (fourni par la vue d'ensemble une fois les infos lues)."""
        self._nas_name = " · ".join(x for x in (hostname, model) if x and x != "—")
        self._update_connection_ui()

    def _update_connection_ui(self):
        if self.is_connected:
            state, tone = "Connecté", "ok"
            meta = f"{self.ssh.username}@{self.ssh.host}" + (
                f":{self.ssh.port}" if self.ssh.port != 22 else "")
            name = self._nas_name or self.ssh.host
        elif self._reconnecting:
            state, tone = f"Reconnexion… (tentative {self._reconnect_attempt})", "warn"
            meta = f"Liaison perdue avec {self.ssh.host}"
            name = self._nas_name or self.ssh.host
        else:
            state, tone = "Déconnecté", "neutral"
            host = self.config.get("host")
            meta = f"{self.config.get('username')}@{host}" if host else "Aucun serveur configuré"
            name = self._nas_name or host or "Aucun NAS"
        self.server.name.setText(name)
        self.conn_chip.setText(state)
        style.set_tone(self.conn_chip, tone)
        self.server.dot.set_tone(tone)
        self.conn_host.setText(meta)
        self.connect_btn.setVisible(not self.is_connected)
        if self._reconnecting:
            self.connect_btn.setText("Arrêter la reconnexion")
            style.set_kind(self.connect_btn, "")
        else:
            self.connect_btn.setText("Se connecter…")
            style.set_kind(self.connect_btn, "primary")
        # Pages : contenu si connecté (ou en cours de reconnexion), sinon état vide
        shown = self.is_connected or self._reconnecting
        first_run = not self.config.get("host")
        for page in getattr(self, "pages", []):
            page.set_connected_view(shown, first_run)

    def _toggle_connection(self):
        if self._reconnecting:
            self._stop_reconnect()
            self.disconnect_ssh()
        elif self.is_connected:
            self.disconnect_ssh()
        else:
            self.open_connection_dialog()

    def open_connection_dialog(self):
        dialog = ConnectionDialog(self.config, self)
        try:                                    # lu après exec() : voir _open_settings
            accepted = dialog.exec() == QDialog.Accepted
            ssh = dialog.ssh
        finally:
            dialog.deleteLater()
        if accepted and ssh is not None:
            self._stop_reconnect()
            self.ssh.close()
            self.ssh = ssh
            self._on_connected()

    _open_connection_dialog = open_connection_dialog     # compatibilité

    def _auto_connect(self):
        host = self.config.get("host")
        port = int(self.config.get("port", 22))
        user = self.config.get("username")
        password = self.config.get_password()
        key_path = self.config.get("key_path")
        passphrase = self.config.get_passphrase() if key_path else ""
        if not (password or key_path):
            self.open_connection_dialog()
            return
        self.conn_chip.setText("Connexion…")

        def do_connect():
            ssh = SSHClient()
            ssh.connect(host, port, user, password=password, key_path=key_path,
                        passphrase=passphrase)
            return ssh

        def on_ok(ssh):
            self.ssh.close()
            self.ssh = ssh
            self._on_connected()

        def on_fail(message):
            self._update_connection_ui()
            notify(message, "Connexion automatique échouée", "error")
            self.open_connection_dialog()

        run_async(do_connect, on_done=on_ok, on_error=on_fail, label="connexion")

    def _on_connected(self):
        self._want_connected = True
        host = self.ssh.host
        if self.ssh.first_trust:
            notify(f"Première connexion à {host} : empreinte de la clé d'hôte enregistrée\n"
                   f"{self.ssh.host_fingerprint}", "Serveur approuvé", "info")
        self._update_connection_ui()
        for page in self.pages:
            page.on_connected()

    def disconnect_ssh(self):
        self._want_connected = False
        self._nas_name = ""
        self._stop_reconnect()
        self.ssh.close()
        self._status("Déconnecté")
        self._update_connection_ui()
        for page in self.pages:
            page.on_disconnected()

    # ---- Surveillance et reconnexion automatique (audit REL-01) ----
    def _probe_connection(self):
        if not self._want_connected or self._reconnecting or self._probe_running:
            return
        if not self.ssh.connected:
            self._connection_lost("transport SSH fermé")
            return
        self._probe_running = True
        ssh = self.ssh

        def probe():
            ssh.run("true", timeout=10, use_path=False)

        def ok(_):
            self._probe_running = False

        def fail(message):
            self._probe_running = False
            if ssh is self.ssh and self._want_connected:
                self._connection_lost(message)

        run_async(probe, on_done=ok, on_error=fail)

    def _connection_lost(self, reason: str):
        if self._reconnecting:
            return
        log.warning("Connexion perdue : %s", reason)
        self.ssh.drop()
        for page in self.pages:
            page.on_disconnected()
        if not (self.config.get("auto_reconnect", True) and self.ssh.has_credentials):
            self._want_connected = False
            self._update_connection_ui()
            notify(f"La connexion au NAS a été perdue ({reason}).", "Déconnecté", "error")
            return
        self._reconnecting = True
        self._reconnect_attempt = 0
        notify("Liaison SSH perdue — reconnexion automatique en cours…",
               "Connexion perdue", "warn")
        self._schedule_reconnect()

    def _schedule_reconnect(self):
        delay = RECONNECT_DELAYS[min(self._reconnect_attempt, len(RECONNECT_DELAYS) - 1)]
        self._reconnect_attempt += 1
        self._update_connection_ui()
        self._status(f"Nouvelle tentative dans {delay} s")
        self._reconnect_timer.start(delay * 1000)

    def _try_reconnect(self):
        if not self._reconnecting:
            return
        ssh = self.ssh

        def ok(_):
            if ssh is not self.ssh or not self._reconnecting:
                return
            self._reconnecting = False
            log.info("Reconnexion réussie après %s tentative(s)", self._reconnect_attempt)
            notify(f"Connexion rétablie avec {ssh.host}.", "Reconnecté", "success")
            self._on_connected()

        def fail(message):
            if ssh is not self.ssh or not self._reconnecting:
                return
            log.info("Tentative de reconnexion échouée : %s", message)
            if "clé d'hôte" in message.lower() or "authentification" in message.lower():
                # Erreurs non transitoires : inutile d'insister.
                self._stop_reconnect()
                self._want_connected = False
                self._update_connection_ui()
                notify(message, "Reconnexion impossible", "error")
                return
            self._schedule_reconnect()

        run_async(ssh.reconnect, on_done=ok, on_error=fail, label="reconnexion")

    def _manual_reconnect(self):
        if self.is_connected:
            notify("La connexion est active.", "Connexion", "info")
            return
        if not self.ssh.has_credentials:
            self.open_connection_dialog()
            return
        self._reconnecting = True
        self._reconnect_timer.stop()
        self._try_reconnect()

    def _stop_reconnect(self):
        self._reconnecting = False
        self._reconnect_timer.stop()
        self._reconnect_attempt = 0

    def _open_diagnostics(self):
        if not self.is_connected:
            notify(NOT_CONNECTED, "Diagnostics", "warn")
            return
        DiagnosticsDialog(self.ssh, self).exec()

    def closeEvent(self, event):
        running = tasks.manager.running_count
        if running:
            from .widgets import confirm
            if not confirm(self, "Opérations en cours",
                           f"{running} opération(s) encore en cours. Quitter quand même ?\n\n"
                           "Les opérations côté NAS (installation…) peuvent continuer, "
                           "mais leur suivi sera perdu.", action="Quitter"):
                event.ignore()
                return
        self._save_window_state()
        self.watchdog.stop()
        self._stop_reconnect()
        set_toast_host(None)
        if self.tray is not None:
            self.tray.hide()
        self.ssh.close()
        super().closeEvent(event)
