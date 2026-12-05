"""Écrit requirements-lock.txt : versions exactes des dépendances d'exécution
(fermeture de requirements.txt), pour des constructions reproductibles.
Usage : python scripts/lock_requirements.py  (après une mise à jour volontaire)"""

from pathlib import Path

from gen_notices import ROOT, runtime_closure

lines = ["# Généré par scripts/lock_requirements.py — ne pas modifier à la main.",
         "# Versions exactes utilisées pour construire les versions publiées."]
lines += sorted(f"{d.metadata['Name']}=={d.version}" for d in runtime_closure())
(Path(ROOT) / "requirements-lock.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"{len(lines) - 2} dépendances verrouillées")
