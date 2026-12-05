# Contribuer

Merci de votre intérêt ! Les contributions (corrections, compatibilité avec d'autres
modèles de NAS, traductions, documentation) sont bienvenues.

## Avant de commencer

- Pour un changement important, ouvrez d'abord un ticket pour en discuter.
- Pour une vulnérabilité, suivez [SECURITY.md](SECURITY.md) (signalement privé).

## Mise en place

Voir [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Règles

- **Tests** : toute logique nouvelle (analyse d'une sortie QTS, commande construite,
  garde-fou) est accompagnée d'un test dans `tests/`, sans NAS réel (voir `FakeSSH` dans
  `tests/conftest.py`).
- **Sécurité** : toute valeur insérée dans une commande shell est échappée
  (`shlex.quote`) ; jamais de commande exécutée en root à partir d'une entrée non validée.
- **Interface** : textes en français, vouvoiement ; icônes via `qnap_toolbox/ui/icons.py`.
- **Qualité** : `ruff check` et `pytest` doivent passer (l'intégration continue les exécute).
- **Commits** : un sujet clair à l'impératif, en français.

## Compatibilité NAS

Les commandes QTS varient selon les modèles et versions. Si une page affiche des données
vides, le rapport **Diagnostics** de l'application permet d'adapter les analyseurs :
joignez-le à votre ticket (il ne contient ni mot de passe ni clé).
