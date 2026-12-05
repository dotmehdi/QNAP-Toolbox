"""Système de thèmes : jetons de design, thèmes clair / sombre, suivi du thème Windows.

Direction visuelle (v6) : un **instrument de mesure**, pas un site SaaS.
- Neutres chauds (graphite / papier), jamais de noir ni de blanc purs.
- La couleur est réservée au **sens** : états (OK, attention, défaut) et sélection.
  Les actions principales sont « encre » (texte du thème), pas bleues.
- Relief par filets d'un pixel ; l'ombre est réservée à ce qui flotte (toasts, palette).
- Les mesures (chiffres) utilisent Bahnschrift, police de signalétique livrée avec
  Windows : lecture rapide, chiffres de largeur égale.
- Les teintes d'état s'appliquent par propriété dynamique (`tone`) : elles suivent un
  changement de thème en cours de session sans code spécifique (audit QUA-21).
- Tout texte (y compris le texte tertiaire de 12 px et les teintes d'état) atteint un
  contraste d'au moins 4,5:1 sur les trois fonds (BG, SURFACE, SURFACE_2) dans les deux
  thèmes, et le texte neutre aussi sur les fonds teintés (*_SOFT : bandeaux, sélection)
  — WCAG 1.4.3, vérifié par `tests/test_ui.py::test_contrastes_aa`.

Les constantes de module (ACCENT, SURFACE, TEXT…) sont mises à jour par `apply_theme()`.
Les anciens noms (PANEL, BORDER, TEXT_DIM…) restent disponibles comme alias.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette

THEMES = {
    "dark": {
        "BG": "#141413", "SUNK": "#0f0f0e", "SURFACE": "#1b1b19", "SURFACE_2": "#252522",
        "LINE": "#2f2e2b", "LINE_STRONG": "#403f3a",
        "TEXT": "#ecebe7", "TEXT_2": "#a6a39b", "TEXT_3": "#97948c",
        "INK": "#ecebe7", "ON_INK": "#141413",
        "ACCENT": "#5cbdb3", "ACCENT_SOFT": "#1c302e",
        "OK": "#6cc58a", "OK_SOFT": "#1b2c20",
        "WARN": "#e9a94b", "WARN_SOFT": "#33281a",
        "ERROR": "#ef6f62", "ERROR_SOFT": "#3a1f1c",
        "CONSOLE": "#0f0f0e",
    },
    "light": {
        "BG": "#f5f4f1", "SUNK": "#ecebe6", "SURFACE": "#fbfaf8", "SURFACE_2": "#efede8",
        "LINE": "#e1ded6", "LINE_STRONG": "#ccc8be",
        "TEXT": "#1d1c1a", "TEXT_2": "#5c5850", "TEXT_3": "#69655d",
        "INK": "#1d1c1a", "ON_INK": "#f5f4f1",
        "ACCENT": "#11706f", "ACCENT_SOFT": "#dcecea",
        "OK": "#29783f", "OK_SOFT": "#e0efe3",
        "WARN": "#995808", "WARN_SOFT": "#f6ead6",
        "ERROR": "#b8342b", "ERROR_SOFT": "#f7e1de",
        "CONSOLE": "#f8f7f4",
    },
}
# Alias des noms historiques (pages, tests, graphiques)
for _t in THEMES.values():
    _t.update(PANEL=_t["SURFACE"], PANEL_LIGHT=_t["SURFACE_2"], BORDER=_t["LINE"],
              TEXT_DIM=_t["TEXT_2"], ACCENT_DARK=_t["ACCENT"], SELECTION=_t["ACCENT_SOFT"])

# Teinte → (couleur du texte, fond doux)
TONES = {"ok": ("OK", "OK_SOFT"), "warn": ("WARN", "WARN_SOFT"),
         "error": ("ERROR", "ERROR_SOFT"), "accent": ("ACCENT", "ACCENT_SOFT"),
         "neutral": ("TEXT_2", "SURFACE_2")}

# Jetons courants (remplis par _set_tokens)
BG = SUNK = SURFACE = SURFACE_2 = LINE = LINE_STRONG = ""
TEXT = TEXT_2 = TEXT_3 = INK = ON_INK = ACCENT = ACCENT_SOFT = ""
OK = OK_SOFT = WARN = WARN_SOFT = ERROR = ERROR_SOFT = CONSOLE = ""
PANEL = PANEL_LIGHT = BORDER = TEXT_DIM = ACCENT_DARK = SELECTION = ""
CURRENT = "dark"

FONT = "'Segoe UI Variable Text', 'Segoe UI', sans-serif"
FONT_DISPLAY = "'Segoe UI Variable Display', 'Segoe UI', sans-serif"
FONT_MONO = "'Cascadia Mono', 'Consolas', monospace"
NUMERIC_FAMILY = "Bahnschrift"     # chiffres de mesure (Windows 10+)
MONO_FAMILY = "Consolas"


def _set_tokens(name: str):
    global CURRENT
    CURRENT = name
    globals().update(THEMES[name])


_set_tokens("dark")


def tone_colors(tone: str) -> tuple[str, str]:
    """(texte, fond doux) d'une teinte d'état, dans le thème courant."""
    fg, bg = TONES.get(tone or "neutral", TONES["neutral"])
    return globals()[fg], globals()[bg]


def numeric_font(px: int, weight=QFont.DemiBold) -> QFont:
    font = QFont(NUMERIC_FAMILY)
    font.setPixelSize(px)
    font.setWeight(weight)
    return font


def mono_font(pt: float = 9.5) -> QFont:
    font = QFont(["Cascadia Mono", MONO_FAMILY])
    font.setPointSizeF(pt)
    font.setStyleHint(QFont.Monospace)
    return font


def set_tone(widget, tone: str = ""):
    """Colore un libellé selon une teinte d'état (suit les changements de thème)."""
    widget.setProperty("tone", tone or "")
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def set_kind(widget, kind: str = ""):
    """Change la variante d'un bouton (primary, danger, ghost…) et réapplique le style."""
    widget.setObjectName(kind)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def system_theme() -> str:
    """Thème de Windows (Qt ≥ 6.5), « dark » par défaut si indéterminé."""
    try:
        if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Light:
            return "light"
    except AttributeError:
        pass
    return "dark"


