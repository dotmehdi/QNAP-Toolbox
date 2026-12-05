"""Explorateur (hors écran, deux panneaux sur le PC) : clavier, copie, dossier,
suppression, filtre, fichiers cachés, réglages, droits d'un partage."""

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


def _wait(app, cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture(scope="module")
def page(qapp):
    from qnap_toolbox.config import Config
    from qnap_toolbox.ui import style, widgets
    from qnap_toolbox.ui.main_window import MainWindow
    from qnap_toolbox.ui.pages.files import FilesPage
    style.apply_theme(qapp, "dark")
    w = MainWindow(Config())
    w.show()
    p = next(x for x in w.pages if isinstance(x, FilesPage))
    w.show_page(p)
    qapp.processEvents()
    yield p
    w.watchdog.stop()
    w._stop_reconnect()
    widgets.set_toast_host(None)
    w.hide()


@pytest.fixture
def dirs(qapp, page, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "a.txt").write_text("A", encoding="utf-8")
    (src / ".cache").write_text("x", encoding="utf-8")
    (src / "Photos").mkdir()
    page._save_settings(dict(page.settings, conflict_policy="overwrite", show_hidden=False,
                             confirm_delete=False, delete_mode="permanent"))
    page.left.set_fs(page.local, str(src))
    page.right.set_fs(page.local, str(dst))
    assert _wait(qapp, lambda: page.left.path == str(src) and page.right.path == str(dst))
    return src, dst


def _select(qapp, pane, name):
    for row in range(pane.table.rowCount()):
        if pane.table.item(row, 0).text() == name:
            pane.table.setCurrentCell(row, 0)
            pane.table.selectRow(row)
            qapp.processEvents()
            return
    raise AssertionError(f"{name} absent")


def _names(pane):
    return sorted(pane.table.item(r, 0).text() for r in range(pane.table.rowCount()))


def test_dossiers_dabord_et_fichiers_caches(qapp, page, dirs):
    assert _names(page.left) == ["Photos", "a.txt"]           # .cache masqué
    assert page.left.table.item(0, 0).text() == "Photos"       # dossiers en premier
    page.run_command(page.left, "hidden")                      # Ctrl+H
    assert ".cache" in _names(page.left)
    page.run_command(page.left, "hidden")


def test_filtre(qapp, page, dirs):
    page.left.filter.setText("pho")
    assert _names(page.left) == ["Photos"]
    page.left.filter.clear()


def test_f5_copie_vers_l_autre_panneau(qapp, page, dirs):
    src, dst = dirs
    _select(qapp, page.left, "a.txt")
    page.left.table.setFocus()
    QTest.keyClick(page.left.table, Qt.Key_F5)                 # prioritaire sur le F5 global
    assert _wait(qapp, lambda: (dst / "a.txt").exists())
    assert _wait(qapp, lambda: "a.txt" in _names(page.right))


def test_nouveau_dossier_et_suppression(qapp, page, dirs, monkeypatch):
    src, _dst = dirs
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Nouveau", True))
    page.run_command(page.left, "mkdir")
    assert _wait(qapp, lambda: (src / "Nouveau").is_dir())
    assert _wait(qapp, lambda: "Nouveau" in _names(page.left))

    from qnap_toolbox.ui.pages import files as files_page
    monkeypatch.setattr(files_page, "confirm", lambda *a, **k: True)
    _select(qapp, page.left, "Nouveau")
    page.run_command(page.left, "delete")                      # réglage : définitif
    assert _wait(qapp, lambda: not (src / "Nouveau").exists())


def test_renommer(qapp, page, dirs, monkeypatch):
    src, _dst = dirs
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("b.txt", True))
    _select(qapp, page.left, "a.txt")
    page.run_command(page.left, "rename")
    assert _wait(qapp, lambda: (src / "b.txt").exists() and not (src / "a.txt").exists())


def test_reglages_aller_retour(qapp, page):
    from qnap_toolbox.ui.file_dialogs import ExplorerSettingsDialog
    dialog = ExplorerSettingsDialog(dict(page.settings, delete_mode="ask", verify=True))
    values = dialog.values()
    dialog.deleteLater()
    assert values["delete_mode"] == "ask" and values["verify"] is True
    assert values["nas_home"] == "/share"


