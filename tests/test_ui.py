"""Interface (hors écran) : navigation, toasts, consoles non modales, tâches, thèmes,
palette, reconnexion automatique, alimentation. Aucune connexion au NAS."""

import time
from pathlib import Path

import pytest

from qnap_toolbox import tasks
from qnap_toolbox.ssh_client import SSHError


def _wait(app, cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture(scope="module")
def window(qapp):
    from qnap_toolbox.config import Config
    from qnap_toolbox.ui import style, widgets
    from qnap_toolbox.ui.main_window import MainWindow
    style.apply_theme(qapp, "dark")
    w = MainWindow(Config())
    w.show()
    qapp.processEvents()
    yield w
    # Pas de close() : il demanderait confirmation s'il restait une tâche en cours.
    w.watchdog.stop()
    w._stop_reconnect()
    widgets.set_toast_host(None)
    w.hide()


def test_navigation_par_sections(window):
    assert len(window.sections) == 10 and len(window.pages) == 22
    assert window.nav.count() == 10 + 1           # sections + un séparateur
    for i, page in enumerate(window.pages):
        window._select_page(i)
        assert window.current_page() is page
        section = window.stack.currentWidget()
        assert page in section.pages
        # l'en-tête affiche les actions de la page courante
        assert section.actions.currentWidget() is page.actions_bar


def test_toasts_dedoublonnes(qapp, window):
    from qnap_toolbox.ui import widgets
    host = widgets._toast_host
    page = window.pages[0]
    widgets.show_error(page, "délai dépassé (test)", "Erreur test")
    widgets.show_error(page, "délai dépassé (test)", "Erreur test")
    same = [t for t in host.toasts if t.text == "délai dépassé (test)"]
    assert len(same) == 1 and same[0].count == 2
    before = len(host.toasts)
    widgets.show_info(page, "info (test)")
    assert len(host.toasts) == before + 1


def test_console_non_modale_suivie(qapp, window):
    from qnap_toolbox.ui.widgets import StreamDialog
    d = StreamDialog("Opération test", window.pages[0])
    d.exec()
    assert d.isVisible() and not d.isModal()
    d.line_received.emit("ligne 1")
    d.progress_changed.emit(5, 10)
    d.close()                                    # fermer = masquer
    assert not d.isVisible() and d.task.running
    assert _wait(qapp, lambda: list(d.task.lines) == ["ligne 1"] and d.task.progress == (5, 10))
    d.finished_ok.emit(True)
    assert _wait(qapp, lambda: d.task.status == tasks.SUCCESS)


def test_run_async_exception_marque_echec(qapp):
    from qnap_toolbox.workers import run_async
    run_async(lambda: 1 / 0, label="tâche exception (test)", track=True)
    assert _wait(qapp, lambda: any(t.title == "tâche exception (test)"
                                   and t.status == tasks.FAILED for t in tasks.manager.tasks))


def test_centre_de_taches(qapp, window):
    window.task_center.show()
    window.task_center.rebuild()
    assert window.task_center.list.count() == len(tasks.manager.tasks) > 0
    tasks.manager.clear_finished()
    assert all(t.running for t in tasks.manager.tasks)


def test_themes(qapp, window):
    from qnap_toolbox.ui import style
    window._set_theme("light")
    assert style.CURRENT == "light" and style.PANEL == style.THEMES["light"]["PANEL"]
    window._set_theme("dark")
    assert style.CURRENT == "dark"
    window._set_theme("system")
    assert style.CURRENT in ("light", "dark")


def test_palette_filtre_et_execute(qapp, window):
    from qnap_toolbox.ui.palette import CommandPalette
    pal = CommandPalette([("Conteneurs › Conteneurs", "Page", lambda: window._select_page(6)),
                          ("Thème sombre", "Apparence", lambda: None)], window)
    pal.input.setText("conteneur")
    assert pal.list.count() == 1
    pal._run_current()
    assert window.current_page() is window.pages[6]


def test_perte_de_connexion_sans_identifiants(window):
    window._want_connected = True
    window._connection_lost("test")
    assert not window._reconnecting
    assert "Déconnecté" in window.conn_chip.text()


def test_reconnexion_planifiee_puis_arretee(window):
    window.ssh.host, window.ssh._password = "10.255.255.1", "x"
    window._want_connected = True
    window._connection_lost("test")
    assert window._reconnecting and window._reconnect_timer.isActive()
    assert "Reconnexion" in window.conn_chip.text()
    window._toggle_connection()                  # « Arrêter la reconnexion »
    assert not window._reconnecting and not window._reconnect_timer.isActive()


class _Res:
    def __init__(self, ok):
        self.ok = ok


@pytest.mark.parametrize("action, attendu", [
    (lambda ssh: _Res(True), "demandé"),
    (lambda ssh: (_ for _ in ()).throw(SSHError("liaison coupée")), "demandé"),  # attendu
    (lambda ssh: _Res(False), "refusé"),
])
def test_alimentation(qapp, window, action, attendu):
    from qnap_toolbox.ui.pages.power import PowerPage
    page = next(p for p in window.pages if isinstance(p, PowerPage))
    page.status_label.setText("")
    page._power(action, "Extinction")
    assert _wait(qapp, lambda: attendu in page.status_label.text())
    task = next(t for t in tasks.manager.tasks if t.title == "Extinction du NAS")
    assert _wait(qapp, lambda: not task.running)
    assert task.status == (tasks.FAILED if attendu == "refusé" else tasks.SUCCESS)


# ---- Version 6 : états, synthèse de santé, états vides, paramètres ----
@pytest.mark.parametrize("value, tone", [
    ("Good", "ok"), ("Normal", "ok"), ("OK", "ok"),
    ("Abnormal", "error"),                       # contient « normal » (audit REL-20)
    ("Broken", "warn"),                          # contient « ok »
    ("Warning", "warn"), ("—", "neutral"), ("", "neutral"),
])
def test_teinte_smart_exacte(value, tone):
    from qnap_toolbox.ui.pages.smart_health import smart_tone
    assert smart_tone(value) == tone


def test_synthese_de_sante():
    from qnap_toolbox.ui.pages.dashboard import assess
    vol = lambda pct: {"mount": "/share/CACHEDEV1_DATA", "pct": pct}  # noqa: E731
    assert assess([vol(40)], 45, 50)[0] == "ok"
    tone, title, issues = assess([vol(85)], 45, 50)
    assert tone == "warn" and title == "1 point d'attention" and "85 %" in issues[0]
    tone, title, issues = assess([vol(85)], 82, 50)
    assert tone == "error" and title == "1 problème à traiter"
    assert issues[0].startswith("processeur")    # le plus grave en premier


def test_paquet_identifie_par_son_entete(tmp_path):
    """Audit REL-21 : un nom de fichier quelconque active quand même le garde-fou."""
    from qnap_toolbox.ui.pages.apps import package_name
    from tests.test_plex import make_qpkg
    path = Path(make_qpkg(tmp_path))
    renamed = path.with_name("plex-x86_64.qpkg")
    path.rename(renamed)
    assert package_name(str(renamed), []) == "PlexMediaServer"


def test_etat_vide_sans_connexion(window):
    from qnap_toolbox.ui.pages.power import PowerPage
    window.disconnect_ssh()
    dashboard = window.pages[0]
    assert dashboard._views.currentWidget() is dashboard.empty
    assert "Bienvenue" in dashboard.empty.title.text()       # aucun serveur configuré
    power = next(p for p in window.pages if isinstance(p, PowerPage))
    assert power._views.currentIndex() == 0                  # utilisable hors connexion
    window.config.set("host", "nas.local")
    window._update_connection_ui()
    assert dashboard.empty.title.text() == "Non connecté"
    window.config.set("host", "")


def test_parametres_valeurs(window):
    from qnap_toolbox.ui.dialogs import SettingsDialog
    dlg = SettingsDialog(window.config, window)
    dlg.interval.setValue(7)
    dlg.auto_reconnect.setChecked(False)
    values = dlg.values()
    assert values["refresh_interval"] == 7 and values["auto_reconnect"] is False
    assert set(values) >= {"theme", "auto_connect", "notify_on_finish", "check_updates"}


def test_memorisation_fenetre(qapp, window):
    window._select_page(5)
    window._save_window_state()
    assert window.config.get("last_page") == 5 and window.config.get("window_geometry")
    window._select_page(0)
    window._restore_window_state()
    assert window.current_page() is window.pages[5]


def test_consentement_ia_requis(qapp, window, monkeypatch):
    from qnap_toolbox.ui.pages import assistant_page
    page = next(p for p in window.pages if isinstance(p, assistant_page.AssistantPage))
    asked = []
    monkeypatch.setattr(assistant_page, "ai_consent", lambda *a: asked.append(a) or False)
    monkeypatch.setattr(type(window), "is_connected", property(lambda self: True))
    monkeypatch.setattr(window.config, "get_api_key", lambda *a: "sk-test")
    window.config.set("ai_consent", [])
    page._send("Quel est l'état du NAS ?")
    assert asked and page.assistant is None                  # refus : rien n'est envoyé


def test_a_propos_et_ressources():
    from qnap_toolbox import resource_path
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md", "PRIVACY.md"):
        assert resource_path(name).is_file(), name


# ---- Seconde lecture de la refonte (accessibilité, stabilité de la mise en page) ----
def _contrast(a: str, b: str) -> float:
    from PySide6.QtGui import QColor

    from qnap_toolbox.ui.pages.disk_usage import contrast
    return contrast(QColor(a), QColor(b))


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_contrastes_aa(theme):
    """WCAG 1.4.3 : tout texte (12 px tertiaire et teintes d'état compris) lit à 4,5:1
    sur les fonds de page, de carte et de carte secondaire."""
    from qnap_toolbox.ui.style import THEMES
    t = THEMES[theme]
    for text in ("TEXT", "TEXT_2", "TEXT_3", "OK", "WARN", "ERROR", "ACCENT"):
        for bg in ("BG", "SURFACE", "SURFACE_2"):
            assert _contrast(t[text], t[bg]) >= 4.5, (theme, text, bg)
    assert _contrast(t["ON_INK"], t["INK"]) >= 4.5           # boutons principaux
    assert _contrast(t["ON_INK"], t["TEXT_2"]) >= 4.5        # bouton principal survolé
    for tone in ("OK", "WARN", "ERROR", "ACCENT"):           # pastilles sur fond doux : 3:1
        assert _contrast(t[tone], t[f"{tone}_SOFT"]) >= 3.0, (theme, tone)
    # Bandeaux teintés et ligne sélectionnée : « Mis à jour à … » (TEXT_3, 12 px) lisait
    # à 4,34:1 sur le bandeau ambre du thème sombre (constaté sous Windows).
    for text in ("TEXT", "TEXT_2", "TEXT_3"):
        for bg in ("OK_SOFT", "WARN_SOFT", "ERROR_SOFT", "ACCENT_SOFT"):
            assert _contrast(t[text], t[bg]) >= 4.5, (theme, text, bg)


def test_tuile_de_mesure_passe_a_la_ligne(qapp):
    """À 980 px, les tuiles ne doivent pas imposer la largeur de leur plus long texte
    (barre de défilement horizontale constatée sous Windows)."""
    from qnap_toolbox.ui.widgets import MetricTile
    tile = MetricTile("Température processeur", "°C")
    long_text = "Émission 5 Ko/s (pointillés) sur l'interface principale"
    tile.set("4", long_text)
    assert tile.minimumSizeHint().width() < tile.sub.fontMetrics().horizontalAdvance(long_text)


def test_raccourcis_de_section_en_azerty(window):
    """Ctrl + touche « 1 » d'un clavier AZERTY arrive comme Ctrl+& : les sections
    doivent répondre aux deux formes (constaté sous Windows, clavier FRA)."""
    from PySide6.QtGui import QKeySequence, QShortcut
    keys = {k.toString() for s in window.findChildren(QShortcut) for k in s.keys()}
    for seq in ("Ctrl+1", "Ctrl+&", "Ctrl+2", "Ctrl+É", "Ctrl+8", "Ctrl+_"):
        assert QKeySequence(seq).toString() in keys, seq


def test_carte_garde_le_focus_apres_exploration(window, monkeypatch):
    """Entrée explore un dossier : pendant l'analyse la carte est désactivée, ce qui lui
    retirait le focus ; Retour arrière ne répondait plus (constaté sous Windows)."""
    from qnap_toolbox.ui.pages import disk_usage
    page = next(p for p in window.pages if isinstance(p, disk_usage.DiskUsagePage))
    monkeypatch.setattr(type(window), "is_connected", property(lambda self: True))
    monkeypatch.setattr(disk_usage, "run_async", lambda *a, **k: None)
    monkeypatch.setattr(page.treemap, "hasFocus", lambda: True)
    focused = []
    monkeypatch.setattr(page.treemap, "setFocus", lambda *a: focused.append(True))
    page._drill("/share/X/Public")
    assert not page.treemap.isEnabled()
    page._show({"path": "/share/X/Public", "total": 2048, "items": []})
    assert page.treemap.isEnabled() and focused


def test_tab_sort_des_tableaux(qapp):
    """Tab quitte le tableau (les flèches parcourent les lignes) : constaté sous Windows,
    Tab restait coincé de cellule en cellule dans « Services à l'écoute »."""
    from PySide6.QtWidgets import QTableWidget

    from qnap_toolbox.ui.widgets import setup_table
    table = QTableWidget()
    setup_table(table, ["A", "B"])
    assert not table.tabKeyNavigation()


def test_segment_coche_sans_changement_de_graisse():
    """Le gras de l'état coché n'entre pas dans la largeur calculée du bouton : le libellé
    « Services à l'écoute 25 » était rogné des deux côtés."""
    import re

    from qnap_toolbox.ui import style
    qss = style.build_qss()
    # Idem pour l'onglet de section actif : « Exporter » s'affichait « Exporte ».
    for selector in (r"QPushButton#segment:checked", r"QTabBar#sectionTabs::tab:selected"):
        rule = re.search(selector + r"\s*\{[^}]*\}", qss).group(0)
        assert "font-weight" not in rule, selector


def test_nom_du_serveur_passe_a_la_ligne(window):
    """Barre latérale fixe : un nom long passe à la ligne au lieu d'être coupé (« TS-26 »)."""
    name = window.server.name
    name.setText("nas-du-salon · TS-464 · un nom vraiment très long")
    assert name.minimumSizeHint().width() < name.fontMetrics().horizontalAdvance(name.text())


def test_bloc_serveur_au_clavier(qapp, window, monkeypatch):
    """WCAG 2.1.1 : le bloc serveur s'ouvre à Entrée / Espace, pas seulement au clic."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    opened = []
    monkeypatch.setattr(window.server, "on_click", lambda pos: opened.append(pos))
    assert window.server.focusPolicy() == Qt.StrongFocus and window.server.accessibleName()
    QTest.keyClick(window.server, Qt.Key_Space)
    QTest.keyClick(window.server, Qt.Key_Return)
    assert len(opened) == 2


def test_barre_contextuelle_sans_saut(qapp):
    """La barre garde la hauteur de ses boutons même quand seul le résumé est visible."""
    from qnap_toolbox.ui.widgets import SelectionBar
    bar = SelectionBar()
    button = bar.add_button("Démarrer", lambda: None)
    assert bar.minimumHeight() >= button.sizeHint().height() > 0
    assert bar.summary.isVisibleTo(bar) and not bar.selection.isVisibleTo(bar)
    bar.set_selected("jellyfin")
    assert bar.selection.isVisibleTo(bar) and not bar.summary.isVisibleTo(bar)
    assert bar.name.text() == "jellyfin"
    bar.set_selected(None)
    assert bar.summary.isVisibleTo(bar)


def test_securite_detail_du_constat(qapp, window):
    """Le détail d'un constat se lit en sélectionnant la ligne (plus seulement au survol)."""
    from qnap_toolbox.ui.pages.security_page import SecurityPage
    page = next(p for p in window.pages if isinstance(p, SecurityPage))
    page._show({"score": 72, "counts": {"crit": 1, "warn": 0, "ok": 3}, "findings": [
        {"severity": "crit", "category": "SSH", "title": "Mot de passe root autorisé",
         "detail": "PermitRootLogin yes dans sshd_config.", "reco": "Passer à prohibit-password."},
        {"severity": "ok", "category": "Ports", "title": "Telnet fermé", "detail": "", "reco": ""},
    ]})
    # La page affiche l'état « non connecté » : on teste la visibilité propre des volets.
    assert page.detail.isHidden()
    page.table.selectRow(0)
    assert not page.detail.isHidden()
    assert "Mot de passe root" in page.detail_title.text()
    assert "PermitRootLogin" in page.detail_text.text()
    assert page.detail_reco.text().startswith("Recommandation")
    page.table.selectRow(1)
    assert page.detail_text.isHidden() and page.detail_reco.isHidden()
    page.table.clearSelection()
    assert page.detail.isHidden()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_libelles_de_la_carte_lisibles(theme):
    """Chaque tuile de la carte d'occupation, quel que soit son rang, porte un libellé
    à 4,5:1 au moins (la règle fixe « rang < 8 » descendait à 2,4:1)."""
    from PySide6.QtGui import QColor

    from qnap_toolbox.ui import style
    from qnap_toolbox.ui.pages.disk_usage import TreemapWidget, contrast, label_color
    t = style.THEMES[theme]
    widget = TreemapWidget()
    saved = style.CURRENT
    style._set_tokens(theme)
    try:
        candidates = (t["INK"], t["ON_INK"])
        background = QColor(t["BG"])
        for rank in range(0, 60):
            for is_dir in (True, False):
                fill = widget._tile_color(rank, {"is_dir": is_dir})
                chosen = QColor(label_color(fill, background, candidates))
                a = fill.alphaF()
                blended = QColor.fromRgbF(
                    fill.redF() * a + background.redF() * (1 - a),
                    fill.greenF() * a + background.greenF() * (1 - a),
                    fill.blueF() * a + background.blueF() * (1 - a))
                assert contrast(chosen, blended) >= 4.5, (theme, rank, is_dir)
    finally:
        style._set_tokens(saved)


def test_carte_au_clavier(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from qnap_toolbox.ui.pages.disk_usage import TreemapWidget
    widget = TreemapWidget()
    widget.resize(600, 400)
    widget.set_items([{"name": "Multimedia", "path": "/share/Multimedia", "size": 800,
                       "is_dir": True},
                      {"name": "disque.img", "path": "/share/disque.img", "size": 200,
                       "is_dir": False}])
    widget._layout()
    drilled, backs, hovered = [], [], []
    widget.drill.connect(drilled.append)
    widget.back.connect(lambda: backs.append(True))
    widget.hovered.connect(hovered.append)
    QTest.keyClick(widget, Qt.Key_Right)
    assert hovered and hovered[-1]["name"] == "Multimedia"
    QTest.keyClick(widget, Qt.Key_Return)
    assert drilled == ["/share/Multimedia"]
    QTest.keyClick(widget, Qt.Key_Right)
    QTest.keyClick(widget, Qt.Key_Return)                   # un fichier ne s'explore pas
    assert hovered[-1]["name"] == "disque.img" and len(drilled) == 1
    QTest.keyClick(widget, Qt.Key_Backspace)
    assert backs == [True]


def test_console_detruite_quand_la_tache_quitte_l_historique(qapp, window):
    """PERF-21 : effacer les tâches terminées libère les consoles masquées."""
    from qnap_toolbox.ui.widgets import StreamDialog
    d = StreamDialog("Opération test (purge)", window.pages[0])
    d.exec()
    d.finished_ok.emit(True)
    assert _wait(qapp, lambda: not d.task.running)
    d.close()                                    # fermer = masquer tant que la tâche existe
    assert not d.isVisible() and d.task.view is d
    destroyed = []
    d.destroyed.connect(lambda *_: destroyed.append(True))
    tasks.manager.clear_finished()
    assert _wait(qapp, lambda: bool(destroyed))


# ---- Fenêtres lues après exec() : jamais WA_DeleteOnClose (plantage constaté sous Windows) ----
def _accept_and_flush(dialog):
    """Simule exec() : accepte, puis exécute les destructions différées comme le fait la
    boucle d'événements au retour d'une fenêtre modale."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QDialog
    dialog.accept()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    return QDialog.Accepted


def test_parametres_lus_apres_fermeture(qapp, window, monkeypatch):
    from qnap_toolbox.ui import main_window
    monkeypatch.setattr(main_window.SettingsDialog, "exec", _accept_and_flush)
    before = window.config.get("refresh_interval")
    window._open_settings()                 # levait « Internal C++ object already deleted »
    assert window.config.get("refresh_interval") == before


def test_connexion_lue_apres_fermeture(qapp, window, monkeypatch):
    from types import SimpleNamespace

    from qnap_toolbox.ui import main_window
    idle = SimpleNamespace(out="", err="", rc=0, ok=True)
    fake = SimpleNamespace(connected=False, host="nas-test", port=22, username="admin",
                           first_trust=False, has_credentials=False, host_fingerprint="",
                           close=lambda: None, drop=lambda: None,
                           run=lambda *a, **k: idle, run_root=lambda *a, **k: idle)

    def fake_exec(self):
        self.ssh = fake
        return _accept_and_flush(self)

    monkeypatch.setattr(main_window.ConnectionDialog, "exec", fake_exec)
    previous = window.ssh
    try:
        window.open_connection_dialog()
        assert window.ssh is fake                # lu après la fermeture de la fenêtre
    finally:
        window.ssh = previous
        window._want_connected = False
        window._update_connection_ui()


def _ctr(name, cid):
    return {"id": cid, "name": name, "state": "running", "image": "img", "ports": "",
            "status": "Up", "health": ""}


def test_selection_conteneur_suit_le_nom_apres_actualisation(window):
    """Constaté sous Windows : après la mise à jour de qtb-test (recréé, nouvel id), la
    barre d'actions visait « wallos », ligne masquée par le filtre « qtb »."""
    from qnap_toolbox.ui.pages import containers
    page = next(p for p in window.pages if isinstance(p, containers.ContainersPage))
    page._fill([_ctr("alpha", "1"), _ctr("qtb-test", "2"), _ctr("wallos", "3")])
    page.filter_edit.setText("qtb")
    page.table.selectRow(1)
    assert page._selected()["name"] == "qtb-test"
    # Recréé : nouvel identifiant, et un conteneur en moins avant lui
    page._fill([_ctr("qtb-test", "9"), _ctr("wallos", "3")])
    assert page._selected()["name"] == "qtb-test"
    # Disparu : plus aucune sélection plutôt qu'un voisin
    page._fill([_ctr("alpha", "1"), _ctr("wallos", "3")])
    assert page._selected() is None
    # Le filtre masque la ligne choisie : elle cesse d'être la cible des actions
    page.filter_edit.setText("")
    page.table.selectRow(1)
    page.filter_edit.setText("alpha")
    assert page._selected() is None
    page.filter_edit.setText("")


def test_colonnes_ajustees_sur_toutes_les_lignes_malgre_le_filtre(window):
    """Constaté sous Windows : filtre « qtb » actif, la colonne État était ajustée sur une
    ligne masquée (« Actif ») et la pastille « Redémarre » de qtb-test était rognée."""
    from qnap_toolbox.ui.pages import containers
    page = next(p for p in window.pages if isinstance(p, containers.ContainersPage))
    restarting = {**_ctr("qtb-test", "2"), "state": "restarting"}
    page.filter_edit.setText("")
    page._fill([restarting])
    wide = page.table.columnWidth(1)               # référence : « Redémarre » seul
    page.filter_edit.setText("qtb")
    page._fill([_ctr("alpha", "1"), restarting])   # ligne 0 masquée, ligne 1 visible
    page._fill([restarting, _ctr("alpha", "1")])   # qtb-test recréé passe en ligne 0
    assert page.table.columnWidth(1) >= wide
    page.filter_edit.setText("")


def test_apercu_export_suit_la_case_masquer(window):
    """Constaté sous Windows : « Masquer » coché, l'aperçu montrait JWT_SECRET en clair."""
    from qnap_toolbox.ui.pages import export_page
    page = next(p for p in window.pages if isinstance(p, export_page.ExportPage))
    page._show({"containers": [{"name": "app", "image": "img", "compose_project": "",
                                "run_cmd": "docker run -e JWT_SECRET=abc123 -e TZ=Europe/Paris img"}],
                "compose_files": {}})
    text = page.preview.toPlainText()
    assert "abc123" not in text and "TZ=Europe/Paris" in text
    page.mask_check.setChecked(False)
    assert "JWT_SECRET=abc123" in page.preview.toPlainText()
    page.mask_check.setChecked(True)


def test_confirmation_dangereuse_bouton_rouge(window, monkeypatch):
    """Constaté sous Windows : « Remplacer le stack » montrait un bouton neutre ; le nom
    d'objet était posé après le stylage du bouton par QMessageBox."""
    from PySide6.QtWidgets import QMessageBox, QPushButton

    from qnap_toolbox.ui import style, widgets
    seen = set()

    def fake_exec(box):
        box.show()
        btn = next(b for b in box.findChildren(QPushButton) if b.text() == "Remplacer")
        img = btn.grab().toImage()
        seen.update(img.pixelColor(x, y).name()
                    for x in range(0, img.width(), 2) for y in range(0, img.height(), 2))
        box.hide()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    widgets.confirm(window, "Remplacer le stack", "…", action="Remplacer", danger=True)
    assert style.ERROR.lower() in seen


def test_selection_application_pas_de_glissement(window):
    from qnap_toolbox.ui.pages import apps
    page = next(p for p in window.pages if isinstance(p, apps.AppsPage))

    def app(name):
        return {"name": name, "display_name": name, "version": "1", "enabled": True,
                "install_path": "/x"}
    page._fill([app("A"), app("B"), app("C")])
    page.table.selectRow(1)
    page._fill([app("A"), app("C")])           # B désinstallée
    assert page._selected() is None


def test_modification_conteneur_lue_apres_fermeture(qapp, window, monkeypatch):
    from qnap_toolbox.ui.pages import containers
    page = next(p for p in window.pages if isinstance(p, containers.ContainersPage))
    monkeypatch.setattr(containers.EditDialog, "exec", _accept_and_flush)
    page._edit({"id": "abc", "name": "web", "state": "running"})   # valeurs inchangées : rien lancé