def resolve(preference: str) -> str:
    return system_theme() if preference == "system" else (
        preference if preference in THEMES else "dark")


def build_qss() -> str:
    tones = "\n".join(
        f'QLabel[tone="{t}"] {{ color: {globals()[fg]}; }}' for t, (fg, _) in TONES.items())
    # Pas de règle `*` sur la police : elle écraserait les polices posées par le code
    # (mesures en Bahnschrift, consoles en chasse fixe). La police de base est celle de
    # l'application (`apply_theme`).
    return f"""
QMainWindow, QDialog, QDockWidget {{ background-color: {BG}; color: {TEXT}; }}
QWidget {{ color: {TEXT}; selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT}; }}
QWidget#content {{ background-color: {BG}; }}
QScrollArea, QScrollArea > QWidget > QWidget#scrollBody {{ background: transparent; }}

/* ---------- Barre latérale ---------- */
QFrame#sidebar {{ background-color: {SUNK}; border-right: 1px solid {LINE}; }}
QLabel#brand {{ color: {TEXT_3}; font-size: 11px; font-weight: 600; letter-spacing: 0.4px; }}
QFrame#serverBlock {{ background: transparent; border: 1px solid transparent; border-radius: 6px; }}
QFrame#serverBlock:hover {{ background-color: {SURFACE_2}; }}
QFrame#serverBlock:focus {{ border-color: {ACCENT}; }}
QLabel#serverName {{ font-family: {FONT_DISPLAY}; font-size: 15px; font-weight: 600; }}
QLabel#serverMeta {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#chip {{ font-size: 12px; font-weight: 600; }}
QListWidget#navList {{ background: transparent; border: none; outline: none; }}
QListWidget#navList::item {{
    padding: 7px 10px; margin: 1px 8px; border-radius: 6px; color: {TEXT_2};
    border-left: 2px solid transparent;
}}
QListWidget#navList::item:hover {{ background-color: {SURFACE_2}; color: {TEXT}; }}
QListWidget#navList::item:selected {{
    background-color: {SURFACE}; color: {TEXT}; font-weight: 600;
    border-left: 2px solid {ACCENT};
}}
QLabel#activity {{ color: {TEXT_2}; font-size: 12px; }}

/* ---------- En-têtes de page ---------- */
QLabel#pageTitle {{
    font-family: {FONT_DISPLAY}; font-size: 26px; font-weight: 600; color: {TEXT};
}}
QLabel#pageSubtitle {{ color: {TEXT_2}; font-size: 13px; }}
QLabel#emptyTitle {{ font-family: {FONT_DISPLAY}; font-size: 22px; font-weight: 600; }}
QLabel#sectionTitle {{ font-size: 13px; font-weight: 600; color: {TEXT}; }}
QLabel#dim, QLabel#hint {{ color: {TEXT_2}; }}
QLabel#faint {{ color: {TEXT_3}; font-size: 12px; }}
QLabel#stepNumber {{
    color: {TEXT_2}; border: 1px solid {LINE_STRONG}; border-radius: 11px;
    font-size: 12px; font-weight: 600;
}}
QLabel#headline {{ font-family: {FONT_DISPLAY}; font-size: 20px; font-weight: 600; }}
QLabel#kvKey {{ color: {TEXT_2}; }}
QLabel#kvValue {{ color: {TEXT}; }}
{tones}

/* ---------- Onglets de section ---------- */
QTabBar#sectionTabs {{ background: transparent; }}
QTabBar#sectionTabs::tab {{
    background: transparent; border: none; border-bottom: 2px solid transparent;
    padding: 6px 2px 8px 2px; margin-right: 22px; color: {TEXT_2}; font-weight: 500;
}}
QTabBar#sectionTabs::tab:hover {{ color: {TEXT}; }}
QTabBar#sectionTabs::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {INK}; }}
QFrame#rule {{ background-color: {LINE}; border: none; max-height: 1px; min-height: 1px; }}

/* Bascule compacte (Services / Partages…) */
QPushButton#segment {{
    background: transparent; border: 1px solid transparent; border-radius: 5px;
    padding: 3px 10px; color: {TEXT_2};
}}
QPushButton#segment:hover {{ color: {TEXT}; }}
QPushButton#segment:checked {{ background-color: {SURFACE}; border-color: {LINE}; color: {TEXT}; }}

/* ---------- Surfaces ---------- */
QFrame#card, QFrame#tile {{
    background-color: {SURFACE}; border: 1px solid {LINE}; border-radius: 8px;
}}
QFrame#banner {{ border-radius: 8px; border: 1px solid {LINE}; background-color: {SURFACE}; }}
QFrame#banner[tone="ok"] {{ background-color: {OK_SOFT}; border-color: {OK_SOFT}; }}
QFrame#banner[tone="warn"] {{ background-color: {WARN_SOFT}; border-color: {WARN_SOFT}; }}
QFrame#banner[tone="error"] {{ background-color: {ERROR_SOFT}; border-color: {ERROR_SOFT}; }}
QLabel#cardTitle {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#cardValue {{ color: {TEXT}; font-size: 15px; font-weight: 600; }}

/* ---------- Boutons ---------- */
QPushButton, QToolButton {{
    background-color: {SURFACE}; border: 1px solid {LINE_STRONG}; border-radius: 6px;
    padding: 6px 13px; color: {TEXT};
}}
QPushButton:hover, QToolButton:hover {{ background-color: {SURFACE_2}; }}
QPushButton:pressed, QToolButton:pressed {{ background-color: {LINE}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {TEXT_3}; background-color: {SURFACE}; border-color: {LINE}; }}
QPushButton#primary {{ background-color: {INK}; border-color: {INK}; color: {ON_INK}; font-weight: 600; }}
QPushButton#primary:hover {{ background-color: {TEXT_2}; border-color: {TEXT_2}; }}
QPushButton#primary:focus {{ border-color: {ACCENT}; }}
QPushButton#primary:disabled {{ background-color: {SURFACE_2}; border-color: {LINE}; color: {TEXT_3}; }}
QPushButton#danger {{ background-color: transparent; border-color: {LINE_STRONG}; color: {ERROR}; }}
QPushButton#danger:hover {{ background-color: {ERROR_SOFT}; border-color: {ERROR}; }}
QPushButton#ghost, QPushButton#flat, QToolButton#flat {{
    background: transparent; border: 1px solid transparent; padding: 5px 8px; color: {TEXT_2};
}}
QPushButton#ghost:hover, QPushButton#flat:hover, QToolButton#flat:hover {{
    background-color: {SURFACE_2}; color: {TEXT};
}}
QPushButton#ghost:focus, QPushButton#flat:focus {{ border-color: {ACCENT}; }}
QPushButton#link {{ background: transparent; border: none; padding: 0; color: {ACCENT}; text-align: left; }}
QPushButton#link:hover {{ text-decoration: underline; }}
QPushButton#suggestion {{
    background: transparent; border: 1px solid {LINE}; border-radius: 6px;
    padding: 7px 12px; color: {TEXT_2}; text-align: left;
}}
QPushButton#suggestion:hover {{ border-color: {LINE_STRONG}; color: {TEXT}; background-color: {SURFACE}; }}
QPushButton::menu-indicator {{ width: 0; }}

/* ---------- Champs ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {SURFACE}; border: 1px solid {LINE_STRONG}; border-radius: 6px;
    padding: 5px 9px; color: {TEXT};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {TEXT_3}; background-color: {SURFACE_2}; }}
QLineEdit#paletteInput {{
    font-size: 16px; padding: 12px 14px; border: none; border-bottom: 1px solid {LINE};
    border-radius: 0; background: transparent;
}}
QComboBox QAbstractItemView {{
    background-color: {SURFACE}; border: 1px solid {LINE_STRONG}; selection-background-color: {SURFACE_2};
}}
QCheckBox {{ spacing: 7px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 15px; height: 15px; }}

/* ---------- Tableaux et listes ---------- */
QTableWidget, QTableView {{
    background-color: {SURFACE}; alternate-background-color: {SURFACE};
    border: 1px solid {LINE}; border-radius: 8px; gridline-color: {LINE};
}}
QTableView::item {{ border-bottom: 1px solid {LINE}; padding: 0 8px; }}
QTableView::item:hover {{ background-color: {SURFACE_2}; }}
QTableView::item:selected {{ background-color: {ACCENT_SOFT}; color: {TEXT}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background-color: {SURFACE}; color: {TEXT_2}; border: none; border-bottom: 1px solid {LINE};
    padding: 8px; font-size: 12px; font-weight: 600;
}}
QTableCornerButton::section {{ background-color: {SURFACE}; border: none; }}
QListWidget {{ background-color: {SURFACE}; border: 1px solid {LINE}; border-radius: 8px; }}
QListWidget#taskList::item, QListWidget#paletteList::item {{ padding: 8px 10px; border-radius: 6px; margin: 1px 4px; }}
QListWidget#taskList::item:selected, QListWidget#paletteList::item:selected {{
    background-color: {SURFACE_2}; color: {TEXT};
}}
QListWidget#paletteList {{ border: none; background: transparent; }}

QPlainTextEdit, QTextEdit {{
    background-color: {CONSOLE}; border: 1px solid {LINE}; border-radius: 8px; color: {TEXT};
    padding: 4px;
}}
QTextEdit#transcript {{ background-color: {SURFACE}; padding: 10px 14px; }}

/* ---------- Défilement ---------- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {LINE_STRONG}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {TEXT_3}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {LINE_STRONG}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    height: 0; width: 0; background: transparent;
}}

QProgressBar {{
    background-color: {SURFACE_2}; border: none; border-radius: 2px; color: transparent;
    max-height: 4px; min-height: 4px;
}}
QProgressBar::chunk {{ background-color: {ACCENT}; border-radius: 2px; }}
QProgressBar#thin {{ max-height: 2px; min-height: 2px; }}

/* ---------- Divers ---------- */
QDockWidget {{ color: {TEXT}; }}
QDockWidget::title {{
    background-color: {BG}; padding: 10px 12px; border-bottom: 1px solid {LINE}; font-weight: 600;
}}
QToolTip {{
    background-color: {INK}; color: {ON_INK}; border: none; padding: 5px 8px; border-radius: 4px;
}}
QMenu {{ background-color: {SURFACE}; border: 1px solid {LINE_STRONG}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background-color: {SURFACE_2}; color: {TEXT}; }}
QMenu::item:disabled {{ color: {TEXT_3}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 6px; }}
QGroupBox {{
    border: 1px solid {LINE}; border-radius: 8px; margin-top: 22px; padding: 14px 12px 12px 12px;
    background-color: {SURFACE};
}}
QGroupBox::title {{
    subcontrol-origin: margin; subcontrol-position: top left; left: 2px; padding: 0 0 4px 0;
    color: {TEXT}; font-weight: 600;
}}
QFrame#toast {{ background-color: {SURFACE}; border: 1px solid {LINE_STRONG}; border-radius: 8px; }}
QLabel#toastTitle {{ font-weight: 600; }}
QLabel#toastBody {{ color: {TEXT_2}; }}
QDialog#palette {{ background-color: {SURFACE}; border: 1px solid {LINE_STRONG}; border-radius: 10px; }}
QLabel#kbd {{
    color: {TEXT_2}; border: 1px solid {LINE_STRONG}; border-radius: 4px; padding: 0 5px;
    font-size: 11px;
}}
"""


