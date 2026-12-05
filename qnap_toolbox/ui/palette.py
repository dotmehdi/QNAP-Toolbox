"""Palette de commandes (Ctrl+K) : accès clavier à toutes les pages et actions."""

import unicodedata

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from . import icons, style


def _norm(text: str) -> str:
    """Minuscules sans accents, pour une recherche tolérante (« reseau » ≈ « Réseau »)."""
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def matches(query: str, label: str) -> bool:
    """Tous les mots de la requête doivent figurer dans le libellé."""
    target = _norm(label)
    return all(word in target for word in _norm(query).split())


class CommandPalette(QDialog):
    """`commands` : liste de (libellé, catégorie, callable[, nom d'icône])."""

    def __init__(self, commands, parent=None):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.Popup)
        self.setObjectName("palette")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.commands = commands
        self.setFixedWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        self.input = QLineEdit()
        self.input.setObjectName("paletteInput")
        self.input.setPlaceholderText("Rechercher une page ou une action…")
        self.input.textChanged.connect(self._filter)
        self.input.returnPressed.connect(self._run_current)
        layout.addWidget(self.input)

        self.list = QListWidget()
        self.list.setObjectName("paletteList")
        self.list.setMinimumHeight(320)
        self.list.itemActivated.connect(self._run)
        self.list.itemClicked.connect(self._run)
        layout.addWidget(self.list)

        hint = QLabel("↑↓ pour naviguer · Entrée pour exécuter · Échap pour fermer")
        hint.setObjectName("dim")
        layout.addWidget(hint)
        self._filter("")

    def showEvent(self, event):
        parent = self.parentWidget()
        if parent is not None:
            geo = parent.geometry()
            self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 90)
        self.input.setFocus()
        super().showEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Down, Qt.Key_Up):
            row = self.list.currentRow() + (1 if key == Qt.Key_Down else -1)
            if 0 <= row < self.list.count():
                self.list.setCurrentRow(row)
            return
        super().keyPressEvent(event)

    def _filter(self, query: str):
        self.list.clear()
        for index, (label, category, *rest) in enumerate(self.commands):
            if matches(query, f"{label} {category}"):
                item = QListWidgetItem(f"{label}      ·  {category}")
                item.setData(Qt.UserRole, index)
                if len(rest) > 1 and rest[1]:
                    item.setIcon(icons.icon(rest[1], style.TEXT_DIM, 18))
                self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run_current(self):
        self._run(self.list.currentItem())

    def _run(self, item):
        if item is None:
            return
        action = self.commands[item.data(Qt.UserRole)][2]
        self.accept()
        action()
