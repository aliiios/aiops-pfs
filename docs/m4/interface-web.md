# Interface web AIOps (M4) : Architecture en direct, Mesures, Scénarios

> Grafana reste l'outil d'exploration. Cette interface montre le projet **en trois écrans**, pour
> l'équipe, l'encadrant et le jury : le système qui travaille en ce moment, les mesures avec les
> décisions du système, et ce que la chaîne a fait pendant chaque panne.

État : implémenté et testé (tests API avec et sans PostgreSQL). Vérifié sur des données de
démonstration ; **pas encore validé sur node0** (aperçu prévu sur le port 8001 avant fusion).

## 1. Ouvrir l'interface

L'API écoute en local sur node0 (`127.0.0.1:8000`). Depuis le PC, il faut un tunnel SSH :

```powershell
ssh -N -i C:\Users\hp\Downloads\project1 -L 8000:localhost:8000 rssp@c220g1-031119.wisc.cloudlab.us
```

Ensuite, ouvrir **http://127.0.0.1:8000/ui/** et saisir le **jeton de lecture**
(`/srv/aiops/secrets/aiops_read_token`). Le jeton n'est jamais dans l'adresse : il reste dans
l'onglet (sessionStorage), il est effacé à la fermeture de l'onglet ou avec « Quitter ».

En haut de chaque écran : la **minute en cours** (fenêtre fermée → ETL +18 s → modèle +30 s →
worker +40 s ; chaque étape s'allume quand la base montre qu'elle a vraiment eu lieu), l'état
global (« En direct » ou « N incident(s) en cours ») et l'heure UTC du serveur.

## 2. Écran « Architecture en direct » (actualisé toutes les 5 s)

Le plan des trois machines (node2 laboratoire, node1 calcul, node0 socle stable) avec chaque
composant, son propriétaire (M1 à M4), son état et ses chiffres réels.

| Élément | Ce qu'il montre | Source |
|---|---|---|
| Cartes des composants | application de lab (CPU, mémoire, réponse, dispo, 60 min de CPU), serveurs, Prometheus (cibles collectées, séries, mesures/s, règles, sonde), ETL (dernière fenêtre, curseur), PostgreSQL (volumes par table), worker ML (méthodes, dernière fenêtre), worker d'incidents, API, Alertmanager, Grafana | `GET /api/v1/topology`, `GET /api/v1/live` |
| Signaux qui circulent | bleu = collecte (au rythme réel de chaque cible), vert = fenêtre écrite, violet = résultat du modèle, orange = incident et alerte ; un signal part **seulement** quand la base montre une nouvelle écriture | horodatages de `topology` |
| Bandeau | une phrase : tout est à jour, une étape en retard, ou l'incident en cours avec l'heure d'ouverture et l'état de sa notification : **reçue** (seulement si une notification `firing` est enregistrée depuis la dernière ouverture ou réouverture), **attendue** (moins de 3 min), **en retard** (au-delà) | `live` |
| Clic sur un composant | panneau : rôle, ce qu'il fait chaque minute, chiffres en direct | — |
| Visite guidée | 8 étapes qui suivent une minute de bout en bout (pour le jury) | — |
| Rejeu | depuis l'écran Scénarios : la panne rejouée sur le plan, étape par étape, aux heures réelles | `GET /api/v1/episodes` |

## 3. Écran « Mesures » (actualisé toutes les 60 s)

