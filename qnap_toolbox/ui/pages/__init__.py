"""Pages de l'application.

Organisation v6 : la barre latérale mène à des **sections** (Vue d'ensemble, Stockage,
Conteneurs…). Une section affiche un en-tête unique (titre, description, actions de la
page courante) et, si elle regroupe plusieurs pages, des onglets. Chaque page
(`BasePage`) ne fournit que son contenu et ses actions d'en-tête.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from .. import icons
from ..widgets import Rule, dim_label, show_error

NOT_CONNECTED = "Connectez-vous d'abord au NAS."

FIRST_RUN_STEPS = [
    ("Activez SSH sur le NAS",
     "QTS ▸ Panneau de configuration ▸ Réseau et services de fichiers ▸ Telnet/SSH, "
     "puis cochez « Autoriser la connexion SSH »."),
    ("Utilisez un compte administrateur",
     "Le compte doit appartenir au groupe administrators (le compte admin convient)."),
    ("Connectez-vous",
     "L'identité du NAS est mémorisée à la première connexion ; elle sera vérifiée "
     "ensuite à chaque fois."),
]


class EmptyState(QWidget):
    """État « non connecté » : explication, étapes au premier lancement, actions."""

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 24, 0, 0)
        column = QVBoxLayout()
        column.setSpacing(14)
        self.title = QLabel()
        self.title.setObjectName("emptyTitle")
        self.text = dim_label("")
        self.text.setMaximumWidth(560)
        column.addWidget(self.title)
        column.addWidget(self.text)

        self.steps = QWidget()
        grid = QGridLayout(self.steps)
        grid.setContentsMargins(0, 6, 0, 6)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        for row, (head, body) in enumerate(FIRST_RUN_STEPS):
            number = QLabel(str(row + 1))
            number.setObjectName("stepNumber")
            number.setFixedSize(22, 22)
            number.setAlignment(Qt.AlignCenter)
            text = QVBoxLayout()
            text.setSpacing(2)
            h = QLabel(head)
            h.setObjectName("sectionTitle")
            b = dim_label(body)
            b.setMaximumWidth(520)
            text.addWidget(h)
            text.addWidget(b)
            grid.addWidget(number, row, 0, Qt.AlignTop)
            grid.addLayout(text, row, 1)
        column.addWidget(self.steps)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.button = QPushButton("Se connecter…")
        self.button.setObjectName("primary")
        self.button.clicked.connect(lambda: self.app.open_connection_dialog())
        self.wake_button = QPushButton("Réveiller le NAS")
        self.wake_button.setToolTip("Envoie un paquet Wake-on-LAN à l'adresse MAC mémorisée")
        self.wake_button.clicked.connect(lambda: self.app.wake_nas())
        buttons.addWidget(self.button)
        buttons.addWidget(self.wake_button)
        buttons.addStretch()
        column.addLayout(buttons)
        column.addStretch()
        outer.addLayout(column)
        outer.addStretch()

    def configure(self, first_run: bool):
        self.steps.setVisible(first_run)
        self.wake_button.setVisible(not first_run and bool(self.app.config.get("mac_address")))
        if first_run:
            self.title.setText("Bienvenue dans QNAP-Toolbox")
            self.text.setText("Trois étapes pour administrer votre NAS depuis ce PC.")
            self.button.setText("Configurer la connexion…")
        else:
            self.title.setText("Non connecté")
            host = self.app.config.get("host")
            self.text.setText(f"Connectez-vous à {host} pour afficher cette page."
                              if host else "Connectez-vous à votre NAS pour afficher cette page.")
            self.button.setText("Se connecter…")


class BasePage(QWidget):
    """Contenu d'une page ; les sous-classes implémentent `build_ui()` et `refresh()`.

    - `title` : nom de l'onglet (ou de la section si elle est seule) ;
    - `subtitle` : une phrase qui dit à quoi sert la page ;
    - `needs_connection = False` pour les pages utilisables hors connexion.
    """

    title = "Page"
    subtitle = ""
    needs_connection = True

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app          # MainWindow : .ssh, .config, .is_connected
        self._loaded = False
        self.actions_bar = QWidget()
        self._actions = QHBoxLayout(self.actions_bar)
        self._actions.setContentsMargins(0, 0, 0, 0)
        self._actions.setSpacing(8)
        self._actions.addStretch()      # actions alignées à droite, jamais étirées

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._views = QStackedWidget()
        content = QWidget()
        self.layout_root = QVBoxLayout(content)
        self.layout_root.setContentsMargins(0, 0, 0, 0)
        self.layout_root.setSpacing(12)
        self.empty = EmptyState(app)
        self._views.addWidget(content)
        self._views.addWidget(self.empty)
        outer.addWidget(self._views, 1)
        self.build_ui()

    # ---- En-tête ----
    def add_action(self, widget: QWidget, kind: str = "") -> QWidget:
        """Ajoute un bouton (ou un contrôle) dans l'en-tête de la section."""
        if kind:
            widget.setObjectName(kind)
        self._actions.addWidget(widget)
        return widget

    def action(self, text: str, slot, kind: str = "", tip: str = "") -> QPushButton:
        btn = QPushButton(text)
        btn.clicked.connect(slot)
        if tip:
            btn.setToolTip(tip)
        return self.add_action(btn, kind)

    def icon_action(self, icon_name: str, tip: str, slot) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("ghost")
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)
        btn.clicked.connect(slot)
        icons.set_icon(btn, icon_name, 16)
        return self.add_action(btn)

    @property
    def ssh(self):
        return self.app.ssh

    def ensure_connected(self) -> bool:
        if self.app.is_connected:
            return True
        show_error(self, NOT_CONNECTED)
        return False

    def set_connected_view(self, connected: bool, first_run: bool = False):
        """Affiche le contenu, ou l'état vide si la page exige une connexion."""
        show_empty = self.needs_connection and not connected
        if show_empty:
            self.empty.configure(first_run)
        self._views.setCurrentIndex(1 if show_empty else 0)
        self.actions_bar.setVisible(not show_empty)

    def build_ui(self):
        raise NotImplementedError

    def refresh(self):
        """Recharge les données depuis le NAS (appelé connecté uniquement)."""

    def on_show(self):
        if self.app.is_connected and not self._loaded:
            self._loaded = True
            self.refresh()

    def on_hide(self):
        pass

    def on_connected(self):
        self._loaded = False
        if self.isVisible():
            self._loaded = True
            self.refresh()

    def on_disconnected(self):
        self._loaded = False


