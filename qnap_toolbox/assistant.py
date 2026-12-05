"""Assistant IA : Claude API (tool-use) sur les données du NAS, en lecture seule.

Les fonctions métier existantes (`qnap/*`) sont exposées comme outils que le
modèle appelle pour répondre. Aucun outil destructeur : l'assistant observe et
explique, il n'éteint ni ne supprime rien.
"""

import json
import shlex

from .qnap import diskusage, docker, qpkg, registry, security, smart, system

SYSTEM_PROMPT = """Tu es l'assistant intégré de QNAP-Toolbox, une application de gestion d'un NAS QNAP (QTS ou QuTS hero).
Tu aides l'utilisateur (francophone) à comprendre et diagnostiquer l'état de son serveur.

Règles :
- Réponds en français, de façon concise et concrète. Utilise le Markdown (listes, gras) si utile.
- Pour répondre à une question factuelle sur l'état du NAS, APPELLE les outils disponibles plutôt que de deviner.
- Tu es en lecture seule : tu ne peux pas redémarrer, supprimer ni modifier quoi que ce soit. Si l'utilisateur veut agir, explique-lui quel onglet/bouton de l'application utiliser.
- Les tailles sont en octets bruts dans les outils ; convertis-les en Go/To pour l'utilisateur.
- Si un outil renvoie une erreur, explique-la simplement et propose une piste."""

TOOLS = [
    {"name": "get_system_overview",
     "description": "Vue d'ensemble système : modèle, firmware, uptime, CPU, températures, RAM, charge.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_volumes",
     "description": "Volumes de stockage : taille, utilisé, libre, pourcentage d'occupation.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_listening_ports",
     "description": "Ports réseau en écoute et services associés.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "list_apps",
     "description": "Applications QPKG installées avec leur version et état (activé ou non).",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "list_containers",
     "description": "Conteneurs Docker (Container Station) : nom, image, état.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_container_stats",
     "description": "Consommation temps réel par conteneur : CPU, RAM, réseau, disque.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "check_container_updates",
     "description": "Vérifie quels conteneurs ont une image plus récente disponible dans leur registre. Peut prendre 30-60 s.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_disks_health",
     "description": "Santé des disques : modèle, capacité, température, statut S.M.A.R.T. par baie.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "analyze_disk_usage",
     "description": "Tailles des dossiers contenus dans un chemin donné (pour trouver ce qui remplit l'espace). Défaut : le volume principal.",
     "input_schema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Chemin à analyser (un volume monté sous /share/, voir les volumes de get_system_overview)"}}}},
    {"name": "security_audit",
     "description": "Lance un audit de sécurité (ports exposés, SSH, conteneurs à risque) et renvoie les constats et un score.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "run_readonly_command",
     "description": "Exécute une commande shell EN LECTURE SEULE sur le NAS pour un diagnostic ponctuel (ex: 'free -h', 'getsysinfo sysfan 1'). Les commandes modifiant le système sont refusées.",
     "input_schema": {"type": "object", "properties": {
         "command": {"type": "string", "description": "Commande shell en lecture seule"}},
         "required": ["command"]}},
]

# Outil shell de l'assistant : LISTE BLANCHE (audit SEC-06).
# L'ancienne liste noire était contournable (`/bin/rm`, `find -delete`, `eval`, `python -c`…),
# alors que l'assistant lit des données issues du NAS (noms de conteneurs, journaux)
# susceptibles de contenir des instructions injectées. Refus par défaut.
#
# Exclus volontairement : `env`, `xargs`, `awk` (lancent d'autres commandes : `env rm`,
# `awk 'BEGIN{system(…)}'`), `sed` (commande `w` d'écriture), `setsid`, `nice`…
# `printenv` est admis : l'environnement de la session SSH ne porte pas de secret ; les
# fichiers qui en portent (SENSITIVE_PATHS) sont refusés à toutes les commandes.
# Les binaires capables de MODIFIER le système selon leurs arguments (`ip link set`,
# `ifconfig eth0 down`, `hdparm --security-erase`, `nvme format`, `date -s`, `mount -o`)
# ne sont admis qu'avec des arguments de consultation (règles ci-dessous).
ALLOWED_BINARIES = frozenset({
    "cat", "head", "tail", "ls", "stat", "file", "wc", "grep", "egrep", "fgrep",
    "cut", "sort", "uniq", "tr", "column", "strings",
    "df", "du", "free", "uptime", "date", "uname", "hostname", "id", "whoami",
    "printenv", "nproc", "ps", "top", "netstat", "ss", "ip", "ifconfig",
    "route", "arp", "lsblk", "blkid", "mount", "getcfg", "getsysinfo",
    "qcli_storage", "nvme", "hdparm", "smartctl", "echo", "printf",
    "basename", "dirname", "readlink", "realpath", "find", "which",
})
_FORBIDDEN = (";", "&", "`", "$(", "${", ">", "<", "\n", "\r")
_FIND_FORBIDDEN = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint",
                   "-fprint0", "-fprintf", "-fls"}
