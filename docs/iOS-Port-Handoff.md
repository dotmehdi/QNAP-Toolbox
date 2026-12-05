# QNAP-Tool → Portage iOS — Document de passation

> **But de ce document** : permettre à un nouveau chat de démarrer le développement d'une
> **application iOS** de QNAP-Tool sans redécouvrir tout le savoir accumulé sur le desktop.
> À lire en premier dans le projet iOS. Tout ce qui suit a été **vérifié en réel** sur un NAS
> de test (sauf mention contraire).

> **Statut (octobre 2026)** : portage **réalisé** — app iOS dans `ios/` (dépôt distinct,
> IPA non signée produite par GitHub Actions). Desktop en **v5.0**.
> Les correctifs de l'[audit 2026-09](AUDIT-2026-09.md) sont appliqués des deux côtés
> (garde-fou de relocalisation préventif, intégrité Plex, API Docker, centre de tâches,
> reconnexion automatique). Ce document reste la référence du savoir métier QTS.

L'app desktop existante (Python + PySide6, v4.0) reste la **référence fonctionnelle**. Le code
Python n'est pas réutilisable tel quel en iOS (Swift), mais **tout le savoir métier l'est** :
commandes SSH exactes, pièges du firmware, endpoints, et logique non-SSH (API plex.tv,
comparaison de digests OCI, Wake-on-LAN).

---

## 1. Le NAS de référence (configuration type vérifiée)

| Élément | Valeur |
|---|---|
| Matériel | NAS QNAP x86_64 (Celeron), QTS **5.2**, noyau 5.10-qnap ; NVMe M.2 + disques SATA |
| SSH | Port configurable (souvent **différent de 22**), compte **non-root** du groupe administrators |
| sudo | **Disponible et nécessaire** pour beaucoup de lectures (voir §4). Mot de passe transmis par stdin : `sudo -S -k -p '' sh -c '<cmd>'` |
| Volumes | Plusieurs volumes `/share/CACHEDEVn_DATA` (ou `/share/ZFS…_DATA` sur QuTS hero) ; une application peut être installée sur un autre volume que le volume par défaut |
| Docker | Container Station. Binaire : `/share/<volume>/.qpkg/container-station/bin/docker`, compose v2 (`docker compose`) |
| Stacks compose | Partage `Container` : `getcfg Container path -f /etc/config/smb.conf` |
| Cache App Center | `/home/httpd/RSS/rssdoc/qpkgcenter_eng.xml` |

---

## 2. Décision d'architecture #1 (à trancher en début de projet iOS)

Comment l'app iOS parle-t-elle au NAS ? Trois options :

