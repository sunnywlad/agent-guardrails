# agent-guardrails

Six petits outils en ligne de commande pour les développeurs qui laissent un agent de code, comme Claude Code ou Codex, travailler dans leurs dépôts.

Un agent saute le fichier de règles, annonce des tests verts sans dire sur quel commit, et remplit son contexte de journaux. Chaque outil règle un de ces problèmes et s'emploie seul. Python 3.11 ou plus, bibliothèque standard seule. Détails, exemples et limites dans [docs/tools.md](docs/tools.md), en anglais.

| Commande | Rôle |
|---|---|
| `read-gate` | Hook Claude Code : ni édition ni commande shell tant qu'un fichier choisi n'a pas été lu |
| `commit-proof` | Lie le résultat d'une commande au commit sur lequel elle a tourné |
| `quiet-tests` | Lance les tests et affiche quelques lignes au lieu de toute la sortie |
| `wait-stable` | Attend que des fichiers existent et ne changent plus |
| `wait-for-log` | Attend une ligne dans un journal qui grandit |
| `session-digest` | Réduit une longue session Claude Code à ce qu'il faut pour la reprendre. La sortie peut contenir des secrets |

Installer les six commandes, avec [uv](https://docs.astral.sh/uv/) :

```sh
uv tool install git+https://github.com/sunnywlad/agent-guardrails
```

`read-gate` est un rappel, pas une barrière de sécurité : l'agent agit avec vos droits et peut le contourner. Sans configuration, il bloque et dit ce qui manque.

Licence [MIT](LICENSE).