# `ip` en liste blanche (audit SEC-24) : options de présentation, objets consultables,
# verbes d'affichage. `-batch`, `-force`, `set`, `add`, `flush`… sont refusés d'office.
_IP_OPTIONS = {"-4", "-6", "-s", "-stats", "-statistics", "-d", "-details", "-br", "-brief",
               "-o", "-oneline", "-h", "-human", "-human-readable", "-c", "-color"}
_IP_OBJECTS = {"addr", "address", "a", "link", "l", "route", "r", "neigh", "neighbor",
               "neighbour", "n", "rule", "ru", "maddr", "maddress", "m"}
_IP_SHOW = {"show", "list", "ls", "sh", "s", "lst"}
_IP_WRITE = {"set", "add", "del", "delete", "flush", "change", "replace", "append",
             "down", "up", "save", "restore", "exec", "attach", "detach", "get"}
# Chemins dont le contenu ne doit jamais partir vers un fournisseur d'IA (audit SEC-22) :
# secrets du système et des services. Vérifié sur chaque argument de chaque commande.
SENSITIVE_PATHS = ("/etc/shadow", "/etc/config/", "/etc/ssh/ssh_host", "/.ssh/", "/root/",
                   ".key", ".pem", ".p12", ".pfx", ".env", "docker-compose", "compose.y",
                   "known_hosts", "id_rsa", "id_ed25519", "id_ecdsa", "authorized_keys",
                   "secrets", "credentials", "/.qtb-backup/")
# Lecteurs de contenu : jamais sur un périphérique (`cat /dev/sda` lirait un disque entier)
_CONTENT_READERS = {"cat", "head", "tail", "strings", "file", "wc", "grep", "egrep", "fgrep",
                    "cut", "sort", "uniq", "tr", "column"}
_FOLLOW = {"-f", "-F", "--follow", "--follow=name", "--follow=descriptor", "--retry"}


def _only_flags(allowed: set[str]):
    """Validateur : uniquement les options listées (+ chemins de périphérique /dev/…)."""
    def check(args: list[str]) -> bool:
        return all(a in allowed or a.startswith("/dev/") for a in args)
    return check


def _ip_rule(args: list[str]) -> bool:
    rest = [a for a in args if not a.startswith("-")]
    if any(a.startswith("-") and a not in _IP_OPTIONS for a in args):
        return False
    if not rest or rest[0] not in _IP_OBJECTS:
        return False
    return not any(a in _IP_WRITE for a in rest[1:])


def _grep_rule(args: list[str]) -> bool:
    """Pas de parcours récursif : `grep -r PASSWORD /share` lirait tous les secrets."""
    for a in args:
        if a in ("--recursive", "--dereference-recursive"):
            return False
        if a.startswith("-") and not a.startswith("--") and ("r" in a or "R" in a):
            return False
    return True


_ARG_RULES = {
    "find": lambda args: not any(a in _FIND_FORBIDDEN for a in args),
    "ip": _ip_rule,
    "grep": _grep_rule, "egrep": _grep_rule, "fgrep": _grep_rule,
    "tail": lambda args: not any(a in _FOLLOW or a.startswith("--follow") for a in args),
    "ifconfig": lambda args: len(args) <= 1 or args == ["-a"],
    "route": _only_flags({"-n", "-e", "-v"}),
    "arp": _only_flags({"-a", "-n", "-e", "-v"}),
    "hostname": _only_flags({"-f", "-i", "-I", "-s", "-d", "-A"}),
    "date": lambda args: all(a.startswith("+") or a in {"-u", "-R", "-I"} for a in args),
    "mount": lambda args: not args or args in (["-l"], ["-v"]),
    "hdparm": _only_flags({"-I", "-i", "-C", "-g", "-B", "-W"}),
    "smartctl": _only_flags({"-a", "-i", "-H", "-A", "-x", "-c", "--scan", "--all",
                             "--info", "--health", "-d", "sat", "nvme", "ata", "auto",
                             "-l", "error", "selftest"}),
    "nvme": lambda args: bool(args) and args[0] in {"list", "smart-log", "id-ctrl",
                                                    "id-ns", "error-log"}
                                        and all(a.startswith(("/dev/", "-o", "json",
                                                              "normal", "-H"))
                                                for a in args[1:]),
    "qcli_storage": _only_flags({"-d"}),
    # Mode interactif interdit (bloquerait) et nombre d'itérations obligatoire : sans
    # `-n`, `top -b` ne se termine jamais (audit SEC-21).
    "top": lambda args: "-b" in args and any(a == "-n" or a.startswith("-n") for a in args),
}


