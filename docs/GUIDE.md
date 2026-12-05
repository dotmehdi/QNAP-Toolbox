# Guide d'utilisation

## 1. Connexion au NAS

### Préparer le NAS
- Activez SSH : **QTS ▸ Panneau de configuration ▸ Réseau et services de fichiers ▸
  Telnet/SSH**, cochez « Autoriser la connexion SSH » et notez le port.
- Utilisez un compte membre du groupe **administrators**. Le compte `admin` intégré
  fonctionne, mais un compte nominatif est préférable.

### Se connecter
Ouvrez **Se connecter…** (barre latérale) et renseignez l'adresse du NAS (IP ou nom),
le port, l'utilisateur et le mot de passe (ou une clé privée OpenSSH ; si la clé est
protégée, sa phrase secrète se saisit dans un champ distinct et ne quitte jamais votre PC —
le mot de passe du compte, facultatif avec une clé, sert alors uniquement à sudo).

- **Mémoriser le mot de passe** le place dans le Gestionnaire d'identifiants Windows.
- **Connexion automatique** se reconnecte au démarrage de l'application.
- À la **première connexion**, l'empreinte de la clé du NAS (`SHA256:…`) est enregistrée.
  Elle est vérifiée à chaque connexion suivante.

### Droits administrateur (sudo)
Certaines informations exigent les droits root : températures, S.M.A.R.T. détaillé,
noms des processus, extinction. Avec un compte non-root, l'application utilise `sudo`
de façon transparente ; le mot de passe est transmis de façon sûre, jamais en clair dans
une ligne de commande. Sans sudo, ces valeurs s'affichent « — ».

## 2. Interface

| Élément | Rôle |
|---|---|
| Barre latérale | Les sections ; `Ctrl+1…9` pour les neuf premières au clavier |
| Bloc serveur (en haut) | Nom du NAS et état de la liaison (connecté, reconnexion, déconnecté) ; un clic (ou Entrée, une fois le bloc atteint avec Tab) ouvre le menu : connexion, diagnostics, redémarrage, extinction, réveil |
| `Ctrl+K` | Palette de commandes : toutes les pages et actions au clavier |
| `Ctrl+T` | Centre de tâches |
| `F5` | Rafraîchir la page affichée |
| `Ctrl+,` | Paramètres (thème, reconnexion, notifications, intervalle des mesures en direct) |

Si la liaison avec le NAS est perdue, l'application **se reconnecte automatiquement**
(nouvelles tentatives espacées de 5 s à 1 min).

## 3. Les sections

La barre latérale mène à dix sections ; celles qui regroupent plusieurs pages ont des
onglets. Les actions d'une page sont dans son en-tête, en haut à droite.

- **Vue d'ensemble** : bandeau de synthèse (tout va bien, points d'attention, problèmes),
  mesures en direct (processeur, mémoire, réseau, température), occupation des volumes,
  informations système, services à l'écoute et dossiers partagés.
- **Stockage**
  - *Disques* : état, température et S.M.A.R.T. de chaque disque (M.2 compris), rapport
    détaillé.
  - *Occupation* : carte des dossiers (double-clic ou Entrée pour explorer, Retour
    arrière pour remonter, flèches pour parcourir), corbeilles `@Recycle` avec vidage
    confirmé.
