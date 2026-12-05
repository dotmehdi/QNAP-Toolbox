"""Analyseur d'espace disque : carte proportionnelle interactive + corbeilles.

Les tuiles ne sont pas colorées « arc-en-ciel » : les dossiers (explorables) reprennent
la teinte d'accent, plus claire à mesure que leur taille diminue ; les fichiers restent
neutres. La couleur porte donc une information (dossier ou fichier, rang de taille).
"""

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...qnap import diskusage
from ...workers import run_async
from .. import icons, style
from ..widgets import (
    confirm,
    dim_label,
    fit_columns,
    mono_item,
    number_item,
    run_operation,
    setup_table,
    show_error,
)
from . import BasePage


def _squarify(items, x, y, w, h):
    """Treemap squarifié : renvoie [(item, QRectF), …]."""
    rects = []
    total = sum(i["size"] for i in items) or 1
    items = [i for i in items if i["size"] > 0]
    _squarify_rec(list(items), total, x, y, w, h, rects)
    return rects


def _aspect(areas, length):
    s = sum(areas)
    if s == 0 or length == 0:
        return float("inf")
    side = s / length
    worst = 0.0
    for a in areas:
        if a <= 0:
            continue
        other = a / side
        ratio = max(side / other, other / side)
        worst = max(worst, ratio)
    return worst


def _squarify_rec(items, total, x, y, w, h, out):
    if not items or w <= 1 or h <= 1:
        return
    # Échelle : surface disponible / somme des tailles
    area = w * h
    scale = area / (sum(i["size"] for i in items) or 1)

    row = []
    while items:
        horizontal = w >= h
        length = h if horizontal else w
        candidate = row + [items[0]]
        if not row or _aspect([i["size"] * scale for i in candidate], length) <= \
                _aspect([i["size"] * scale for i in row], length):
            row.append(items.pop(0))
        else:
            break
    # Place la rangée le long du côté court
    row_area = sum(i["size"] * scale for i in row)
    horizontal = w >= h
    if horizontal:
        rw = row_area / h if h else 0
        oy = y
        for i in row:
            ih = (i["size"] * scale) / rw if rw else 0
            out.append((i, QRectF(x, oy, rw, ih)))
            oy += ih
        _squarify_rec(items, total, x + rw, y, w - rw, h, out)
    else:
        rh = row_area / w if w else 0
        ox = x
        for i in row:
            iw = (i["size"] * scale) / rh if rh else 0
            out.append((i, QRectF(ox, y, iw, rh)))
            ox += iw
        _squarify_rec(items, total, x, y + rh, w, h - rh, out)


def _luminance(color: QColor) -> float:
    """Luminance relative (WCAG) d'une couleur opaque."""
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return (0.2126 * channel(color.redF()) + 0.7152 * channel(color.greenF())
            + 0.0722 * channel(color.blueF()))


def contrast(a: QColor, b: QColor) -> float:
    la, lb = _luminance(a), _luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def label_color(tile: QColor, background: QColor, candidates: tuple[str, str]) -> str:
    """Couleur de libellé la plus contrastée sur une tuile semi-transparente.

    La tuile est d'abord composée sur le fond (son alpha dépend de son rang), puis on
    retient celui des deux candidats (encre sombre / texte clair) qui lit le mieux.
    Remplace une règle fixe « rang < 8 » qui tombait sous 3:1 dans les deux thèmes.
    """
    a = tile.alphaF()
    blended = QColor.fromRgbF(
        tile.redF() * a + background.redF() * (1 - a),
        tile.greenF() * a + background.greenF() * (1 - a),
        tile.blueF() * a + background.blueF() * (1 - a))
    return max(candidates, key=lambda c: contrast(QColor(c), blended))