def is_sensitive_path(token: str) -> bool:
    """Un argument désigne-t-il un secret (fichier de configuration, clé, compose…) ?"""
    low = token.lower()
    return any(marker in low for marker in SENSITIVE_PATHS)


def is_readonly_command(cmd: str) -> bool:
    """Chaque segment de pipeline doit démarrer par un binaire autorisé, sans
    redirection, chaînage ni substitution, avec des arguments de consultation, sans
    chemin sensible ni lecture de périphérique."""
    probe = cmd.replace("2>/dev/null", " ").replace("2>&1", " ")
    if not probe.strip() or any(bad in probe for bad in _FORBIDDEN):
        return False
    for segment in probe.split("|"):
        try:
            tokens = shlex.split(segment)
        except ValueError:                      # guillemets non fermés
            return False
        if not tokens:
            return False
        binary = tokens[0].rsplit("/", 1)[-1]
        if binary not in ALLOWED_BINARIES:
            return False
        args = tokens[1:]
        if any(is_sensitive_path(a) for a in args):
            return False
        if binary in _CONTENT_READERS and any(
                a.startswith("/dev/") and a != "/dev/null" for a in args):
            return False
        rule = _ARG_RULES.get(binary)
        if rule is not None and not rule(args):
            return False
    return True


COMMAND_TIMEOUT = 25        # secondes accordées à une commande de l'assistant sur le NAS


def _has_timeout(ssh) -> bool:
    """`timeout` (busybox/coreutils) est-il disponible sur le NAS ? Sondé une fois par
    session, mémorisé sur l'objet de connexion (vidé à chaque reconnexion)."""
    cache = getattr(ssh, "session_cache", None)
    if cache is None:
        cache = ssh.session_cache = {}
    if "has_timeout" not in cache:
        try:
            cache["has_timeout"] = ssh.run("command -v timeout", timeout=10).ok
        except Exception:
            cache["has_timeout"] = False
    return cache["has_timeout"]


def guarded_command(ssh, cmd: str) -> str:
    """Commande de l'assistant encadrée par `timeout` quand le NAS le propose : une
    commande qui traîne (`find /`, `du`) est tuée côté NAS, pas seulement abandonnée
    côté PC (audit SEC-21)."""
    if _has_timeout(ssh):
        return f"timeout {COMMAND_TIMEOUT} sh -c {shlex.quote(cmd)}"
    return cmd


def _truncate(obj, limit=6000) -> str:
    s = json.dumps(obj, ensure_ascii=False, default=str)
    return s if len(s) <= limit else s[:limit] + "…(tronqué)"


def _dispatch(ssh, name: str, args: dict) -> str:
    if name == "get_system_overview":
        return _truncate(system.get_overview(ssh))
    if name == "get_volumes":
        return _truncate(system.get_volumes(ssh))
    if name == "get_listening_ports":
        return _truncate(system.get_listening_ports(ssh))
    if name == "list_apps":
        return _truncate([{"name": a["name"], "version": a["version"],
                           "enabled": a["enabled"]} for a in qpkg.list_qpkgs(ssh)])
    if name == "list_containers":
        return _truncate([{"name": c["name"], "image": c["image"], "state": c["state"]}
                          for c in docker.list_containers(ssh)])
    if name == "get_container_stats":
        return _truncate(docker.docker_stats(ssh))
    if name == "check_container_updates":
        cts = docker.list_containers(ssh)
        digests = docker.get_image_digests(ssh, [c["image"] for c in cts])
        results = registry.check_many(
            (c["name"], c["image"], digests.get(c["image"], "")) for c in cts)
        return _truncate([{"name": c["name"], "image": c["image"],
                           "status": results[c["name"]]["status"]} for c in cts])
    if name == "get_disks_health":
        return _truncate(smart.list_disks(ssh))
    if name == "analyze_disk_usage":
        path = (args or {}).get("path") or diskusage.list_volumes_roots(ssh)[0]
        return _truncate(diskusage.scan(ssh, path))
    if name == "security_audit":
        return _truncate(security.run_audit(ssh))
    if name == "run_readonly_command":
        cmd = (args or {}).get("command", "")
        if not is_readonly_command(cmd):
            return json.dumps({"error": "Commande refusée : seules les commandes de lecture "
                               "sont autorisées (pas de redirection, de chaînage ni "
                               "d'écriture). Binaires acceptés : "
                               + ", ".join(sorted(ALLOWED_BINARIES))}, ensure_ascii=False)
        res = ssh.run(guarded_command(ssh, cmd), timeout=COMMAND_TIMEOUT + 5)
        output = (res.out or res.err)[:4000]
        if res.rc == 124:
            output += f"\n(commande interrompue après {COMMAND_TIMEOUT} s)"
        return _truncate({"rc": res.rc, "output": output})
    return json.dumps({"error": f"Outil inconnu : {name}"})


