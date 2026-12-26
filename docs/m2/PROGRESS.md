# PFS AIOps M2 — suivi de conformité Niveau 1

Dernière analyse : 2026-12-26 (audit prioritaire ground truth et PR)
Branche principale de travail : feat/m2-backup-restore
Référence main : origin/main b3917a2 (fetch du 2026-12-26)
Cadrage officiel : PDF 21 pages du 2026-12-18, SHA-256 3c0a279029f01281613082613502a2f5a28a8a605ac246c23d3a3d3f33c449a3. Voir aussi docs/m2/PLAN.md.

Ce document distingue code présent, tests, validation réelle et seuils mesurés. Une issue clôturée ne suffit pas à conclure que le cadrage PDF est satisfait.

## Synthèse d’acceptation

| Domaine | Classement | État fondé sur le dépôt/proofs |
|---|---|---|
| Contrat SQL/JSON, migrations 001–005, rôles/vues | Réalisé et validé | #42/#43/#57 fusionnées; smoke SQL et permissions passés sur base jetable; contrats v1 documentés. |
| Prometheus query_range et ETL transactionnel | Réalisé, exploitation partiellement validée | #47/#58 et #12 fermées; tests de parser, unité, retry, replay et PostgreSQL passés; preuve CloudLab de reprise disponible. Les seuils de couverture saine et lag p95 du PDF ne sont pas mesurés ici. |
| Compatibilité count ETL → M3 | Réalisée sur branche isolée, pas encore intégrée/validée par M3 | Commit 0ebc762, PR #74 ouverte et mergeable; 16 tests ciblés, 207 data/ETL, Ruff F passés; 10 cas PostgreSQL ignorés en mode unitaire. |
| Dataset / ground truth | Pipeline validé; dataset final J10 partiel | #61 et outils testés; dataset pilote cloudlab-lab-api-20261220-v1 vérifié sur node-0 et sur node-1 au chemin /home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261220-v1/; les 8 sommes sont valides. Le pilote se concentre sur s3.lab-api et une expérience CPU pressure. Jeu J10 multi-runs/final, data card et acceptation M3 restent à faire. |
| Sauvegarde, rétention et restauration | Restore indépendante validée; PR et revues en attente | #62 ouverte, mergeable, M1 approuve. Preuve offsite 2026-12-26 : checksum, 8 tables, 2 cursors, rôles, hashes exclus, RPO 1315.519 s, RTO 10 s. Timer offsite activé. M3 et M4 sont demandés comme reviewers (vérifié le 2026-12-26); aucun merge effectué. |
| Docker ETL / santé / métriques | Partiel | Dockerfile non-root, Compose, logs JSON, tests unitaires et PG présents. Le service ETL n’expose ni /health ni /metrics et Compose ETL n’a pas de healthcheck. Les endpoints M4 ne démontrent pas la santé/fraîcheur ETL. |
| Documentation/data card/bilan et démo finale | Partiel | Schéma, ETL, datasets, déploiement, DR et preuves documentés. Data card autonome, bilan M2 au format du cours et démonstration finale non attestés. |

## État Git

Comparaison de références par ancêtres contre origin/main b3917a2, lue depuis ef760d5 avant ce commit documentaire :

