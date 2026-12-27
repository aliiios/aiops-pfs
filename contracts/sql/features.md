
# AIOps — Contrat d'entrée SQL/ML v1

## 1. Objectif

Ce contrat définit les données produites par l'ETL M2,
stockées dans PostgreSQL et consommées par M3 et M4.

- Version : 1
- Producteur : M2
- Consommateurs : M3 et M4
- Table PostgreSQL : public.features
- Source des métriques : contracts/metric.yml

## 2. Fenêtres temporelles

- Collecte Prometheus : 15 secondes
- Fenêtre d'agrégation : 60 secondes
- Pas entre fenêtres : 60 secondes
- Fuseau horaire : UTC
- Délai de grâce : 15 secondes
- Échantillons attendus : 4
- Minimum d'échantillons utilisables : 3

Une fenêtre terminant à 18:00:00Z représente
l'intervalle (17:59:00Z, 18:00:00Z].

La clé primaire est (target_id, window_end).

## 3. Schéma SQL

| Champ | Type SQL | Unité / Description |
|---|---|---|
| target_id | TEXT | Identifiant stable de la cible |
| window_end | TIMESTAMPTZ | Fin de fenêtre UTC |
| cpu_pct | DOUBLE PRECISION | Pourcentage |
| ram_pct | DOUBLE PRECISION | Pourcentage |
| disk_pct | DOUBLE PRECISION | Pourcentage |
| net_rx_Bps | DOUBLE PRECISION | Octets/s |
| net_tx_Bps | DOUBLE PRECISION | Octets/s |
| net_err_ps | DOUBLE PRECISION | Erreurs/s |
| uptime_s | DOUBLE PRECISION | Secondes |
| latency_ms | DOUBLE PRECISION | Millisecondes |
| err_pct | DOUBLE PRECISION | Pourcentage |
| availability | SMALLINT | 0 ou 1 |
| counts | JSONB | Échantillons utilisables par métrique |
| quality | TEXT | valid, partial ou missing |
| schema_version | INTEGER | Version du contrat |
| ingested_at | TIMESTAMPTZ | Date d'ingestion |

Toutes les colonnes numériques de métriques sont nullables.

Les identifiants SQL net_rx_Bps et net_tx_Bps
conservent leur casse et nécessitent des guillemets
doubles dans les requêtes SQL.

## 4. Catalogue des cibles

| target_id | Serveur | Profil | Environnement |
|---|---|---|---|
| s1.host | node0 | host | stable |
| s2.host | node1 | host | stable |
| s3.host | node2 | host | lab |
| s3.lab-api | node2 | lab_api | lab |

Le fichier contracts/metric.yml constitue la source
de référence des cibles et de leurs profils.

## 5. Profils de métriques

### Profil host

Métriques obligatoires :

- cpu_pct
- ram_pct
- disk_pct
- net_rx_Bps
- net_tx_Bps
- net_err_ps
- uptime_s

Métriques non applicables :

- latency_ms
- err_pct
- availability

### Profil lab_api

Métriques obligatoires :

- cpu_pct
- ram_pct
- latency_ms
- err_pct
- availability

Métriques non applicables :

- disk_pct
- net_rx_Bps
- net_tx_Bps
- net_err_ps
- uptime_s

## 6. Agrégation

Les métriques numériques sont agrégées par moyenne
sur une fenêtre de 60 secondes, sauf indication
contraire dans contracts/metric.yml.

La disponibilité utilise le minimum des valeurs :

- 1 : toutes les sondes utilisables ont réussi.
- 0 : au moins une sonde utilisable a échoué.
- NULL : aucune mesure utilisable.

La qualité de la fenêtre doit également être prise
en compte pour interpréter la disponibilité.

## 7. Qualité des données

### valid

Toutes les métriques requises possèdent une valeur
utilisable et au moins 3 échantillons utilisables.

### partial

Certaines mesures requises sont utilisables,
mais au moins une métrique obligatoire est incomplète.

### missing

Aucune mesure requise exploitable n'est disponible.

## 8. Valeurs manquantes

- Une valeur absente est représentée par SQL NULL.
- En JSON, elle est représentée par null.
- Une valeur absente ne doit jamais être remplacée par 0.
- NaN et les valeurs infinies sont rejetées.
- Les métriques non applicables restent à NULL
  sans dégrader la qualité de la fenêtre.
- counts contient uniquement les métriques applicables.
- Chaque count est compris entre 0 et expected_samples (4).
- L’ETL agrège tous les échantillons valides de la fenêtre;
  si le jitter dépasse 4 points, le count est plafonné à 4
  et l’ETL journalise le nombre brut.
- Une métrique requise absente possède un count de 0.
- Un taux d'erreur inconnu en l'absence de requêtes
  ne doit pas être remplacé par 0 %.

## 9. Identification des fenêtres saines

Une fenêtre valide n'est pas nécessairement saine.

Les fenêtres d'entraînement saines sont sélectionnées
selon les conditions suivantes :

1. quality = valid.
2. La fenêtre est entièrement comprise dans une
   période saine explicitement identifiée.
3. Aucun scénario de panne n'affecte la cible
   pendant cette période.
4. Les contrôles de santé indépendants sont satisfaits.
5. La fenêtre ne chevauche pas une phase de transition
   ou de récupération non confirmée.

Les résultats des modèles ML ne sont pas utilisés
pour définir la vérité terrain.

Les intervalles expérimentaux seront documentés
dans experiment_runs et les labels seront conservés
séparément des variables d'entrée des modèles.

Le format précis des phases normales, anormales
et de récupération reste à valider avec M1 et M3.

## 10. Utilisation par le Machine Learning

- Entraînement : fenêtres saines confirmées.
- Validation : périodes et expériences indépendantes
  utilisées pour calibrer les modèles.
- Test : expériences indépendantes jamais utilisées
  pour ajuster les modèles.

La séparation est chronologique et effectuée par run.

Une marge temporelle évite les chevauchements entre
les partitions, selon la profondeur d'historique
et l'horizon de prévision.

Les variables run_id, partition et les labels
ne doivent pas être utilisées comme features ML.

Les fenêtres partial ou missing ne doivent pas
produire une décision ML considérée comme valide.

## 11. Exemple de requête PostgreSQL

    SELECT f.*
    FROM public.features AS f
    WHERE f.target_id = 's3.host'
      AND f.quality = 'valid'
    ORDER BY f.window_end ASC;

Cette requête sélectionne les fenêtres valides,
pas nécessairement les fenêtres saines.

## 12. Fixtures

- contracts/fixtures/sql/feature_host.json
- contracts/fixtures/sql/feature_lab_api.json

Ces deux fichiers sont des exemples synthétiques
du format contractuel v1.

Ils ne constituent pas des mesures CloudLab réelles.

## 13. Statut

Contrat v1 proposé par M2 pour validation par M3 et M4.

Les migrations SQL, les tests d'intégration et
l'implémentation complète de l'ETL sont en cours.