class Section(QWidget):
    """Destination de la barre latérale : en-tête + onglets + pages."""

    def __init__(self, title: str, icon: str, pages: list[BasePage], parent=None):
        super().__init__(parent)
        self.setObjectName("content")
        self.title, self.icon, self.pages = title, icon, pages
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 28, 36, 24)
        layout.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(12)
        title_label = QLabel(title)
        title_label.setObjectName("pageTitle")
        head.addWidget(title_label, 0, Qt.AlignBottom)
        head.addStretch()
        self.actions = QStackedWidget()
        self.actions.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        for page in pages:
            self.actions.addWidget(page.actions_bar)
        head.addWidget(self.actions, 0, Qt.AlignBottom)
        layout.addLayout(head)
        layout.addSpacing(4)
        self.subtitle = dim_label("")
        layout.addWidget(self.subtitle)
        layout.addSpacing(16)

        self.tabs = None
        if len(pages) > 1:
            self.tabs = QTabBar()
            self.tabs.setObjectName("sectionTabs")
            self.tabs.setDrawBase(False)
            self.tabs.setExpanding(False)
            self.tabs.setFocusPolicy(Qt.TabFocus)
            for page in pages:
                self.tabs.addTab(page.title)
            self.tabs.currentChanged.connect(self._on_tab)
            layout.addWidget(self.tabs, 0, Qt.AlignLeft)
            layout.addWidget(Rule())
            layout.addSpacing(18)

        self.body = QStackedWidget()
        for page in pages:
            self.body.addWidget(page)
        layout.addWidget(self.body, 1)
        self._sync_header(0)

    def current_page(self) -> BasePage:
        return self.body.currentWidget()

    def _sync_header(self, index: int):
        page = self.pages[index]
        self.actions.setCurrentIndex(index)
        self.subtitle.setText(page.subtitle)
        self.subtitle.setVisible(bool(page.subtitle))

    def _on_tab(self, index: int):
        previous = self.current_page()
        if previous is not self.pages[index]:
            previous.on_hide()
        self.body.setCurrentIndex(index)
        self._sync_header(index)
        if self.isVisible():
            self.pages[index].on_show()

    def select(self, page: BasePage):
        index = self.pages.index(page)
        if self.tabs is not None and self.tabs.currentIndex() != index:
            self.tabs.setCurrentIndex(index)     # déclenche _on_tab
        else:
            self.body.setCurrentIndex(index)
            self._sync_header(index)

    def on_show(self):
        self.current_page().on_show()

    def on_hide(self):
        self.current_page().on_hide()