| Branche | Derrière / devant | PR / observation |
|---|---:|---|
| feat/m2-backup-restore, locale et distante | 0 / 31 | #62 ouverte; tête locale/remote ef760d5, worktree principal propre au dernier contrôle. CI cinq jobs était verte sur c46bafa; ef760d5 est une mise à jour documentaire et aucun run n’a été retourné pour ce SHA. |
| fix/m2-etl-m3-counts, locale et distante | 0 / 1 | #74 ouverte; commit 0ebc762; PR CI réussie; worktree /tmp/aiops-pfs-m2-etl-counts. |
| feat/m2-ground-truth-sync, locale et distante | 0 / 7 | Nouvelle branche issue #13, base origin/main b3917a2; suivi seulement, code automation à venir après clarification du transfert M1; worktree /tmp/aiops-pfs-m2-ground-truth-sync. |
| feat/m2-completion, locale seulement | 11 / 1 | Pointe b1b0277, aucun PR; branche conservée. |
| feat/m2-ground-truth, locale | 11 / 1 | #61 fusionnée; commit local b1b0277 en plus du remote b92a606. |
| feature/m2-etl-observability, locale seulement | 11 / 1 | Pointe b1b0277; aucun PR; branche conservée. |
| feat/m2-data-schema, locale + remote | 152 / 0 | #43 fusionnée; worktree schema détaché propre à 1728d29. |
| feat/m2-etl, locale + remote | 100 / 0 | #50 puis #58 intégrées. |
| feat/m2-etl-deployment, locale + remote | 89 / 0 | #59 fusionnée. |
| feat/m2-input-contract, locale + remote | 160 / 0 | #42 fusionnée; worktree aiops-pfs-contracts propre. |
| feat/m2-migration-005, locale + remote | 110 / 0 | #57 fusionnée. |
| feat/m2-prometheus-client | local 158 / 0; remote 99 / 0 | #47/#58 fusionnées; branche historique. |
| fix/m2-etl-extra-samples, remote | 29 / 2 | #71 fusionnée; branche conservée. |
| main locale | 88 / 0 | Retard historique; comparaison des tâches faite contre origin/main, ne pas utiliser cette main locale comme référence. |

Les écarts de branches historiques ne signifient pas que leurs fonctionnalités manquent de main. Ne pas les rebaser/synchroniser sans besoin concret. Les worktrees recensés sont le principal, aiops-pfs-contracts, aiops-pfs-schema détaché, /tmp/aiops-pfs-m2-etl-counts et /tmp/aiops-pfs-m2-ground-truth-sync; aucun n’a été supprimé. Les branches locales b1b0277 ne sont pas poussées. Aucun travail local préexistant n’a été écrasé.

## PR et issues M2

| Élément | État | Lecture d’acceptation |
|---|---|---|
| #42 contrats SQL/ML | Fusionnée | Contrat/features et fixtures. |
| #43 schéma PostgreSQL | Fusionnée | Tables, rôles, vues et tests; validation SQL réelle jetable. |
| #47 client Prometheus | Fusionnée | Client et tests; smoke live documenté. |
| #50 ETL | Fusionnée dans la branche de travail ETL | #58 porte l’intégration à main. |
| #57 migration 005 | Fusionnée | Historique incident/checkpoint worker. |
| #58 intégration ETL | Fusionnée | Upsert/watermark/ingestion. |
| #59 déploiement PostgreSQL/ETL | Fusionnée | Déploiement S1 documenté; critères #15/#16 non entièrement satisfaits. |
| #61 datasets/ground truth | Fusionnée | Outils et dataset pilote; issue #13 reste ouverte pour le final J10. |
| #62 backup/restore | Ouverte, mergeable | Approbation M1; CI cinq jobs verte sur c46bafa; M3/M4 restent à consulter. Ne pas merger sans autorisation. |
| #71 échantillons supplémentaires | Fusionnée | A permis l’agrégation de samples supplémentaires; contrat count actuel corrigé séparément par #74. |
| #74 plafond count ETL v1 | Ouverte, mergeable | PR CI réussie sur 0ebc762; revue M3 attendue. |

Issues : #10, #11 et #12 fermées; #13 datasets/J10, #14 backup/restore, #15 Docker/health/metrics/tests et #16 documentation/bilan ouvertes. Issue M1 #8 reste ouverte et partage les essais reprise/overhead avec M2.

## Contrôles de données et CloudLab

