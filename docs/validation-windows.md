# Validation manuelle sur Windows 11

Les tests automatiques utilisent un moteur simulé : ils **ne prouvent pas** le comportement réel de SendInput. Cette
procédure se déroule sur un vrai bureau. Cocher chaque ligne et noter la date, la version de Windows et le matériel.

Préparer : installer ou lancer OctoTap, ouvrir le Bloc-notes (cible), garder la souris libre.

| # | Étape | Attendu |
|---|---|---|
| 1 | Laboratoire : régler 50 clics à 20 clics/s, « Lancer le test » | Verdict « ✔ 50 demandés, 50 comptés » |
| 2 | Idem à 100 clics/s puis à 1 clic/s | Compte exact, cadence réelle proche de la consigne |
| 3 | AutoTap sur Bloc-notes : touche `A` 20 fois | 20 « a » exactement |
| 4 | Pendant une exécution, cliquer sur une autre fenêtre | Pause « cible inactive », aucune entrée dans l'autre fenêtre |
| 5 | Revenir sur la cible | Reprise automatique, total final exact |
| 6 | Pendant une exécution, F6 (OctoTap en arrière-plan) | Arrêt immédiat |
| 7 | Maintenir une touche (macro `key_down`), puis F6 | La touche est relâchée (aucune répétition) |
| 8 | Fermer la fenêtre cible en cours d'exécution | Arrêt, raison « cible fermée » |
| 9 | Verrouiller la session (Win+L) en cours d'exécution | Arrêt, raison « session verrouillée » |
| 10 | Texte avec accents et majuscules dans le Bloc-notes | Texte identique (clavier AZERTY) |
| 11 | Macro : pavé numérique, combinaison Ctrl+A, Ctrl+C | Effets corrects |
| 12 | Défilement vertical et horizontal dans le laboratoire | Compteurs de crans corrects |
| 13 | Position absolue sur chaque écran, dont un écran à coordonnées négatives | Le curseur atteint le point choisi |
| 14 | Écran à mise à l'échelle 125 % / 150 % | Positions correctes (pixels physiques) |
| 15 | Enregistrer : clic, texte, Ctrl+V, défilement ; rejouer | Rejeu fidèle ; F6/F7 etc. absents de la macro |
| 16 | Enregistrement dans une fenêtre de connexion | Événements ignorés, avertissement visible |
| 17 | Planification dans 2 minutes, activée, cible active | Déclenchement à l'heure |
| 18 | Idem, cible inactive | Occurrence ignorée, notée dans l'historique |
| 19 | Mettre l'ordinateur en veille avant l'heure, réveiller après | Aucun rattrapage, occurrence « manquée » |
| 20 | Fermer la fenêtre : zone de notification ; Quitter | Reste actif puis quitte proprement, aucune touche coincée |
| 21 | Lancer une deuxième instance | La première s'affiche, pas de deuxième processus |
| 22 | Installeur : installation silencieuse, lancement, désinstallation | Entrée supprimée, données conservées sauf demande |

Test automatisé sur bureau réel (déplace la souris !) : `$env:OCTOTAP_REAL_DESKTOP = "1"; python -m pytest tests/test_real_desktop.py`.
