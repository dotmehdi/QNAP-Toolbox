"""Centre de tâches : suivi de toutes les opérations lancées par l'utilisateur.

Chaque opération (installation QPKG, mise à jour Plex ou conteneur, audit, analyse
disque…) devient une `Task` avec un statut, une durée, une progression et un journal
consultable même après la fermeture de sa fenêtre. Le gestionnaire émet des signaux Qt
pour que l'interface (panneau Tâches, barre d'état, notifications) se mette à jour.

Les mises à jour peuvent venir de threads de travail : elles sont relayées vers le
thread de l'interface par des signaux (connexions en file d'attente).
"""

import itertools
import time
from collections import deque
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from .logging_setup import get_logger

log = get_logger("tasks")

RUNNING, SUCCESS, FAILED = "running", "success", "failed"
MAX_LOG_LINES = 5000
MAX_HISTORY = 60


@dataclass
class Task:
    id: int
    title: str
    kind: str = "operation"            # operation | action
    status: str = RUNNING
    started: float = field(default_factory=time.time)
    ended: float = 0.0
    progress: tuple[int, int] = (0, 0)
    message: str = ""                  # dernier message significatif
    lines: deque = field(default_factory=lambda: deque(maxlen=MAX_LOG_LINES))
    view: object = None                # fenêtre associée (réaffichable)

    @property
    def running(self) -> bool:
        return self.status == RUNNING

    @property
    def duration(self) -> float:
        return (self.ended or time.time()) - self.started

    @property
    def duration_text(self) -> str:
        secs = int(self.duration)
        if secs < 60:
            return f"{secs} s"
        minutes, secs = divmod(secs, 60)
        return f"{minutes} min {secs:02d} s"


class TaskManager(QObject):
    """Registre des tâches (singleton applicatif : `tasks.manager`)."""

    task_added = Signal(object)
    task_updated = Signal(object)
    task_finished = Signal(object)
    task_removed = Signal(object)           # sortie de l'historique : sa fenêtre peut partir
    counts_changed = Signal(int, int)       # en cours, total

    # Relais thread-safe (émis depuis n'importe quel thread)
    _line = Signal(object, str)
    _progress = Signal(object, int, int)
    _finish = Signal(object, bool, str)

    def __init__(self):
        super().__init__()
        self._ids = itertools.count(1)
        self.tasks: list[Task] = []
        self._line.connect(self._on_line)
        self._progress.connect(self._on_progress)
        self._finish.connect(self._on_finish)

    # ---- API (appelable depuis le thread UI) ----
    def create(self, title: str, kind: str = "operation", view=None) -> Task:
        task = Task(id=next(self._ids), title=title, kind=kind, view=view)
        self.tasks.insert(0, task)
        evicted = [t for t in self.tasks[MAX_HISTORY:] if not t.running]
        self.tasks = [t for t in self.tasks if t.running or t not in evicted]
        log.info("Tâche #%s démarrée : %s", task.id, title)
        self.task_added.emit(task)
        for old in evicted:
            self.task_removed.emit(old)
        self._emit_counts()
        return task

    # ---- API thread-safe ----
    def append(self, task: Task, line: str):
        self._line.emit(task, line)

    def set_progress(self, task: Task, done: int, total: int):
        self._progress.emit(task, int(done), int(total))

    def finish(self, task: Task, ok: bool, message: str = ""):
        self._finish.emit(task, bool(ok), message)

    # ---- Requêtes ----
    @property
    def running_count(self) -> int:
        return sum(1 for t in self.tasks if t.running)

    def clear_finished(self):
        removed = [t for t in self.tasks if not t.running]
        self.tasks = [t for t in self.tasks if t.running]
        self._emit_counts()
        self.task_updated.emit(None)
        for task in removed:            # les consoles associées se détruisent (PERF-21)
            self.task_removed.emit(task)

    # ---- Slots (thread UI) ----
    def _on_line(self, task: Task, line: str):
        task.lines.append(line)
        stripped = line.strip()
        if stripped and not stripped.startswith("[stderr]"):
            task.message = stripped[:160]
        self.task_updated.emit(task)

    def _on_progress(self, task: Task, done: int, total: int):
        task.progress = (done, total)
        self.task_updated.emit(task)

    def _on_finish(self, task: Task, ok: bool, message: str):
        if not task.running:
            return
        task.status = SUCCESS if ok else FAILED
        task.ended = time.time()
        if message:
            task.message = message
        log.info("Tâche #%s %s en %s : %s", task.id,
                 "réussie" if ok else "échouée", task.duration_text, task.title)
        self.task_updated.emit(task)
        self.task_finished.emit(task)
        self._emit_counts()

    def _emit_counts(self):
        self.counts_changed.emit(self.running_count, len(self.tasks))


manager = TaskManager()