def _brief(name: str, args: dict) -> str:
    if name == "run_readonly_command":
        return f"$ {(args or {}).get('command', '')}"
    if name == "analyze_disk_usage" and args.get("path"):
        return f"{name}({args['path']})"
    return name


# Coût de la conversation (audit PERF-24) : l'historique est borné à MAX_TURNS questions,
# et les résultats d'outils des tours anciens sont remplacés par une mention courte.
MAX_TURNS = 12
RECENT_TURNS = 2          # tours dont les résultats d'outils sont conservés intégralement
OMITTED = "(résultat d'un tour antérieur, omis pour alléger la conversation)"


class BaseAssistant:
    """Conversation multi-tours. À piloter depuis un worker (thread)."""

    provider = "base"

    def __init__(self, config, ssh):
        self.config = config
        self.ssh = ssh
        self.messages = []  # historique au format natif du fournisseur

    def reset(self):
        self.messages = []

    def send(self, user_text: str, on_text, on_tool, max_iters: int = 8):
        raise NotImplementedError

    # ---- Fenêtre glissante ----
    def _is_question(self, message) -> bool:
        """Le message est-il une question de l'utilisateur (début d'un tour) ?"""
        raise NotImplementedError

    def _compact(self, message):
        """Version allégée d'un message ancien (résultats d'outils omis)."""
        return message

    def trim_history(self):
        """Ne garde que les MAX_TURNS derniers tours ; allège les résultats d'outils des
        tours antérieurs aux RECENT_TURNS plus récents. Les paires appel / résultat d'outil
        restent intactes : on coupe toujours au début d'un tour."""
        starts = [i for i, m in enumerate(self.messages) if self._is_question(m)]
        if len(starts) > MAX_TURNS:
            offset = starts[-MAX_TURNS]
            self.messages = self.messages[offset:]
            starts = [s - offset for s in starts[-MAX_TURNS:]]
        if len(starts) > RECENT_TURNS:
            cutoff = starts[-RECENT_TURNS]
            self.messages = [self._compact(m) if i < cutoff else m
                             for i, m in enumerate(self.messages)]


class ClaudeAssistant(BaseAssistant):
    """Backend Anthropic (Claude) via tool-use.

    Mise en cache du préfixe (audit PERF-24) : le prompt système et la liste d'outils,
    stables, portent un `cache_control` ; seuls les messages varient d'un appel à l'autre.
    """

    provider = "claude"
    _SYSTEM = [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}]
    _TOOLS = TOOLS[:-1] + [{**TOOLS[-1], "cache_control": {"type": "ephemeral"}}]

    def __init__(self, config, ssh):
        super().__init__(config, ssh)
        self._client = None

    def _is_question(self, message) -> bool:
        return message.get("role") == "user" and isinstance(message.get("content"), str)

    def _compact(self, message):
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, list):
            return message
        blocks = [{**b, "content": OMITTED} if b.get("type") == "tool_result" else b
                  for b in content]
        return {**message, "content": blocks}

    def _client_ok(self):
        import anthropic
        if self._client is None:
            key = self.config.get_api_key("claude")
            if not key:
                raise RuntimeError("Aucune clé API Anthropic configurée. "
                                   "Renseignez-la via le bouton « Clé API ».")
            self._client = anthropic.Anthropic(api_key=key)
        return self._client

    def send(self, user_text, on_text, on_tool, max_iters=8):
        client = self._client_ok()
        model = self.config.get("assistant_model", "claude-haiku-5-5")
        self.messages.append({"role": "user", "content": user_text})
        self.trim_history()

        for _ in range(max_iters):
            resp = client.messages.create(
                model=model, max_tokens=2048, system=self._SYSTEM,
                tools=self._TOOLS, messages=self.messages)
            self.messages.append({"role": "assistant", "content": resp.content})

            for block in resp.content:
                if block.type == "text" and block.text.strip():
                    on_text(block.text)
            if resp.stop_reason != "tool_use":
                return

            results = []
            for block in resp.content:
                if block.type != "tool_use":
                    continue
                on_tool(_brief(block.name, block.input or {}))
                try:
                    result = _dispatch(self.ssh, block.name, block.input or {})
                except Exception as e:
                    result = json.dumps({"error": str(e)})
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": result})
            self.messages.append({"role": "user", "content": results})

        on_text("_(Limite d'étapes atteinte — reformulez ou précisez votre demande.)_")


