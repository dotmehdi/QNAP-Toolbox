# Développement

## Environnement

Prérequis : Windows 10/11, Python 3.10+ (3.12 recommandé), Inno Setup 6 pour
l'installateur (facultatif).

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements-lock.txt -r requirements-dev.txt
.venv\Scripts\python main.py
```

`requirements.txt` fixe des **plages** de versions (minimums de sécurité inclus) ;
`requirements-lock.txt` fige les **versions exactes** utilisées pour les constructions
publiées. Après une mise à jour volontaire des dépendances :

```bat
.venv\Scripts\python scripts\lock_requirements.py
.venv\Scripts\python scripts\gen_notices.py
.venv\Scripts\pip-audit -r requirements-lock.txt
```

## Vérifications

```bat
.venv\Scripts\ruff check qnap_toolbox main.py tests scripts
.venv\Scripts\python -m pytest --cov
.venv\Scripts\bandit -q -r qnap_toolbox -ll
.venv\Scripts\pip-audit -r requirements-lock.txt
```

- Les tests n'utilisent jamais la configuration réelle (`QNAP_TOOLBOX_CONFIG_DIR` pointe
  vers un dossier temporaire) ni de NAS réel (`FakeSSH`, `tests/conftest.py`).
- La couverture minimale du cœur (`qnap_toolbox/` hors interface) est de 60 %.
- L'intégration continue (`.github/workflows/ci.yml`) exécute tout cela puis construit
  l'installateur à chaque modification.

## Construction de la version distribuable

```bat
build_exe.bat
```

`scripts/build.py` produit dans `dist/` :

| Fichier | Contenu |
|---|---|
| `QNAP-Toolbox/` | Application en mode dossier (bibliothèques Qt séparées, remplaçables — LGPL) |
| `installer/QNAP-Toolbox-Setup-<version>.exe` | Installateur (par utilisateur, sans droits administrateur) |
| `QNAP-Toolbox-<version>-portable.zip` | Version portable |
| `SHA256SUMS.txt` | Empreintes des fichiers publiés |

Le script génère l'icône et la ressource de version Windows, met à jour
`THIRD-PARTY-NOTICES.md`, **retire les composants Qt non distribuables** (Qt Virtual
Keyboard, sous GPL seule) et vérifie que chaque DLL restante se charge, puis lance
l'auto-test de l'exécutable (`QNAP_TOOLBOX_SMOKE`).

## Architecture

| Dossier | Rôle |
|---|---|
| `qnap_toolbox/qnap/` | Accès au NAS (aucune dépendance Qt) : système, QPKG, Plex, Docker, disques, sécurité |
| `qnap_toolbox/ssh_client.py` | SSH (paramiko), vérification d'identité TOFU, sudo |
| `qnap_toolbox/config.py` | Configuration (écriture atomique) et secrets (coffre Windows) |
| `qnap_toolbox/tasks.py`, `workers.py` | Centre de tâches et exécution asynchrone |
| `qnap_toolbox/ui/` | Interface : fenêtre, pages, thèmes (`style.py`), icônes (`icons.py`) |
| `scripts/` | Construction, notices tierces, verrouillage des dépendances |
| `packaging/` | Script Inno Setup |

## Conventions

- Toute commande shell construite à partir d'une donnée est échappée (`shlex.quote`).
- Un service démarré via SSH est détaché de la session (`qpkg.DETACH`).
- Une page qui fonctionne sans connexion déclare `needs_connection = False`.
- Icônes : nom logique (`icons.GLYPHS`) ; les libellés commençant par un émoji connu sont
  convertis automatiquement.
