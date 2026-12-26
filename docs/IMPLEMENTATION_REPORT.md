# Rapport d'implémentation — OctoTap 1.0.0

Date : 2026-12-12. Auteur du code : session de développement autonome. **Rien n'est publié** : pas de commit, pas de
dépôt distant, pas de release. Le dépôt Git local est initialisé (`git init`, branche `main`), vide de commit.

## 1. État global du projet

OctoTap 1.0.0 est fonctionnellement complet selon le cahier des charges, **validé avec un moteur simulé** et construit
(PyInstaller + Inno Setup) avec un lancement réussi depuis l'archive portable. **L'injection réelle de clics et de
touches n'a pas été exécutée sur le bureau de l'utilisateur** (voir §7) : la procédure manuelle `docs/validation-windows.md`
et le test opt-in `tests/test_real_desktop.py` restent à passer avant toute publication.

## 2. Architecture

Monolithe modulaire, détaillé dans [`architecture.md`](architecture.md) : `models`, `keys`, `machine`, `coords`,
`backend` (+ `FakeBackend`), `engine`, `winapi` (backend Windows en ctypes), `triggers`, `recorder`, `scheduler`,
`store`, `service` (façade sans Qt), `ui/` (PySide6). Le moteur ne connaît que l'interface `Backend`.

## 3. Arborescence

```
OctoTap/
├─ pyproject.toml  requirements-tested.txt  LICENSE  THIRD_PARTY_NOTICES.md  README.md  CHANGELOG.md  AGENTS.md
├─ src/octotap/  __init__ __main__ models keys machine coords backend engine winapi triggers recorder scheduler store service
│  ├─ ui/  theme widgets pages_run pages_macros pages_other window
│  └─ assets/  branding/octotap.png  fonts/chakra-petch-bold.ttf  licenses/  ASSETS.md
├─ tests/  conftest test_engine test_models test_schedule test_recorder test_service test_ui test_reefkit_release test_real_desktop
├─ packaging/  reefkit_release.py release.json octotap.spec octotap.iss launcher.py collect_licenses.py licenses/
├─ scripts/  check.ps1 build_windows.ps1 security.ps1
├─ .github/workflows/  checks.yml release.yml
└─ docs/  architecture guide-utilisateur validation-windows distribution-windows IMPLEMENTATION_REPORT chantiers/
```

## 4. Dépendances

Exécution : `PySide6-Essentials` (6.12.1 testé). Win32 par `ctypes` (aucun pywin32, aucun pynput). Développement :
pytest, pytest-qt, ruff, mypy. Audit : bandit, pip-audit. Build : PyInstaller 6.22.3, Pillow (icône seulement).
Versions testées dans `requirements-tested.txt`.

## 5. Fonctionnalités

Statuts : **T** testé automatiquement (moteur simulé) · **P** partiellement testé · **M** à valider manuellement sur Windows réel · **—** absent.