def test_tableau_des_droits_par_protocole(qapp):
    from qnap_toolbox.qnap import shares
    from qnap_toolbox.ui.file_dialogs import protocol_table
    from tests.test_files import GROUP, PASSWD, SMB
    glob, parsed = shares.parse_smb_conf(SMB)
    state = shares.ShareState(glob, parsed, shares.parse_accounts(PASSWD, GROUP),
                              {"smb": True, "ftp": True, "filestation": True, "webdav": False},
                              {"samba": ("deny", {"console"})}, False, {})
    widget = protocol_table(parsed[0], state)
    from PySide6.QtWidgets import QTableWidget
    table = widget.findChild(QTableWidget)
    rows = {table.item(r, 0).text(): [table.item(r, c).text() for c in range(1, 5)]
            for r in range(table.rowCount())}
    assert rows["console"] == ["Refusé"] * 3 + ["Service désactivé"]
    assert rows["carol"][0] == "Lecture seule"
    widget.deleteLater()


def _selected(pane):
    return sorted(e.name for e in pane.selected_entries())


def test_selection_par_masque_et_inversion(qapp, page, dirs, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("*.txt", True))
    page.left.table.clearSelection()
    page.run_command(page.left, "select")
    assert _selected(page.left) == ["a.txt"]
    page.run_command(page.left, "invert")
    assert _selected(page.left) == ["Photos"]


def test_comparaison_selectionne_les_differences(qapp, page, dirs):
    src, dst = dirs
    (dst / "Photos").mkdir()
    (dst / "autre.txt").write_text("x", encoding="utf-8")
    page.left.reload()
    page.right.reload()
    assert _wait(qapp, lambda: "autre.txt" in _names(page.right) and "Photos" in _names(page.right))
    page.run_command(page.left, "compare")
    assert _selected(page.left) == ["a.txt"]
    assert _selected(page.right) == ["autre.txt"]


def test_renommage_en_lot(qapp, page, dirs, monkeypatch):
    src, _dst = dirs
    (src / "b.txt").write_text("B", encoding="utf-8")
    page.left.reload()
    assert _wait(qapp, lambda: "b.txt" in _names(page.left))
    from qnap_toolbox.ui import file_dialogs
    from qnap_toolbox.ui.pages import files as files_page

    class Auto(file_dialogs.BatchRenameDialog):
        def exec(self):
            self.name_mask.setText("note [C]")
            self.digits.setValue(2)
            return 1
    monkeypatch.setattr(files_page, "BatchRenameDialog", Auto)
    page.left.table.clearSelection()
    page.left.select_names({"a.txt", "b.txt"})
    page.run_command(page.left, "multirename")
    assert _wait(qapp, lambda: (src / "note 01.txt").exists() and (src / "note 02.txt").exists())


def test_compression_et_extraction_locales(qapp, page, dirs, monkeypatch):
    src, _dst = dirs
    from qnap_toolbox.ui.pages import files as files_page
    monkeypatch.setattr(files_page, "ask_compress", lambda *a: ("lot.zip", "zip"))
    page.left.table.clearSelection()
    page.left.select_names({"a.txt", "Photos"})
    page.run_command(page.left, "compress")
    assert _wait(qapp, lambda: "lot.zip" in _names(page.left))
    _select(qapp, page.left, "lot.zip")
    page.run_command(page.left, "extract")
    assert _wait(qapp, lambda: (src / "lot" / "a.txt").exists() and (src / "lot" / "Photos").is_dir())


def test_taille_d_un_dossier(qapp, page, dirs):
    src, _dst = dirs
    (src / "Photos" / "p.jpg").write_bytes(b"x" * 2048)
    _select(qapp, page.left, "Photos")
    page.run_command(page.left, "dir_size")
    path = str(src / "Photos")
    assert _wait(qapp, lambda: page.left.dir_sizes.get(path) == 2048)
    row = next(r for r in range(page.left.table.rowCount())
               if page.left.table.item(r, 0).text() == "Photos")
    assert page.left.table.item(row, 1).text() != ""