- Lecture seule sur node-0 le 2026-12-26 : manifest et sept fichiers du dataset cloudlab-lab-api-20261220-v1 valides par SHA-256.
- La copie consommateur du pilote existe sur node-1 au chemin documenté dans docs/m2/datasets.md (/home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-20261220-v1/); le manifest annonce 174 features et les 8 sommes passent. Le chemin /srv/aiops/m2/datasets est le côté producteur node-0, pas le chemin node-1.
- node-0 staging M1, lu sans écriture : 453 fichiers avec manifest SHA-256 (453/453 valides), 150 UUID uniques. Importer existant : completed 144 done, interrupted 4 aborted, status-repair 1 done, validation-only 1 done; aucun doublon, 1 cas config_hash inconnu sans config.json. Les 144 completed ont 8 510 fenêtres valides; les 4 aborted 83 valides; status-repair 60 valides; validation-only 3 valides + 1 partial.
- Prévision DB (transaction unique) : 148 insertions + 1 transition running→done; 0 doublon/conflit attendu; le validation-only reste exclu de ce premier lot faute de décision sur CF6C. Rejeu attendu : 149 unchanged. Aucun write effectué; autorisation regroupée du propriétaire en attente. Backups S1/S2 23:00/23:05 UTC sont vérifiés sans échec de checksum.
- node-2 : agrégat de lecture au 2026-12-26 : 160 répertoires run, 159 started, 158 finished, 153 configs; le producteur a davantage de données que le snapshot staging. La plupart des configs sont healthy_variable; pas de littéral CF6C dans les configs parcourues. Node-0 ne peut pas se connecter en SSH à node-2 et le compte courant ne peut pas lire le spool; automatisation sync bloquée sur un canal restreint à convenir avec M1.
- CF6C ne figure pas dans les champs run_id/scenario/target/config_hash/expected_symptoms examinés du staging/DB. Le candidat container_failure_validation est en validation-only (4 fenêtres, dont 1 partial), mais son lien à CF6C n’est pas prouvé et il reste hors dataset/import jusqu’à confirmation M1/M3.
- Aucune donnée n’a été modifiée. Pas de test de panne sur PostgreSQL de production. Pas de secret, archive ou clé affiché.
- Une ancienne preuve ETL de reprise après perte Prometheus indique 6 fenêtres, 24 feature rows, 18 valid (75 %) et 6 partial. C’est une observation de reprise après incident, pas un essai de couverture saine ≥95 %.

## Tests et preuves déjà réalisés (non relancés pour cette analyse)

- Branche backup/restore : 6 tests offsite; data/ETL 209 passés et 10 tests PostgreSQL ignorés en mode unitaire; migrations 001–005, smoke SQL, test ETL integration 1 et repository 9 passés en PostgreSQL jetable sur port 25432.
- Retention : 6/6; scénarios jetables disque et indisponibilité/récupération DB passés.
- Restore indépendante : backup aiops-20261226T210000Z-1846003, SHA-256 validé, 8 tables, 35 336 feature rows, 2 cursors, droits applicatifs conservés, secrets exclus; RPO 1315.519 s / RTO 10 s.
- Branche #74 : 16 tests normalisation/jitter; 207 tests data/ETL; 10 tests PostgreSQL ignorés; Ruff F sur les trois fichiers Python passés.
- ML : Ruff et 338 tests passés, 7 ignorés. API : 168 passés, 24 ignorés. Infrastructure Compose/promtool/build validés.
- Le conteneur PostgreSQL local préexistant sur 15432 a été préservé; tests PostgreSQL sur port 25432.

## PR et revue vérifiées le 2026-12-26

| PR | État actuel | Action requise / proposition |
|---|---|---|
| #62 | Ouverte, CLEAN, reviewDecision APPROVED, head 7df627b; checks 5/5 verts au run 52017985514; reviewers M3 (aliiios) et M4 (ilyasZAOUIA) demandés | Aucun nouveau test restore relancé. Attendre les revues; ne pas merger.
| #74 | Ouverte, CLEAN, head 0ebc762; checks 5/5 verts au run 52014535157; reviewer M3 demandé | Attendre validation sémantique counts par M3.
| #68 | Ouverte, CLEAN, head 0c8a215; checks 5/5 verts, review CHANGES_REQUESTED M1 | Demande M1 sur scénario d’origine contre healthy-only et test régression fault étiqueté normal toujours ouverte. Proposition M2 : REQUEST_CHANGES après inspection; ne pas publier sans accord.
| #69 | Ouverte, CLEAN, head ee11b17; checks 5/5 verts, review CHANGES_REQUESTED M1 | Demande M1 de rejeter IsolationForest non entraîné au démarrage + test régression toujours ouverte. Proposition : REQUEST_CHANGES après inspection; ne pas publier sans accord.
| #73 | Ouverte, CLEAN, head 0504f37; checks 5/5 verts, reviewer M2 demandé, aucune review | M1 CD2/CD3; tests déclarés mockés, publication/scanning live non vérifiés. Proposition COMMENT avec cette limite si les diffs restent conformes; ne pas publier sans accord.

