# Politique de confidentialité

QNAP-Toolbox est une application de bureau qui s'exécute **entièrement sur votre
ordinateur**. Elle ne comporte **aucune télémétrie, aucune publicité, aucun compte** et
n'envoie aucune donnée à son éditeur.

## Données conservées sur votre ordinateur

| Donnée | Emplacement | Protection |
|---|---|---|
| Adresse du NAS, port, utilisateur, préférences | `%APPDATA%\QNAP-Toolbox\config.json` | Fichier de votre profil Windows |
| Mot de passe SSH, phrase secrète de la clé privée, clés API de l'assistant | Gestionnaire d'identifiants Windows | Chiffré par Windows, lié à votre session |
| Empreintes des clés SSH des serveurs connus | `%APPDATA%\QNAP-Toolbox\known_hosts` | Fichier de votre profil Windows |
| Journaux de fonctionnement | `%APPDATA%\QNAP-Toolbox\logs\` (1 Mo × 3, rotation) | Mots de passe et clés masqués |

Désinstaller l'application ne supprime pas ces données ; vous pouvez effacer le dossier
`%APPDATA%\QNAP-Toolbox` et les entrées « QNAP-Toolbox » du Gestionnaire d'identifiants.

## Connexions réseau effectuées

| Destination | Quand | Ce qui est transmis |
|---|---|---|
| Votre NAS (SSH) | Quand vous vous connectez | Vos identifiants (chiffrés par SSH) et les commandes d'administration |
| `plex.tv` | Onglet Plex | Aucune donnée personnelle (consultation des versions publiées) |
| Registres d'images Docker (Docker Hub, GHCR…) | Vérification des mises à jour de conteneurs | Le nom des images vérifiées |
| GitHub | Recherche de nouvelles versions de l'application (désactivable dans les Paramètres) | Aucune donnée personnelle |
| **Anthropic ou Google** | **Uniquement si vous utilisez l'assistant IA**, après votre consentement explicite | Votre question et les informations consultées sur le NAS pour y répondre (état du système, volumes, conteneurs, ports, extraits de journaux). Jamais vos mots de passe ; la lecture des fichiers de configuration, clés et fichiers compose du NAS est refusée à l'assistant. |

## Assistant IA

L'assistant est **facultatif** et désactivé tant que vous n'avez pas saisi votre propre
clé API. Avant le premier envoi, l'application vous demande votre accord. Les données
transmises sont traitées par le fournisseur choisi selon sa propre politique :

- Anthropic : <https://www.anthropic.com/legal/privacy>
- Google : <https://policies.google.com/privacy>

L'assistant fonctionne en **lecture seule** : il ne peut modifier ni supprimer quoi que ce
soit sur votre NAS.

## Contact

Pour toute question relative à vos données, ouvrez une demande sur le dépôt du projet.
