# Publier une version

## Avant la toute première publication

1. **Licence** : le projet est sous licence MIT (`LICENSE`). Vérifiez que ce choix vous
   convient avant de publier ; le changer ensuite est plus difficile.
2. **Historique neuf** : l'historique Git de développement contient des détails de
   l'environnement de test de l'auteur (adresse IP, noms de compte, organisation des
   volumes). Publiez depuis un historique propre :
   ```bat
   git checkout --orphan publication
   git add -A
   git commit -m "QNAP-Toolbox 5.0.0"
   git remote add origin https://github.com/<propriétaire>/QNAP-Toolbox.git
   git push -u origin publication:main
   ```
   Vérifiez d'abord qu'aucun fichier personnel n'est suivi :
   `git grep -n -i -E "192\.168|mot de passe|password ="`.
3. **Dépôt des versions** : renseignez `UPDATE_REPO = "<propriétaire>/QNAP-Toolbox"` dans
   `qnap_toolbox/__init__.py` pour activer la recherche de nouvelles versions, et remplacez
   `OWNER` dans `pyproject.toml`.
4. **Signalements privés** : activez *Private vulnerability reporting* dans les réglages
   de sécurité du dépôt GitHub (référencé par `SECURITY.md`).
5. **Offre de sources LGPL** : `THIRD-PARTY-NOTICES.md` indique que l'éditeur fournit sur
   demande les sources de Qt for Python et de paramiko. Conservez une copie des archives
   sources des versions publiées (versions dans `requirements-lock.txt`).

## Signature de code (recommandée)

Sans signature, Windows SmartScreen affiche « Éditeur inconnu ». Options :

- **Azure Artifact Signing** (ex-Trusted Signing) : ~10 $/mois ; réservé aux
  organisations, et aux particuliers aux États-Unis et au Canada.
- **Certificat OV** d'une autorité reconnue (Sectigo, Certum…) : accessible aux
  particuliers européens ; Certum propose une offre « Open Source ».

Même signé, un nouvel exécutable acquiert sa réputation SmartScreen progressivement.
Signer l'installateur et `QNAP-Toolbox.exe` avec `signtool sign /fd SHA256 /tr <horodatage>`.

## À chaque version

1. Mettre à jour `__version__` (`qnap_toolbox/__init__.py`) et `CHANGELOG.md`.
2. `.venv\Scripts\pip-audit -r requirements-lock.txt` : aucune vulnérabilité.
3. `build_exe.bat` : l'auto-test doit afficher « OK ».
4. Tester l'installateur sur un Windows propre : installation, lancement, connexion,
   désinstallation.
5. Créer la version GitHub `v<version>` avec l'installateur, l'archive portable et
   `SHA256SUMS.txt` (l'intégration continue produit aussi ces fichiers).

## Application iOS

La soumission à l'App Store nécessite un compte Apple Developer (99 $/an), la signature
et une fiche (captures, description, politique de confidentialité). Le manifeste de
confidentialité requis (`PrivacyInfo.xcprivacy`) est fourni dans le projet iOS.
