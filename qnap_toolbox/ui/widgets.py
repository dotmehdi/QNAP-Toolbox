"""Composants partagés : mesures, états, tableaux, dépôt de fichier, console d'opération,
notifications.

Règles de la refonte v6 :
- un état s'exprime par un **mot + une pastille** (jamais la couleur seule, WCAG 1.4.1) ;
- les jauges et pastilles des tableaux sont des délégués de rendu, pas des widgets
  recréés à chaque rafraîchissement (audit PERF-25) ;
- les couleurs sont lues dans `style` au moment du dessin : elles suivent le thème.
"""

import time
from collections import deque

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import tasks
from ..qnap.diskusage import human_size  # noqa: F401  (réexporté pour les pages)
from . import icons, style

TONE_ROLE = Qt.UserRole + 20       # teinte d'une cellule « état »
METER_ROLE = Qt.UserRole + 21      # valeur (0-100) d'une cellule « jauge »


def tone_for(value: float, warn: float, crit: float) -> str:
    """Teinte d'une mesure selon deux seuils."""
    if value >= crit:
        return "error"
    if value >= warn:
        return "warn"
    return "ok"


# ---------------------------------------------------------------------------
# Libellés et surfaces
# ---------------------------------------------------------------------------

class SectionTitle(QLabel):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("sectionTitle")


def dim_label(text: str = "", wrap: bool = True, name: str = "dim") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


class Rule(QFrame):
    """Filet horizontal d'un pixel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("rule")
        self.setFixedHeight(1)


class Card(QFrame):
    """Carte « titre + valeur » (informations ponctuelles)."""

    def __init__(self, title: str, value: str = "—", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("cardTitle")
        self.value_label = QLabel(value)
        self.value_label.setObjectName("cardValue")
        self.value_label.setWordWrap(True)
        self.value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value: str, tone: str = ""):
        self.value_label.setText(value if value else "—")
        style.set_tone(self.value_label, tone)


class KeyValueList(QWidget):
    """Liste de définitions « clé — valeur » alignée (faits système, détails)."""

    def __init__(self, keys: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.values: dict[str, QLabel] = {}
        for row, (key, label) in enumerate(keys):
            k = QLabel(label)
            k.setObjectName("kvKey")
            v = QLabel("—")
            v.setObjectName("kvValue")
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(k, row, 0, Qt.AlignTop)
            grid.addWidget(v, row, 1, Qt.AlignTop)
            self.values[key] = v

    def set(self, key: str, value, tone: str = ""):
        label = self.values[key]
        label.setText(str(value) if value not in (None, "") else "—")
        style.set_tone(label, tone)


class Banner(QFrame):
    """Bandeau d'état teinté : phrase de synthèse + détails."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("banner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        self.dot = StatusDot(10)
        layout.addWidget(self.dot, 0, Qt.AlignTop | Qt.AlignLeft)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = QLabel("")
        self.title.setObjectName("headline")
        self.detail = dim_label("")
        text.addWidget(self.title)
        text.addWidget(self.detail)
        layout.addLayout(text, 1)
        self.side = QLabel("")
        self.side.setObjectName("faint")
        layout.addWidget(self.side, 0, Qt.AlignTop)

    def set_state(self, tone: str, title: str, detail: str = "", side: str = ""):
        style.set_tone(self, tone)
        self.dot.set_tone(tone)
        self.title.setText(title)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.side.setText(side)


class SelectionBar(QWidget):
    """Barre contextuelle d'une liste : un résumé quand rien n'est sélectionné, le nom et
    les actions de l'élément sélectionné sinon.

    Sa hauteur est celle de ses boutons dès la construction : le tableau situé dessous ne
    saute pas quand la sélection apparaît ou disparaît.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.summary = dim_label("", wrap=False)
        self.selection = QWidget()
        self._buttons = QHBoxLayout(self.selection)
        self._buttons.setContentsMargins(0, 0, 0, 0)
        self._buttons.setSpacing(6)
        self.name = QLabel("")
        self.name.setObjectName("sectionTitle")
        self._buttons.addWidget(self.name)
        self._buttons.addSpacing(8)
        layout.addWidget(self.summary)
        layout.addWidget(self.selection)
        layout.addStretch()
        self.right = dim_label("", wrap=False, name="faint")
        layout.addWidget(self.right)
        self.selection.setVisible(False)
        self.setMinimumHeight(QPushButton("x").sizeHint().height())

    def add_button(self, text: str, slot) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(slot)
        self._buttons.addWidget(button)
        return button

    def set_selected(self, name: str | None):
        self.selection.setVisible(name is not None)
        self.summary.setVisible(name is None)
        if name is not None:
            self.name.setText(name)


class StatusDot(QWidget):
    """Pastille d'état (LED)."""

    def __init__(self, size: int = 8, tone: str = "neutral", parent=None):
        super().__init__(parent)
        self._tone = tone
        self._size = size
        self.setFixedSize(size + 4, size + 4)

    def set_tone(self, tone: str):
        self._tone = tone
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(style.tone_colors(self._tone)[0]))
        r = self._size / 2
        p.drawEllipse(QPointF(self.width() / 2, self.height() / 2), r, r)


