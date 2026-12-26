# Chantier du 2026-12-25 : menus clic droit, poing de la mascotte, page du site

## Fait

- Macros : menu clic droit (Modifier, Dupliquer, Supprimer, Exporter).
- Planification : une planification est une seule ligne sans quadrillage ; clic droit (Modifier, Activer ou Désactiver, Supprimer, Nouvelle) ; « Activée » en vert, « Désactivée » en rouge.
- Vocabulaire : « armé » devient « activé » dans l'interface (le champ `armed` des fichiers JSON ne change pas).
- Une planification peut viser « la fenêtre au premier plan » : elle agit dans la fenêtre qui est devant à l'heure prévue.
- Mascotte : un clic envoie un poing au hasard (4 images, inclinaison et sens au hasard) qui grossit depuis la mascotte, avec le bruit `assets/sounds/punch.wav` (converti du MP3 d'Universfield). Réutilisable : `ui/punch.py` (`punch()`, `PunchLabel`).
- Site (`Blue-Shrimp-Site`) : page `octotap.html`, carte dans Projets, favicon, captures, même poing et même son dans le navigateur (`src/assets/octotap/`).

## Pas fait

- Rien n'est commité (OctoTap ni site) ; le site contient aussi d'autres changements non commités.
- Le son n'a pas été écouté, ni dans l'application ni dans un vrai navigateur (l'appel de lecture a été vérifié, pas l'audio).
- Licence exacte du son à noter dans `ASSETS.md`.
- Page « ReefKit » du site : OctoTap reste en « À venir », sans lien vers sa page.
- Pas de tests sur un vrai bureau, pas de reconstruction de l'exécutable.
