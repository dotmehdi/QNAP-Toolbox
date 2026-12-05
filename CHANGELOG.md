# Journal des modifications

Format inspiré de [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) ; numérotation
[SemVer](https://semver.org/lang/fr/).

## [5.2.0] — 2026-12-01 — panneau de configuration et outils de l'explorateur

### Ajouté
- **Section Configuration**, le panneau de configuration du serveur, réglé par QCLI (l'outil officiel de QTS) :
  - *Système* : date et heure (fuseau, formats, serveur NTP), matériel (veille des disques, alerte d'espace, cache d'écriture, bips), ventilation, alimentation (EuP, Wake-on-LAN, reprise après coupure, planification des arrêts et démarrages), mises à jour du microprogramme et recherche d'une nouvelle version ;
  - *Services* : SMB, AFP, NFS, FTP (QuFTP), Telnet, serveur de temps, corbeille réseau (réglages et vidage) ; état en lecture seule de WebDAV, du serveur web, de SNMP, UPnP, Bonjour et HTTPS imposé ;
  - *Utilisateurs* : création, mot de passe, groupes, applications autorisées, activation, suppression, quota ;
  - *Groupes* : création, membres, suppression ;
  - *Journaux* : événements système, connexions, utilisateurs connectés, filtre, réglages du journal ;
  - *Applications QTS* : les applications livrées avec QTS, leur rôle et ce que leur arrêt interrompt.
- Les réglages dont dépend l'application (SSH, SFTP) restent en lecture seule. Les options risquées à distance renvoient vers QTS : heure manuelle, options SMB avancées.
- `docs/QTS-REFERENCE.md` : synthèse de recherche sur QTS 5.2 (menu principal, arborescence du panneau de configuration, applications par défaut, API QCLI, pièges vérifiés sur le NAS).
- **Explorateur** :
  - renommage en lot (`Ctrl+M`) avec masques `[N]` `[E]` `[C]`, rechercher/remplacer, expressions régulières, casse et aperçu des conflits ; les échanges de noms (a ↔ b) sont gérés ;
  - comparaison des deux panneaux (`Maj+F2`) : ce qui manque en face, est plus récent ou diffère en taille est sélectionné ;
  - compression (`Alt+F5` : zip, tar.gz, 7z sur le NAS) et extraction (`Alt+F9`) dans un sous-dossier. Sur le NAS, tout se fait sur place et les noms accentués sont conservés ;
  - taille des dossiers (`Espace`), sélection par masque (`+`, `-`), inversion (`*`), empreinte SHA-256 avec comparaison à une valeur attendue ;
  - corbeille réseau : ouverture de la corbeille du partage et restauration à l'emplacement d'origine ;
  - ACL par compte dans les propriétés : ajout, retrait, héritage et application récursive. Si le volume est monté sans ACL (permissions avancées désactivées dans QTS), l'onglet l'explique.
- Guide : sections Fichiers et Configuration, raccourcis de l'explorateur.

### Corrigé
- Les erreurs QCLI renvoyées avec un code 0 (« Illegal name », « cannot », « already exist ») ne passent plus inaperçues.
- La mise à la corbeille respecte l'interrupteur global de la corbeille réseau de QTS. Corbeille désactivée, l'application ne déplace plus de fichiers dans `@Recycle`, où QTS ne les aurait jamais purgés.
- L'état du service WebDAV, dans les droits par protocole, est lu à la bonne clé (`QWEB` ▸ `Enable_WebDAV`).

## [5.1.0] — 2026-11-28 — interface redessinée et explorateur de fichiers

Suite de l'[audit de code de novembre 2026](docs/AUDIT-2026-11.md) (34 constats).

### Modifié
- **Interface entièrement redessinée** : navigation en 8 sections (Vue d'ensemble,
  Stockage, Conteneurs, Applications, Sécurité, Assistant, Terminal, Alimentation) avec
  onglets, en-tête de page unique portant les actions, bandeau de synthèse de santé,
  mesures en direct intégrées à la vue d'ensemble (l'ancien moniteur disparaît), barre
  d'actions contextuelle à la sélection d'un conteneur ou d'une application (plus
  d'actions cachées dans le clic droit), états exprimés par un mot et une pastille,
  neutres chauds et accent unique, polices de mesure et de console.
- Boutons de confirmation nommant l'action (« Supprimer », « Éteindre ») au lieu de Oui/Non.
- Modèle Claude par défaut : `claude-haiku-5-5` ; liste de modèles proposée.
- Le consentement de l'assistant IA décrit désormais le risque réel (fichiers de
  configuration lus sur le NAS pouvant contenir des secrets).
