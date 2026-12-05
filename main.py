"""QNAP-Toolbox — point d'entrée."""

import os
import sys
import threading
import traceback

from PySide6.QtWidgets import QApplication

from qnap_toolbox import APP_NAME, __version__, resource_path
from qnap_toolbox.config import Config
from qnap_toolbox.logging_setup import get_logger, setup_logging
from qnap_toolbox.ui import style
from qnap_toolbox.ui.main_window import MainWindow


def _smoke(app, window, result_path: str):
    """Auto-test du binaire figé : vérifie les imports critiques puis quitte.

    Activé via la variable d'environnement QNAP_TOOLBOX_SMOKE=<fichier résultat>.
    Permet de valider qu'un build PyInstaller embarque bien toutes les dépendances
    (y compris les imports tardifs anthropic / google-genai et le backend keyring).
    """
    from PySide6.QtCore import QTimer

    def run():
        try:
            for i in range(len(window.pages)):
                window._select_page(i)
            window._toggle_tasks()
            for theme in ("light", "dark"):
                style.apply_theme(app, theme)
            from qnap_toolbox.ui.dialogs import AboutDialog, SettingsDialog
            SettingsDialog(window.config, window)
            AboutDialog(window.windowIcon(), window)
            for name in ("LICENSE", "THIRD-PARTY-NOTICES.md", "PRIVACY.md"):
                if not resource_path(name).is_file():
                    raise FileNotFoundError(f"ressource absente : {name}")
            import defusedxml.ElementTree  # noqa: F401 — parseur XML durci
            import keyring
            keyring.get_keyring()           # force la résolution du backend
            import anthropic  # import tardif de l'assistant Claude
            from google import genai  # import tardif de l'assistant Gemini
            _ = (anthropic.__version__, genai.__name__)
            msg = "OK"
        except Exception:
            msg = "FAIL\n" + "".join(traceback.format_exc())
        try:
            with open(result_path, "w", encoding="utf-8") as f:
                f.write(msg)
        except OSError:
            pass
        app.exit(0 if msg == "OK" else 1)

    QTimer.singleShot(400, run)


def main():
    log_path = setup_logging()
    log = get_logger("main")
    log.info("Démarrage de %s v%s (journal : %s)", APP_NAME, __version__, log_path)

    showing = []

    def _excepthook(exc_type, exc, tb):
        log.critical("Exception non gérée", exc_info=(exc_type, exc, tb))
        # Sans console (exécutable), l'utilisateur doit voir qu'une erreur s'est produite.
        if QApplication.instance() is not None and not showing and not smoke_path:
            showing.append(True)
            try:
                from qnap_toolbox.ui.dialogs import show_crash
                show_crash("".join(traceback.format_exception(exc_type, exc, tb)))
            finally:
                showing.clear()

    smoke_path = os.environ.get("QNAP_TOOLBOX_SMOKE")
    sys.excepthook = _excepthook
    threading.excepthook = lambda a: log.critical(
        "Exception non gérée (thread %s)", a.thread.name if a.thread else "?",
        exc_info=(a.exc_type, a.exc_value, a.exc_traceback))

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_NAME)
    app.setStyle("Fusion")
    config = Config()
    style.apply_theme(app, config.get("theme", "system"))
    window = MainWindow(config)

    if smoke_path:
        _smoke(app, window, smoke_path)

    window.show()
    code = app.exec()
    log.info("Arrêt (code %s)", code)
    sys.exit(code)


if __name__ == "__main__":
    main()
