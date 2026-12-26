# Guide utilisateur

## Sécurité d'abord

- **F6 arrête tout**, de n'importe où, même si OctoTap n'est pas la fenêtre active. Le petit bouton rouge ⏻ en bas à
  droite de la fenêtre et l'icône de la zone de notification font la même chose. Les touches d'arrêt, de pause et de
  reprise (F6, F8, F9 par défaut) ne sont prises par OctoTap que pendant qu'une automatisation ou un enregistrement est
  en cours ; le reste du temps, elles vont au jeu ou à l'application au premier plan. La touche de démarrage reste
  toujours à OctoTap.
- L'état s'affiche en texte coloré au centre du bas de la fenêtre : vert « En cours », rouge « Arrêté » pendant quelques
  secondes, puis « Inactif », avec le compteur de clics en dessous. Toute erreur ouvre une fenêtre d'erreur avec des
  détails techniques copiables.
- OctoTap n'agit **que dans la fenêtre cible**. Si elle perd le focus, l'automatisation se met en pause, relâche les
  touches maintenues, puis reprend d'elle-même au retour du focus.
- Rien ne se déclenche sans action de votre part. Les planifications doivent être **activées** une à une.
- Utilisez-le seulement là où l'automatisation est permise (jeux en ligne et applications protégées peuvent l'interdire).

## Fenêtre

Quatre onglets en haut : **Autoclicker**, **Macros**, **Planification**, **Historique**. L'icône d'épingle garde la
fenêtre au premier plan ; l'**engrenage** ouvre les paramètres (et les outils avancés : profils AutoTap, laboratoire de
test). Sur ces pages, **← Retour**, la touche Échap ou un second clic sur l'engrenage ramènent à l'onglet précédent.
La fenêtre garde une seule petite taille pour toutes les pages ; elle peut être rétrécie ou agrandie.
Les macros se modifient dans une fenêtre pop-up (double-clic sur une macro). Dans la liste, **cocher une macro l'active** :
OctoTap demande son raccourci, puis la macro se lance avec cette touche, même si OctoTap est en arrière-plan. La décocher libère la touche.
Dans l'éditeur, « Exécuter » avec la cible « fenêtre active » laisse 3 s pour cliquer dans la fenêtre à contrôler.

- **Autoclicker, touche du clavier** : le champ « Appui » (50 ms par défaut) règle le temps pendant lequel la touche reste
  enfoncée ; les jeux ne lisent les touches qu'une fois par « tick » et ignorent un appui trop court. Les touches sont
  envoyées avec leur code matériel, comme un vrai clavier.
  Le même champ existe pour les clics de souris (0 ms par défaut) et dans les profils AutoTap ; un jeu qui ignore
  les clics trop brefs demande 30 à 50 ms.
- **Planification** : une programmation exige une fenêtre ou une application cible précise (jamais « celle où je clique »).
- **Autoclicker** : choisir le bouton (clic gauche, droit, milieu ou une touche du clavier), l'intervalle tapé à la
  main (ms, s ou min), éventuellement « Varier le rythme » (± %), le nombre de répétitions et le départ différé, puis
  **Démarrer**. La touche de démarrage (F7 par défaut) sert aussi à arrêter. La rubrique **Fenêtre** règle où
  agir : « Celle où je clique après le départ » (cliquez dans la fenêtre voulue pendant le départ différé ; OctoTap
  refuse d'agir sur sa propre fenêtre) ou « Une fenêtre précise » (Démarrer la met alors au premier plan), choisie dans la liste des fenêtres ouvertes ou avec **Aperçus…** (images des fenêtres) (mettez-la
  au premier plan : OctoTap n'agit que lorsqu'elle est active).
- **Macros** : séquences d'actions (souris, clavier, texte, attentes) réorganisables par glisser-déposer, avec cible,
  répétitions et raccourci. Import et export JSON ; **Enregistrer une macro** capture clics et touches pendant une session.
- **Planification** : une fois, quotidien, jours choisis, hebdomadaire, mensuel (le 31 devient le dernier jour des mois
  courts), intervalle. Une occurrence manquée est ignorée et notée dans l'historique.
- **Historique** : résultats et compteurs ; le texte saisi n'est jamais conservé.
- **Paramètres > Laboratoire de test** : zone de clic, clavier, défilement, positions ; mesure la cadence réelle et vérifie que
  « 50 clics demandés = 50 clics comptés ».
- **Engrenage > Paramètres** : raccourcis globaux (conflits signalés), limites, compte à rebours par défaut, zone de notification.

## Enregistrer une macro

Le plus simple pour créer une macro : « Enregistrer une macro… » capture vos gestes. « Saisir manuellement… » (sous le
bouton) permet de la saisir action par action. Dans OctoTap, **Enregistrer** veut toujours dire capturer ; garder une
modification se dit **Sauvegarder**.

L'enregistrement capture clics et touches dans **toutes** les fenêtres tant que le bandeau rouge est affiché. Ne saisissez
aucun mot de passe. Les champs de mot de passe classiques et les fenêtres de connexion sont ignorés, mais cette détection
ne couvre pas tous les cas. Les raccourcis de contrôle d'OctoTap ne sont pas enregistrés.

## Limites connues

- Une fenêtre exécutée **en administrateur** ignore les entrées d'une application ordinaire.
- Certaines applications (jeux, protections anti-triche, bureau à distance) lisent les entrées autrement et ne réagissent pas.
- Les écrans à DPI différents sont gérés en pixels physiques ; une capture de coordonnées faite avant un changement
  de résolution doit être refaite.
- La veille du système interrompt l'automatisation (pas de rattrapage au réveil).