- **Fichiers**
  - *Explorateur* : deux panneaux, chacun sur le PC ou sur le NAS. Le mode administrateur
    (en-tête) passe par sudo. Les réglages (icône d'engrenage) choisissent l'affichage, la
    suppression, les conflits, l'ouverture et le démarrage. Clavier, façon Total
    Commander :

    | Touche | Action |
    |---|---|
    | `F3` / `F4` | Ouvrir / modifier (le fichier est renvoyé au NAS après enregistrement) |
    | `F5` / `F6` | Copier / déplacer vers l'autre panneau (de NAS à NAS, sans passer par le PC) |
    | `F7` / `F2` | Nouveau dossier / renommer |
    | `F8`, `Suppr` | Supprimer selon le réglage (`Maj` : l'inverse) |
    | `Ctrl+M` | Renommer en lot : masques `[N]` nom, `[E]` extension, `[C]` compteur, rechercher/remplacer (expressions régulières), casse, aperçu des conflits |
    | `Maj+F2` | Comparer les panneaux : sélectionne ce qui manque en face, est plus récent ou diffère en taille (puis `F5`) |
    | `Alt+F5` / `Alt+F9` | Compresser (zip, tar.gz, 7z sur le NAS) / extraire dans un sous-dossier |
    | `Espace` | Calculer la taille des dossiers sélectionnés |
    | `+` `-` `*` | Sélectionner, désélectionner par masque (`*.jpg;*.png`), inverser |
    | `Alt+Entrée` | Propriétés : droits Unix, ACL par compte, accès au partage par protocole |
    | `Ctrl+F` `Ctrl+L` `Ctrl+H` | Rechercher, saisir un chemin, afficher les fichiers cachés |
    | `Ctrl+Maj+L` | Lien symbolique, avec sa visibilité en SMB, FTP et File Station |

    Le menu *Outils* du clic droit propose aussi l'empreinte SHA-256. Sur le NAS, le clic
    droit ouvre la *corbeille du partage* et *restaure* un élément à son emplacement
    d'origine. Volumes, partages et dossiers système ne peuvent être ni supprimés ni
    déplacés.
  - *Dossiers partagés* : création, propriétés, droits par compte et par groupe, accès
    invité, suppression (données comprises, sur confirmation), par l'outil officiel de
    QTS.
  - *Droits d'accès* : matrice partages × comptes pour un protocole (SMB, FTP, File
    Station / Qfile, WebDAV), privilèges d'application compris.
- **Conteneurs**
  - *Conteneurs* : sélectionnez un conteneur pour afficher ses actions (arrêter,
    redémarrer, journaux, mise à jour, modification, suppression…) ; vérification des
    mises à jour d'images ; le clic droit reste disponible. La mise à jour télécharge
    l'image puis recrée le conteneur (par compose s'il en provient, sinon par l'API
    Docker avec l'intégralité de sa configuration : entrypoint, utilisateur, limites,
    healthcheck, réseaux…), l'ancien étant conservé en cas d'échec.
  - *Ressources* : processeur, mémoire, réseau et disque par conteneur.
  - *Déployer* : coller une commande `docker run` ou un `docker-compose.yml`, ou partir
    d'un modèle. Un stack qui existe déjà n'est jamais écrasé sans votre accord.
  - *Exporter* : sauvegarde de la configuration de tous les conteneurs (commandes
    `docker run` reconstruites et fichiers compose d'origine). Les mots de passe, jetons
    et clés sont masqués par défaut (à compléter à la restauration) ; décochez l'option
    pour un export en clair, à ranger hors d'un dossier synchronisé.
- **Applications**
  - *Installées* : sélectionnez une application pour la démarrer, l'arrêter, l'activer
    au démarrage, la mettre à jour depuis l'App Center ou la désinstaller ; installez un
    `.qpkg` par glisser-déposer.
    - Une application installée sur un autre volume que le volume par défaut ne peut pas
      être mise à jour par fichier : QTS la réinstallerait à neuf. Utilisez l'App Center.
  - *Plex Media Server* : voir § 4.
- **Configuration** : le panneau de configuration du serveur, réglé par QCLI, l'outil
  officiel de QTS (double-clic sur un réglage pour le modifier ; les changements sensibles
  demandent confirmation). Il exige le mot de passe d'un compte administrateur.
  - *Système* : date et heure, matériel, ventilation, alimentation (et sa planification),
    mises à jour du microprogramme.
  - *Services* : SMB, AFP, NFS, FTP, Telnet, serveur de temps, corbeille réseau. SSH et
    SFTP restent en lecture seule : l'application en dépend.
  - *Utilisateurs* et *Groupes* : comptes, mots de passe (16 caractères au plus par cette
    voie), groupes, applications autorisées, quota.
  - *Journaux* : événements système, connexions, utilisateurs connectés.
  - *Applications QTS* : les applications livrées avec QTS et ce que leur arrêt
    interrompt.
  - Les détails techniques et les limites sont décrits dans
    [QTS-REFERENCE.md](QTS-REFERENCE.md).
- **Sécurité** : score sur 100 ; sélectionnez un constat pour lire son détail et sa
  recommandation.
- **Assistant** : voir § 5.
- **Terminal** : console intégrée.
- **Alimentation** : redémarrer, éteindre, réveiller le NAS (Wake-on-LAN, utilisable NAS
  éteint). Ces actions sont aussi dans le menu du bloc serveur.

## 4. Mettre à jour Plex sans risque

La mise à jour remplace uniquement les programmes de Plex, **à leur emplacement actuel**.
Avant toute modification, l'application vérifie :

1. que Plex est bien enregistré et présent ;
2. que ses données (bibliothèques, réglages, identité) sont là ;
3. qu'aucune donnée ne pourrait être supprimée par l'installeur ;
4. qu'il reste assez d'espace ;
5. que l'identité du serveur correspond à ses données.

Elle sauvegarde ensuite l'identité du serveur et, si l'option est cochée, **tout le
dossier Plex**. Après l'installation, elle vérifie que Plex répond avec **la même
identité** : vos partages et bibliothèques sont conservés. Le paquet est téléchargé
depuis plex.tv pour l'architecture de votre NAS, et son empreinte est vérifiée.

## 5. Assistant IA (facultatif)

L'assistant répond en langage naturel (« qu'est-ce qui remplit mon disque ? »). Il
fonctionne avec **votre propre clé API** Anthropic (Claude) ou Google (Gemini), saisie
dans la page. Avant le premier envoi, l'application vous demande votre accord : vos
questions et les données consultées sur le NAS sont transmises au fournisseur choisi
(voir [PRIVACY.md](../PRIVACY.md)). L'assistant est en **lecture seule** : ses commandes
sont limitées à une liste blanche, bornées à 25 s et à 1 Mo de sortie, et la lecture des
fichiers de configuration, clés et fichiers compose du NAS lui est refusée. L'historique
est borné aux douze derniers échanges.