### A. SSH direct depuis Swift
Bibliothèque : **[Citadel](https://github.com/orlandos-nl/Citadel)** (pur Swift, basé sur SwiftNIO SSH) ou NMSSH/libssh2.
- ➕ Réutilise **directement** tout le catalogue de commandes du §5.
- ➖ SSH depuis un mobile : connexion à gérer finement, `sudo` par stdin, timeouts longs (docker ps ~20-30 s, install QPKG ~5-10 min), et **iOS coupe les tâches réseau en arrière-plan** (pas de connexion SSH persistante en tâche de fond).

### B. Backend compagnon en conteneur SUR le NAS ⭐ (recommandé)
Un petit service (FastAPI/Python ou Node) **déployé en conteneur Container Station**, qui exécute
les commandes **localement** (il est déjà sur le NAS → pas besoin de SSH) et expose une **API REST/HTTPS**.
L'app iOS ne fait que des appels HTTPS.
- ➕ Cohérent avec le profil de l'utilisateur (homelab Docker, il construit déjà des serveurs MCP/API).
- ➕ **Réutilise la logique Python `qnap/*` quasi telle quelle** : il suffit de remplacer la couche
  `ssh.run(cmd)` par un `subprocess.run(cmd)` local (même commandes, même parsing).
- ➕ Découple l'app du réseau local ; accès distant via **myQNAPcloud** / reverse proxy ; sert aussi
  une future app Android/web ; permet des **notifications push** (le backend surveille et pousse).
- ➖ Un composant à déployer/maintenir sur le NAS (mais l'app peut fournir sa propre image + compose,
  cf. la « Console de déploiement » déjà existante).

### C. Hybride
API QTS officielle (`/cgi-bin/authLogin.cgi` pour l'auth, puis endpoints CGI) pour ce qu'elle couvre,
+ conteneur pour le reste. Plus fragile (endpoints QTS non documentés/instables).

**Recommandation : option B.** Elle transforme le code Python existant en backend réutilisable et
règle proprement l'accès distant + l'arrière-plan. Garder l'option A en tête pour un MVP rapide si on
veut éviter tout déploiement au départ.

> Note : quel que soit le choix, l'**assistant IA** (Claude/Gemini) peut appeler l'API du fournisseur
> **directement depuis iOS** (URLSession), exactement comme le desktop le fait depuis le PC.

---

## 2 bis. Cible plateforme & design : iOS 26 / iOS 27 (exigence produit — tranchée)

> **Décision utilisateur (juillet 2026)** : l'app est développée **en priorité pour iOS 26 et iOS 27**,
> avec les codes UI qui caractérisent ces versions (design **Liquid Glass**). Pas de support des
> versions antérieures.

### Cibles techniques
- **Deployment target : iOS 26.0 minimum** ; build avec **Xcode 27 / SDK iOS 27**.
- **SwiftUI exclusivement** (pas d'UIKit sauf impossibilité) : les apps SwiftUI adoptent Liquid Glass
  automatiquement et suivent gratuitement les évolutions du design (dont le slider d'intensité d'iOS 27).
- ⚠ **Liquid Glass est obligatoire sous iOS 27** : en compilant avec le SDK iOS 27, la clé
  d'opt-out `UIDesignRequiresCompatibility` est **ignorée** (échéance App Store annoncée : avril 2027).
  Aucune raison de la poser pour un projet neuf — partir 100 % Liquid Glass dès le départ.

### Codes UI iOS 26 (socle Liquid Glass)
- Matériau verre : `.glassEffect()` sur les vues custom, regroupées dans un `GlassEffectContainer`
  (fusion/morphing des formes de verre). Boutons : `.buttonStyle(.glass)` / `.glassProminent`.
- Barres système translucides : `TabView` et toolbars Liquid Glass natives, tab bar qui se réduit au
  scroll, barre de recherche en bas de l'écran (`.searchable` repositionné).
- Icône de l'app au format **Icon Composer** (calques verre, modes clair/sombre/teinté/clair-verre).

### Codes UI iOS 27 (à exploiter dès la Phase 1)
- **Slider d'intensité Liquid Glass système** (clair ↔ opaque) : automatique en SwiftUI — ne jamais
  figer d'opacité en dur, toujours passer par les matériaux système.
- Toolbars : `.toolbarMinimizeBehavior(.onScrollDown, for: .navigationBar)`, `ToolbarOverflowMenu`
  (actions secondaires), `.visibilityPriority(.high)` (éléments à garder visibles sur petits écrans).
- `Tab(role: .prominent)` pour l'onglet mis en avant (ex. **Tableau de bord**).
- `.swipeActions` généralisés à toute vue scrollable (avec `.swipeActionsContainer()`) → actions
  start/stop/restart directement sur les lignes de conteneurs/QPKG.
- `.reorderable()` / `.reorderContainer()` → réordonner les cartes du tableau de bord.
- `.confirmationDialog(item:)` / `.alert(item:)` (liaison par item) → confirmations d'actions
  destructives (extinction NAS, suppression conteneur).
- `AsyncImage` avec cache HTTP automatique (+ `.asyncImageURLSession()`) → icônes d'apps du
  catalogue App Center / logos de conteneurs.
- `@State` avec init lazy pour classes `@Observable` → view-models.

### Correspondance écrans → composants
- **Tableau de bord** : cartes `glassEffect` dans un `GlassEffectContainer`, jauges **Swift Charts**.
- **Moniteur / stats conteneurs** : Swift Charts temps réel (CPU/RAM/réseau/températures).
- **Listes** (conteneurs, QPKG, disques) : `List` + swipe actions + pull-to-refresh.
- **Assistant IA** : conversation SwiftUI, saisie dans une barre Liquid Glass flottante.
- Secrets : Keychain + **Face ID** (cf. §7) ; long-running (install QPKG 5-10 min) : live activity
  ou notification locale de fin plutôt qu'un spinner bloquant.

---

## 3. Inventaire fonctionnel à porter (app desktop v3.2)

14 écrans. Priorité suggérée entre crochets.

1. **Connexion** [P1] — host/port/user/mot de passe ou clé, connexion auto, stockage sécurisé.
2. **Tableau de bord** [P1] — modèle, firmware, uptime, températures, RAM, charge, volumes (%), partages, ports/services.
3. **Moniteur temps réel** [P2] — graphes CPU/RAM/réseau/températures.
4. **Applications QPKG** [P3] — liste, start/stop/enable, MAJ App Center, installation par fichier.
5. **Plex** [P2] — version, état, MAJ auto (voir §5 : le piège `-A`).
6. **Conteneurs Docker** [P1] — liste, start/stop/pause, logs, inspect, **détecteur de MAJ** (digests), édition, suppression, MAJ (pull+recréation).
7. **Ressources conteneurs** [P2] — `docker stats` temps réel.
8. **Déploiement** [P3] — `docker run`/compose + catalogue d'apps.
9. **Santé des disques** [P2] — température/statut/SMART par baie.
10. **Espace disque** [P2] — treemap `du`, corbeilles.
11. **Audit sécurité** [P3] — score + constats.
12. **Export config (IaC)** [P3] — sauvegarde des conteneurs.
13. **Assistant IA** [P2] — chat Claude/Gemini + tool-use lecture seule.
14. **Alimentation** [P1] — extinction/redémarrage, **Wake-on-LAN**.

---

## 4. Privilèges : ce qui exige root/sudo

En compte non-root (cas de l'utilisateur), ces lectures/actions **renvoient vide ou échouent** sans sudo :
- Températures : `getsysinfo cputmp/systmp/hdtmp`, ventilateur `getsysinfo sysfan 1`.
- Disques : `getsysinfo hdsmart/hdtmp`, `nvme smart-log`, `hdparm -I`.
- Réseau : `netstat -tulnp` (les **noms de processus** exigent root ; les ports seuls non).
- Analyse disque : `du` en root pour des tailles exactes (droits de traversée).
- Actions : `/sbin/poweroff`, `/sbin/reboot`, `qpkg_service`, `qpkg_cli`, actions QPKG.

**Repli sans root** utile : température CPU via `cat /sys/class/hwmon/hwmon0/temp1_input` (÷1000, lisible non-root).
`qcli_storage -d` (mapping baies↔devices) fonctionne **sans** root.

---

## 5. Catalogue des commandes & pièges (le trésor)

> Toutes vérifiées sur le NAS de test en QTS 5.2.9. Les commandes marquées 🔐 exigent root/sudo.

### Système
- Modèle : `getsysinfo model` → `NAS de test`
- Firmware : `getcfg System Version` (`5.2.9`), `getcfg System 'Build Number'`
- Uptime : `cat /proc/uptime` ; noyau : `uname -r` ; hostname : `/bin/hostname`
- 🔐 CPU temp : `getsysinfo cputmp` (sinon vide → repli hwmon) · 🔐 Sys temp : `getsysinfo systmp` · 🔐 Ventilo : `getsysinfo sysfan 1`
- RAM : `/proc/meminfo` (MemTotal, MemAvailable) · Charge : `/proc/loadavg` · CPU % : delta de la 1ʳᵉ ligne de `/proc/stat` · Réseau : `/proc/net/dev`

### Volumes / partages / réseau
- Volumes : `df -kP` — ⚠ **QTS replie les longs noms de périphériques sur 2 lignes** (le parseur doit rejoindre la ligne « device seul » avec la suivante). Filtrer `tmpfs/none/devtmpfs/cgroup_root` et les montages internes `/share/external/.nd|.cm`.
- Partages : `cat /etc/config/smb.conf` (sections INI ; ignorer `global/printers/homes` ; champs `path`, `comment`, `browsable`).
- 🔐 Ports : `netstat -tulnp` (noms de process = root). Bind `0.0.0.0`/`::` = exposé.
- Interfaces : `ip -o link show` + `ip -o -4 addr show` ; masquer `docker/veth/br-/lxd/bond/dummy/tap/tun/lo`. La MAC sert au Wake-on-LAN.

### Disques / SMART
- `getsysinfo hdnum` (= **4**, inclut déjà les M.2) · 🔐 `getsysinfo hdmodel N` / `hdtmp N` / `hdstatus N` / `hdsmart N`
- NVMe listés dans `/sys/block` (`nvme0n1`, `nvme1n1`) — **dédupliquer** avec `hdnum` par modèle pour ne pas compter double.
- ⚠ **`smartctl` est ABSENT** sur ce NAS. Rapport détaillé : `qcli_storage -d` (sans root), 🔐 `nvme smart-log /dev/nvme0`, 🔐 `hdparm -I /dev/sda`.

### QPKG (applications)
- Liste : `cat /etc/config/qpkg.conf` (INI ; sections = apps ; `Version/Enable/Install_Path/Shell/Display_Name`).
- 🔐 Actions : `qpkg_service {start|stop|restart|enable|disable} "<Nom>"` (⚠ **positionnel**, pas `-n`).
- 🔐 **Install / MAJ d'un QPKG tiers (Plex, etc.) — LE PIÈGE MAJEUR** :
  `qpkg_cli -m "<chemin>" -A -K`
  - **`-A` (--ignore_cert) est OBLIGATOIRE** : les QPKG tiers ne sont pas signés par QNAP
    (`cs_qpkg_verify_v2.sh` renvoie `-2:-2`). **Sans `-A`, qpkgd abandonne l'install SILENCIEUSEMENT**
    à l'étape `check_require_in_xml` — aucune erreur, la version ne change pas.
  - **`-K` (--keep)** conserve le fichier (l'install en a besoin).
  - ⚠ **Asynchrone ET LENT (~5-10 min)** : ne PAS supprimer le `.qpkg` avant la fin ; **attendre que la
    version dans `qpkg.conf` change** (timeout 15 min). Statut : `qpkg_cli -s <Nom> --output 2` (JSON). File : `qpkg_cli -l`.
- 🔐 Désinstallation : `qpkg_cli --remove "<Nom>"`.
- MAJ App Center : parser `/home/httpd/RSS/rssdoc/qpkgcenter_eng.xml` (`internalname`/`version`) vs versions installées.

### Plex
- Version QPKG : `getcfg PlexMediaServer Version -f /etc/config/qpkg.conf` · installé sur `/share/CACHEDEV2_DATA/.qpkg/PlexMediaServer`.
- Version serveur : `curl -sk http://127.0.0.1:32400/identity` → attribut `version="…"` ⚠ (attention : le prologue `<?xml version="1.0">` matche aussi un regex naïf — prendre la 2ᵉ occurrence).
- Process : `ps ww | grep "[P]lex Media Server"` (⚠ **`pgrep` est ABSENT** sur QTS).
- Dernière version (côté client, pas le NAS) : API **`https://plex.tv/api/downloads/5.json`** → clé `nas` → entrée QNAP → release **x86_64** `.qpkg` (champs `url`, **`checksum` = SHA-1**). Télécharger sur le device, **vérifier le SHA-1**, puis téléverser (SFTP) et installer via la commande ci-dessus.
- ⛔ **Piège majeur (incident Plex)** : `qpkg_cli -m` installe toujours sur `defVolMP`
  (`getcfg SHARE_DEF defVolMP -f /etc/config/def_share.info` → `/share/CACHEDEV1_DATA`). Plex et 12 autres
  apps sont sur **CACHEDEV2** : une installation manuelle les réinstallerait à neuf. **Bloquer avant** si
  `Install_Path` n'est pas sous `defVolMP`.
  ✅ **Solution validée (oct. 2026)** : l'en-tête QDK du `.qpkg` installe dans `$QINSTALL_PATH/<Nom>`
  (à défaut : volume du partage Public, lui aussi sur CACHEDEV1). Lancer en root
  `QINSTALL_PATH=/share/CACHEDEV2_DATA/.qpkg sh ./PlexMediaServer-x.qpkg` = mise à jour **en place**
  (`qinstall.sh` détecte l'existant, `Library/` absente du paquet et de `.list`). Code retour toujours 10 :
  vérifier ensuite `Install_Path`, `Version` et `/identity` (machineIdentifier). Cf. `plex.update_in_place`.

### Docker / Container Station
- Binaire : `command -v docker || ls /share/*/.qpkg/container-station/bin/docker`.
- ⚠ **`docker ps` est LENT (~20-30 s)** → utiliser l'**API Docker Engine** : socket `/var/run/docker.sock`
  (`srw-rw---- admin:administrators`, API 1.46, Engine 27.1.2-qnap8), accessible **sans root** :
  `curl -s --unix-socket /var/run/docker.sock http://localhost/containers/json?all=1` → **0,05 s** (mesuré).
  Aussi `/images/json` (digests `RepoDigests` en un appel), `/containers/<id>/json` (inspect), `/_ping` (→ `OK`).
  Repli CLI : `docker ps -a --no-trunc --format '{{json .}}'` (timeouts ≥ 180 s).
- Stats : `docker stats --no-stream --format '{{json .}}'` (2,6 s).
- Santé : le champ `Status` contient `(healthy)`, `(unhealthy)` ou `(health: starting)`.
- **Détecteur de MAJ (portable, non-SSH côté registre)** : comparer le digest **local** de l'image
  (`docker image inspect <img> --format '{{index .RepoDigests 0}}'` → sha de l'index) au digest **distant**
  du tag via le flux **Bearer OCI/registry v2** (HEAD `…/v2/<repo>/manifests/<tag>` avec Accept manifest-list →
  en-tête `Docker-Content-Digest`). Registres gérés : Docker Hub (⚠ mapper `docker.io`→`registry-1.docker.io`),
  GHCR, lscr, quay. **Ces requêtes partent du client**, pas du NAS. Cf. `qnap_toolbox/qnap/registry.py` (logique
  pure HTTP, transposable en Swift URLSession).
- Actions : `docker {start|stop|restart|pause|unpause|rm} <id>`, `docker logs`, `docker inspect`.
- MAJ conteneur : `docker pull` + recréation (`docker compose up -d` si projet compose détecté via labels
  `com.docker.compose.*`, sinon reconstruire un `docker run` depuis `docker inspect` ; garder l'ancien en
  sauvegarde et rollback si échec). Cf. `qnap_toolbox/qnap/docker.py` (`build_run_command`, `update_container`).
- Export IaC : reconstruire les `docker run` + récupérer les `docker-compose.yml` d'origine.

### Espace disque
- ⚠ **`du -d 1` NE FONCTIONNE PAS** (busybox/GNU selon le PATH sudo, renvoie vide). Utiliser :
  🔐 `du -sk "<dir>"/* "<dir>"/.[!.]*` (visibles + cachés ; ~15-20 s pour scanner 10 To). Sous-dossiers (pour le
  drill-down) : `find "<dir>" -maxdepth 1 -mindepth 1 -type d`.
- Corbeilles : 🔐 `du -sk /share/*/@Recycle` ; vider = supprimer le contenu (root).

### Sécurité (audit)
- `sshd_config` lisible : `/etc/ssh/sshd_config` (world-readable) → `PermitRootLogin`, `PasswordAuthentication`.
- Ports sensibles exposés sur `0.0.0.0`/`::` (SSH, SMB, Docker API 2376, admin 8080…).
- Conteneurs : `docker inspect` → `HostConfig.Privileged`, `Config.User` (vide/0/root = alerte), `PortBindings` (HostIp vide = 0.0.0.0).

### Alimentation
- 🔐 `/sbin/poweroff`, `/sbin/reboot`.
- **Wake-on-LAN** : paquet magique UDP envoyé **depuis le client** (broadcast, ports 9 et 7), MAC du NAS
  détectée à la première connexion. Logique triviale, transposable en Swift (`Network`/BSD sockets).
  À activer sur le NAS : Panneau de config → Système → Matériel → Wake-on-LAN.

---

## 6. Briques réutilisables non-SSH (à retranscrire en Swift)

- **API plex.tv** (`plex.tv/api/downloads/5.json`) — dernière version + URL du `.qpkg` QNAP x86_64.
- **Comparaison de digests OCI** (registre Docker) — flux Bearer générique, cf. `qnap_toolbox/qnap/registry.py`.
- **Wake-on-LAN** — construction du paquet magique.
- **API assistant IA** — Anthropic (`claude-haiku-4-5`) et Google Gemini (`gemini-2.5-flash`), tool-use en
  **lecture seule** sur des « outils » qui mappent les commandes ci-dessus. Clés API par fournisseur.

---

## 7. Sécurité & identifiants (iOS)

- Stocker identifiants SSH / token API / clés IA dans le **Keychain iOS** (idéalement adossé au Secure Enclave),
  jamais en clair. Équivalent du coffre Windows (`keyring`) utilisé sur desktop.
- Option B : privilégier **token API + HTTPS** (le mot de passe SSH ne quitte jamais le NAS).
- Biométrie (Face ID / Touch ID) pour déverrouiller l'accès aux secrets = bonus naturel sur mobile.

---

## 8. Plan par phases suggéré

- **Phase 0** — Trancher l'architecture (A SSH direct vs B backend conteneur). Si B : squelette FastAPI +
  image Docker + auth par token, réutilisant `qnap/*` avec une couche d'exécution locale.
- **Phase 1** — Connexion/auth + Tableau de bord + Alimentation/WoL (le socle « je vois mon NAS »).
- **Phase 2** — Conteneurs (liste/actions/stats/MAJ) — cœur homelab de l'utilisateur.
- **Phase 3** — Plex, QPKG, Disques, Espace disque, Moniteur.
- **Phase 4** — Assistant IA (appel direct Claude/Gemini depuis iOS).
- **Phase 5** — Audit sécurité, Export IaC, **notifications push** (surveillance côté backend → push).

---

## 9. Fichiers de référence dans le repo Python

Le code desktop reste la source de vérité pour le comportement exact :

| Domaine | Fichier |
|---|---|
| Client SSH (sudo, timeouts, stream) | `qnap_toolbox/ssh_client.py` |
| Système / volumes / réseau / stats | `qnap_toolbox/qnap/system.py` |
| QPKG (install `-A -K`, attente async) | `qnap_toolbox/qnap/qpkg.py` |
| Plex (API plex.tv, identity) | `qnap_toolbox/qnap/plex.py` |
| Docker (stats, MAJ, IaC, run reconstruit) | `qnap_toolbox/qnap/docker.py` |
| Détecteur MAJ registre (digests OCI) | `qnap_toolbox/qnap/registry.py` |
| Disques / SMART | `qnap_toolbox/qnap/smart.py` |
| Espace disque (`du -sk`) | `qnap_toolbox/qnap/diskusage.py` |
| Audit sécurité | `qnap_toolbox/qnap/security.py` |
| Assistant IA multi-fournisseurs | `qnap_toolbox/assistant.py` |

> Pour transposer proprement en backend (option B), la plupart de ces modules prennent un objet « ssh »
> avec `.run(cmd)` / `.run_root(cmd)` : il suffit de fournir une implémentation qui exécute en local
> (`subprocess`) au lieu de SSH, et 90 % du code reste valable.
