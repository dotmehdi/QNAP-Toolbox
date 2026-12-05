"""Panneau de configuration : lecture des sorties QCLI, commandes de réglage, comptes."""

import pytest

from qnap_toolbox.qnap import qts
from tests.conftest import FakeResult, FakeSSH

USERS = """home_folder_enable 0
home_folder_disk_volume_ID -1

username           fullName      status   QuotaSize description
admin              administrator Enabled  --        Compte système
alice                            Enabled  --        Une description avec espaces
carol                            Disabled --
Total 3 ,Display 1-3 item(s)
"""

FTP = """EnableFTP Standard PortNumber anonymous maxallconnections PassiveFTPPortType PassivePortStart PassivePortEnd
Enabled   Enabled  802        Disabled  10                manual             55536            55537
"""

TIME = """timezone      (GMT+01:00) Brussels, Copenhagen, Madrid, Paris
dateformat    7
NTP enable    1
server        pool.ntp.org
timeinterval  1
interval_type hour
"""


def test_tableau_aligne_valeurs_avec_espaces_ou_vides():
    rows = qts.parse_table(USERS, "username")
    assert [r["username"] for r in rows] == ["admin", "alice", "carol"]
    assert rows[0]["fullName"] == "administrator" and rows[1]["fullName"] == ""
    assert rows[1]["description"] == "Une description avec espaces"
    assert rows[2]["QuotaSize"] == "" and rows[2]["status"] == "Disabled"


def test_cle_valeur_avec_cle_composee():
    kv = qts.parse_kv(TIME)
    assert kv["NTP enable"] == "1" and kv["timezone"].startswith("(GMT+01:00)")


def _read(panel_key, output):
    class Q:
        def run(self, cmd, check=True):
            return output
    return qts.read_panel(Q(), qts.PANEL[panel_key])


def test_lecture_typee_des_panneaux():
    ftp = _read("ftp", FTP)
    assert ftp["EnableFTP"] is True and ftp["PortNumber"] == 802
    assert ftp["anonymous"] is False and ftp["PassiveFTPPortType"] == "2"   # « manual »
    heure = _read("heure", TIME)
    assert heure["timesetting"] is True and heure["interval_type"] == "1"   # « hour »
    journal = _read("journal", "HTTP        Enabled\nRetention   Last 180 days\n")
    assert journal["HTTP"] is True and journal["retention"] == "3"


def test_ecriture_complete_de_la_commande():
    # QCLI remet à leur valeur par défaut les paramètres absents : on renvoie tout ce qui a
    # été lu, et rien de ce que le NAS n'a pas fourni.
    panel = qts.PANEL["ftp"]
    current = _read("ftp", FTP)
    assert current["unicode"] is None                     # absent de la sortie
    cmds = qts.changes(panel, current, {**current, "PortNumber": 21})
    assert cmds == ["qcli_networkservice --editftp EnableFTP=Enabled Standard=Enabled "
                    "PortNumber=21 anonymous=Disabled maxallconnections=10 PassiveFTPPortType=2 "
                    "PassivePortStart=55536 PassivePortEnd=55537"]
    assert qts.changes(panel, current, dict(current)) == []


def test_journal_renvoie_tous_les_protocoles():
    panel = qts.PANEL["journal"]
    current = {f.key: False for f in panel.fields}
    current.update(HTTP=True, FTP=True, retention="3")
    cmd = qts.changes(panel, current, {**current, "SAMBA": True})[0]
    assert "SAMBA=Enabled" in cmd and "HTTP=Enabled" in cmd and "FTP=Enabled" in cmd
    assert "NFS=Disabled" in cmd and "retention=3" in cmd


def test_heure_toujours_en_mode_ntp_complet():
    panel = qts.PANEL["heure"]
    current = _read("heure", TIME)
    cmd = qts.changes(panel, current, {**current, "dateformat": "8"})[0]
    assert cmd.startswith("qcli_timezone --settime ")
    for part in ("dateformat=8", "timesetting=2", "server=pool.ntp.org", "timeinterval=1",
                 "interval_type=1"):
        assert part in cmd
    assert "timezone=" not in cmd                         # fuseaux non chargés : inchangé
    manual = {**current, "timesetting": False}
    assert qts.changes(panel, manual, {**manual, "dateformat": "8"}) == []


