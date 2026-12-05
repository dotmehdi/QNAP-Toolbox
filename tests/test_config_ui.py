"""Section Configuration (hors écran, données simulées) : formulaire d'un panneau, listes
des réglages, comptes, journaux, applications QTS."""

import pytest

from qnap_toolbox.qnap import qts

FTP = {"EnableFTP": True, "Standard": True, "Explicit": True, "PortNumber": 802,
       "unicode": True, "anonymous": False, "maxallconnections": 10, "maxsingleconnections": 10,
       "FTPtransferlimitation": False, "Maximumuploadrate": 20, "Maximumdownloadrate": 100,
       "PassiveFTPPortType": "2", "PassivePortStart": 55536, "PassivePortEnd": 55537,
       "RespondwithexternalIP": False, "Externaladdress": None}


@pytest.fixture(scope="module")
def window(qapp):
    from qnap_toolbox.config import Config
    from qnap_toolbox.ui import style, widgets
    from qnap_toolbox.ui.main_window import MainWindow
    style.apply_theme(qapp, "light")
    w = MainWindow(Config())
    w.show()
    yield w
    w.watchdog.stop()
    w._stop_reconnect()
    widgets.set_toast_host(None)
    w.hide()


def _page(window, cls):
    page = next(p for p in window.pages if isinstance(p, cls))
    window.show_page(page)
    page._views.setCurrentIndex(0)
    return page


def test_formulaire_grise_et_renvoie_tout(qapp, window):
    from qnap_toolbox.ui.pages.config_panel import PanelDialog
    dialog = PanelDialog(qts.PANEL["ftp"], dict(FTP), window)
    assert "RespondwithexternalIP" not in dialog.widgets          # champ caché
    assert dialog.wanted() == FTP                                  # rien touché : identique
    assert not dialog.widgets["Maximumuploadrate"].isEnabled()     # limitation éteinte
    dialog.widgets["anonymous"].setChecked(True)
    assert dialog.warnings() and "mot de passe" in dialog.warnings()[0]
    dialog.widgets["EnableFTP"].setChecked(False)
    assert not dialog.widgets["PortNumber"].isEnabled()
    cmds = qts.changes(qts.PANEL["ftp"], FTP, dialog.wanted())
    assert cmds == ["qcli_networkservice --editftp EnableFTP=Disabled"]
    dialog.deleteLater()


def test_ssh_en_lecture_seule_dans_le_formulaire(qapp, window):
    from qnap_toolbox.ui.pages.config_panel import PanelDialog
    values = {"Allowtelnet": False, "telnetport": 13131, "AllowSSH": True, "sshport": 801,
              "EnableSFTP": True}
    dialog = PanelDialog(qts.PANEL["ssh"], values, window)
    assert not dialog.widgets["AllowSSH"].isEnabled()
    assert not dialog.widgets["sshport"].isEnabled()
    dialog.deleteLater()


def test_page_systeme(qapp, window):
    from qnap_toolbox.ui.pages.config_panel import SystemConfigPage
    page = _page(window, SystemConfigPage)
    heure = {"timezone": "(GMT+01:00) Paris", "dateformat": "7", "timeformat": "24",
             "AMPM_option": None, "timesetting": True, "server": "pool.ntp.org",
             "timeinterval": 1, "interval_type": "1"}
    page._show({"panels": {"heure": heure, "materiel": qts.QtsError("illisible")},
                "info": {"model_name": "TS-464", "total_memory": "8192", "CPU": "N5105",
                         "firmware_version": "5.2.11", "firmware_build_time": "20261114"},
                "timezones": (("25", "(GMT+01:00) Paris"),)})
    rows = {page.table.item(r, 0).text(): (page.table.item(r, 1).text(),
                                           page.table.item(r, 2).text())
            for r in range(page.table.rowCount())}
    assert rows["Date et heure"][0] == "Synchronisée (NTP)"
    assert "(GMT+01:00) Paris" in rows["Date et heure"][1]        # libellé, pas l'index
    assert heure["timezone"] == "25"
    assert rows["Matériel"][0] == "Illisible"
    assert page.facts.values["memory"].text() == "8 Go"


def test_comptes_proteges(qapp, window):
    from qnap_toolbox.ui.pages.config_panel import GroupsPage, UsersPage
    data = {"users": [{"username": "admin", "fullName": "", "enabled": True,
                       "groups": ["administrators", "everyone"], "description": ""},
                      {"username": "bob", "fullName": "", "enabled": False,
                       "groups": ["everyone"], "description": "essai"}],
            "groups": [{"groupname": "administrators", "members": ["admin"]},
                       {"groupname": "everyone", "members": ["admin", "bob"]}], "home": False}
    page = _page(window, UsersPage)
    page._got(data)
    assert page.table.item(0, 2).text() == "Administrateur"
    assert page.table.item(1, 2).text() == "Désactivé"
    page.table.selectRow(0)
    qapp.processEvents()
    assert not page.delete_btn.isEnabled()
    page.table.selectRow(1)
    qapp.processEvents()
    assert page.delete_btn.isEnabled() and page.toggle_btn.text() == "Activer"
    groups = _page(window, GroupsPage)
    groups._got(data)
    assert groups.table.rowCount() == 2


def test_journaux_filtres(qapp, window):
    from qnap_toolbox.ui.pages.config_panel import LogsPage
    page = _page(window, LogsPage)
    rows = [{"type": "info", "date": "2026-11-28", "time": "10:00", "user": "admin",
             "ip": "10.0.0.2", "computer": "", "desc": "[Users] Created user \"bob\"."},
            {"type": "warning", "date": "2026-11-28", "time": "10:01", "user": "bob",
             "ip": "10.0.0.3", "computer": "", "desc": "Échec de connexion"}]
    page._show((rows, 1234))
    assert page.table.rowCount() == 2 and page.table.item(1, 0).text() == "Avertissement"
    page.filter.setText("bob")
    assert page.table.rowCount() == 2
    page.filter.setText("échec")
    assert page.table.rowCount() == 1
    assert "1234" in page.summary.text()
    page.filter.clear()


def test_applications_qts(qapp, window):
    from qnap_toolbox.ui.pages.config_panel import QtsAppsPage
    page = _page(window, QtsAppsPage)
    page._show([{"name": "Samba", "display_name": "SMB Service", "enabled": True,
                 "version": "4.15"},
                {"name": "PlexMediaServer", "display_name": "Plex", "enabled": True,
                 "version": "1"}])
    assert page.table.rowCount() == 1                    # seules les applications de QTS
    assert page.table.item(0, 3).text() == "l'accès SMB aux partages"