## 6. Dépannage

| Symptôme | Solution |
|---|---|
| « Connexion impossible » | Vérifiez l'adresse, le port et que SSH est activé sur le NAS. |
| « Authentification refusée » | Vérifiez l'utilisateur et le mot de passe ; le compte doit appartenir au groupe *administrators*. |
| « L'identité SSH de … a changé » | Si vous avez réinstallé ou réinitialisé le NAS, utilisez **Oublier la clé d'hôte** dans la fenêtre de connexion. Sinon, n'insistez pas : la connexion est peut-être interceptée. |
| Valeurs « — » (températures, S.M.A.R.T.) | sudo indisponible pour ce compte. |
| Conteneurs lents à apparaître | L'API Docker du NAS ne répond pas : repli sur la commande `docker ps` (20 à 30 s). |
| « Installation bloquée » sur un QPKG | L'application est sur un autre volume : mettez-la à jour depuis l'App Center de QTS. |
| Mot de passe redemandé à chaque lancement | Le Gestionnaire d'identifiants Windows est indisponible ; un avertissement s'affiche au démarrage. |
| Autre problème | Lancez **Diagnostics** (barre latérale), copiez le rapport et joignez-le à votre signalement avec le journal (Paramètres ▸ Journaux). |

## 7. Où sont mes données ?

Configuration, empreintes des NAS connus et journaux : `%APPDATA%\QNAP-Toolbox`.
Mots de passe et clés API : Gestionnaire d'identifiants Windows (entrées « QNAP-Toolbox »).
Détails : [PRIVACY.md](../PRIVACY.md).
