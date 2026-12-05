"""Panneau « Tâches » : suivi de toutes les opérations (en cours et terminées)."""

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import tasks
from . import icons, style

_STATUS = {
    tasks.RUNNING: ("sync", "ACCENT", "En cours"),
    tasks.SUCCESS: ("check", "OK", "Réussie"),
    tasks.FAILED: ("error", "ERROR", "Échec"),
}


def _progress_text(task) -> str:
    done, total = task.progress
    if task.running and total > 0:
        return f" — {done * 100 // total} %"
    return ""


class TaskLogDialog(QDialog):
    """Journal d'une tâche sans fenêtre dédiée (actions rapides)."""

    def __init__(self, task, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"Tâche #{task.id} — {task.title}")
        self.resize(720, 420)
        layout = QVBoxLayout(self)
        _, _, label = _STATUS[task.status]
        info = QLabel(f"{label} · durée {task.duration_text} · démarrée à "
                      f"{time.strftime('%H:%M:%S', time.localtime(task.started))}")
        info.setObjectName("dim")
        layout.addWidget(info)
        out = QPlainTextEdit()
        out.setReadOnly(True)
        out.setFont(style.mono_font(9.5))
        out.setPlainText("\n".join(task.lines) or task.message or "(aucune sortie)")
        layout.addWidget(out)
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)


class TaskCenter(QDockWidget):
    """Liste des tâches ; double-clic = rouvrir la console / le journal."""

    def __init__(self, parent=None):
        super().__init__("Tâches", parent)
        self.setObjectName("taskCenter")
        self.setAllowedAreas(Qt.RightDockWidgetArea | Qt.LeftDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        self.setMinimumWidth(330)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(10, 10, 10, 10)
        self.summary = QLabel("Aucune tâche")
        self.summary.setObjectName("dim")
        layout.addWidget(self.summary)

        self.list = QListWidget()
        self.list.setObjectName("taskList")
        self.list.setWordWrap(True)
        self.list.itemActivated.connect(self._open)
        self.list.itemDoubleClicked.connect(self._open)
        layout.addWidget(self.list)

        row = QHBoxLayout()
        open_btn = QPushButton("Afficher le journal")
        open_btn.clicked.connect(lambda: self._open(self.list.currentItem()))
        clear_btn = QPushButton("Effacer les terminées")
        clear_btn.clicked.connect(tasks.manager.clear_finished)
        row.addWidget(open_btn)
        row.addWidget(clear_btn)
        layout.addLayout(row)
        self.setWidget(body)

        tasks.manager.task_added.connect(self.rebuild)
        tasks.manager.task_updated.connect(self._on_update)
        tasks.manager.task_finished.connect(self.rebuild)

        # Durées des tâches en cours : rafraîchies chaque seconde si le panneau est visible
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_running)
        self._timer.start(1000)
        self.rebuild()

    def _item_text(self, task) -> str:
        _, _, label = _STATUS[task.status]
        kind = "Opération" if task.kind == "operation" else "Action"
        started = time.strftime("%H:%M:%S", time.localtime(task.started))
        detail = task.message if task.message else ""
        if len(detail) > 90:
            detail = detail[:87] + "…"
        text = (f"{task.title}\n"
                f"{kind} · {label}{_progress_text(task)} · {started} · {task.duration_text}")
        return text + (f"\n{detail}" if detail else "")

    def rebuild(self, *_):
        current = self.list.currentItem()
        current_id = current.data(Qt.UserRole) if current else None
        self.list.clear()
        for task in tasks.manager.tasks:
            item = QListWidgetItem(self._item_text(task))
            item.setData(Qt.UserRole, task.id)
            glyph, token, _ = _STATUS[task.status]
            item.setIcon(icons.icon(glyph, getattr(style, token), 16))
            if task.status == tasks.FAILED:
                item.setForeground(QColor(style.ERROR))
            self.list.addItem(item)
            if task.id == current_id:
                self.list.setCurrentItem(item)
        running = tasks.manager.running_count
        total = len(tasks.manager.tasks)
        self.summary.setText(
            "Aucune tâche" if not total else
            f"{running} en cours · {total - running} terminée(s) — double-clic pour le journal")

    def _on_update(self, task):
        if task is None:
            self.rebuild()
            return
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(Qt.UserRole) == task.id:
                item.setText(self._item_text(task))
                return

    def _refresh_running(self):
        if not self.isVisible():
            return
        for task in tasks.manager.tasks:
            if task.running:
                self._on_update(task)

    def _find(self, task_id):
        return next((t for t in tasks.manager.tasks if t.id == task_id), None)

    def _open(self, item):
        if item is None:
            return
        task = self._find(item.data(Qt.UserRole))
        if task is None:
            return
        view = task.view
        if view is not None:
            try:
                view.show()
                view.raise_()
                view.activateWindow()
                return
            except RuntimeError:        # fenêtre détruite
                task.view = None
        TaskLogDialog(task, self.window()).exec()
