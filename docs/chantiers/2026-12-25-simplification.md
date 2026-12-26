# Simplification du code (lots A à C) — 2026-12-25

Branche `refactor/simplify`, partie du commit initial de `main`. Aucun comportement ni format de fichier modifié.

## Fait

- **A, code mort** : `keys.is_modifier`, `Recorder.elapsed_events`, `HotkeyTable.unregister`, `FakeBackend.fine_timer`, paramètre `role` de `_mouse_unit`, `theme.STATE_COLORS`, quelques attributs et affectations inutiles de l'interface, deux `type: ignore` inutiles (mypy repasse au vert).
- **B, doublons du cœur** : filtre de fenêtre de `_lock_target` (réutilise `target_matches`), `_do_key_press` (réutilise `_units_with_gaps`), `Engine.snapshot`, `service._upsert`, `_dispatch_hotkey`, `flush_moves`, condition d'entier de `models._decode` (réécrite, comportement identique).
- **C, interface** : `BackdropDialog` (4 dialogues à fond peint), `boxed`, `button_row`, `confirm`, `make_table`, `coord_spin` réutilisé, slot `_touched` du panneau rapide.
- **Tests ajoutés** : appuis répétés avec pause (`key_press`, `count>1`), décodage des entiers, fonds des dialogues, `confirm`, tableaux, câblage du panneau rapide.
- **Vérifié** : ruff, ruff format, mypy, pytest (250 réussis, 18 ignorés) ; 14 écrans (7 pages, 4 actions, enregistrement, programmation, éditeur) rendus pixel pour pixel identiques avant/après.

## Pas fait

- Lot D (découpage de `events_to_actions`, `validate_*`, `_decode`, `_lock_target`, `refresh_status`, `quick.load`, `_check_hotkeys`).
- `Interval.mean_ms` conservé : ReefKit-Bridge l'utilise. La copie figée de `models.py` et `keys.py` dans le Bridge n'est pas resynchronisée.
- Fusion des trois `validate_position` de `validate_action` : l'ordre des messages d'erreur changerait.
- Liste des six raccourcis de contrôle : l'écrire une fois n'enlève rien, le dictionnaire de `refresh_bindings` la répète.
- Petits helpers à gain nul (`repolish`, `fit_combo`, `_gate`, constantes de libellés), `getattr` d'initialisation de `quick`/`pages_run`.
- Hors périmètre, à décider : `Settings.window_geometry` (champ enregistré mais jamais lu, retirer demande une migration), `recorder.truncated` (jamais signalé à l'utilisateur), `triggers.reset_state` (jamais branché après verrouillage de session).
- Non exécuté : `tests/test_real_desktop.py` (injection réelle), `scripts/security.ps1`.