# ---------------------------------------------------------------------------
# Mesures
# ---------------------------------------------------------------------------

class Sparkline(QWidget):
    """Courbe temporelle sobre (une ou deux séries), sans cadre ni légende."""

    def __init__(self, fixed_max: float | None = 100.0, max_points: int = 120,
                 color: str = "ACCENT", parent=None):
        super().__init__(parent)
        self.fixed_max = fixed_max
        self.color = color
        self.series: list[deque] = [deque(maxlen=max_points), deque(maxlen=max_points)]
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def add(self, value: float | None, second: float | None = None):
        if value is not None:
            self.series[0].append(max(value, 0.0))
        if second is not None:
            self.series[1].append(max(second, 0.0))
        self.update()

    def clear(self):
        for s in self.series:
            s.clear()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        plot = QRectF(self.rect()).adjusted(0, 3, 0, -1)
        p.setPen(QPen(QColor(style.LINE), 1))
        p.drawLine(plot.bottomLeft(), plot.bottomRight())
        values = [v for s in self.series for v in s]
        if not values:
            return
        vmax = self.fixed_max or max(max(values) * 1.2, 1e-6)
        maxlen = self.series[0].maxlen
        step = plot.width() / max(maxlen - 1, 1)
        colors = [QColor(getattr(style, self.color, self.color)), QColor(style.TEXT_3)]
        for idx, serie in enumerate(self.series):
            if len(serie) < 2:
                continue
            x0 = plot.right() - (len(serie) - 1) * step
            path = QPainterPath()
            for i, v in enumerate(serie):
                pt = QPointF(x0 + i * step, plot.bottom() - min(v / vmax, 1.0) * plot.height())
                path.lineTo(pt) if i else path.moveTo(pt)
            if idx == 0:
                fill = QPainterPath(path)
                fill.lineTo(plot.right(), plot.bottom())
                fill.lineTo(x0, plot.bottom())
                fill.closeSubpath()
                tint = QColor(colors[0])
                tint.setAlpha(34)
                p.fillPath(fill, tint)
            pen = QPen(colors[idx], 1.6 if idx == 0 else 1.2)
            if idx == 1:
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawPath(path)


class MetricTile(QFrame):
    """Tuile de mesure en direct : libellé, valeur (police de mesure), contexte, courbe."""

    def __init__(self, title: str, unit: str = "", fixed_max: float | None = 100.0,
                 color: str = "ACCENT", parent=None):
        super().__init__(parent)
        self.setObjectName("tile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(2)
        head = QHBoxLayout()
        self.title = QLabel(title)
        self.title.setObjectName("cardTitle")
        self.badge = QLabel("")
        self.badge.setObjectName("faint")
        head.addWidget(self.title)
        head.addStretch()
        head.addWidget(self.badge)
        layout.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.value = QLabel("—")
        self.value.setFont(style.numeric_font(30))
        self.unit = QLabel(unit)
        self.unit.setObjectName("dim")
        row.addWidget(self.value, 0, Qt.AlignBottom)
        row.addWidget(self.unit, 0, Qt.AlignBottom)
        row.addStretch()
        layout.addLayout(row)
        self.sub = QLabel("")
        self.sub.setObjectName("faint")
        # Retour à la ligne : sans lui, la largeur du plus long texte s'impose et, à
        # 980 px, les quatre tuiles débordent (barre de défilement horizontale).
        self.title.setWordWrap(True)
        self.sub.setWordWrap(True)
        layout.addWidget(self.sub)
        layout.addSpacing(6)
        self.chart = Sparkline(fixed_max, color=color)
        layout.addWidget(self.chart)

    def set(self, value: str, sub: str = "", tone: str = ""):
        self.value.setText(value)
        style.set_tone(self.value, tone if tone in ("warn", "error") else "")
        self.sub.setText(sub)

    def clear(self):
        self.value.setText("—")
        self.sub.setText("")
        self.chart.clear()


class Meter(QWidget):
    """Jauge horizontale fine (occupation d'un volume…)."""

    def __init__(self, warn: float = 80, crit: float = 90, parent=None):
        super().__init__(parent)
        self.value = 0.0
        self.warn, self.crit = warn, crit
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value: float):
        self.value = max(0.0, min(float(value), 100.0))
        self.update()

    def paintEvent(self, event):
        paint_meter(QPainter(self), QRectF(self.rect()), self.value, self.warn, self.crit)