| Fonction | Implémentée | Statut |
|---|---|---|
| Moteur unique, états et transitions | oui | T |
| Clics G/D/M/X1/X2, double-clic, appui/relâchement | oui | T (simulé) + M |
| Défilement V/H, déplacements, glisser-déposer | oui | T (simulé) + M |
| Positions : courante, absolue, relative fenêtre, points multiples, zone aléatoire | oui | T (simulé) + M |
| Sélecteur visuel de coordonnées, multi-écrans, coordonnées négatives, DPI | oui | P (import/UI) ; lecture écrans réels OK (3 écrans, origine négative) ; M |
| Clavier : touches, répétition, maintien, combinaisons, séquences, texte, AZERTY, pavé numérique | oui (texte en Unicode) | T (simulé) + M |
| Cadence fixe / débit / aléatoire, délais, cycle, compte à rebours | oui | T |
| Arrêts : clics exacts, cycles, durée, heure, relâchement ; premier atteint | oui | T |
| Horloge monotone, pauses non comptées, pas de rafale | oui | T |
| Cible fenêtre / application / active ; pause focus, reprise sans rejouer ; arrêt cible fermée / session verrouillée | oui | T (simulé) + M |
| Raccourcis globaux (F6 urgence, démarrer, pause, reprise, arrêt, enregistrement, par macro), conflits, anti-auto-déclenchement | oui | T (service) + M (hook réel) |
| Déclencheurs manuel, raccourci, maintien, bascule, différé, planifié | oui | T |
| Gestionnaire de macros, duplication, réorganisation, import/export validé, simulation | oui | T ; glisser-déposer UI : P (boutons testés, `rowsMoved` non) |
| Enregistrement (session explicite, simplification, exclusions, contexte sensible) | oui | T (événements simulés) + M |
| Planification (6 récurrences, armement explicite, ignorées/manquées, DST, jours invalides) | oui | T |
| Onglets Autoclicker, Macros, Planification, Historique ; pages AutoTap, Macros, Laboratoire, Paramètres (engrenage), notification | oui | P (ouverture et formulaires testés ; rendu non revu visuellement) |
| Laboratoire : compteurs, cadence réelle, « 50 clics = 50 » | oui | P : compteurs testés ; le verdict 50/50 exige un bureau réel (M) |
| Persistance : JSON versionné atomique, `.bak`, quarantaine, migrations, SQLite sans texte saisi | oui | T |
| Instance unique, `--self-test`, zone de notification | oui | T (self-test) + build |
| Traductions | structure `tr()` seulement, pas de `.qm` | — |
| Quatrième mode de cible « aucune » | volontairement absent | — |

## 6. Tests (exécutés le 2026-12-12)

```powershell
python -m pytest tests -q        # 199 passed, 3 skipped (tests bureau réel : OCTOTAP_REAL_DESKTOP=1), ~70 s (état du 2026-12-13)
python -m ruff check . ; python -m ruff format --check .   # All checks passed ; 33 files already formatted
python -m mypy                   # Success: no issues found in 21 source files (ui.* exclu : stubs Qt)
python -m bandit -r src -q       # 0 haute, 1 moyenne (B608 : constante de colonnes, faux positif), 17 basses (assert, except best-effort)
```

Répartition : moteur 38, modèles 34, planification 23, enregistreur 12, service 38, interface 10, convention de release 13,
bureau réel 1 (ignoré sans `OCTOTAP_REAL_DESKTOP=1`). Le garde de `conftest.py` interdit toute injection réelle
(`winapi._send_input` lève une erreur) et isole les données (`OCTOTAP_DATA_DIR`). **Non exécutés** : `pip-audit` (réseau),
`scripts/check.ps1` et `security.ps1` tels quels (leurs commandes ont été lancées une à une).

## 7. Validation sur Windows réel

Fait (lecture seule, aucune injection) : positions du curseur, 3 écrans dont origine négative, fenêtres, session non
verrouillée, `RegisterHotKey` sondé pour F6 et Ctrl+Alt+F11, `sizeof(INPUT) == 40`. Fait : build PyInstaller, `--self-test`
depuis l'archive extraite (environnement vidé), lancement de l'interface 8 s depuis l'archive, installeur compilé.
**Fait ensuite (2026-12-12, sur demande)** : test réel du laboratoire, 50 clics à 20 clics/s dans la fenêtre OctoTap :
moteur 50, laboratoire 50 (`tests/test_real_desktop.py`, 1 passé). Ce test a révélé un bug réel, corrigé : le laboratoire
comptait deux fois le second clic d'une paire rapide (75 au lieu de 50) car Qt renvoie le double-clic vers
`mousePressEvent` ; test de non-régression ajouté. Constat : sans premier plan, le moteur se met correctement en pause
« cible inactive » (il ne force jamais le focus) ; le test passe donc par un Alt + `SetForegroundWindow`.
**Non fait** : autres clics et touches réels (clavier, texte, défilement, glisser), hook clavier réel (F6 non pressé), installation / désinstallation silencieuses (couvertes par le
workflow `release.yml`, non exécuté localement), enregistrement réel, comportement sous DPI ≠ 100 %, application cible en
administrateur. À passer : [`validation-windows.md`](validation-windows.md).

## 8. Bugs trouvés et corrigés

