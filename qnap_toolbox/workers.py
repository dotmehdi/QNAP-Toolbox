"""Exécution asynchrone de fonctions bloquantes (SSH) hors du thread UI."""

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from . import tasks
from .logging_setup import get_logger

log = get_logger("workers")

_pool_ready = False


def _pool() -> QThreadPool:
    """Pool partagé. Certaines commandes du NAS sont lentes (téléchargements,
    installations) : un pool dimensionné évite qu'elles monopolisent tous les threads
    et figent les rafraîchissements. Configuré au premier usage (après QApplication)."""
    global _pool_ready
    pool = QThreadPool.globalInstance()
    if not _pool_ready:
        pool.setMaxThreadCount(max(8, pool.maxThreadCount()))
        _pool_ready = True
    return pool


class WorkerSignals(QObject):
    done = Signal(object)
    error = Signal(str)


class _Activity(QObject):
    """Bus d'activité : suit les opérations en cours pour l'indicateur temps réel."""
    changed = Signal(int, str)  # nombre d'opérations actives, dernier libellé

    def __init__(self):
        super().__init__()
        self._labels = []

    def begin(self, label: str):
        self._labels.append(label)
        self.changed.emit(len(self._labels), label)

    def end(self, label: str):
        try:
            self._labels.remove(label)
        except ValueError:
            pass
        self.changed.emit(len(self._labels), self._labels[-1] if self._labels else "")


activity = _Activity()

_active_workers = set()


class FnWorker(QRunnable):
    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    def run(self):
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as e:
            log.exception("Erreur dans une tâche d'arrière-plan (%s)",
                          getattr(self.fn, "__name__", "?"))
            self._safe_emit(self.signals.error, str(e) or e.__class__.__name__)
        else:
            self._safe_emit(self.signals.done, result)

    @staticmethod
    def _safe_emit(signal, payload):
        # À la fermeture de l'application, les QObject cibles peuvent déjà
        # être détruits pendant qu'un worker SSH se termine.
        try:
            signal.emit(payload)
        except RuntimeError:
            pass


def run_async(fn, on_done=None, on_error=None, *args, label="", track=False,
              **kwargs) -> FnWorker:
    """Lance fn(*args) dans le pool ; callbacks invoqués dans le thread UI.

    - `label` alimente l'indicateur d'activité de la barre d'état ;
    - `track=True` enregistre en plus l'opération dans le centre de tâches
      (actions déclenchées par l'utilisateur : démarrage de conteneur, audit…).
    """
    worker = FnWorker(fn, *args, **kwargs)
    task = tasks.manager.create(label or "Opération", kind="action") if track else None
    if on_done is not None:
        worker.signals.done.connect(on_done)
    if on_error is not None:
        worker.signals.error.connect(on_error)
    _active_workers.add(worker)

    def _cleanup(*_):
        _active_workers.discard(worker)
        if label:
            activity.end(label)

    def _task_ok(result):
        # Une fonction qui renvoie explicitement False signale un échec métier.
        tasks.manager.finish(task, result is not False)

    def _task_error(message):
        tasks.manager.append(task, message)
        tasks.manager.finish(task, False, message.splitlines()[0][:160] if message else "")

    worker.signals.done.connect(_cleanup)
    worker.signals.error.connect(_cleanup)
    if task is not None:
        worker.signals.done.connect(_task_ok)
        worker.signals.error.connect(_task_error)
    if label:
        activity.begin(label)
    _pool().start(worker)
    return worker
