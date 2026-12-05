# Audit de préparation à la publication — octobre 2026

> Objectif : rendre QNAP-Toolbox **publiable auprès du grand public**, c'est-à-dire
> utilisable par une personne qui ne connaît ni le projet, ni son auteur, ni son NAS,
> avec un niveau de finition, de transparence et de conformité attendu d'un logiciel
> professionnel. Cet audit complète celui de septembre 2026 (sécurité / fiabilité),
> dont les 50 constats sont clos.

---

## 1. Méthode

| Axe | Référentiel / outil | Question posée |
|---|---|---|
| Conformité de diffusion | Licences des dépendances (`pip-licenses`), obligations LGPL de Qt ([Qt — obligations LGPL](https://www.qt.io/licensing/open-source-lgpl-obligations), [FAQ 3.7](https://www.qt.io/faq/3.7.-what-are-my-obligations-when-using-qt-under-the-lgpl)) | Peut-on distribuer légalement l'exécutable tel quel ? |
| Confiance de l'utilisateur | Guide Microsoft sur la signature de code et la réputation SmartScreen ([options de signature](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options)) | Que verra l'utilisateur au téléchargement / lancement ? |
| Données personnelles | Recherche systématique (IP, identifiants, modèle, identifiants Plex) dans les fichiers suivis et l'historique | Le dépôt expose-t-il l'environnement de l'auteur ? |
| Généralisation | Revue des hypothèses codées en dur (volumes, architecture, chemins) | L'app fonctionne-t-elle sur un autre NAS que celui de l'auteur ? |
| Qualité perçue (UI) | ISO/IEC 25010 — utilisabilité ; parcours « premier lancement » capturé hors écran | Une personne nouvelle comprend-elle quoi faire ? |
| Qualité du code | `pytest --cov`, `ruff` (règles étendues), `mypy`, `radon` | Le code est-il maintenable et vérifié ? |
| Performance | Mesure du démarrage de l'exécutable, profil d'import | L'app démarre-t-elle rapidement ? |
| iOS | Exigences App Store : manifeste de confidentialité « Required Reason API » (rejet ITMS-91053 sinon), accessibilité | L'app iOS est-elle soumissible ? |

Toutes les mesures ont été réalisées sur le poste de développement, sans action sur le NAS.

---

## 2. Synthèse

| Axe | Constats | Bloquants publication | État |
|---|---|---|---|
| Conformité & diffusion | 10 | 5 | ⛔ Non publiable en l'état → ✅ publiable (signature et historique : auteur) |
| Interface & expérience | 10 | 0 | 🟡 Fonctionnelle mais « outil personnel » → ✅ |
| Fiabilité (autres NAS) | 6 | 2 | 🟠 Suppose l'environnement de l'auteur → ✅ |
| Performance | 2 | 0 | 🟡 Démarrage lent (6,4 s) → ✅ 4,4 s |
| Sécurité | 6 | 1 | 🟡 Bonne base, transparence insuffisante → ✅ |
| Qualité du code | 6 | 0 | 🟡 Couverture 48 %, pas d'intégration continue → ✅ 63 %, CI |
| Documentation | 5 | 1 | 🟠 Écrite pour l'auteur, pas pour le public → ✅ |
| iOS | 6 | 1 | 🟠 Non soumissible à l'App Store → ✅ (compte Apple : auteur) |

**Les quatre bloquants principaux :**
1. **Aucune licence** : sans licence, personne n'a légalement le droit d'utiliser ou de redistribuer le logiciel.
2. **Données personnelles de l'auteur** dans les documents et l'historique Git (adresse IP du NAS, identifiant SSH, modèle, identifiant de serveur Plex, organisation des volumes).
3. **Conformité LGPL de Qt** : l'exécutable « fichier unique » empaquette Qt sans permettre son remplacement et sans les textes de licence requis.
4. **Assistant IA** : des données du NAS sont envoyées à un service tiers (Anthropic ou Google) sans information ni consentement explicite.

---

## 3. Constats détaillés

Barème : 🔴 bloquant publication · 🟠 élevé · 🟡 moyen · ⚪ amélioration.

### 3.1 Conformité et diffusion

| ID | Sév. | Constat | Preuve | Recommandation | Statut |
|---|---|---|---|---|---|
| PUB-01 | 🔴 | Aucun fichier de licence | inventaire (56 fichiers suivis) | Ajouter une licence (MIT proposée — **décision à confirmer par l'auteur**) | ✅ MIT (à confirmer) |
| PUB-02 | 🔴 | Données personnelles : IP, compte SSH, uid, modèle, ID Plex, volumes, noms de conteneurs | 26 occurrences dans 10 fichiers suivis + historique | Anonymiser les documents ; publier depuis un **historique neuf** | ✅ Fichiers · 📋 historique (procédure `docs/RELEASE.md`) |
| PUB-03 | 🔴 | Qt (LGPL-3.0) et paramiko (LGPL-2.1) empaquetés en fichier unique, sans textes de licence ni moyen de remplacer les bibliothèques | `pip-licenses`, `build_exe.bat --onefile` | Distribution **en dossier** (DLL Qt remplaçables), textes de licence et offre de sources fournis, liste des composants tiers | ✅ |
| PUB-04 | 🔴 | L'assistant IA transmet des données du NAS à un tiers sans information ni consentement | `assistant.py` (outils → API Anthropic/Gemini) | Politique de confidentialité + consentement explicite au premier usage | ✅ |
| PUB-05 | 🟠 | Pas d'installateur : pas de raccourci, pas de désinstallation, pas d'emplacement standard | `build_exe.bat` | Installateur (Inno Setup) : menu Démarrer, désinstallation propre | ✅ |
| PUB-06 | 🟠 | Exécutable sans métadonnées (éditeur, version, description, icône de fichier) | propriétés du `.exe` | Ressource de version Windows + icône `.ico` | ✅ |
| PUB-07 | 🟠 | Exécutable non signé : avertissement SmartScreen « Éditeur inconnu » | guide Microsoft | Documenter les options (Artifact Signing, certificat OV) — **nécessite un achat par l'auteur** | 📋 Documenté |
| PUB-09 | 🔴 | *(découvert)* **Qt Virtual Keyboard (GPL-3.0 seule) était distribué** : ajouté d'office par le greffon de saisie de PyInstaller (versions antérieures comprises), avec Qt Quick/QML | inventaire du dossier construit | Retrait après construction + vérification que toutes les DLL restantes se chargent ; contrôle bloquant dans `scripts/build.py` | ✅ |
| PUB-10 | 🟠 | *(découvert)* Outils de développement embarqués dans l'application (`mypy`, tests du SDK Google) | inventaire du dossier construit | Exclusions explicites à la construction | ✅ |
| PUB-08 | 🟡 | Le produit se présente comme « boîte à outils personnelle » et l'assistant suppose un « TS-264 » | `README.md`, `assistant.py:SYSTEM_PROMPT` | Discours produit générique | ✅ |

### 3.2 Interface et expérience utilisateur

| ID | Sév. | Constat | Preuve | Recommandation | Statut |
|---|---|---|---|---|---|
| UX-01 | 🟠 | 138 émojis servent d'icônes : rendu hétérogène, couleurs criardes, aspect amateur | décompte sur `ui/` | Jeu d'icônes **natif Windows** (police Segoe Fluent Icons), monochrome, suivant le thème | ✅ |
| UX-02 | 🟠 | Premier lancement : tableau de bord vide rempli de « — », aucune explication | capture hors écran | Écran d'accueil : prérequis (activer SSH dans QTS), bouton de connexion | ✅ |
| UX-03 | 🟠 | Pages vides sans connexion (aucun état « non connecté ») | 7 pages sans message | État vide commun avec action « Se connecter » | ✅ |
| UX-04 | 🟠 | Aucun écran de paramètres : intervalle de rafraîchissement, notifications, reconnexion automatique sont inaccessibles | `config.DEFAULTS` vs interface | Fenêtre **Paramètres** | ✅ |
| UX-05 | 🟡 | Aucune fenêtre « À propos » (version, licence, composants tiers) | — | Fenêtre À propos | ✅ |
| UX-06 | 🟡 | Taille/position de la fenêtre et dernière page non mémorisées | aucune `saveGeometry` | Mémorisation | ✅ |
| UX-07 | 🟡 | « Alimentation » masquée sous 840 px de hauteur ; en-tête de colonne tronqué (« stème de fichie ») | capture | Barre latérale défilante discrète, colonnes dimensionnées | ✅ |
| UX-08 | 🟡 | Ton incohérent : tutoiement (assistant, export) et vouvoiement ailleurs | `assistant_page.py`, `export_page.py` | Vouvoiement partout | ✅ |
| UX-09 | 🟡 | Boutons réduits à une icône sans nom accessible (lecteurs d'écran) | `main_window.py` (🔬, ⌘, 🌓) | Noms accessibles + infobulles | ✅ |
| UX-10 | 🟡 | Une erreur inattendue est seulement journalisée : dans l'exécutable sans console, l'utilisateur ne voit rien | `main.py:_excepthook` | Fenêtre d'erreur avec rapport copiable et lien vers les journaux | ✅ |

### 3.3 Fiabilité sur d'autres NAS

| ID | Sév. | Constat | Preuve | Recommandation | Statut |
|---|---|---|---|---|---|
| GEN-01 | 🔴 | Mise à jour Plex : paquet **x86_64 toujours choisi**, y compris sur un NAS ARM | `plex.fetch_latest_plex` | Choix selon l'architecture du NAS (`uname -m`) | ✅ |
| GEN-02 | 🔴 | `/share/CACHEDEV1_DATA` codé en dur : modèles de déploiement, dossier des stacks, dépôt des paquets, racine d'analyse disque | 11 occurrences | Chemins lus sur le NAS (`smb.conf` : partages Public / Container, volumes montés) | ✅ |
| GEN-03 | 🟠 | Analyseurs système / S.M.A.R.T. / sécurité très peu testés (9 à 13 %) alors qu'ils dépendent du firmware | `pytest --cov` | Tests sur sorties de référence | ✅ |
| GEN-04 | 🟡 | Diagnostics : `/dev/sda`, `/dev/nvme0` en dur | `main_window.DIAG_COMMANDS` | Énumération des disques réels | ✅ |
| GEN-05 | 🟡 | Exemple d'aide « ex : /share/CACHEDEV1_DATA » dans les outils de l'assistant | `assistant.py:51` | Exemple neutre | ✅ |
| GEN-06 | ⚪ | iOS : même choix x86_64 pour Plex | `PlexService.fetchLatest` | Même correctif | ✅ |

### 3.4 Performance

| ID | Sév. | Constat | Mesure | Recommandation | Statut |
|---|---|---|---|---|---|
| PERF-01 | 🟠 | Démarrage de l'exécutable lent : décompression de 66 Mo à chaque lancement | 6,4 s (auto-test) | Distribution en dossier (pas de décompression) | ✅ |
| PERF-02 | ⚪ | Import de la fenêtre principale : 0,78 s, dont paramiko 0,32 s | `python -X importtime` | Acceptable — aucune action | ✅ Analysé |

### 3.5 Sécurité

| ID | Sév. | Constat | Preuve | Recommandation | Statut |
|---|---|---|---|---|---|
| SEC-01 | 🟠 | Builds non reproductibles : dépendances en plages de versions | `requirements.txt` | Fichier de versions verrouillées pour la construction | ✅ |
| SEC-02 | 🟡 | Aucun moyen d'informer l'utilisateur d'une mise à jour de sécurité | — | Vérification des versions publiées (désactivable) | ✅ |
| SEC-03 | 🟡 | Pas de procédure de signalement de vulnérabilité | — | `SECURITY.md` | ✅ |
| SEC-05 | 🟠 | *(découvert)* `urllib3` 2.7.0 vulnérable (PYSEC-2026-4175/4176/4177, proxy HTTPS) | `pip-audit` du fichier verrouillé | `urllib3` ≥ 2.8.0 | ✅ |
| SEC-06 | 🟡 | *(découvert)* Modification d'un conteneur : identifiant et politique de redémarrage insérés sans validation dans la commande | revue `docker.update_container_settings` | Validation + échappement, tests d'injection | ✅ |
| SEC-04 | ⚪ | Base saine : TOFU, coffre Windows, listes blanches, journaux masqués (audit 2026-09) | — | — | ✅ |

### 3.6 Qualité du code

| ID | Sév. | Constat | Mesure | Recommandation | Statut |
|---|---|---|---|---|---|
| Q-01 | 🟠 | Pas d'intégration continue : rien ne vérifie automatiquement les contributions | — | GitHub Actions : lint, tests, audit des dépendances, construction | ✅ |
| Q-02 | 🟡 | Pas de `pyproject.toml` (métadonnées, configuration des outils) | — | `pyproject.toml` | ✅ |
| Q-03 | 🟡 | Couverture de tests 48 % | `pytest --cov` | Objectif ≥ 60 % sur le cœur (`qnap/`, `ssh_client`, `config`) | ✅ |
| Q-04 | ⚪ | `ruff` étendu : 376 remarques (dont 226 lignes longues), 17 imports non triés | `ruff --statistics` | Correction des remarques sûres, configuration partagée | ✅ |
| Q-06 | 🟠 | *(découvert)* Syntaxe réservée à Python 3.12 dans la reconstruction `docker run` : plantage à l'import sous 3.10/3.11 (versions annoncées) | `ruff` (cible py310) | Syntaxe compatible | ✅ |
| Q-05 | ⚪ | `mypy` : 86 erreurs de typage ; 6 fonctions de complexité D/E (`build_run_command` : 40) | `mypy`, `radon cc` | Suivi en dette technique (pas de refonte risquée avant publication) | ✅ Analysé |

### 3.7 Documentation

| ID | Sév. | Constat | Recommandation | Statut |
|---|---|---|---|---|
| DOC-01 | 🔴 | README rédigé pour l'auteur (sa configuration, son port SSH) | README public : présentation, installation, prérequis, captures | ✅ |
| DOC-02 | 🟠 | Pas de guide utilisateur | `docs/GUIDE.md` | ✅ |
| DOC-03 | 🟡 | Pas de guide de contribution ni de construction | `CONTRIBUTING.md`, `docs/DEVELOPMENT.md` | ✅ |
| DOC-04 | 🟡 | Pas de procédure de publication (signature, historique neuf, vérifications) | `docs/RELEASE.md` | ✅ |
| DOC-05 | ⚪ | Journal des modifications non normalisé et contenant des détails personnels | Format *Keep a Changelog*, anonymisé | ✅ |

### 3.8 Application iOS

| ID | Sév. | Constat | Recommandation | Statut |
|---|---|---|---|---|
| IOS-01 | 🔴 | Aucun manifeste de confidentialité alors que l'app utilise `UserDefaults` (« Required Reason API ») : rejet à la soumission | `PrivacyInfo.xcprivacy` (raison `CA92.1`, aucune collecte, aucun pistage) | ✅ |
| IOS-02 | 🟠 | Aucun libellé d'accessibilité (0 occurrence) sur les boutons-icônes | Libellés VoiceOver | ✅ |
| IOS-03 | 🟡 | Choix x86_64 du paquet Plex (cf. GEN-06) | Choix selon l'architecture | ✅ |
| IOS-05 | 🟠 | *(découvert)* L'**adresse IP du NAS de l'auteur** était la valeur par défaut d'un nouveau profil, et le port par défaut 801 | `ConnectionProfile.swift` | Hôte vide, port 22 | ✅ |
| IOS-06 | 🟠 | *(découvert)* `/share/CACHEDEV1_DATA` codé en dur (dépôt de paquets, stacks, analyse disque, assistant) et modèle « TS-264 » dans l'assistant | revue du code Swift | Chemins lus dans `smb.conf`, discours générique | ✅ |
| IOS-04 | ⚪ | Soumission App Store : compte développeur, signature, fiche — **actions de l'auteur** | Documenté dans `docs/RELEASE.md` | 📋 Documenté |

---

## 4. Plan de mise à niveau

1. **Conformité** : licence, composants tiers, distribution en dossier + installateur, ressource de version, confidentialité et consentement IA, anonymisation.
2. **Interface** : icônes natives, accueil, états vides, paramètres, À propos, mémorisation de la fenêtre, accessibilité, ton, fenêtre d'erreur.
3. **Généralisation** : chemins lus sur le NAS, architecture Plex, diagnostics.
4. **Qualité** : `pyproject.toml`, intégration continue, versions verrouillées, tests des analyseurs.
5. **Documentation** : README public, guide, contribution, publication, sécurité.
6. **iOS** : manifeste de confidentialité, accessibilité, architecture Plex.

## 5. Hors de portée (actions de l'auteur)

| Action | Pourquoi elle ne peut pas être faite ici |
|---|---|
| Choix définitif de la licence | Décision juridique de l'auteur (MIT proposée par défaut) |
| Signature de code Windows | Achat d'un certificat / abonnement au nom de l'auteur |
| Publication (GitHub, site) et historique Git neuf | Compte et décision de l'auteur — procédure fournie |
| Compte Apple Developer, signature et soumission iOS | Compte payant au nom de l'auteur |

---

## 6. Validation de la mise à niveau

| Contrôle | Avant | Après |
|---|---|---|
| Tests automatisés | 142 | **208**, tous réussis |
| Couverture du cœur (`qnap_toolbox/` hors interface) | 48 % | **63 %** (seuil bloquant 60 %) |
| `ruff` (configuration du projet) | 39 remarques dont 2 erreurs de syntaxe 3.10 | **0** |
| `bandit` (sévérité moyenne et plus) | 5 faux positifs non annotés | **0** (justifications en ligne) |
| `pip-audit` (versions de construction) | 3 vulnérabilités (urllib3) | **0** |
| Démarrage de l'exécutable (même auto-test) | 6,4 s | **4,4 s** |
| Taille installée / installateur | 66 Mo (fichier unique) | 115 Mo dossier · **38 Mo** installateur |
| Modules Qt non LGPL embarqués | Qt Virtual Keyboard (GPL) | **aucun** (contrôle bloquant) |
| Données personnelles dans les fichiers suivis | 26 occurrences | **0** (hors nom de l'éditeur) |
| Installateur | — | Installation sans droits admin, raccourci, entrée « Applications installées », auto-test de la version installée, désinstallation sans résidu : **validés** |
| Captures de l'interface | émojis, page vide au premier lancement | icônes natives, écran d'accueil, état « Non connecté » |