def paint_meter(p: QPainter, rect: QRectF, value: float, warn: float, crit: float):
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    radius = rect.height() / 2
    p.setBrush(QColor(style.SURFACE_2 if style.CURRENT == "light" else style.LINE))
    p.drawRoundedRect(rect, radius, radius)
    tone = tone_for(value, warn, crit)
    color = style.TEXT_2 if tone == "ok" else style.tone_colors(tone)[0]
    if value > 0:
        filled = QRectF(rect.x(), rect.y(), max(rect.width() * value / 100, rect.height()),
                        rect.height())
        p.setBrush(QColor(color))
        p.drawRoundedRect(filled, radius, radius)


class StatusDelegate(QStyledItemDelegate):
    """Cellule d'état : pastille teintée + mot (le texte de l'élément)."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        widget = opt.widget
        widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)
        if not text:
            return
        if text in ("—", "-", "?"):              # valeur absente : pas de pastille
            painter.save()
            painter.setPen(QColor(style.TEXT_3))
            painter.drawText(opt.rect.adjusted(8, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
            painter.restore()
            return
        fg, bg = style.tone_colors(index.data(TONE_ROLE) or "neutral")
        fm = opt.fontMetrics
        h, pad, dot = 20, 8, 6
        width = pad + dot + 6 + fm.horizontalAdvance(text) + pad
        rect = QRectF(opt.rect.x() + 8, opt.rect.center().y() - h / 2 + 1, width, h)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setBrush(QColor(fg))
        painter.drawEllipse(QPointF(rect.x() + pad + dot / 2, rect.center().y()), dot / 2, dot / 2)
        painter.setPen(QColor(style.TEXT))
        painter.drawText(rect.adjusted(pad + dot + 6, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft,
                         text)
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width() + 34, max(size.height(), 34))


class MeterDelegate(QStyledItemDelegate):
    """Cellule « jauge + valeur » (ressources des conteneurs)."""

    def __init__(self, warn=70, crit=90, parent=None):
        super().__init__(parent)
        self.warn, self.crit = warn, crit

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        value = float(index.data(METER_ROLE) or 0)
        painter.save()
        bar = QRectF(opt.rect.x() + 10, opt.rect.center().y() - 2, 64, 4)
        paint_meter(painter, bar, min(value, 100), self.warn, self.crit)
        painter.setPen(QColor(style.TEXT))
        painter.setFont(opt.font)
        painter.drawText(QRectF(bar.right() + 10, opt.rect.y(), opt.rect.width(), opt.rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width() + 90, size.height())


def status_item(text: str, tone: str = "neutral") -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setData(TONE_ROLE, tone)
    return item


def mono_item(text: str) -> QTableWidgetItem:
    """Cellule d'identifiant technique (image, port, chemin) en chasse fixe."""
    item = QTableWidgetItem(text)
    item.setFont(style.mono_font(9))
    item.setToolTip(text)
    return item