- Seconde lecture de la refonte (accessibilité) : contrastes de texte d'au moins 4,5:1
  dans les deux thèmes (texte tertiaire et teintes d'état relevés), bloc serveur
  utilisable au clavier, barre d'actions contextuelle à hauteur constante (le tableau ne
  saute plus à la sélection), volet de détail des constats de sécurité (le détail n'était
  lisible qu'au survol), carte d'occupation parcourable au clavier avec des libellés
  lisibles sur chaque tuile, libellé « moniteur » obsolète remplacé dans Paramètres.

### Ajouté
- **Section Fichiers** :
  - **Explorateur à deux panneaux** (chacun sur le PC ou le NAS), touches façon
    Total Commander (F2 à F8, Suppr, Alt+Entrée, Ctrl+F/H/L/R), glisser-déposer entre
    panneaux et depuis l'Explorateur Windows, favoris et dossiers partagés, filtre,
    recherche, transferts suivis et annulables (politique de conflit, dates conservées,
    vérification), copies internes au NAS sans transit par le PC, corbeille réseau
    `@Recycle`, modification d'un fichier du NAS renvoyé à l'enregistrement, mode
    administrateur (sudo) ; volumes, dossiers partagés et dossiers d'applications protégés.
  - **Propriétés** : droits Unix (chmod, chown, récursif), ACL, droit effectif de chaque
    compte sur le partage par protocole.
  - **Liens symboliques** simplifiés, avec la visibilité prévue en SMB, FTP et File Station.
  - **Dossiers partagés** : création, propriétés, droits par utilisateur et groupe,
    suppression, par `qcli_sharedfolder` (outil officiel de QTS).
  - **Droits par protocole** : matrice partages × comptes pour SMB, FTP (QuFTP),
    File Station / Qfile et WebDAV, privilèges d'application compris.
  - Réglages dédiés (affichage, suppression, conflits, ouverture, démarrage).
- Bouton « Annuler » dans les consoles d'opération qui le permettent.
- Champ « Phrase secrète de la clé » distinct du mot de passe dans la fenêtre de connexion ;
  la phrase déchiffre la clé localement et n'est jamais envoyée au NAS (SEC-23).
- Export : masquage des mots de passe, jetons et clés, activé par défaut (SEC-26).
- Déploiement : un stack compose existant n'est plus écrasé sans confirmation (REL-28).
- Sécurité : volet de détail du constat sélectionné.
- Recherche des nouvelles versions activée sur le dépôt GitHub du projet (REL-34).

### Corrigé
- Plantage « Internal C++ object already deleted » en enregistrant les Paramètres (et en
  modifiant un conteneur) : ces fenêtres étaient détruites à la fermeture avant la lecture
  de leurs valeurs ; destruction différée après usage, tests de régression ajoutés.
- **Sécurité** : l'assistant IA ne peut plus saturer la mémoire du PC ni laisser des
  commandes tourner sur le NAS : sortie SSH plafonnée à 1 Mo par flux, canal fermé sur
  délai ou erreur, commandes encadrées par `timeout`, `top` exige `-n`, pas de lecture de
  périphérique ni de suivi `tail -f` (SEC-21, REL-23).
- **Sécurité** : la lecture des fichiers sensibles du NAS (configuration QTS, clés,
  `.env`, fichiers compose, sauvegardes) est refusée à l'assistant, et `grep` ne parcourt
  plus récursivement (SEC-22) ; `ip` passe en liste blanche (SEC-24).
- **Mise à jour d'un conteneur hors compose** : recréation par l'API Docker avec
  l'intégralité de la configuration (entrypoint, utilisateur, dossier de travail, labels,
  healthcheck, limites, journalisation, réseaux secondaires et alias), commande de
  l'ancienne image non figée, restauration de l'ancien conteneur en cas d'échec ; les
  codes retour d'arrêt et de renommage sont vérifiés (REL-22).
