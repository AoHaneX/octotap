# OctoTap

[![Checks](https://github.com/AoHaneX/octotap/actions/workflows/checks.yml/badge.svg)](https://github.com/AoHaneX/octotap/actions/workflows/checks.yml)

Automatisation locale des clics et des touches pour Windows 11 x64, de la suite ReefKit. Mascotte : la pieuvre OctoTap.

OctoTap réunit un **autoclicker** (AutoTap), un **gestionnaire de macros** et une **planification**, autour d'un seul
moteur. Tout reste sur votre ordinateur : ni compte, ni serveur, ni télémétrie, ni droits administrateur. OctoTap
n'agit que dans la fenêtre cible choisie, ne la met au premier plan que lorsque vous la choisissez explicitement puis cliquez sur Démarrer, et ne contourne aucune protection de
Windows (il ne fonctionne donc pas dans une fenêtre exécutée en administrateur si OctoTap ne l'est pas).

> **Arrêt d'urgence : F6**, depuis n'importe quelle application. Il relâche aussi toutes les entrées maintenues.

## Installer

Version autonome (sans Python) : télécharger `OctoTap-vX.Y.Z-setup.exe` ou `OctoTap-vX.Y.Z-win64.zip` depuis les
releases du dépôt. Détails, construction et données : [`docs/distribution-windows.md`](docs/distribution-windows.md).

## Depuis les sources

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]" -c requirements-tested.txt
.\.venv\Scripts\python -m octotap
```

## Documentation

- [Guide utilisateur](docs/guide-utilisateur.md)
- [Architecture](docs/architecture.md)
- [Validation manuelle sur Windows 11](docs/validation-windows.md)
- [Distribution Windows](docs/distribution-windows.md)

## Vérifications

```powershell
powershell -NoProfile -File .\scripts\check.ps1      # ruff, format, mypy, pytest (Qt hors écran, aucune entrée réelle)
powershell -NoProfile -File .\scripts\security.ps1   # bandit, pip-audit
```

Les tests automatiques n'injectent **jamais** de clic ni de touche réels : ils utilisent un moteur de substitution
(`FakeBackend`). Les tests sur bureau réel (`tests/test_real_desktop.py`) sont ignorés sauf si
`OCTOTAP_REAL_DESKTOP=1`.

## Licence

Code sous licence MIT ; illustrations réservées ; police Chakra Petch sous SIL OFL 1.1. Voir [`LICENSE`](LICENSE) et
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