def test_champ_inactif_jamais_envoye():
    panel = qts.PANEL["ftp"]
    current = _read("ftp", FTP)
    # FTP coupé : le port modifié en même temps n'a pas de sens, seul l'arrêt part
    cmds = qts.changes(panel, current, {**current, "EnableFTP": False, "PortNumber": 21})
    assert cmds == ["qcli_networkservice --editftp EnableFTP=Disabled"]


def test_interrupteur_allume_emporte_ses_champs():
    panel = qts.PANEL["quota"]
    cmds = qts.changes(panel, {"EnableQuota": False, "QuotaSize": 0},
                       {"EnableQuota": True, "QuotaSize": 5000})
    assert cmds == ["qcli_quota --setquota EnableQuota=Enabled QuotaSize=5000"]
    with pytest.raises(qts.QtsError):              # taille 0 refusée (QCLI l'exige ≥ 1)
        qts.changes(panel, {"EnableQuota": False, "QuotaSize": 0},
                    {"EnableQuota": True, "QuotaSize": 0})


def test_ssh_jamais_modifie_et_toujours_renvoye_avec_telnet():
    panel = qts.PANEL["ssh"]
    current = {"Allowtelnet": False, "telnetport": 13131, "AllowSSH": True, "sshport": 801,
               "EnableSFTP": True}
    assert qts.changes(panel, current, {**current, "AllowSSH": False, "sshport": 22}) == []
    cmd = qts.changes(panel, current, {**current, "Allowtelnet": True})[0]
    assert "AllowSSH=Enabled" in cmd and "sshport=801" in cmd and "EnableSFTP=Enabled" in cmd


def test_commandes_propres_a_chaque_champ():
    panel = qts.PANEL["alimentation"]
    current = {"eup": False, "wol": True, "recover": "LAST_STATE", "enableschedule": True,
               "postponeschedule": False}
    cmds = qts.changes(panel, current, {**current, "wol": False, "recover": "POWER_ON"})
    assert cmds == ["qcli_power -w wol=no", "qcli_power -r recover=POWER_ON"]


def test_regulation_du_ventilateur_selon_le_pilotage():
    panel = qts.PANEL["ventilation"]
    current = {"fan_type": "1", "fan_speed": 0, "fan_action": "0", "fan_mode": "2",
               "temp_high": 45, "temp_auto": 35, "temp_low": 25}
    assert not panel.active(panel.field("fan_speed"), current)
    assert panel.active(panel.field("fan_mode"), current)
    cmds = qts.changes(panel, current, {**current, "fan_mode": "1", "temp_high": 50})
    assert cmds == ["qcli_hardware --setsmartfan fan_type=1 fan_action=0 fan_mode=1"]


def test_options_longues_verifiees():
    # noms refusés par QCLI malgré son aide (constaté sur le NAS)
    text = "\n".join(c for p in qts.PANELS for c in (*p.read, p.write, *(f.write for f in p.fields)))
    for wrong in ("--msnetinfo", "--powereup", "--powerrecover", "--powerwakeonlan"):
        assert wrong not in text


def test_liste_des_comptes_sans_pagination_decalee():
    ssh = FakeSSH({"qcli -l": "sid is ABC", "--userlist": USERS,
                   "--usergrouplist": "groupname      description\nadministrators\nUtil           x\n",
                   "--groupuserinfo 'groupname=administrators'":
                       "username choose\nadmin    1\nalice    1\ncarol    0\n",
                   "--groupuserinfo": "username choose\nalice    1\n"})
    data = qts.list_users(ssh)
    assert all("lower=" not in c for c in ssh.commands)
    alice = next(u for u in data["users"] if u["username"] == "alice")
    assert alice["groups"] == ["Util", "administrators"] and alice["enabled"]
    assert not next(u for u in data["users"] if u["username"] == "carol")["enabled"]