#74 description et demande M3 documentées. Aucune review #68/#69/#73 n’a été publiée par M2.

## Dépendances et blocages

- M1 : labels/cibles Prometheus, règles/scrape, réseau, interprétation de santé/fraîcheur ETL, runs autorisés et limites du lab. Pour #8, preuves de reprise, restart exporter, overhead et réseau négatif sur clone.
- M3 : sémantique de counts, history/lookback/horizon, validation du split/J10, modèle de lecture et acceptation de la copie dataset sur S2.
- M4 : rôles, vues/features, incident worker, représentation de santé et lecture des preuves DR.
- Blocage technique #15 : décision d’interface et de scraping de santé ETL; le processus batch actuel ne sert pas HTTP.
- Blocage #13/#16 : runs approuvés/jeu final et attentes de format du data card/bilan.

## Prochaines étapes ordonnées

1. Obtenir la décision regroupée sur l’import CloudLab des 149 enregistrements (148 insertions et 1 mise à jour); préserver le cas validation-only jusqu’à confirmation CF6C.
2. Obtenir la revue M3 de #74 et valider le contrat counts; suivre CI de la PR.
3. Cadrer la télémétrie ETL avec M1/M4, puis fermer l’écart /health, /metrics et healthcheck sans refaire le worker existant.
4. Coordonner les runs M2 disk/DB jetables et l’apport M1/M3 au dataset J10; produire manifest, splits, audit de fuite et mesure réelle.
5. Produire le nouveau dataset immuable et vérifier son transfert au chemin node-1 déjà convenu; exclure CF6C du training et faire valider tout usage validation/test par M1/M3.
6. Développer l’automatisation sur une branche M2 dédiée; M1 doit fournir un canal sync restreint depuis node-2. Demander une autorisation séparée avant installation/activation CloudLab.
7. Mesurer couverture saine, lag p95, stale, replay sans doublon et conserver les dénominateurs; ne pas substituer les tests unitaires à ces mesures.
8. Obtenir les revues M3/M4 de #62; conserver les preuves existantes, ne modifier pas la production et ne fusionner aucune PR.
9. Compléter data card, bilan individuel et preuve de démo J13/J14 à partir de résultats existants; appliquer le format de cours lorsque fourni.

## Historique

- 2026-12-26 : analyse intégrale du cadrage officiel 21 pages; inventaire GitHub/branches/worktrees et comparaison des livrables M2.
- 2026-12-26 : rédigé docs/m2/PLAN.md et ajouté AGENTS.md M2, fondés sur les écarts observés. Le plan sépare les exigences déjà validées, partielles et non mesurées.
- 2026-12-26 : audit staging ground truth et vérification read-only DB/backup/node-1; correction du chemin dataset consommateur; aucune écriture DB ni publication. GitHub CLI authentifié comme Andahmou-Mouatassime.
- 2026-12-26 : demandé reviewers M3/M4 à #62 et reviewer M3 à #74; #68/#69 changerequests restent ouverts; aucun avis ni merge émis. Relecture des diffs confirme l’absence des deux tests de régression demandés dans #68/#69; #73 contient un pipeline de promotion par digest mais validation live non effectuée. Checks actuels #62/#74/#68/#69/#73 sont 5/5 verts.
- 2026-12-26 : suivi copié dans la branche isolée feat/m2-ground-truth-sync; worktree sous /tmp/aiops-pfs-m2-ground-truth-sync, base origin/main b3917a2; suivi committé (33d7a2c) et branche poussée sans force-push. Aucun fichier de la PR #62 n’a été modifié après ce transfert. Le PR #13 dédié reste à ouvrir après code et tests de l’automatisation.
