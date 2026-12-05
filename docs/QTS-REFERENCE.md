# QTS 5.2 : interfaces, applications par défaut et API d'administration

Synthèse de recherche ayant servi au **Panneau de configuration** de QNAP-Toolbox (version 5.2).

Sources :
- le *QTS 5.2.x User Guide* officiel (version 2 du 04/02/2026, docs.qnap.com) ;
- la sonde en lecture seule d'un NAS sous QTS 5.2.11 (build 20261114, QCLI 5.2.11) :
  aide des 17 outils `qcli_*`, sorties d'information, `uLinux.conf`, `qpkg.conf`.

Les commandes citées ont toutes été lues ou exécutées sur ce NAS.

## 1. Menu principal de QTS

| Groupe | Élément | Rôle |
|---|---|---|
| Système | Panneau de configuration | Réglages du système, des privilèges, des services et des applications serveur |
| Système | Storage & Snapshots | Disques, groupes de stockage, volumes, instantanés, cache SSD |
| Système | iSCSI & Fibre Channel | Cibles iSCSI, LUN, Fibre Channel |
| Système | Utilisateurs | Raccourci vers Panneau ▸ Privilèges ▸ Utilisateurs |
| Système | Network & Virtual Switch | Cartes réseau, IP, DNS, DHCP, DDNS, VLAN, agrégation, commutateurs virtuels |
| Système | myQNAPcloud | Accès à distance, DDNS myqnapcloud.com, certificat |
| Système | Resource Monitor | Processeur, mémoire, disques, réseau, processus |
| Système | App Center | Installation, mise à jour et désinstallation des QPKG |
| Système | Help Center, Qboost | Aide en ligne ; nettoyage mémoire et démarrage des applications |
| Applications | File Station | Gestionnaire de fichiers web |
| Applications | Hybrid Backup Sync 3 | Sauvegarde, restauration, synchronisation |
| Applications | Helpdesk | Diagnostic et tickets d'assistance |
| Applications | License Center | Licences des applications |
| Applications | Multimedia Console | Indexation et dossiers multimédias |
| Applications | Notification Center | Règles d'alerte (courriel, SMS, push) |
| Applications | QTS SSL Certificate | Certificats du serveur (Let's Encrypt, import) |

## 2. Panneau de configuration (arborescence QTS 5.2)

**Système**
- *Paramètres généraux* :
  - administration : nom du serveur (14 caractères), port web (8080), HTTPS et sa version TLS, HTTPS forcé ;
  - heure : fuseau, NTP, heure d'été ; page de codes ; région ; écran de connexion ; console de gestion.
- *Sécurité* :
  - liste d'autorisation ou de refus (`/etc/config/ipsec_allow.conf`, `ipsec_deny.conf`) ;
  - protection d'accès par IP et par compte (section `[Ban Engine]`) ;
  - certificat SSL ; politique de mot de passe (`Password constraints`, `Password Min Limit`).
- *Matériel* :
  - réglages généraux : bouton de réinitialisation, veille des disques, alerte d'espace libre, cache d'écriture EXT4, alimentation redondante ;
  - alertes sonores ; ventilateur intelligent ; ressources matérielles.
- *Alimentation* : EuP, Wake-on-LAN, reprise après coupure, planification (arrêt, redémarrage, mise en marche).
- *Notification*, *Mise à jour du microprogramme* (vérification, mise à jour automatique), *Sauvegarde et restauration*, *Périphériques externes* (onduleur, USB), *État du système*, *QuLog Center*.

**Privilèges**
- *Utilisateurs* (compte admin par défaut, dossiers personnels), *Groupes* (`administrators` et `everyone` ne se suppriment pas), *Administration déléguée*.
- *Dossiers partagés* :
  - dossiers par défaut : Multimedia, Public, Web, homes ;
  - instantanés, ISO, permissions, agrégation de dossiers, chiffrement.
- *Quota*, *Sécurité du domaine* (AD, LDAP, Azure SSO), *Contrôleur de domaine*.

**Services réseau et fichiers**
- *Accès réseau* : liaison des services aux interfaces, proxy, proxy inverse.
- *Telnet / SSH* :
  - seuls les comptes administrateurs peuvent se connecter en SSH ;
  - une liste d'accès par compte s'ajoute à cette règle.
- *SNMP* (v1/v2/v3, interruptions).
- *Win/Mac/NFS/WebDAV* : SMB (« SMB Service », mis à jour à part), AFP, NFS v2/v3/v4, WebDAV.
- *FTP* : application QuFTP Service.
- *Découverte de services* : UPnP, Bonjour, Qfinder.
- *Corbeille réseau* : activation, durée de conservation (180 jours par défaut, au plus 9999), extensions exclues, vidage.

**Applications**
- Antivirus, Multimedia Console, serveur web.
- Serveurs LDAP, MariaDB, Syslog, RADIUS, TFTP et NTP.

## 3. Applications installées d'office (QPKG système)

Sur QTS 5.2, une partie des fonctions de base est livrée sous forme de QPKG, visibles dans `/etc/config/qpkg.conf`.
L'application les distingue des applications de l'App Center grâce au tableau `SYSTEM_APPS` de `qnap/qts.py`.

| QPKG | Nom affiché | Rôle | L'arrêter coupe… |
|---|---|---|---|
| `Samba` | SMB Service | Partage Windows/macOS (SMB) | l'accès SMB aux partages |
| `QuFTP` | QuFTP Service | Serveur FTP/FTPS | l'accès FTP |
| `FileStation5`, `FileStation6` | File Station | Gestionnaire de fichiers web, Qfile | File Station et Qfile |
| `netmgr` | Network & Virtual Switch | Configuration réseau | l'interface réseau de QTS |
| `QuLog` | QuLog Center | Journaux système et de connexion | la consultation des journaux |
| `NotificationCenter` | Notification Center | Alertes | les notifications |
| `ResourceMonitor` | Resource Monitor | Supervision | la supervision dans QTS |
| `HybridBackup` | Hybrid Backup Sync | Sauvegardes | les tâches de sauvegarde |
| `MalwareRemover` | Malware Remover | Recherche de logiciels malveillants | les analyses planifiées |
| `SecurityCounselor` | Security Center | Conseiller de sécurité | les analyses de sécurité |
| `QcloudSSLCertificate` | QTS SSL Certificate | Certificats | le renouvellement Let's Encrypt |
| `MyCloudNas`, `CloudLink` | myQNAPcloud (Link) | Accès à distance | l'accès à distance par QNAP |
| `LicenseCenter` | License Center | Licences | l'activation des licences |
| `MultimediaConsole` | Multimedia Console | Indexation multimédia | les miniatures et l'indexation |
| `helpdesk` | Helpdesk | Assistance | l'envoi de tickets |
| `SSDLaboratory` | SSD Profiling Tool | Tests de SSD | les tests de surprovisionnement |
| `QDMS` | Media Streaming Add-on | DLNA | la diffusion DLNA |

## 4. API officielle : QCLI 5.2.11

**Fonctionnement d'une session**
- On ouvre une session avec `qcli -l user=… pw=… saveauthsid=no`, qui répond « sid is XXX ».
- Chaque commande reçoit ensuite `sid=XXX`.
- On ferme la session avec `qcli -lo sid=XXX`.
- Le mot de passe passe par l'entrée standard : `read -r P; … pw="$P"`.

**Aide d'une option** : `qcli_<outil> -<opt> -h`.

**Format des sorties**
- « clé valeur » sur chaque ligne, ou tableau à colonnes de largeur fixe.
- Un en-tête donne les positions des colonnes ; une valeur peut contenir des espaces.
- La ligne `Total N ,Display a-b item(s)` termine les listes.

| Outil | Lecture | Écriture | Utilisé par l'appli |
|---|---|---|---|
| `qcli_systemstatus` | `--systeminfo`, `--hardwareinfo`, `--networkstatus` | — | Système |
| `qcli_timezone` | `--timeinfo`, `--timezonelist` | `--settime` (fuseau 1–88, format de date 1–9, 12/24 h, NTP : serveur, intervalle) | Système ▸ Heure |
| `qcli_ntp` | `--getntpinfo` | `--setntp NTPservice=` (le NAS devient serveur NTP) | Services |
| `qcli_hardware` | `--gethardwareinfo`, `--getsmartfaninfo`, `--getbuzzerinfo` | `--sethardware`, `--setsmartfan`, `--setbuzzer` | Matériel |
| `qcli_power` | `--powerinfo` | `-e` (EuP), `-w` (WOL), `-r` (reprise), `--powerschedule` | Matériel ▸ Alimentation |
| `qcli_firmwareupdate` | `--firmwareinfo`, `--checkupdate` | `--autocheck` (mise à jour auto : Enabled/Notify/Disabled) | Système |
| `qcli_networkservice` | `-s` (msnet), `--applenetinfo`, `--nfsinfo`, `--ftpinfo`, `--telsshinfo` | `--editmsnet`, `--editadvancedmsnet`, `--editapplenet`, `--editnfs`, `--editftp`, `--edittelssh` | Services |
| `qcli_networkrecyclebin` | `--recyclebininfo` | `--setrecyclebin`, `--emptyrecyclebin` | Services ▸ Corbeille réseau |
| `qcli_quota` | `--quotainfo`, `--volumequotainfo` | `--setquota` | Utilisateurs ▸ Quota |
| `qcli_users` | `--userlist`, `--userprofileinfo`, `--usergroupinfo`, `--appprivilegeinfo` | `--adduser`, `--deleteuser`, `--edituserprofile`, `--editusergroup`, `--editappprivilege`, `--changepassword` | Utilisateurs |
| `qcli_usergroups` | `--usergrouplist`, `--groupuserinfo` | `--addusergroup`, `--deleteusergroup`, `--editgroupuser` | Utilisateurs ▸ Groupes |
| `qcli_log` | `--systemeventloglist`, `--systemconnectionloglist`, `--onlineuser`, `--systemconnectionlogoptioninfo` | `--systemconnectionlogoptionmgmt` | Journaux |
| `qcli_sharedfolder` | `-l`, `-f`, `-u` | `-s`, `-e`, `-B/-b/-M`, `-D`, `-U` | Fichiers ▸ Partages (5.1) |
| `qcli_network`, `qcli_domainsecurity`, `qcli_externaldevice` | infos | réseau, AD/LDAP, disques externes | lecture seule ou non utilisés |
| `qcli_admin`, `qcli_backuprestore` | — | arrêt, veille, **remise à zéro** | **jamais** (voir § 5) |

**Fichiers de configuration**
- `/etc/config/uLinux.conf`, lu par `getcfg Section Clé`. Sections `System`, `Misc` (matériel), `LOGIN` (SSH/Telnet), `Samba`, `Appletalk`, `NFS`, `QWEB` (serveur web, `Enable_WebDAV`), `SNMP`, `UPnP Service`, `Bonjour Service`, `Network Recycle Bin`, `Ban Engine`.
- `/etc/config/smb.conf` (partages), `proftpd.conf` (QuFTP), `nas_priv2.db` (privilèges d'application), `qpkg.conf` (applications).

## 5. Pièges vérifiés sur le NAS

- **Beaucoup de commandes d'écriture réécrivent tout.** Un paramètre absent reprend sa valeur par défaut, sans le dire. Constaté sur le NAS :
  - `qcli_timezone --settime dateformat=8` a fait passer la synchronisation NTP d'une heure à une minute ;
  - `qcli_log --systemconnectionlogoptionmgmt SAMBA=Enabled` a coupé le journal des autres protocoles ;
  - `qcli_users --edituserprofile description=…` a changé l'état activé/désactivé du compte.

  L'application relit donc l'état et renvoie **tous** les paramètres de la commande, y compris des champs cachés (zone AFP, adresse externe FTP, multicast NTP). Chaque aller-retour a été vérifié : la sortie QCLI complète est identique avant et après, pour l'heure, le journal, le matériel, les mises à jour, le FTP, l'AFP et le NTP. Les options avancées SMB (version, NTLMv2) restent dans QTS : leur commande réécrit aussi WINS, AIO et le mode noyau.
- **QCLI refuse sans code d'erreur.** « Illegal name… », « … cannot smaller than … » ou « Password only can have 0-16 characters » reviennent avec un code de retour 0. L'application cherche ces formulations dans la sortie.
- **Comptes** :
  - nom sans espace, sans tiret ni `@ # + = / \ : | * ? < > ; [ ] % , ` ' "` ; un nom de groupe accepte le tiret ;
  - mot de passe de **16 caractères au plus** par QCLI (un mot de passe plus long se règle dans QTS) ;
  - le privilège d'une application absente (Qsync) est lu vide et refusé à l'écriture (« does not supported »).
- **L'heure en réglage manuel** exige la date complète : l'application ne modifie l'heure qu'en mode NTP.
- **L'aide de QCLI n'est pas fiable sur les noms d'options.** Elle ignore la casse des options courtes (`-I -h` affiche l'aide de `-i`, et `-l` comme `-L` renvoient le même journal de connexions). Elle annonce aussi des options longues que l'outil refuse (`--msnetinfo`, `--powereup`, `--powerrecover`, `--powerwakeonlan`). L'application emploie les options longues vérifiées une à une (`qcli_X --option -h` répond sans rien exécuter), sinon une option courte sans homonyme en majuscule.
- **La pagination commence à 0.** `lower=1` fait disparaître la première ligne (le compte admin, le groupe administrators) : on ne passe que `upper=`.
- **Les tableaux sont alignés par colonnes.** Il faut les découper aux positions de l'en-tête : un nom complet ou une description peut contenir des espaces, ou être vide.
- **Les valeurs de vérité changent selon l'outil** : `Enabled/Disabled`, `yes/no`, `1/0`, `TRUE/FALSE`. Les paramètres d'écriture suivent la même logique que la lecture.
- **SSH et SFTP font vivre l'application.** Les désactiver, ou changer le port SSH, couperait la connexion en cours. Ces réglages restent donc en lecture seule dans l'application.
- **Corbeille réseau** : il existe un interrupteur global (`[Network Recycle Bin] Enable`) et un réglage par partage (`recycle bin = yes`). Sans l'interrupteur global, QTS ne met rien à la corbeille et ne purge pas `@Recycle`.
- **Les QPKG système s'arrêtent comme les autres.** Arrêter `Samba` ou `QuFTP` coupe immédiatement le service pour tous les utilisateurs.
- **La création d'utilisateur reçoit le mot de passe en paramètre** (`password=`). L'application le transmet par l'entrée standard (`read -r P`), jamais dans la commande journalisée.
- **La planification de l'alimentation** se lit en anglais (`Turn_on_the_server`, `Sunday`) mais s'écrit en numéros (`ActionType=3`, `DaySchedule=10`).

## 6. Ce que l'application laisse à QTS

Ces réglages sont trop risqués à distance, ou trop rares :
- réseau (IP, VLAN, agrégation) ;
- microprogramme (mise à jour manuelle) ;
- remise à zéro ;
- domaine AD/LDAP ;
- certificats ;
- iSCSI ;
- liste d'autorisation IP (gérée par QuFirewall quand il est installé).

L'application affiche alors la valeur et renvoie vers l'interface web de QTS.