- La progression de `docker compose pull` (stderr) s'affiche au fil de l'eau (REL-24).
- Vidage de corbeille : le succès dépend du résultat réel, plus d'un `echo done` (REL-25).
- Caches Docker liés à la session SSH et resondés après un échec : Container Station
  démarré après la connexion ne condamne plus la session au repli CLI (REL-26).
- `find_docker` : un seul parcours des emplacements connus (REL-33).
- Audit SSH : première occurrence d'une directive retenue, blocs `Match` ignorés, comme
  le fait sshd (REL-30).
- Installation d'un paquet à l'en-tête illisible : succès constaté par l'apparition d'une
  nouvelle application, plus de `sleep(30)` suivi d'un succès inconditionnel (REL-31).
- Export, audit des conteneurs : inspection par l'API Docker, repli CLI (PERF-22).
- Assistant : historique borné à douze échanges, résultats d'outils anciens allégés,
  prompt système et outils mis en cache, conversation rendue par ajout incrémental
  (PERF-24).
- Consoles d'opération détruites quand leur tâche quitte l'historique (PERF-21).
- Sauvegardes Plex : une copie intégrale et trois sauvegardes de réglages conservées,
  paquet téléchargé supprimé après installation (QUA-26).
- Couverture de tests étendue à l'interface ; méthodes publiques pour les appels entre
  pages et fenêtre principale ; constantes uniques (QUA-22, QUA-23, QUA-25).