def _palette() -> QPalette:
    pal = QPalette()
    roles = {
        QPalette.Window: BG, QPalette.WindowText: TEXT, QPalette.Base: SURFACE,
        QPalette.AlternateBase: SURFACE, QPalette.Text: TEXT, QPalette.Button: SURFACE,
        QPalette.ButtonText: TEXT, QPalette.Highlight: ACCENT_SOFT,
        QPalette.HighlightedText: TEXT, QPalette.ToolTipBase: INK,
        QPalette.ToolTipText: ON_INK, QPalette.PlaceholderText: TEXT_3,
        QPalette.Link: ACCENT, QPalette.Mid: LINE, QPalette.Dark: LINE_STRONG,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        pal.setColor(QPalette.Disabled, role, QColor(TEXT_3))
    return pal


def apply_theme(app, preference: str = "system") -> str:
    """Applique le thème (préférence : system | dark | light). Renvoie le thème effectif."""
    name = resolve(preference)
    _set_tokens(name)
    base = QFont()
    base.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    base.setPixelSize(13)
    app.setFont(base)
    app.setPalette(_palette())
    app.setStyleSheet(build_qss())
    for widget in app.allWidgets():
        widget.update()
    return name


# Compatibilité : feuille de style du thème par défaut
QSS = build_qss()
