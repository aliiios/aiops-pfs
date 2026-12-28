# Bilan individuel — Ilyas ZAOUIA (M4 : backend, alerting et visualisation)

> Projet de fin de semestre « AIOps — Intelligent Infrastructure Monitoring & Predictive Failure
> Detection », ENSA Marrakech, RSSP, 2026–2027. Encadrant : Pr. Khalid EL BAAMRANI.
> Équipe : Elmahdi AMMARI (M1, infrastructure), Mouatassime ANDAHMOU (M2, données),
> Ali SABA (M3, ML), Ilyas ZAOUIA (M4).

## 1. Ma mission

Transformer les signaux du moteur ML en **incidents fiables**, les rendre **visibles** (API,
Grafana) et faire **partir une notification** quand un incident est actif ; puis déployer cette
partie sur le serveur du projet (node0). J'étais aussi responsable de la **méthode agile** de
l'équipe (Scrumban).

## 2. Ce que j'ai livré

| Livrable | PR | État |
|---|---|---|
| Cycle de vie des incidents (conception, puis machine à états) | #2, #39 | fusionné |
| API FastAPI (lecture des résultats et incidents) | #35 | fusionné |
| Export `/metrics` + règles d'alerte Prometheus | #46 | fusionné |
| Stockage PostgreSQL, worker qui survit aux redémarrages | #48 | fusionné |
| Alertmanager + webhook privé (jeton, dédoublonnage) | #51 | fusionné |
| Grafana : maquettes, vue globale, incidents et ML | #36, #38, #52 | fusionné |
| Sonde HTTP réelle (Blackbox) pour la résolution | #53 | fusionné |
| Kit de déploiement S1 (4 services durcis) | #55 | fusionné |
| Résolution stricte + incidents de disponibilité | #64 | fusionné |
| Sécurité : rôles, limites, journaux sans secret, test de charge | #66 | fusionné |
| Résistance aux coupures réseau silencieuses | #67 | fusionné |
| Documentation, preuve de notification, scripts d'exploitation node0, démo, ce bilan | #85 (issue #30) | en relecture |

En production (node0, version `0be7f5f` de `main`, 28/12/2026) : déploiement automatisé, lecture
sans jeton refusée (401), et pannes rejouées sur les vrais services : base coupée pour l'API et
pour le worker (erreur détectée en 11 s, rien d'écrit, reprise seule), redémarrage repris à la
minute exacte, aucun secret dans les journaux → `SCENARIOS M4 : TOUS OK`.

Relectures faites pour les autres membres : #34, #37, #41, #42, #43, #44, #45, #49, #61, #62,
#69, #72, #80, #81.

## 3. Mes choix principaux et pourquoi

1. **Un incident = (cible, type), pas une alerte par minute.** Sans cela, une panne de 30 minutes
   donne 30 alertes. Avec : un seul incident, avec son historique.
2. **Résolution avec preuve** : 3 minutes normales consécutives, et sonde HTTP saine pour une
   application. Une absence de données met l'incident en `unknown`, jamais en « résolu » : un
   système de supervision ne doit pas annoncer une guérison qu'il n'a pas observée.
3. **Notifications par Prometheus + Alertmanager**, outils standard, plutôt que du code maison :
   regroupement, répétition et message de fin (`resolved`) sans rien réécrire. La notification
   est enregistrée et rattachée à l'incident, mais ne le modifie jamais : une seule source de vérité.
4. **Robustesse avant fonctionnalités** : un seul worker actif (verrou PostgreSQL), une
   transaction par minute, rattrapage après panne, délais réseau bornés. J'ai préféré moins de
   fonctionnalités mais un comportement correct en cas de panne.
5. **Sécurité par défaut** : deux jetons séparés, refus si la configuration manque, secrets en
   fichiers, journaux filtrés, ports seulement en local.

## 4. Difficultés rencontrées et ce que j'en ai appris

| Difficulté | Comment elle a été trouvée | Ce que j'ai fait |
|---|---|---|
| Un incident d'application se fermait dès la 1re minute de sonde saine, même après des minutes en échec | test de bout en bout avec le vrai moteur ML d'Ali | règle stricte : chaque minute de la série doit avoir une sonde saine (#64) |
| La liste des applications à surveiller dépendait des résultats ML (une application jamais analysée n'était pas surveillée) | relecture de Mehdi | liste lue dans la configuration (Prometheus + catalogue de M2) |
| En mode `--once`, une erreur pouvait afficher un morceau du mot de passe de la base | relecture de Mehdi | journal filtré pour toute erreur, test sur un vrai processus (#66) |
| Une coupure réseau « silencieuse » pouvait bloquer le worker sans erreur | analyse des cas limites | délais TCP et SQL bornés ; essai réel avec coupure par pare-feu (#67) |

Leçons : un test de bout en bout avec les **vrais** composants trouve des erreurs que les tests
unitaires ne voient pas ; une relecture exigeante est une aide, pas une attaque ; « ça marche »
ne vaut qu'avec une preuve (journal, mesure).

## 5. Travail d'équipe et méthode

- Tableau Scrumban (GitHub Projects) : seulement des issues, au plus 2 cartes « En cours » par
  personne, chaque membre fusionne ses propres PR après relecture.
- Chaque relecture publiée sur GitHub est annoncée dans le groupe de l'équipe.
- Interfaces fixées par des contrats écrits (schéma des résultats ML, `/metrics`, OpenAPI) pour
  que chacun avance sans attendre les autres.

## 6. Ce que je ferais ensuite

- Distinguer deux causes différentes sur la même cible et la même métrique (une « signature »
  dans la clé de l'incident, par exemple le conteneur responsable).
- Ajouter un canal de notification humain (e-mail ou messagerie) dans `alerts/alertmanager.yml`.
- Exporter dans `/metrics` les vrais libellés de la cible touchée (avec M1).

## 7. Méthode de travail et outils

- **Assistant IA** : j'ai travaillé avec un assistant IA (Claude, d'Anthropic) qui a produit et relu
  une grande partie du code, des tests et de la documentation. Mon rôle : décider de l'architecture
  et des règles (validées avec l'équipe), exiger pour chaque livraison une preuve
  (tests, essais réels, journaux), faire les vérifications et le déploiement sur node0, répondre aux
  relectures, et piloter le travail de l'équipe. Je prépare la soutenance pour savoir expliquer et
  justifier chaque choix moi-même.
- **Outils** : GitHub (PR, relectures, CI, tableau Scrumban), Docker Compose, PostgreSQL,
  Prometheus, Alertmanager, Grafana, PowerShell et SSH vers les serveurs CloudLab.
- **Durée** : du 19/12/2026 (premier document sur le cycle de vie) au 28/12/2026 (déploiement
  final et preuves), en parallèle des autres modules.

## 8. Auto-évaluation

| Point | Mon avis |
|---|---|
| Ce qui est réussi | une partie M4 complète et **prouvée** : tests, preuve de notification de bout en bout, pannes réelles rejouées en production ; des relectures exigeantes qui ont amélioré le projet ; une méthode d'équipe tenue jusqu'au bout |
| Ce qui est à améliorer | je ne suis pas développeur backend : j'ai dû apprendre en cours de route la logique de ce que je livrais ; j'aurais dû planifier plus tôt la démonstration avec le ML et Prometheus en production, qui dépendent de trois membres |
| Ce que je retiens | une supervision fiable dit « je ne sais pas » plutôt que « tout va bien » ; une preuve vaut mieux qu'une affirmation ; un contrat écrit entre les parties fait gagner du temps à toute l'équipe |
