# Consignes de développement — OctoTap

- Application destinée à Windows 11 x64 (PySide6 Widgets, ctypes pour Win32, aucune dépendance native supplémentaire).
- Lire `README.md` et `docs/architecture.md` avant de coder.
- Couches : `models`, `keys`, `machine`, `coords`, `scheduler`, `recorder`, `triggers`, `store`, `engine`, `service` sont
  sans appel Windows ni Qt ; les appels Win32 sont dans `winapi.py` (implémentation de `backend.Backend`), l'interface
  dans `ui/`. Le moteur ne parle qu'à l'interface `Backend` : `FakeBackend` sert à tous les tests.
- **Les tests automatiques ne doivent jamais injecter d'entrée réelle** (`tests/conftest.py` le garantit) ni toucher
  au profil réel (`OCTOTAP_DATA_DIR`). Les tests sur bureau réel portent le marqueur `real_desktop`.
- Ne jamais cibler une fenêtre en arrière-plan, ne jamais forcer le premier plan depuis le moteur (seul le bouton Démarrer de l'onglet Autoclicker active la fenêtre choisie explicitement), ne rien exécuter depuis un fichier
  importé : les fichiers sont décodés strictement (`models.load`).
- Chaînes d'interface en français via `ui.theme.tr()` ; code, identifiants et commentaires en anglais.
- Ne pas ajouter de dépendance inutile ; vérifier licences et compatibilité Windows.
- Lancer `scripts/check.ps1` et `scripts/security.ps1` ; signaler explicitement les tests non exécutés.
- Ne pas modifier les dépôts des autres applications ReefKit sans demande explicite.
- Commits : `feat|fix|chore: phrase` en anglais, sans mention d'outil d'IA ni trailer `Co-Authored-By`.