- **Sécurité** : le nom de service compose (label d'image, donc contrôlé par un tiers) est
  échappé et validé avant `docker compose up` (SEC-20).
- Un état S.M.A.R.T. « Abnormal » était affiché en vert (REL-20).
- Le garde-fou anti-relocalisation des QPKG lit l'en-tête du paquet, plus le nom du
  fichier (REL-21).
- Connexion orpheline si la fenêtre de connexion était annulée pendant la tentative (REL-27).
- Adresse de diffusion Wake-on-LAN invalide : erreur explicite au lieu d'un plantage (REL-29).
- L'adresse MAC du Wake-on-LAN est mémorisée par NAS (REL-32).
- Les couleurs d'état suivent le changement de thème en cours de session (QUA-21).
- Modèle Claude par défaut d'une génération précédente, saisi sans validation (QUA-24).
- Le tableau de bord ne sollicite plus sudo toutes les 20 s : les données privilégiées
  sont lues à la connexion et sur demande (SEC-25, PERF-23).
- Fenêtres de texte, de diagnostics et de rapport détruites à la fermeture (PERF-21, en
  partie) ; une seule fenêtre de texte pour toute l'application (QUA-23, en partie).

### Supprimé
- Conversion automatique des émojis en icônes par filtre d'événements global (PERF-20) ;
  les icônes sont posées explicitement.
- Barre d'état et bouton « Tâches » en double.

## [5.0.0] — 2026-10-20 — première version publique

Mise à niveau issue de l'[audit de publication](docs/AUDIT-2026-10-publication.md).

### Ajouté
- **Installateur Windows** (par utilisateur, sans droits administrateur), version
  portable et fichier d'empreintes `SHA256SUMS.txt` ; exécutable avec icône et
  informations de version.
- **Écran d'accueil** au premier lancement (activation de SSH, compte requis) et état
  « Non connecté » sur toutes les pages qui exigent une connexion.
- **Paramètres** (`Ctrl+,`) : thème, connexion et reconnexion automatiques,
  notifications, intervalle du moniteur, accès aux dossiers de données.
- **À propos** : version, licence, composants tiers, confidentialité, recherche de mise à
  jour (activable à la publication).
- **Consentement explicite** avant le premier envoi de données à l'assistant IA.
- Fenêtre d'**erreur inattendue** avec rapport copiable (auparavant invisible sans console).
- Mémorisation de la taille, de la position de la fenêtre et de la dernière page.
- Licence MIT, notices des composants tiers, politique de confidentialité, politique de
  sécurité, guide utilisateur, guide de contribution, procédure de publication.
- Intégration continue (lint, tests, couverture, audit des dépendances, construction).

### Modifié
- **Icônes natives Windows** (Segoe Fluent Icons) à la place des émojis, monochromes et
  adaptées au thème.
- Distribution **en dossier** : démarrage plus rapide, bibliothèques Qt remplaçables
  (conformité LGPL).
- Ton uniformisé (vouvoiement) et discours générique (plus de référence au NAS de l'auteur).

### Corrigé
- Plex : le paquet **x86_64 était choisi même sur un NAS ARM** ; la variante est
  désormais déterminée par l'architecture du NAS (x86_64, aarch64, ARMv7 avec ou sans NEON).
- Chemins `/share/CACHEDEV1_DATA` codés en dur (déploiement, dépôt des paquets, stacks,
  analyse disque) : chemins lus sur le NAS (QuTS hero, volumes multiples, anciens modèles).
- Modification d'un conteneur : identifiant et politique de redémarrage validés avant
  insertion dans la commande.
- Syntaxe réservée à Python 3.12 dans la reconstruction `docker run` (plantage sous 3.10/3.11).

### Sécurité
- `urllib3` ≥ 2.8.0 (PYSEC-2026-4175/4176/4177), `pyasn1` ≥ 0.6.5 (CVE-2026-119194 à 119197), `certifi` ≥ 2026.10.18 (PYSEC-2026-4320) ; versions de construction verrouillées.
- **Qt Virtual Keyboard (GPL) n'est plus distribué** : il était ajouté automatiquement par
  l'empaquetage ; les composants Qt inutiles sont retirés et le chargement des DLL vérifié.

## [4.1.0] — 2026-10-03 — mise à jour Plex reconstruite

### Corrigé
- **Cause racine** des réinitialisations de Plex : l'installeur d'un `.qpkg` installe dans
  `$QINSTALL_PATH/<Nom>` (à défaut : volume du partage Public) et `qpkg_cli -m` fixe cette
  variable au volume par défaut. Plex installé ailleurs était donc réinstallé à neuf.
  Nouvelle **mise à jour en place** : contrôles préalables, sauvegarde de l'identité
  (et sauvegarde complète optionnelle), installeur lancé sur le volume actuel,
  vérification finale de l'emplacement et de l'identité du serveur.
- Installeur et démarrages de services détachés de la session SSH (commande qui ne se
  terminait jamais).

## [4.0.1] — 2026-10-02

### Modifié
- Extinction et redémarrage suivis dans le centre de tâches ; refus du NAS détecté.
- Indicateur d'activité pour les opérations auparavant silencieuses ; tests d'interface.

## [4.0.0] — 2026-09-26

Mise à niveau issue de l'[audit sécurité et fiabilité](docs/AUDIT-2026-09.md).

### Sécurité
- Vérification de l'identité du NAS (TOFU), secrets uniquement dans le coffre Windows.
- Garde-fou préventif contre la relocalisation des QPKG ; intégrité du paquet Plex.
- Injection de commandes root via un nom de fichier corrigée ; échappement systématique.
- Assistant IA : liste blanche de commandes avec règles d'arguments.

### Ajouté
- Centre de tâches, consoles non bloquantes, notifications de fin d'opération.
- Reconnexion automatique, journal applicatif masquant les secrets.
- Thèmes clair / sombre / système, palette de commandes `Ctrl+K`.

### Performance
- Conteneurs via l'API Docker Engine : 0,05 s au lieu de 22 à 32 s.

## [3.x] et antérieures
- 3.0 : espace disque, audit de sécurité, export IaC, assistant IA (Claude, Gemini).
- 2.0 : détecteur de mises à jour Docker, ressources par conteneur, déploiement.
- 1.0 : connexion SSH, tableau de bord, QPKG, Plex, conteneurs, alimentation.
