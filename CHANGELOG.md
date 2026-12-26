# Changelog

## 1.0.0 - 2026-12-26

Première version d'OctoTap, l'automatisation locale des clics et des touches de ReefKit.

- Un seul moteur pour toutes les automatisations (action répétée, séquence, macro, déclenchée ou planifiée), une seule
  automatisation active à la fois, états IDLE, ARMED, COUNTDOWN, RUNNING, PAUSED_MANUAL, PAUSED_FOCUS, STOPPING,
  COMPLETED et ERROR.
- Souris : clics (gauche, droit, milieu, boutons latéraux, double-clic), appui et relâchement, défilement vertical et
  horizontal, déplacements absolus ou relatifs, glisser-déposer. Positions : sous le curseur, absolues, relatives à
  la fenêtre cible, plusieurs points successifs, zone aléatoire ; sélecteur de coordonnées à l'écran, multi-écrans,
  coordonnées négatives et DPI par écran.
- Clavier : touches, répétitions, maintien, combinaisons, séquences, texte (indépendant de la disposition).
- Cadence : intervalle fixe, débit ou intervalle aléatoire ; délais par action et entre cycles ; compte à rebours.
  Arrêt par nombre exact de clics, de cycles, durée active, heure de fin, ou relâchement de la touche ; la première
  condition atteinte gagne. Horloge monotone, pauses non comptées, aucun rattrapage en rafale.
- Fenêtre cible (fenêtre, application ou fenêtre active au démarrage) : pause automatique à la perte du focus avec
  relâchement des entrées maintenues, reprise sans rejouer, arrêt si la cible se ferme ou la session se verrouille.
  Le moteur ne force jamais le premier plan ; seul Démarrer (onglet Autoclicker) active la fenêtre choisie explicitement.
- Raccourcis globaux : arrêt d'urgence F6 actif même quand OctoTap n'a pas le focus, démarrer, pause, reprendre,
  arrêter, enregistrer, et un raccourci par macro ; détection des conflits ; aucun auto-déclenchement.
- Déclencheurs : manuel, raccourci, maintien, bascule, différé, planifié.
- Gestionnaire de macros : création, duplication, réorganisation par glisser-déposer, import et export JSON versionnés
  et validés (jamais de code exécutable), simulation sans injection.
- Enregistrement de macros par sessions explicites, avec bandeau rouge toujours visible, simplification des
  déplacements et évitement des contextes sensibles.
- Planification : une fois, tous les jours, jours de la semaine, chaque semaine, chaque mois, intervalle ; occurrences
  à venir affichées ; armement explicite ; aucune reprise après redémarrage ni rattrapage.
- Interface PySide6 : onglets Autoclicker, Macros, Planification, Historique, engrenage (Paramètres, profils AutoTap, laboratoire de test), zone de
  notification avec arrêt d'urgence.
- Laboratoire de test : zone de clic, compteurs, cadence réelle, clavier, défilement, positions, test « 50 clics = 50 ».
- Données locales (JSON versionné à écriture atomique, historique SQLite sans texte saisi), fichiers corrompus mis en
  quarantaine, aucune télémétrie.