class TreemapWidget(QWidget):
    """Carte proportionnelle : survol ou flèches pour parcourir, double-clic ou Entrée
    sur un dossier pour l'explorer, Retour arrière pour remonter."""

    drill = Signal(str)   # chemin du dossier
    back = Signal()
    hovered = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []
        self._tiles = []
        self._hover = None
        self.setMinimumHeight(380)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Carte d'occupation du dossier")

    def set_items(self, items):
        self.items = items[:60]  # limite raisonnable de tuiles
        self._hover = None
        self.update()

    def _layout(self):
        r = self.rect().adjusted(0, 0, -1, -1)
        self._tiles = _squarify(self.items, r.x(), r.y(), r.width(), r.height())

    @staticmethod
    def tile_alpha(rank: int) -> int:
        """Opacité d'un dossier selon son rang de taille, par paliers.

        Les paliers évitent les opacités (≈ 145-175 en sombre, ≈ 196-232 en clair) où la
        tuile composée sur le fond ne contraste ni avec l'encre ni avec le papier : chaque
        tuile garde ainsi un libellé lisible à 4,5:1 (`test_libelles_de_la_carte_lisibles`).
        """
        if rank == 0:
            return 235
        if rank <= 3:
            return 190 - (rank - 1) * 7
        return max(70, 140 - (rank - 4) * 8)

    def _tile_color(self, rank: int, item) -> QColor:
        if not item["is_dir"]:
            color = QColor(style.TEXT_3)
            color.setAlpha(70)
            return color
        color = QColor(style.ACCENT)
        color.setAlpha(self.tile_alpha(rank))
        return color

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(style.BG))
        if not self.items:
            p.setPen(QColor(style.TEXT_2))
            p.drawText(self.rect(), Qt.AlignCenter,
                       "Choisissez un volume puis lancez l'analyse.")
            return
        self._layout()
        background = QColor(style.BG)
        candidates = (style.INK, style.ON_INK)      # encre et papier du thème
        for idx, (item, rect) in enumerate(self._tiles):
            tile = rect.adjusted(1, 1, -1, -1)
            fill = self._tile_color(idx, item)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(tile, 3, 3)
            if item is self._hover:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(style.INK), 2))
                p.drawRoundedRect(tile.adjusted(1, 1, -1, -1), 3, 3)
            if tile.width() > 70 and tile.height() > 34:
                p.setPen(QColor(label_color(fill, background, candidates)))
                font = QFont(self.font())
                font.setPixelSize(12)
                font.setBold(True)
                p.setFont(font)
                inner = tile.adjusted(8, 6, -8, -6)
                p.drawText(inner, Qt.AlignTop | Qt.AlignLeft | Qt.TextWordWrap, item["name"])
                p.setFont(style.numeric_font(12, QFont.Normal))
                p.drawText(inner, Qt.AlignBottom | Qt.AlignLeft,
                           diskusage.human_size(item["size"]))

    def _tile_at(self, pos):
        for item, rect in self._tiles:
            if rect.contains(pos):
                return item
        return None

    def _set_current(self, item):
        if item is not self._hover:
            self._hover = item
            self.setCursor(Qt.PointingHandCursor if item and item["is_dir"] else Qt.ArrowCursor)
            self.hovered.emit(item)
            self.update()

    def mouseMoveEvent(self, event):
        self._set_current(self._tile_at(event.position()))

    def mousePressEvent(self, event):
        self.setFocus()
        self._set_current(self._tile_at(event.position()))

    def leaveEvent(self, event):
        if not self.hasFocus():
            self._set_current(None)

    def mouseDoubleClickEvent(self, event):
        item = self._tile_at(event.position())
        if item and item["is_dir"]:
            self.drill.emit(item["path"])

    def keyPressEvent(self, event):
        key = event.key()
        order = [item for item, _ in self._tiles]
        if key in (Qt.Key_Right, Qt.Key_Down, Qt.Key_Left, Qt.Key_Up) and order:
            step = 1 if key in (Qt.Key_Right, Qt.Key_Down) else -1
            # Sans tuile courante : la flèche avant part de la première, l'arrière de la dernière
            index = order.index(self._hover) if self._hover in order else (-1 if step > 0 else 0)
            self._set_current(order[(index + step) % len(order)])
        elif key in (Qt.Key_Return, Qt.Key_Enter) and self._hover and self._hover["is_dir"]:
            self.drill.emit(self._hover["path"])
        elif key == Qt.Key_Backspace:
            self.back.emit()
        else:
            super().keyPressEvent(event)


class RecycleDialog(QDialog):
    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.page = page
        self.setWindowTitle("Corbeilles des partages")
        self.resize(620, 400)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(dim_label("Chaque partage garde les fichiers supprimés dans sa "
                                   "corbeille @Recycle. Vider une corbeille libère "
                                   "l'espace définitivement."))
        self.table = QTableWidget()
        setup_table(self.table, ["Partage", "Taille", "Chemin"])
        self.table.itemSelectionChanged.connect(
            lambda: self.empty_btn.setEnabled(self.table.currentRow() >= 0))
        layout.addWidget(self.table)
        row = QHBoxLayout()
        self.empty_btn = QPushButton("Vider la corbeille…")
        self.empty_btn.setObjectName("danger")
        self.empty_btn.setEnabled(False)
        self.empty_btn.clicked.connect(self._empty)
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        row.addWidget(self.empty_btn)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        self.bins = []
        self._load()

    def _load(self):
        run_async(lambda ssh=self.page.ssh: diskusage.recycle_bins(ssh),
                  on_done=self._fill, on_error=lambda e: show_error(self, e),
                  label="corbeilles")

    def _fill(self, bins):
        self.bins = bins
        self.table.setRowCount(len(bins))
        for r, b in enumerate(bins):
            self.table.setItem(r, 0, QTableWidgetItem(b["share"]))
            self.table.setItem(r, 1, number_item(diskusage.human_size(b["size"])))
            self.table.setItem(r, 2, mono_item(b["path"]))
        fit_columns(self.table)

    def _empty(self):
        r = self.table.currentRow()
        if not (0 <= r < len(self.bins)):
            return
        b = self.bins[r]
        if not confirm(self, "Vider la corbeille",
                       f"Vider définitivement la corbeille du partage « {b['share']} » "
                       f"({diskusage.human_size(b['size'])}) ?\n\nLes fichiers ne pourront "
                       "pas être récupérés.", action="Vider la corbeille", danger=True):
            return
        run_operation(self, f"Vidage de la corbeille — {b['share']}",
                      lambda on_line, _p, ssh=self.page.ssh:
                      diskusage.empty_recycle(ssh, b["path"], on_line),
                      after=lambda _ok: self._load())