def test_mot_de_passe_par_entree_standard():
    ssh = FakeSSH({"qcli -l": "sid is ABC"})
    ssh.username = "alice"
    qts.add_user(ssh, "bob", "S3cret!x", "desc", ["Util"])
    cmd = next(c for c in ssh.commands if "--adduser" in c)
    assert "S3cret" not in cmd and 'password="$P"' in cmd and "groupname=Util" in cmd
    assert "S3cret!x\n" in ssh.stdin
    qts.set_password(ssh, "bob", "N0uveau")
    assert not any("N0uveau" in c for c in ssh.commands)
    with pytest.raises(qts.QtsError):
        qts.set_password(ssh, "admin", "x")


def test_garde_fous_des_comptes():
    ssh = FakeSSH({"qcli -l": "sid is ABC"})
    ssh.username = "alice"
    for call in (lambda: qts.delete_users(ssh, ["admin"]),
                 lambda: qts.delete_users(ssh, ["alice"]),
                 lambda: qts.delete_groups(ssh, ["administrators"]),
                 lambda: qts.edit_user(ssh, "alice", enabled=False),
                 lambda: qts.set_user_groups(ssh, "alice", remove=["administrators"]),
                 lambda: qts.set_group_members(ssh, "administrators", remove=["alice"]),
                 lambda: qts.add_user(ssh, "x;rm -rf /", "p")):
        with pytest.raises(qts.QtsError):
            call()
    assert not any("--delete" in c or "--edit" in c or "--adduser" in c for c in ssh.commands)


def test_erreur_qcli_remontee():
    ssh = FakeSSH({"qcli -l": "sid is ABC",
                   "--addusergroup": FakeResult("Group name is invalid, please check again", 1)})
    with pytest.raises(qts.QtsError):
        qts.add_group(ssh, "essai")


def test_profil_renvoye_en_entier():
    # --edituserprofile réécrit les champs absents : changer la description seule avait
    # réactivé un compte désactivé (constaté sur le NAS)
    profile = ("username     bob\nstatus       Disabled\nEnableQuota  Disabled\n"
               "QuotaSize    --\nemail        bob@example.org\nphone_number --\n"
               "description  Ancienne\n")
    ssh = FakeSSH({"qcli -l": "sid is ABC", "--userprofileinfo": profile})
    ssh.username = "alice"
    cmd = qts.edit_user(ssh, "bob", description="Nouvelle")
    assert "status=Disabled" in cmd and "email=bob@example.org" in cmd
    assert "'description=Nouvelle'" in cmd or "description=Nouvelle" in cmd
    assert "phone_number" not in cmd                       # vide : laissé tel quel


def test_noms_et_mots_de_passe_selon_qcli():
    ssh = FakeSSH({"qcli -l": "sid is ABC"})
    for bad in ("avec-tiret", "a b", "x@y"):
        with pytest.raises(qts.QtsError):
            qts.add_user(ssh, bad, "secret")
    qts.add_group(ssh, "mon-groupe")                       # le tiret est permis pour un groupe
    with pytest.raises(qts.QtsError):
        qts.add_user(ssh, "bob", "x" * 17)                 # QCLI : 16 caractères au plus


def test_privileges_absents_jamais_ecrits():
    ssh = FakeSSH({"qcli -l": "sid is ABC",
                   "--appprivilegeinfo": "SAMBA 1\nFTP   0\nQsync \nWFM   1\n"})
    current = qts.user_privileges(ssh, "bob")
    assert current == {"SAMBA": True, "FTP": False, "WFM": True}
    cmd = qts.set_app_privileges(ssh, "bob", {**current, "FTP": True}, current)[0]
    assert "Qsync" not in cmd and "SAMBA=1" in cmd and "FTP=1" in cmd and "WFM=1" in cmd


def test_planification_mots_du_nas():
    assert qts._schedule_word("Turn_on_the_server", qts.SCHEDULE_ACTIONS) == "3"
    assert qts._schedule_word("Sunday", qts.SCHEDULE_DAYS) == "10"
