# Politique de sécurité

## Versions maintenues

Seule la dernière version publiée reçoit des correctifs de sécurité.

## Signaler une vulnérabilité

Merci de **ne pas ouvrir de ticket public**. Utilisez le signalement privé du dépôt
(onglet *Security ▸ Report a vulnerability* sur GitHub), en indiquant :

- la version de QNAP-Toolbox et de Windows ;
- la description du problème et son impact ;
- les étapes pour le reproduire.

Vous recevrez un accusé de réception sous 7 jours. Un correctif est publié dès que
possible ; votre contribution est mentionnée dans le journal des modifications si vous
le souhaitez.

## Modèle de sécurité

| Sujet | Mesure |
|---|---|
| Identité du NAS | Confiance au premier contact (TOFU) : clé mémorisée, toute clé différente bloque la connexion |
| Secrets | Gestionnaire d'identifiants Windows uniquement ; jamais sur disque en clair ; masqués dans les journaux |
| Droits root | `sudo -S` avec mot de passe par l'entrée standard, jamais en argument |
| Commandes exécutées en root | Échappement systématique, listes blanches d'actions, chemins validés |
| Paquets installés | Plex : HTTPS `plex.tv` et empreinte SHA-1 obligatoires ; noms de fichiers assainis |
| Assistant IA | Lecture seule, liste blanche de commandes avec règles d'arguments, consentement explicite |
| Réseau | HTTPS imposé pour les registres et plex.tv ; XML analysé avec `defusedxml` |
| Dépendances | Versions verrouillées pour les constructions ; `pip-audit` à chaque intégration |
