# agent-guardrails

Six petits outils en ligne de commande pour travailler avec des agents de code. Python 3.11 ou plus, bibliothèque standard seule. Détails, exemples et limites dans le [README anglais](README.md).

| Commande | Rôle |
|---|---|
| `read-gate` | Hook Claude Code : ni édition ni commande shell tant qu'un fichier choisi n'a pas été lu |
| `commit-proof` | Lie le résultat d'une commande au commit sur lequel elle a tourné |
| `quiet-tests` | Lance les tests et affiche quelques lignes au lieu de toute la sortie |
| `wait-stable` | Attend que des fichiers existent et ne changent plus |
| `wait-for-log` | Attend une ligne dans un journal qui grandit |
| `session-digest` | Réduit une longue session Claude Code à ce qu'il faut pour la reprendre. La sortie peut contenir des secrets |

Depuis un clone du dépôt :

```sh
uv tool install ./agent-guardrails
```

`read-gate` est un rappel, pas une barrière de sécurité : l'agent agit avec vos droits et peut le contourner. Sans configuration, il bloque et dit ce qui manque.

Licence [MIT](LICENSE).