def _gemini_declarations():
    """Convertit TOOLS (format Anthropic) en déclarations de fonctions Gemini."""
    decls = []
    for t in TOOLS:
        decl = {"name": t["name"], "description": t["description"]}
        schema = t.get("input_schema") or {}
        # Gemini refuse un objet sans propriétés : on omet 'parameters' si vide
        if schema.get("properties"):
            decl["parameters"] = schema
        decls.append(decl)
    return decls


class GeminiAssistant(BaseAssistant):
    """Backend Google Gemini (AI Studio) via function calling."""

    provider = "gemini"

    def __init__(self, config, ssh):
        super().__init__(config, ssh)
        self._client = None

    def _is_question(self, message) -> bool:
        parts = getattr(message, "parts", None) or []
        return (getattr(message, "role", "") == "user" and len(parts) == 1
                and bool(getattr(parts[0], "text", None)))

    def _compact(self, message):
        from google.genai import types
        parts = getattr(message, "parts", None) or []
        if getattr(message, "role", "") != "user" or not any(
                getattr(p, "function_response", None) for p in parts):
            return message
        new_parts = []
        for p in parts:
            fr = getattr(p, "function_response", None)
            if fr is None:
                new_parts.append(p)
                continue
            kwargs = {"name": fr.name, "response": {"result": OMITTED}}
            if getattr(fr, "id", None):
                kwargs["id"] = fr.id
            new_parts.append(types.Part.from_function_response(**kwargs))
        return types.Content(role="user", parts=new_parts)

    def _client_ok(self):
        from google import genai
        if self._client is None:
            key = self.config.get_api_key("gemini")
            if not key:
                raise RuntimeError("Aucune clé API Gemini configurée. "
                                   "Renseignez-la via le bouton « Clé API ».")
            self._client = genai.Client(api_key=key)
        return self._client

    def send(self, user_text, on_text, on_tool, max_iters=8):
        from google.genai import types
        client = self._client_ok()
        model = self.config.get("gemini_model", "gemini-2.5-flash")
        cfg = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(function_declarations=_gemini_declarations())])

        self.messages.append(types.Content(
            role="user", parts=[types.Part(text=user_text)]))
        self.trim_history()

        for _ in range(max_iters):
            resp = client.models.generate_content(
                model=model, contents=self.messages, config=cfg)
            if not resp.candidates:
                on_text("_(Réponse vide — possible filtre de sécurité côté Gemini.)_")
                return
            content = resp.candidates[0].content
            self.messages.append(content)

            calls = []
            for part in (content.parts or []):
                if getattr(part, "text", None):
                    on_text(part.text)
                if getattr(part, "function_call", None):
                    calls.append(part.function_call)
            if not calls:
                return

            resp_parts = []
            for fc in calls:
                args = dict(fc.args) if fc.args else {}
                on_tool(_brief(fc.name, args))
                try:
                    result = _dispatch(self.ssh, fc.name, args)
                except Exception as e:
                    result = json.dumps({"error": str(e)})
                kwargs = {"name": fc.name, "response": {"result": result}}
                if getattr(fc, "id", None):
                    kwargs["id"] = fc.id
                resp_parts.append(types.Part.from_function_response(**kwargs))
            self.messages.append(types.Content(role="user", parts=resp_parts))

        on_text("_(Limite d'étapes atteinte — reformulez ou précisez votre demande.)_")


def make_assistant(config, ssh) -> BaseAssistant:
    provider = config.get("assistant_provider", "claude")
    if provider == "gemini":
        return GeminiAssistant(config, ssh)
    return ClaudeAssistant(config, ssh)