Détection de pause : curseur hors fenêtre cible (test mal calibré, comportement correct) ; texte tapé en minuscules
(désormais Unicode) ; double-déclenchement du planificateur au retour d'heure d'été ; délai de combinaison compté depuis
la touche et non le premier modificateur ; base SQLite corrompue verrouillée sous Windows ; rafale de rattrapage ;
décorateur `@dataclass` égaré ; compteur d'injections quadratique du faux backend ; migration du stockage ; collision
du test d'arrêt d'urgence avec Ctrl+F6 ; `event_count` appelé comme méthode (détecté par test d'interface).

## 9. Limites connues

Fenêtres administrateur et applications à entrées brutes (jeux, anti-triche, bureau à distance) ; détection de contexte
sensible heuristique ; veille = interruption sans rattrapage ; mise à l'échelle de l'interface prise en compte au
redémarrage ; aucune signature de code (SmartScreen) ; interface en français seulement ; hook clavier : les raccourcis
globaux sont laissés passer pendant leur saisie dans les Paramètres.

## 10. Décisions prises sans validation du propriétaire

Raccourcis par défaut : F6 arrêt d'urgence (tolérant aux modificateurs), F7 démarrer, F8 pause, F9 reprise, Maj+F6 arrêt,
Ctrl+F6 enregistrement. Planification : drapeau « armée » persistant (défaut non), tolérance 60 s, aucune reprise après
redémarrage, jour 31 ramené au dernier jour du mois. Fin en ERREUR pour cible fermée, session verrouillée, erreur
d'entrée, hors écran, cible introuvable ; fin COMPLETED pour utilisateur et limites. Défilement dy > 0 = vers le haut.
Délai de cycle ajouté après l'intervalle de la dernière action. Pas de mode de cible « aucune ». Dépôt prévu
`AoHaneX/octotap` (non créé). Licence MIT + illustrations réservées + OFL, comme CoralPick. Mypy ignore `octotap.ui.*`.

## 11. Risques restants

1. Comportement réel de SendInput et des hooks non éprouvé sur le bureau cible (§7). 2. Sensibilité à la cadence réelle
(≥ 500 clics/s) non mesurée hors simulation. 3. Seul le scénario 50 clics gauche à 20 clics/s a été vérifié en réel.
4. Pas de revue visuelle des pages. 5. Dépendance à Qt 6.12.1 (LGPL, liaison dynamique).

## 12. Construire et empaqueter

```powershell
powershell -NoProfile -File .\scripts\build_windows.ps1            # ZIP + installeur + SHA256SUMS.txt + release-notes.md dans release\
powershell -NoProfile -File .\scripts\build_windows.ps1 -SkipInstaller
```

Exécuté le 2026-12-12 avec Inno Setup 6 : `OctoTap-v1.0.0-win64.zip` (30,0 Mo) et `OctoTap-v1.0.0-setup.exe` (22,8 Mo),
non signés, dans `release/` (ignoré par Git).

## 13. Compatibilité ReefKit Launcher

Convention de release 1 : `packaging/release.json`, noms `OctoTap-vX.Y.Z-win64.zip` / `-setup.exe`, `SHA256SUMS.txt`,
notes Markdown ; l'outil commun `reefkit_release.py` est identique à celui de CoralPick ; `finalize` et `smoke` ont réussi.
L'entrée du catalogue (`octotap`, statut `planned`) n'a **pas** été modifiée.

## 14. Avant toute publication

Passer la validation manuelle (§7) ; exécuter `tests/test_real_desktop.py` ; créer le dépôt `AoHaneX/octotap` ; relire les
raccourcis par défaut ; vérifier la mascotte et la licence des illustrations ; lancer `pip-audit` ; décider de la
signature ; premier commit `chore: Initial commit` puis push (dépôt privé : direct sur main) ; tag `v1.0.0` → brouillon
de release à publier à la main ; seulement ensuite, passer le catalogue ReefKit à « disponible ».

## 15. État Git final et fichiers

`git init` fait dans `Reefkit/apps/OctoTap` ; aucun commit, aucun distant. Tous les fichiers listés au §3 sont nouveaux ;
aucune autre application ReefKit n'a été modifiée (CoralPick n'a été que lue). Artefacts locaux ignorés : `.venv/`,
`build/`, `dist/`, `release/`.
