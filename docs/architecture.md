# Architecture d'OctoTap

Monolithe modulaire : un seul processus, un seul moteur, un seul backend Windows remplaçable.

```
ui/ (PySide6) ──► service.AppService ──► engine.Engine ──► backend.Backend ◄── winapi.WindowsBackend (SendInput…)
                       │                       │                      ▲
                       │                       └── machine, models,   └── backend.FakeBackend (tests, simulation)
                       │                           coords, keys
                       ├── store (JSON atomique, SQLite)   ├── triggers.HotkeyTable ◄── winapi.InputMonitor (hook clavier)
                       ├── scheduler                       └── recorder
```

| Module | Rôle | Dépend de |
|---|---|---|
| `models` | Données et règles : `Macro`, `Action`, `Position`, `Interval`, `StopConditions`, `Target`, `Trigger`, validation, codec JSON strict (champs inconnus refusés : aucun code exécutable) | — |
| `keys` | Table des touches (codes virtuels), alias, parsing des raccourcis `Ctrl+Alt+F6`, raccourcis réservés | — |
| `machine` | États et transitions autorisées (`StateMachine`) | — |
| `coords` | Écrans, bureau virtuel, coordonnées négatives, normalisation SendInput, chemins de glisser | — |
| `backend` | Interface `Backend` + `FakeBackend` (enregistre les appels, fenêtres scriptables, pannes injectables) | `coords` |
| `engine` | Cœur d'exécution (thread dédié) : horloge active, attentes interruptibles, verrou de focus, pauses, arrêts, compteurs exacts | `backend`, `models`, `machine` |
| `winapi` | `WindowsBackend` (SendInput, fenêtres, écrans, DPI, session verrouillée), `InputMonitor` (hooks bas niveau), instance unique | `ctypes` |
| `triggers` | Table des raccourcis globaux : conflits, maintien, bascule, différé | `keys` |
| `recorder` | Sessions d'enregistrement : événements → actions (combinaisons, double-clics, simplification RDP) | `models` |
| `scheduler` | Récurrences, prochaines occurrences, tolérance de retard, DST | `models` |
| `store` | Réglages, collections JSON versionnées (écriture atomique, `.bak`, quarantaine), historique SQLite | `models` |
| `service` | Façade sans Qt : macros, profils, planifications, raccourcis, enregistrement, import/export | tout ce qui précède |
| `ui/*` | Pages, fenêtre principale, zone de notification, bandeau d'enregistrement | `service` |

## Principes du moteur

- **Une automatisation à la fois.** `start` refuse (`EngineBusy`) si l'état est actif.
- **Horloge active** : le temps passé en pause n'est compté ni dans les durées, ni dans les échéances, ni dans la
  cadence. Horloge monotone ; une veille système (saut > 10 s) est traitée comme une pause.
- **Pas de rattrapage** : la chronologie d'une cadence fixe saute les échéances manquées au lieu de les rafaler.
- **Compte exact** : les limites sont testées avant chaque attente finale ; un double-clic est réduit à un clic quand
  il n'en reste qu'un. Le nombre de clics du moteur est celui des injections réussies.
- **Unité** : plus petit groupe d'injections non sécable (ex. appui + relâchement). Une pause l'interrompt entre deux
  unités ; une unité interrompue repart du début.
- **Verrou de focus** : avant chaque injection la fenêtre au premier plan doit correspondre à la cible (et, pour les
  actions souris, la fenêtre sous le pointeur). Sinon : `PAUSED_FOCUS`, entrées maintenues relâchées, reprise
  automatique au retour du focus. Le moteur ne force jamais le premier plan ; seul Démarrer (onglet Autoclicker) active la fenêtre choisie explicitement.
- **Entrées maintenues** : suivies (`_held`), relâchées à la pause, à l'arrêt et en cas d'erreur, ré-appuyées à la
  reprise si la macro les voulait maintenues.
- **Auto-déclenchement impossible** : toute injection porte `OCTOTAP_EXTRA` ; le hook clavier l'ignore.
- **Arrêt d'urgence** : traité dans le hook clavier bas niveau, donc actif quand l'interface est inactive ; modificateurs
  supplémentaires tolérés sauf si une autre liaison exacte existe.

## Données

`%LOCALAPPDATA%\BlueShrimp\OctoTap\` : `settings.json`, `profiles.json`, `macros.json`, `schedules.json`,
`history.sqlite3`. Chaque JSON : `{format, version, items, rejected}`. Écriture atomique avec copie `.bak` ; fichier
illisible : copie `*.corrupt-<horodatage>.json` conservée puis restauration depuis `.bak` ; éléments invalides conservés
dans `rejected` ; version plus récente que le programme : mise en quarantaine, jamais écrasée. L'historique ne contient
que des compteurs, résultats et nom du processus cible, jamais le texte saisi.

## Coordonnées et DPI

Pixels physiques (DPI par écran, V2). SendInput en absolu sur le bureau virtuel puis correction par `SetCursorPos`.
Les positions « relatives à la fenêtre » partent du coin du client de la fenêtre cible.

## Internationalisation

Toutes les chaînes d'interface passent par `ui.theme.tr()` (`QCoreApplication.translate`, contexte `OctoTap`) : une
traduction n'ajoute qu'un fichier `.qm`.
