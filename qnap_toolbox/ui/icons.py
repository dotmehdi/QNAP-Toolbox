"""Icônes de l'interface, dessinées à partir de la police d'icônes de Windows.

Windows 11 fournit « Segoe Fluent Icons », Windows 10 « Segoe MDL2 Assets » (mêmes
codes). Les icônes sont monochromes, suivent le thème et s'adaptent à la densité de
l'écran ; aucune image n'est embarquée. Sans ces polices, les boutons gardent leur texte,
et un bouton « icône seule » affiche son nom accessible.

v6 : les icônes sont posées explicitement à la construction (`set_icon`). L'ancienne
conversion automatique des émojis par un filtre d'événements global (audit PERF-20,
QUA-20) est supprimée. Usage volontairement sobre : navigation, boutons sans texte,
états vides — pas d'icône décorative devant chaque libellé.
"""

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from . import style

GLYPHS = {
    "home": 0xE80F, "monitor": 0xE9D2, "health": 0xE95E, "drive": 0xEDA2,
    "apps": 0xECA5, "film": 0xE8B2, "container": 0xF158, "speed": 0xEC4A,
    "deploy": 0xE898, "shield": 0xEA18, "robot": 0xE99A, "archive": 0xE7B8,
    "terminal": 0xE756, "power": 0xE7E8, "refresh": 0xE72C, "sync": 0xE895,
    "update": 0xE896, "play": 0xE768, "stop": 0xE71A, "pause": 0xE769,
    "restart": 0xE777, "delete": 0xE74D, "edit": 0xE70F, "search": 0xE721,
    "copy": 0xE8C8, "save": 0xE74E, "folder": 0xE8B7, "folder_open": 0xE838,
    "info": 0xE946, "warning": 0xE7BA, "error": 0xEA39, "success": 0xE930,
    "check": 0xE73E, "close": 0xE711, "add": 0xE710, "more": 0xE712,
    "settings": 0xE713, "diagnostic": 0xE9D9, "tasks": 0xE9D5, "key": 0xE8D7,
    "lock": 0xE72E, "connect": 0xE703, "network": 0xE968, "server": 0xE7F4,
    "document": 0xE8A5, "bulb": 0xEA80, "tools": 0xEC7A, "sun": 0xE706,
    "moon": 0xE708, "theme": 0xE793, "chat": 0xE8F2, "help": 0xE897,
    "external": 0xE8A7, "download": 0xE896, "upload": 0xE898, "storage": 0xE8B7,
    "chevron_down": 0xE70D, "chevron_right": 0xE76C, "back": 0xE72B, "send": 0xE724,
    "up": 0xE74A,
}

_family: str | None = None
_cache: dict[tuple, QIcon] = {}


def family() -> str:
    """Police d'icônes disponible ('' si aucune)."""
    global _family
    if _family is None:
        installed = set(QFontDatabase.families())
        _family = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets")
                        if f in installed), "")
    return _family


def _pixmap(name: str, color: str, size: int, dpr: float) -> QPixmap:
    pix = QPixmap(round(size * dpr), round(size * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.TextAntialiasing)
    font = QFont(family())
    font.setPixelSize(round(size * 0.9))
    p.setFont(font)
    p.setPen(QColor(color))
    p.drawText(QRect(0, 0, size, size), Qt.AlignCenter, chr(GLYPHS[name]))
    p.end()
    return pix


def icon(name: str, color: str = "", size: int = 20, selected: str = "") -> QIcon:
    """Icône `name` dans `color` (défaut : texte du thème). `selected` : couleur à
    l'état sélectionné (listes)."""
    if name not in GLYPHS or not family():
        return QIcon()
    color = color or style.TEXT
    app = QApplication.instance()
    dpr = app.devicePixelRatio() if app else 1.0
    key = (name, color, size, selected, dpr, style.CURRENT)
    if key not in _cache:
        ic = QIcon(_pixmap(name, color, size, dpr))
        if selected:
            ic.addPixmap(_pixmap(name, selected, size, dpr), QIcon.Selected)
        _cache[key] = ic
    return _cache[key]


def _button_color(btn: QAbstractButton) -> str:
    kind = btn.objectName()
    if kind == "primary":
        return style.ON_INK
    if kind == "danger":
        return style.ERROR
    if kind in ("flat", "ghost", "taskButton"):
        return style.TEXT_2
    return style.TEXT


def set_icon(widget: QWidget, name: str, size: int = 16):
    """Pose une icône (bouton ou libellé) et la mémorise pour le changement de thème."""
    widget.setProperty("qtb_icon", name)
    widget.setProperty("qtb_icon_size", size)
    _apply(widget)


def _apply(widget: QWidget):
    name = widget.property("qtb_icon")
    size = widget.property("qtb_icon_size") or 16
    if not name:
        return
    if isinstance(widget, QAbstractButton):
        if not family() and not widget.text() and widget.accessibleName():
            # Sans police d'icônes (poste sans Segoe), un bouton « icône seule » serait
            # vide : son nom accessible devient son libellé.
            widget.setText(widget.accessibleName())
        widget.setIcon(icon(name, _button_color(widget), size))
    elif isinstance(widget, QLabel):
        color = widget.property("qtb_icon_color") or "TEXT_2"
        widget.setPixmap(icon(name, getattr(style, color, color), size).pixmap(size, size))


def refresh_all(app: QApplication):
    """Redessine toutes les icônes après un changement de thème."""
    _cache.clear()
    for w in app.allWidgets():
        if w.property("qtb_icon"):
            _apply(w)
