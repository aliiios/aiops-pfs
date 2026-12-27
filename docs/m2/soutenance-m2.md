# Soutenance M2

| Temps | Démonstration |
|---|---|
| 0:00–0:30 | Montrer la santé ETL et le curseur sur S1. |
| 0:30–1:00 | Afficher les dernières fenêtres, leur qualité et la clé composite. |
| 1:00–1:30 | Montrer les tests jetables de reprise ETL et de rejeu d’import, puis la mesure de couverture historique. |
| 1:30–2:00 | Afficher le RPO/RTO mesuré et le manifest candidat. Préciser les conditions du gel J10. |

Sur S1, depuis `/srv/aiops/m2/project` :

```bash
dc() { sudo docker compose --env-file .env.m2.s1 -f data/compose.s1.yml "$@"; }
dc exec -T etl python -c 'from urllib.request import urlopen; print(urlopen("http://127.0.0.1:9108/health", timeout=5).read().decode())'
dc exec -T postgres psql -X -v ON_ERROR_STOP=1 -U aiops_admin -d aiops <<'SQL'
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SELECT committed_until FROM cursors WHERE source = 'prometheus';
SELECT target_id, window_end, quality FROM features
ORDER BY window_end DESC, target_id LIMIT 8;
ROLLBACK;
SQL
```

Sur le poste et en repli si S1 est inaccessible :

```bash
jq '.samples, .read_only_sql' docs/m2/evidence/etl-s1-20261227.json
jq '{backup_id, snapshot_utc, restored_table_counts, rpo_s, rto_s}' docs/m2/evidence/restore-offsite-20261226T210000Z-1846003.json
```

## Questions techniques

- **Pourquoi le rejeu ne duplique-t-il pas les lignes ?** La clé
  `(target_id, window_end)` identifie une fenêtre. L’upsert et le checkpoint
  partagent la transaction. Un lot échoué repart du dernier état validé.
- **Que veut dire NULL ?** Une valeur indisponible ou inapplicable au
  profil. Zéro reste une valeur mesurée. Counts et qualité décrivent la
  fenêtre.
- **Quels sont les trois délais ?** Le lag ETL soustrait le curseur de
  la dernière fenêtre fermée. La fraîcheur compare le curseur à l’heure
  actuelle. Le délai SQL dépend d’un `ingested_at` susceptible de changer
  au rejeu.
- **Comment éviter les fuites ?** Disjoindre les runs, ordonner les périodes,
  appliquer l’embargo lookback + horizon et séparer labels et features.
  Ajuster sur le train, choisir sur validation, évaluer sur le test gelé.
- **Que mesurent RPO et RTO ?** La perte potentielle depuis le snapshot
  vaut 1 315,519 s dans l’essai. Le délai de reprise est de 10 s.
- **Pourquoi J10 est-il ouvert ?** Le [pilote de 77 fenêtres](DATA_CARD.md)
  valide le format. Le [gel](dataset-readiness-20261227.md) exige davantage
  de runs approuvés et les bornes indépendantes convenues avec M1/M3.
