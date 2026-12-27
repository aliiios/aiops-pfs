# Protocole minimal de validation ETL en période saine

## Définir la période avant de mesurer

- Consigner avec M1 les bornes UTC, le run_id, la cible, le profil, le
  config hash, la révision ETL, la source Prometheus et la preuve de
  santé. Pour une première mesure lab_api, prendre un run sain
  d’environ une heure avec charge k6 et chronologie horodatée. Le
  profil host exige une qualification des cibles correspondantes.
- Fixer à l’avance la cadence et conserver toute la période, y compris
  les minutes de source ou de scrape absent. M1 configure les séries
  de scrape partagées. Une collecte interne en lecture seule peut
  documenter M2 à la même cadence en attendant le scrape partagé.

## Couverture saine

1. Générer par cible toutes les fenêtres UTC `(t−60 s,t]` entièrement
   dans le run. En PostgreSQL READ ONLY, joindre `features` sur
   `(target_id, window_end)` en conservant les clés absentes.
2. Comparer `valid / attendu` à **95 %** par run et cible, et publier
   les comptes partial, missing et absent. Dédupliquer les clés dans
   tout agrégat qui combine des intervalles qui se recoupent.
3. Noter l’instant de lecture après le dernier cycle attendu et
   l’état du checkpoint. En cas d’arrivée tardive, dater la seconde
   lecture et consigner les différences.

## Lag p95 sain

1. Fixer une observation par minute à un offset constant après le
   cycle planifié, par exemple seconde UTC 45. Retenir un scrape frais
   par slot, avec horodatage réel, `up`, jauge lag et curseur. Rapporter
   les slots attendus, reçus, absents et leurs échecs. Les slots manquants
   restent visibles, sans interpolation ni report de valeur.
2. Calculer le rang supérieur `ceil(0,95 × n)` sur
   `latest_closed − checkpoint` et comparer à **90 s**. Si des slots
   manquent, publier le p95 observé et signaler que la mesure est
   incomplète pour l’acceptation.
3. Rapporter aussi la fraîcheur `observation_utc − checkpoint` et
   le délai d’arrivée persisté `ingested_at − window_end`. Indiquer
   les reprises ou upserts qui peuvent modifier le délai persisté.
4. Archiver commit, UUID, config hash, intervalle, numérateurs,
   dénominateurs, traces horodatées et méthode de percentile. Conclure
   pour chaque cible et période ayant effectivement été qualifiée.

Voir [l’audit ETL](etl-operational-audit-20261227.md) pour les définitions
et l’exemple de mesure de continuité après déploiement.