def meter_item(value: float, text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setData(METER_ROLE, value)
    return item


def number_item(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item


def setup_table(table: QTableWidget, headers: list[str], status_cols=(), meter_cols=None):
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setFocusPolicy(Qt.StrongFocus)
    # Tab sort du tableau (les flèches parcourent les lignes) : sinon Tab passait de
    # cellule en cellule, une centaine de pressions pour atteindre le contrôle suivant.
    table.setTabKeyNavigation(False)
    table.setMouseTracking(True)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(38)
    table.horizontalHeader().setStretchLastSection(True)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.ElideMiddle)
    for col in status_cols:
        table.setItemDelegateForColumn(col, StatusDelegate(table))
    for col, (warn, crit) in (meter_cols or {}).items():
        table.setItemDelegateForColumn(col, MeterDelegate(warn, crit, table))


def fit_columns(table: QTableWidget, max_width: int = 360):
    """Colonnes ajustées au contenu (bornées), dernière colonne étirée jusqu'au bord."""
    table.resizeColumnsToContents()
    for col in range(table.columnCount()):
        if table.columnWidth(col) > max_width:
            table.setColumnWidth(col, max_width)
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setStretchLastSection(True)


# ---------------------------------------------------------------------------
# Dépôt de fichier
# ---------------------------------------------------------------------------

class DropZone(QFrame):
    """Zone de glisser-déposer pour fichiers .qpkg (style suivant le thème)."""

    file_dropped = Signal(str)

    def __init__(self, text: str = "Déposez un fichier .qpkg ici pour l'installer",
                 extensions: tuple = (".qpkg",), parent=None):
        super().__init__(parent)
        self.extensions = extensions
        self._hover = False
        self.setAcceptDrops(True)
        self.setMinimumHeight(56)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        glyph = QLabel()
        icons.set_icon(glyph, "upload", 16)
        self.label = QLabel(text)
        self.label.setObjectName("dim")
        layout.addStretch()
        layout.addWidget(glyph)
        layout.addWidget(self.label)
        layout.addStretch()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(style.ACCENT if self._hover else style.LINE_STRONG), 1, Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(style.ACCENT_SOFT if self._hover else style.BG))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)

    def _set_hover(self, hover: bool):
        self._hover = hover
        self.update()

    def _valid_file(self, event) -> str:
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = urls[0].toLocalFile()
            if path.lower().endswith(self.extensions):
                return path
        return ""

    def dragEnterEvent(self, event):
        if self._valid_file(event):
            self._set_hover(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._set_hover(False)

    def dropEvent(self, event):
        self._set_hover(False)
        path = self._valid_file(event)
        if path:
            event.acceptProposedAction()
            self.file_dropped.emit(path)


# ---------------------------------------------------------------------------
# Console d'opération longue
# ---------------------------------------------------------------------------

class StreamDialog(QDialog):
    """Console d'une opération longue (installation, mise à jour, déploiement…).

    **Non bloquante** : la fenêtre peut être masquée pendant l'opération, qui continue
    en arrière-plan et reste suivie dans le centre de tâches (journal, progression,
    durée) ; on peut la rouvrir depuis le panneau « Tâches ».

    API : signaux `line_received`, `progress_changed`, `finished_ok` (émissibles depuis
    n'importe quel thread) et `exec()` (qui se contente d'afficher).
    """

    line_received = Signal(str)
    progress_changed = Signal(int, int)
    finished_ok = Signal(bool)

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 520)
        self.setModal(False)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.done_ = False
        self.task = tasks.manager.create(title, kind="operation", view=self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.dot = StatusDot(8, "accent")
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        self.state_label = QLabel("En cours")
        self.state_label.setObjectName("dim")
        self.elapsed_label = QLabel("")
        self.elapsed_label.setFont(style.numeric_font(13, QFont.Normal))
        header.addWidget(self.dot)
        header.addWidget(title_label)
        header.addWidget(self.state_label)
        header.addStretch()
        header.addWidget(self.elapsed_label)
        layout.addLayout(header)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(style.mono_font(9.5))
        self.output.setMaximumBlockCount(tasks.MAX_LOG_LINES)
        layout.addWidget(self.output)

        buttons = QHBoxLayout()
        self.hint = dim_label("Vous pouvez masquer cette fenêtre : l'opération continue "
                              "et reste consultable dans Tâches.")
        buttons.addWidget(self.hint, 1)
        self.cancel_btn = QPushButton("Annuler")
        self.cancel_btn.setVisible(False)
        buttons.addWidget(self.cancel_btn)
        self.close_btn = QPushButton("Masquer")
        self.close_btn.clicked.connect(self.hide)
        buttons.addWidget(self.close_btn)
        layout.addLayout(buttons)

        self.line_received.connect(self._append)
        self.progress_changed.connect(self._set_progress)
        self.finished_ok.connect(self._on_finished)
        self._discard = False
        tasks.manager.task_removed.connect(self._on_task_removed)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)

    def allow_cancel(self, on_cancel):
        """Affiche « Annuler » ; `on_cancel()` est appelé une seule fois."""
        def clicked():
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText("Annulation…")
            on_cancel()
        self.cancel_btn.clicked.connect(clicked)
        self.cancel_btn.setVisible(True)

    def exec(self):
        self.show()
        self.raise_()
        self.activateWindow()
        return 0

    def _tick(self):
        self.elapsed_label.setText(self.task.duration_text)

    def _append(self, line: str):
        tasks.manager.append(self.task, line)
        self.output.appendPlainText(line)
        scrollbar = self.output.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _set_progress(self, done: int, total: int):
        tasks.manager.set_progress(self.task, done, total)
        self.progress.setVisible(True)
        if total > 0:
            self.progress.setMaximum(total)
            self.progress.setValue(done)
        else:
            self.progress.setMaximum(0)

    def _on_finished(self, ok: bool):
        if self.done_:
            return
        self.done_ = True
        self._timer.stop()
        self._tick()
        self.progress.setVisible(False)
        self.cancel_btn.setVisible(False)
        self.hint.setVisible(False)
        self.close_btn.setText("Fermer")
        self.dot.set_tone("ok" if ok else "error")
        self.state_label.setText("Terminé" if ok else "Échec")
        style.set_tone(self.state_label, "ok" if ok else "error")
        tasks.manager.finish(self.task, ok)

    def _on_task_removed(self, task):
        """La tâche a quitté l'historique (effacée ou évincée) : la console est détruite
        avec son journal, au lieu de rester masquée pour toute la session (PERF-21)."""
        if task is self.task:
            self._discard = True
            self.close()

    def closeEvent(self, event):
        if self._discard:
            self.task.view = None
            event.accept()
            self.deleteLater()
            return
        # Fermer = masquer : l'opération (et son journal) restent disponibles.
        event.ignore()
        self.hide()


