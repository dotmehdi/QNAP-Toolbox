# QNAP-Toolbox

**Administrez votre NAS QNAP depuis Windows** : supervision, applications, conteneurs
Docker, Plex, santé des disques, espace disque, sécurité — dans une application de bureau
moderne, sans rien installer sur le NAS.

QNAP-Toolbox se connecte à votre NAS en **SSH** (le même accès que celui des
administrateurs) et vous présente l'essentiel dans une interface claire, en thème clair
ou sombre.

> QNAP, QTS et QuTS hero sont des marques de QNAP Systems, Inc. QNAP-Toolbox est un
> projet indépendant, ni affilié à QNAP ni approuvé par QNAP.

| Premier lancement | Conteneurs Docker (thème sombre) |
|---|---|
| ![Écran d'accueil](docs/images/accueil.png) | ![Conteneurs](docs/images/conteneurs.png) |

## Fonctionnalités

| | |
|---|---|
| **Vue d'ensemble** | Synthèse de santé, mesures en direct (processeur, mémoire, réseau, température), volumes, système, services |
| **Stockage** | État, température et S.M.A.R.T. de chaque disque (NVMe inclus) ; carte interactive de ce qui remplit vos volumes, vidage des corbeilles |
| **Conteneurs** | Liste instantanée, état de santé, actions à la sélection, journaux, mise à jour des images, ressources par conteneur, déploiement, export de configuration |
| **Applications** | Démarrer, arrêter, mettre à jour, installer un `.qpkg` par glisser-déposer ; mise à jour de Plex **sans risque pour vos bibliothèques** (contrôles, sauvegarde, vérification) |
| **Sécurité** | Score et recommandations : services exposés, SSH, conteneurs à risque |
| **Assistant** *(facultatif)* | Questions en langage naturel sur votre NAS (Claude ou Gemini, votre propre clé) |
| **Terminal** | Console SSH intégrée |
| **Alimentation** | Redémarrage, extinction, réveil à distance (Wake-on-LAN) |

Toutes les opérations longues sont suivies dans un **centre de tâches** (progression,
journal, durée) et signalées par une notification Windows quand elles se terminent.

## Installation

1. Téléchargez `QNAP-Toolbox-Setup-<version>.exe` depuis la page des versions.
2. Lancez-le : l'installation se fait pour votre compte, **sans droits administrateur**.
3. Une version portable (archive `.zip`) est aussi proposée.

> **Avertissement Windows SmartScreen** : tant que l'application n'est pas signée par un
> certificat reconnu, Windows peut afficher « Windows a protégé votre ordinateur ».
> Cliquez sur **Informations complémentaires ▸ Exécuter quand même**. Vous pouvez vérifier
> l'intégrité du fichier avec `SHA256SUMS.txt` (`Get-FileHash <fichier>` dans PowerShell).

**Configuration requise :** Windows 10 ou 11 (64 bits) ; un NAS QNAP sous QTS 4.3 ou plus
récent, ou QuTS hero ; un compte du groupe *administrators*.

## Premiers pas

1. **Activez SSH sur le NAS** : QTS ▸ Panneau de configuration ▸ Réseau et services de
   fichiers ▸ Telnet/SSH ▸ cochez « Autoriser la connexion SSH ». Notez le port (22 par
   défaut).
2. **Connectez-vous** depuis QNAP-Toolbox : adresse du NAS, port, compte et mot de passe.
3. À la première connexion, l'application **mémorise l'identité du NAS** (empreinte
   `SHA256:…`) ; si elle change un jour, la connexion est bloquée pour vous protéger.

Le guide complet : [docs/GUIDE.md](docs/GUIDE.md).

## Sécurité et confidentialité

- Mot de passe et clés API stockés **uniquement** dans le Gestionnaire d'identifiants
  Windows ; jamais écrits en clair.
- Vérification de l'identité du NAS à chaque connexion.
- Aucune télémétrie. Les seules connexions sortantes sont décrites dans
  [PRIVACY.md](PRIVACY.md).
- Signaler une vulnérabilité : [SECURITY.md](SECURITY.md).

## Développement

Le code est en Python (PySide6, paramiko). Construire, tester et contribuer :
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) et [CONTRIBUTING.md](CONTRIBUTING.md).
Historique des versions : [CHANGELOG.md](CHANGELOG.md).

## Licence

[MIT](LICENSE). Les composants tiers (dont Qt for Python, sous LGPL) sont listés avec leur
licence dans [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
