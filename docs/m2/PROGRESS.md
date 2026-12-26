# PFS AIOps M2 — suivi d’avancement

Dernière mise à jour : 2026-12-26 (UTC)  
Branche de travail : `feat/m2-backup-restore`  
`origin/main` observé : `b3917a2`

Ce document suit l’état GitHub et les worktrees consultés le 26 décembre 2026. Les écarts indiqués sont calculés par rapport à `origin/main`; « derrière / devant » compte les commits non partagés par ancêtre, donc un PR fusionné avec un merge commit peut apparaître derrière sans avoir de commits uniques encore à intégrer.

## État courant

- `feat/m2-backup-restore` est propre, poussée et à jour; tête `c46bafa`, 0 commit derrière / 30 devant `origin/main`. La branche a intégré `origin/main` par merge sans réécriture ni force-push.
- PR [#62](https://github.com/aliiios/aiops-pfs/pull/62) est ouverte, mergeable et ses cinq jobs Actions sont verts sur `c46bafa`. M1 a approuvé le 26 décembre après vérification des preuves offsite. Les revues M3/M4 restent attendues; les anciennes revues `CHANGES_REQUESTED` restent dans l’historique.
- La branche `fix/m2-etl-m3-counts` est créée et poussée à `0ebc762` depuis `origin/main`, avec un correctif ETL/M3 et tests. PR [#74](https://github.com/aliiios/aiops-pfs/pull/74) ouverte vers `main`; revue M3 attendue.
- Issue [#14](https://github.com/aliiios/aiops-pfs/issues/14) reste ouverte jusqu’à la fusion de la PR. La PR ne sera pas fusionnée sans autorisation explicite.
- Le timer utilisateur `aiops-m2-offsite.timer` est activé. Son exécution planifiée de 21:37 UTC a rapatrié `aiops-20261226T213000Z-1852745`; le timer était actif avec prochain lancement à 21:47 UTC lors du dernier contrôle.
- Dernière restauration isolée documentée : backup `aiops-20261226T210000Z-1846003`; SHA-256 validé, 8 tables et 2 cursors concordants, privilèges validés, hashes de mots de passe exclus, RPO 1315.519 s, RTO 10 s. Le restore a réussi avec un shim SSH configuré pour échouer si appelé; aucune invocation n’a eu lieu. Voir [l’evidence JSON](evidence/restore-offsite-20261226T210000Z-1846003.json) et [le runbook](backup_restore.md).
- Aucune production CloudLab, sauvegarde ou donnée de production n’a été modifiée ou supprimée.

## Branches et worktrees M2

| Référence | État par rapport à `origin/main` | PR / statut connu | Observation |
|---|---:|---|---|
| `feat/m2-backup-restore` (local + remote) | 0 derrière / 30 devant | #62 ouverte | Tête `c46bafa`; worktree principal, propre. |
| `feat/m2-completion` (local seulement) | 11 derrière / 1 devant | Aucun PR identifié | Pointe sur `b1b0277`, patch local de normalisation avec plafond de compteurs. |
| `feat/m2-ground-truth` (local) | 11 derrière / 1 devant | #61 fusionnée; remote à `b92a606` | Le commit local supplémentaire est aussi `b1b0277`; ne pas confondre avec le contenu déjà fusionné de PR #61. |
| `feature/m2-etl-observability` (local seulement) | 11 derrière / 1 devant | Aucun PR identifié | Même pointe `b1b0277` que les deux refs locales ci-dessus. |
| `feat/m2-data-schema` (local + remote) | 152 derrière / 0 devant | #43 fusionnée | Branche historique; worktree associé détaché sur `1728d29`, propre. |
| `feat/m2-etl` (local + remote) | 100 derrière / 0 devant | #50 et #58 fusionnées | Travail intégré à `main`. |
| `feat/m2-etl-deployment` (local + remote) | 89 derrière / 0 devant | #59 fusionnée | Déploiement S1 documenté et réalisé. |
| `feat/m2-input-contract` (local + remote) | 160 derrière / 0 devant | #42 fusionnée | Worktree `aiops-pfs-contracts`, propre. |
| `feat/m2-migration-005` (local + remote) | 110 derrière / 0 devant | #57 fusionnée | Migration et checkpoint worker intégrés. |
| `feat/m2-prometheus-client` (local + remote) | local : 158 derrière / 0 devant; remote : 99 derrière / 0 devant | #47 et #58 fusionnées | Branche historique; les deux pointes sont intégrées dans `main`. |
| `fix/m2-etl-extra-samples` (remote) | 29 derrière / 2 devant | #71 fusionnée | PR fusionnée par merge; la correction accepte les échantillons supplémentaires. |
| `fix/m2-etl-m3-counts` (local + remote) | 0 derrière / 1 devant | #74 ouverte | Tête `0ebc762`; limite le count à 4 tout en agrégeant tous les samples et valide les fenêtres auprès du schéma M3. Worktree sous `/tmp/aiops-pfs-m2-etl-counts`. |

Les trois références locales `feat/m2-completion`, `feat/m2-ground-truth` et `feature/m2-etl-observability` ne sont pas poussées et partagent `b1b0277`. Elles sont conservées. Le worktree `aiops-pfs-schema` est détaché et propre; aucun worktree n’a été supprimé. La branche locale `main` est ancienne; les comparaisons ci-dessus utilisent `origin/main`.

## Pull requests M2

| PR | Sujet | État |
|---:|---|---|
| #42 | Contrat SQL/ML et fixtures | Fusionnée; liée à #10 et #13. |
| #43 | Schéma PostgreSQL, rôles, vues et tests | Fusionnée; liée à #10. |
| #47 | Client Prometheus `query_range` | Fusionnée; liée à #11. |
| #50 | ETL incrémental | Fusionnée dans la branche ETL; #58 l’a ensuite intégrée à `main`. |
| #57 | Migration 005, incidents et checkpoint isolé | Fusionnée; liée à #10. |
| #58 | Intégration ETL incrémentale | Fusionnée; liée à #12. |
| #59 | Déploiement PostgreSQL/ETL S1 | Fusionnée; refs #15/#16, dont certains critères restent ouverts. |
| #61 | Ground truth et datasets versionnés | Fusionnée; #13 reste ouverte pour la suite du dataset. |
| #62 | Sauvegarde, rétention et restauration offsite | Ouverte, mergeable, cinq jobs CI verts, approbation M1; revues M3/M4 attendues. |
| #71 | Échantillons ETL supplémentaires | Fusionnée; le comptage est ajusté par #74 pour respecter la borne du contrat M3. |
| #74 | Compteur ETL plafonné à la limite v1 | Ouverte; 16 tests ciblés, 207 tests data/ETL, Ruff F verts; revue M3 attendue. |

## Issues M2

| Issue | État | Réalisé | Reste à faire / dépendance |
|---:|---|---|---|
| #10 — contrat SQL/JSON, migrations, rôles | Fermée | Contrat v1, migrations 001–005, rôles/vues, fixtures et validations SQL fusionnés. | Rien d’identifié à ce stade; dépendances historiques M3/M4 satisfaites pour le schéma v1. |
| #11 — client Prometheus | Fermée | Requêtes, parsing, erreurs, retries et tests intégrés. | Rien d’identifié. |
| #12 — ETL, upsert, watermark | Fermée | Pipeline incrémental, idempotence, reprise et tests. | Follow-up M2/M3 sur les compteurs dans `fix/m2-etl-m3-counts`; branche poussée, PR distincte en attente d’autorisation. |
| #13 — runs ground truth/datasets | Ouverte | Pipeline, manifests, SHA-256, splits chronologiques et dataset initial `cloudlab-lab-api-20261220-v1` livrés via #61. | Ajouter les runs requis, produire/geler l’évaluation J10 et obtenir l’accord M3 sur les besoins d’historique/modèles. Dépend de nouvelles expériences approuvées avec M1 et validation M3. |
| #14 — backup/restore | Ouverte | Implémentation, test sans SSH, RPO/RTO, timer et preuves prêts dans #62. | Revue M1/M3/M4 puis fusion autorisée par le propriétaire. |
| #15 — Dockerfile ETL, health/metrics, tests | Ouverte | Dockerfile non-root, tests unitaires/SQL/ETL PostgreSQL, CI et logs structurés présents. | Les endpoints HTTP `/health` et `/metrics` n’existent pas dans `data/etl`; préciser/intégrer l’exposition de métriques et la healthcheck, puis mettre à jour la documentation. Le dossier de tests utilise `unittest` même si le texte d’issue mentionne pytest. |
| #16 — documentation data et bilan individuel | Ouverte | Docs de schéma, ETL, déploiement, datasets et DR présentes. | Aucun data card ni bilan individuel M2 explicite trouvé dans les chemins docs inspectés; consolider le runbook/demo et faire relire. Le bilan individuel peut nécessiter les attentes de format du cours. |

## Dépendances M1, M3 et M4

- **M1** fournit l’infrastructure CloudLab, Prometheus, les scénarios et métadonnées d’expériences, ainsi que les contraintes réseau/firewall. L’issue M1 [#8](https://github.com/aliiios/aiops-pfs/issues/8) est ouverte et demande des tests de reprise/overhead avec M2. Les jeux J10 et les runs approuvés de #13 dépendent de la coordination M1.
- **M3** consomme le contrat `features` et les watermarks pour entraînement/inférence. Une incompatibilité a été corrigée dans `fix/m2-etl-m3-counts`: `data/etl/normalization.py` agrège les cinq samples de jitter mais émet un count plafonné à 4, comme l’exige `ml/src/input_validation.py`; le nombre brut est journalisé. La correction et les tests du contrat M3 sont poussés à `0ebc762`. PR #74 ouverte; revue M3 attendue.
- **M4** dépend des rôles/permissions et cursors incident worker introduits avec #57 et consomme PostgreSQL/API/dashboard. M4 doit relire la restauration, les privilèges et la cohérence des checkpoints dans #62; les scénarios incident worker/API partagent aussi la base de données M2.

## Tests vérifiés le 2026-12-26

- Offsite : 6 tests dédiés passés; restauration réelle de l’archive locale avec SSH bloqué, SHA-256, tables, cursors et privilèges validés.
- ETL/data sur `feat/m2-backup-restore` : 209 tests passés; 10 tests PostgreSQL ignorés en mode unitaire. Exécution séparée en PostgreSQL jetable : migrations 001–005 et smoke SQL passés, 1 test ETL d’ingestion et 9 tests repository passés sur port local isolé `25432`.
- Correctif ETL/M3 `fix/m2-etl-m3-counts` : 16 tests normalization/jitter passés; 207 tests data/ETL passés, 10 cas PostgreSQL ignorés en mode unitaire; Ruff `F` passé sur les trois fichiers Python modifiés.
- Rétention : 6/6; scénarios jetables disque et indisponibilité/reprise PostgreSQL passés.
- ML : Ruff passé; 338 tests passés, 7 ignorés.
- API : 168 tests passés, 24 ignorés.
- Infrastructure : Compose validé, `promtool` a validé la config et deux fichiers de règles, build `lab-api` passé.
- GitHub Actions du head PR #62 `c46bafa` : Infrastructure, Data, ML, API et PostgreSQL — tous réussis. M1 a laissé une approbation sur #62 le 26 décembre à 21:55 UTC.

Le test PostgreSQL a d’abord rencontré `15432` occupé par le conteneur local existant `aiops-m2-dev-postgres-1`. Ce conteneur n’a pas été arrêté ni modifié. Le runner accepte maintenant `M2_TEST_PG_PORT` (défaut inchangé à `15432`); les intégrations ont passé sur `25432`.

## Prochaines étapes

1. Obtenir une revue M3 de la PR #74; les tests et le push sont déjà faits.
2. Définir le plan d’implémentation de `/health` et `/metrics` pour #15, avec les besoins de scraping/réseau du déploiement M1.
3. Coordonner M1/M3 sur les runs approuvés, la composition et le gel du dataset J10 pour #13.
4. Compléter le data card et le bilan individuel/documentation #16; demander le format attendu si le cours l’impose.
5. Obtenir les revues M1/M3/M4 de #62. Ne pas fusionner #62 ni aucune PR dans `main` sans autorisation explicite.

## Historique de mise à jour

- 2026-12-26 : inventaire branches/worktrees, PRs #42–#71 et issues M2; restauration offsite/timer/tests/CI vérifiés; incompatibilité de compteur M2/M3 identifiée.
- 2026-12-26 : correctif M2/M3 `0ebc762` testé et poussé; PR #74 ouverte. CI de #62 verte et approbation M1 reçue.
- 2026-12-26 : lecture seule CloudLab : manifest et 7 fichiers du dataset `cloudlab-lab-api-20261220-v1` valides sur node-0; même chemin absent sur node-1; node-2 contient des métadonnées `.ndjson` de runs; PostgreSQL node-0 rapporte 6 runs `done`, 1 `aborted`, 1 `running`. Cela ne confirme pas encore la réplication dataset sur node-1. Aucun contenu de run ni secret n’a été lu. Aucune donnée modifiée. Aucun branch/backup/worktree supprimé.