def run_operation(parent, title: str, work, after=None, cancel=None) -> StreamDialog:
    """Lance une opération longue suivie dans une console (audit QUA-23).

    `work(on_line, on_progress)` s'exécute en arrière-plan et renvoie un booléen ;
    `after(ok)` est appelé dans le thread de l'interface une fois terminé ;
    `cancel()` (facultatif) est appelé par le bouton « Annuler ».
    """
    from ..workers import run_async

    dialog = StreamDialog(title, parent)
    if cancel is not None:
        dialog.allow_cancel(cancel)

    def done(ok):
        dialog.finished_ok.emit(bool(ok))
        if after:
            after(bool(ok))

    def failed(message):
        dialog.line_received.emit(f"Erreur : {message}")
        dialog.finished_ok.emit(False)
        if after:
            after(False)

    run_async(lambda: work(dialog.line_received.emit, dialog.progress_changed.emit),
              on_done=done, on_error=failed)
    dialog.exec()
    return dialog


# ---------------------------------------------------------------------------
# Notifications « toast » (non bloquantes)
# ---------------------------------------------------------------------------

_KIND = {"error": ("error", "error"), "warn": ("warning", "warn"),
         "info": ("info", "accent"), "success": ("success", "ok")}


class Toast(QFrame):
    """Carte de notification éphémère ; clic = détails complets."""

    closed = Signal(object)

    def __init__(self, kind: str, title: str, text: str, parent=None, timeout_ms=5000):
        super().__init__(parent)
        self.setObjectName("toast")
        self.kind, self.title, self.text = kind, title, text
        self.key = (kind, title, text)
        self.count = 1
        self._dismissed = False
        self.setFixedWidth(360)
        self.setCursor(Qt.PointingHandCursor)
        icon, tone = _KIND.get(kind, _KIND["info"])
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 40 if style.CURRENT == "light" else 90))
        self.setGraphicsEffect(shadow)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 8, 12)
        layout.setSpacing(10)
        icon_label = QLabel()
        icon_label.setProperty("qtb_icon_color", style.TONES[tone][0])
        icons.set_icon(icon_label, icon, 18)
        icon_label.setAlignment(Qt.AlignTop)
        layout.addWidget(icon_label, 0, Qt.AlignTop)

        body = QVBoxLayout()
        body.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("toastTitle")
        short = text if len(text) <= 220 else text[:217] + "…"
        self.text_label = QLabel(short)
        self.text_label.setObjectName("toastBody")
        self.text_label.setWordWrap(True)
        body.addWidget(self.title_label)
        body.addWidget(self.text_label)
        layout.addLayout(body, 1)

        close = QPushButton()
        close.setObjectName("ghost")
        close.setAccessibleName("Fermer la notification")
        close.setToolTip("Fermer")
        icons.set_icon(close, "close", 10)
        close.setFixedSize(24, 24)
        close.clicked.connect(self.dismiss)
        layout.addWidget(close, 0, Qt.AlignTop)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._timeout = timeout_ms
        self._timer.start(timeout_ms)

    def bump(self):
        """Même message répété (rafraîchissement périodique) : compteur, pas de doublon."""
        self.count += 1
        self.title_label.setText(f"{self.title}  ×{self.count}")
        self._timer.start(self._timeout)

    def enterEvent(self, event):
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._timer.start(2500)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            box = QMessageBox.critical if self.kind == "error" else QMessageBox.information
            self._timer.stop()
            box(self.window(), self.title, self.text)
            self.dismiss()

    def dismiss(self):
        if self._dismissed:
            return
        self._dismissed = True
        self._timer.stop()
        self.hide()
        self.closed.emit(self)
        self.deleteLater()


