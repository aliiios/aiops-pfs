# Instructions de travail — dépôt AIOps (périmètre M2)

Ces consignes complètent les consignes générales de l’agent. Elles guident les travaux du membre M2 et ne transfèrent pas à M2 la propriété des composants M1, M3 ou M4.

## Références permanentes

Avant une tâche M2, lire :
- docs/m2/PLAN.md pour le cadrage Niveau 1, la matrice d’écarts et les priorités.
- docs/m2/PROGRESS.md pour les branches, PRs, issues, validations, blocages et changements récents.
- Le PDF officiel local ~/Projects/aiops-context/AIOps_Niveau_1_Architecture_Repartition_14_Jours.pdf quand il est disponible. Le plan indique son SHA-256 pour identifier la version analysée.

Après chaque tâche importante, actualiser docs/m2/PROGRESS.md avec les faits observés, les commandes/tests réellement exécutés, leurs résultats, le commit et les étapes suivantes. Ne jamais déclarer une preuve ou un seuil satisfait sur la base d’un statut d’issue seul.

## Périmètre M2

Propriété M2 : data/etl, data/migrations, data/catalog, data/backup, data/datasets, contracts SQL/JSON communs (avec revue des consommateurs), tests/data, lab/scenarios disque/DB, docs/m2. M2 fournit PostgreSQL, features/runs/datasets, les rôles/vues et les garanties d’ETL/DR.

Garder l’architecture et les contrats v1 existants. Étendre de manière compatible; toute rupture nécessite accord producteur/consommateur, nouvelle version explicite, migration et tests synchronisés. Ne pas recommencer les modules déjà validés : combler un écart mesuré ou demandé par une revue, et conserver les preuves antérieures.

Rester dans le Niveau 1. Ne pas introduire Kubernetes, Helm, Argo CD, MLflow, Kafka/Spark, Loki/Tempo, RCA avancée, copilot, remédiation automatique, React ou une plateforme de données supplémentaire.

## Règles de données et de fiabilité

- Fenêtres UTC fermées de 60 secondes; préserver NULL/partial/missing. Une absence de série n’est jamais un zéro.
- Upsert et checkpoint doivent être transactionnels; le checkpoint ne passe qu’après le commit des données. Garder les batches/retries bornés et le replay idempotent.
- Ne pas contaminer les entrées ML avec les labels. Splits par run/temps, provenance/config_hash, gap lookback/horizon, exclusions explicites, manifest immuable et SHA-256.
- Garder données volumineuses, dumps, archives, clés et secrets hors Git. Ne jamais imprimer ni copier des secrets dans logs, preuves, issues ou PR.
- Les essais disque et panne DB se font uniquement dans des volumes/bases jetables et identifiés. Pas de faute induite sur le socle stable, aucun accès destructif à la production.
- Pour backups/restores, privilégier vérification préalable, destination isolée, comparaison checksum/tables/cursors/grants et rapport sans secret. Ne supprimer aucune sauvegarde/donnée sans autorisation explicite.

## Collaboration et Git

- Préserver le travail de tous les membres et les worktrees; inspecter l’état avant de modifier.
- Ne pas force-push, supprimer de branche, modifier les fichiers d’un autre owner ou fusionner une PR sans autorisation explicite.
- Les pushes M2 et PR courtes suivent l’autorisation du propriétaire et les règles d’équipe. Demander revue M3 pour tout changement features/counts/dataset; coordonner M1 pour réseau, scraping et scénarios; coordonner M4 pour SQL/API/incident.
- Ne pas synchroniser une branche historique fusionnée juste pour réduire son retard; ne pas écraser les contributions locales. Distinguer l’avance par ancêtre du contenu fonctionnel.
- Dans les documents, distinguer “implémenté”, “tests passés”, “validé en environnement réel” et “non mesuré”. Indiquer les versions et commits concernés.

## Validation

Utiliser d’abord les tests et scripts déjà présents. Exécuter des tests quand la tâche ou une autorisation de session le demande; ne pas ajouter une nouvelle suite redondante. Avant un test DB, identifier le port, volume et cible; ne pas arrêter ou réinitialiser un service existant. Les essais en production sont en lecture seule sauf autorisation explicite et procédure sûre.

Ne pas annoncer une exigence satisfaite sans comparer au critère officiel correspondant. Les objectifs du PDF (par exemple couverture saine, lag p95, stale, RPO/RTO) doivent être étayés par des mesures conservées avec unités, heures UTC, run_id et dénominateurs.