- Choix de la **cible** (cartes avec l'état : normal, anomalie, incident) et de la **période**
  (1 h, 6 h, 24 h, 3 j, 7 j ; au plus 360 points).
- Bilan : minutes mesurées, mesures complètes, minutes anormales selon le modèle, incidents,
  notifications.
- Une courbe par métrique, avec des noms lisibles : utilisation CPU, mémoire utilisée, disque
  utilisé, trafic réseau (entrant / sortant), erreurs réseau, temps de réponse HTTP, réponses HTTP en
  erreur, disponibilité du service (bande d'état). Trait épais = moyenne de l'intervalle, trait fin
  = maximum ; bandes violettes = minutes jugées anormales ; zones rouges = incidents. Le curseur
  est synchronisé entre toutes les courbes. La valeur en tête est celle de la **dernière minute**.
- Les bandes violettes d'une courbe ne montrent que les décisions **de cette métrique** (MAD, seuil
  statique). Le **comportement global** (Isolation Forest, résultat `multivariate`) juge la cible
  entière : il a sa propre bande (anormal, normal, pas de décision) et n'est jamais recopié sur une
  métrique.
- « Minutes mesurées » compte les minutes reçues et les minutes attendues sur la même plage : la
  minute en cours n'est due qu'à partir de W + 30 s, même si l'ETL l'a déjà écrite à W + 18 s
  (jamais plus de 100 %).

## 4. Écran « Scénarios » (actualisé toutes les 60 s)

- **Chaîne de réaction** sur 7 jours : pannes repérées → signalées par le modèle → devenues
  incident → notifiées → résolues, avec les délais médians. Chaque étape compte sur les mêmes
  pannes : la chaîne ne peut que décroître.
- **Repère opérationnel, pas une évaluation** : ces pannes sont déduites des mesures par l'API
  (`basis: operational_inference`). Ce n'est ni la vérité terrain approuvée des expériences, ni une
  précision, un rappel ou un F1 : les scores scientifiques du modèle viennent des rapports
  d'évaluation qualifiés de M3.
- **Frise** des 7 jours, une ligne par cible : couleur = type de panne, losange = détection du
  modèle, triangle = incident ouvert.
- **Détail** d'une panne : les cinq étapes avec leur heure et leur délai, la courbe autour de la
  panne (zoom minute par minute), et « Rejouer sur l'architecture ».

Règle de détection d'une panne (côté API, sans le ML, pour juger le ML) : une minute est « hors
habitude » si la valeur dépasse la médiane de la cible sur la période de plus de
max(6 × 1,4826 × MAD, plancher) — planchers : 2 points de %, 50 ms de latence — ou si le service
est indisponible. Les minutes proches (trou ≤ 3 min) forment une panne ; une seule minute est du
bruit, sauf une indisponibilité. Un incident sans écart de mesure est montré à part (en gris).

## 5. Règles respectées

- **Une absence n'est jamais un zéro** : minute sans mesure = trou dans la courbe ; métrique sans
  décision du modèle = « sans décision », jamais « normal » ; source injoignable = dite injoignable.
- **Même décision que le worker** : pour chaque clé (type + métrique), la première méthode
  exploitable dans l'ordre isolation_forest > mad > static. Isolation Forest écrit la clé
  `multivariate` : c'est un signal global de la cible, exposé à part (`ml_global`), qui ouvre son
  propre type d'incident.
- **Lecture seule** : les requêtes ouvrent une transaction `read_only` avec le rôle `aiops_api` ;
  Prometheus, Alertmanager et Grafana sont lus par leurs routes de lecture (Grafana : `/api/health`,
  sans identifiant). Réponses limitées à 8 Mo, délai 2,5 s, résultat partagé 5 s (l'écran ne
  multiplie pas les requêtes).
- **Sécurité** : jeton de lecture obligatoire sur toutes les routes de données ; page servie avec
  `Content-Security-Policy` (`default-src 'none'`, scripts, styles et polices du même site
  seulement, aucune intégration dans un cadre), `nosniff`, `no-referrer` ; aucune ressource externe
  (polices IBM Plex servies localement, licence OFL dans `ui/fonts/`) ; les données sont insérées
  comme texte (aucune injection HTML possible).
- **Accessibilité** : navigation au clavier, focus visible, animations coupées si le système
  demande moins de mouvement.
- **Niveau 1** : HTML/CSS/JS (modules ES) sans bibliothèque, servi par l'API existante. Pas de
  React, pas de nouveau service.

## 6. Configuration

Le conteneur `aiops-api` lit `PROMETHEUS_URL`, `ALERTMANAGER_URL` et `GRAFANA_URL`
(`deploy/m4/compose.yml`, réseau de la stack s1). Une variable absente : la section correspondante
de la topologie dit « non configuré », le reste fonctionne.

## 7. Limites connues

- Les **libellés de scénario** (`experiment_runs`, M2) ne sont pas lisibles par le rôle `aiops_api` :
  une panne se voit par son effet (écart de mesure, détection, incident).
- Tant que le ML n'est pas déployé sur node0, la colonne « détectée par le modèle » reste vide et le
  worker attend le ML jusqu'à 3 min par fenêtre : c'est l'état réel, il est affiché tel quel.
- La détection des pannes est limitée à 20 000 minutes anormales sur la période.
- Écran conçu pour 1366 px de large et plus (utilisable dès 1024 px).