class ToastHost(QObject):
    """Empile les toasts en bas à droite de la fenêtre principale."""

    MAX = 4

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self.toasts: list[Toast] = []
        self._recent: dict[tuple, float] = {}
        window.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.window and event.type() in (QEvent.Resize, QEvent.Show):
            self._layout()
        return False

    def show(self, kind: str, title: str, text: str):
        key = (kind, title, text)
        for toast in self.toasts:
            if toast.key == key:
                toast.bump()
                return
        # Anti-rafale : un message identique fermé il y a moins de 20 s n'est pas réaffiché
        now = time.monotonic()
        self._recent = {k: t for k, t in self._recent.items() if now - t < 20}
        if key in self._recent:
            return
        timeout = 9000 if kind == "error" else 5000
        toast = Toast(kind, title, text, self.window, timeout_ms=timeout)
        toast.closed.connect(self._on_closed)
        self.toasts.append(toast)
        while len(self.toasts) > self.MAX:
            self.toasts[0].dismiss()
        toast.adjustSize()
        toast.show()
        toast.raise_()
        self._layout()

    def _on_closed(self, toast):
        self._recent[toast.key] = time.monotonic()
        if toast in self.toasts:
            self.toasts.remove(toast)
        self._layout()

    def _layout(self):
        margin = 20
        bottom = self.window.height() - margin
        for toast in reversed(self.toasts):
            toast.adjustSize()
            bottom -= toast.sizeHint().height()
            toast.move(QPoint(self.window.width() - toast.width() - margin, bottom))
            toast.raise_()
            bottom -= 10


_toast_host: ToastHost | None = None


def set_toast_host(host: ToastHost | None):
    global _toast_host
    _toast_host = host


def notify(text: str, title: str = "Information", kind: str = "info") -> bool:
    """Affiche un toast si l'hôte est disponible. Renvoie False sinon."""
    if _toast_host is None:
        return False
    try:
        _toast_host.show(kind, title, text)
        return True
    except RuntimeError:        # fenêtre en cours de destruction
        return False


def _in_main_window(parent) -> bool:
    if _toast_host is None or parent is None:
        return False
    try:
        return parent.window() is _toast_host.window and _toast_host.window.isVisible()
    except (RuntimeError, TypeError):
        return False


def confirm(parent, title: str, text: str, action: str = "Confirmer",
            danger: bool = False) -> bool:
    """Confirmation explicite : le bouton nomme l'action (« Supprimer »), pas « Oui »."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Warning if danger else QMessageBox.Question)
    box.setText(text)
    ok = box.addButton(action, QMessageBox.AcceptRole)
    cancel = box.addButton("Annuler", QMessageBox.RejectRole)
    # set_kind repolit le bouton : QMessageBox l'a déjà stylé à addButton, un simple
    # setObjectName laissait « Remplacer » / « Supprimer » neutres (constaté sous Windows).
    style.set_kind(ok, "danger" if danger else "primary")
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is ok


def show_error(parent, text: str, title: str = "Erreur"):
    """Erreur non bloquante (toast) dans la fenêtre principale, boîte modale ailleurs."""
    if _in_main_window(parent) and notify(text, title, "error"):
        return
    QMessageBox.critical(parent, title, text)


def show_info(parent, text: str, title: str = "Information"):
    if _in_main_window(parent) and notify(text, title, "success"):
        return
    QMessageBox.information(parent, title, text)