class DiskUsagePage(BasePage):
    title = "Occupation"
    subtitle = ("Ce qui occupe vos volumes, dossier par dossier. Double-cliquez sur un "
                "dossier (ou Entrée) pour l'explorer.")

    def build_ui(self):
        self._stack = []  # fil d'Ariane des chemins
        self.treemap_path = ""
        self.action("Corbeilles…", self._open_recycle,
                    tip="Taille des corbeilles @Recycle et vidage")

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.vol_combo = QComboBox()
        self.vol_combo.setMinimumWidth(240)
        self.vol_combo.setAccessibleName("Volume à analyser")
        toolbar.addWidget(self.vol_combo)
        self.scan_btn = QPushButton("Analyser")
        self.scan_btn.setObjectName("primary")
        self.scan_btn.clicked.connect(self._scan_root)
        toolbar.addWidget(self.scan_btn)
        toolbar.addSpacing(16)
        self.up_btn = QPushButton()
        self.up_btn.setObjectName("ghost")
        self.up_btn.setToolTip("Dossier parent")
        self.up_btn.setAccessibleName("Dossier parent")
        icons.set_icon(self.up_btn, "back", 14)
        self.up_btn.clicked.connect(self._go_up)
        self.up_btn.setEnabled(False)
        toolbar.addWidget(self.up_btn)
        self.crumb = QLabel("")
        self.crumb.setFont(style.mono_font(9.5))
        self.crumb.setTextInteractionFlags(Qt.TextSelectableByMouse)
        toolbar.addWidget(self.crumb, 1)
        self.total = QLabel("")
        self.total.setFont(style.numeric_font(16))
        toolbar.addWidget(self.total)
        self.layout_root.addLayout(toolbar)

        self.treemap = TreemapWidget()
        self.treemap.drill.connect(self._drill)
        self.treemap.back.connect(self._go_up)
        self.treemap.hovered.connect(self._on_hover)
        self.layout_root.addWidget(self.treemap, 1)

        legend = QHBoxLayout()
        self.status = dim_label("", wrap=False)
        legend.addWidget(self.status, 1)
        legend.addWidget(dim_label("Dossiers en couleur, fichiers en gris", wrap=False,
                                   name="faint"))
        self.layout_root.addLayout(legend)

    def on_connected(self):
        super().on_connected()
        run_async(lambda ssh=self.ssh: diskusage.list_volumes_roots(ssh),
                  on_done=self._fill_volumes, on_error=lambda e: None)

    def _fill_volumes(self, roots):
        self.vol_combo.clear()
        self.vol_combo.addItems(roots)
        if not roots:
            show_error(self, "Aucun volume de données trouvé sous /share/.", "Occupation")

    def _scan_root(self):
        path = self.vol_combo.currentText().strip()
        if path:
            self._stack = []
            self._load(path)

    def _drill(self, path):
        self._stack.append(self.treemap_path)
        self._load(path)

    def _go_up(self):
        if self._stack:
            self._load(self._stack.pop())

    def _load(self, path):
        if not self.app.is_connected:
            return
        self.treemap_path = path
        self.up_btn.setEnabled(bool(self._stack))
        self.scan_btn.setEnabled(False)
        # Désactiver la carte lui retire le focus (il partait sur le bloc serveur) : on le
        # lui rend à la fin, sinon Entrée puis Retour arrière ne s'enchaînent pas au clavier.
        self._refocus = self.treemap.hasFocus()
        self.treemap.setEnabled(False)
        self.crumb.setText(path)
        self.status.setText("Analyse en cours… un volume complet peut prendre 15 à 20 s.")
        run_async(lambda ssh=self.ssh: diskusage.scan(ssh, path),
                  on_done=self._show, on_error=self._on_err, label="analyse disque")

    def _enable(self):
        self.scan_btn.setEnabled(True)
        self.treemap.setEnabled(True)
        if getattr(self, "_refocus", False):
            self.treemap.setFocus()

    def _show(self, result):
        self._enable()
        self.crumb.setText(result["path"])
        self.total.setText(diskusage.human_size(result["total"]))
        self.treemap.set_items(result["items"])
        n = len(result["items"])
        self.status.setText(f"{n} élément{'s' if n > 1 else ''}. Survolez une tuile ou "
                            "parcourez-les avec les flèches ; Entrée explore, Retour "
                            "arrière remonte.")

    def _on_err(self, message):
        self._enable()
        self.status.setText("")
        show_error(self, message, "Analyse impossible")

    def _on_hover(self, item):
        if item:
            kind = "Dossier" if item["is_dir"] else "Fichier"
            self.status.setText(f"{kind} {item['name']} — {diskusage.human_size(item['size'])}"
                                + ("  ·  double-clic pour explorer" if item["is_dir"] else ""))

    def _open_recycle(self):
        if self.ensure_connected():
            RecycleDialog(self, self).exec()
