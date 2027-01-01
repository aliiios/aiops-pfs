# Présentation collective M2 — fiche et reçu vierge

**Statut : à présenter.** Démonstration sur preuves, en deux minutes.

1. Montrer la version et le SHA du [candidat daté](dataset-candidate-20261227.md).
   Expliquer la fenêtre UTC fermée, la qualité et le lien au run. Utiliser
   les agrégats du candidat et laisser le held-out J10 réservé.
2. Montrer la [répétition isolée](evidence/soutenance-synthetique-20261227.json)
   et la [restauration offsite](backup_restore_validation.md). Identifier
   la base isolée, les contrôles de tables/cursors et les mesures RPO/RTO.
3. Suivre une seule génération du [reçu du service](evidence/ground-truth-first-import-20261230.json)
   entre import (8 insérés, 224 inchangés) et rejeu (232 inchangés).
   Expliquer comment distinguer qualité de fenêtre, import SQL et approbation ML.

### Déroulé à projeter

| Temps | À montrer |
|---|---|
| 0:00–0:40 | [Répétition isolée](soutenance-repetition.md) : 240 clés, zéro modification au rejeu et 8 tables restaurées. Expliquer le checkpoint et la reprise. |
| 0:40–1:15 | [Restauration hors CloudLab](backup_restore_validation.md) : RPO de 1 315,519 s et RTO de 10 s sur l’essai documenté. Montrer le reçu de restauration, distinct de la sauvegarde préalable à l’import. |
| 1:15–2:00 | [Jeu de développement daté](evidence/development-v1/README.md) : 945 train, 75 validation et test vide. Montrer le manifeste et le [nouveau reçu S2](evidence/import-s2-host-20270101.json) : une insertion et une ligne inchangée au rejeu. |

Exécuter depuis un checkout contenant les preuves. Les commandes ci-dessous
lisent uniquement les reçus :

```bash
jq '{etl, restore}' docs/m2/evidence/soutenance-synthetique-20261227.json
jq '{backup_id, rpo_s, rto_s, table_counts_match, cursors_match}' \
  docs/m2/evidence/restore-offsite-20261226T210000Z-1846003.json
awk '$2 == "manifest.json"' docs/m2/evidence/development-v1/published-SHA256SUMS.txt
jq '{run_id, target_id, backup, import, replay, final_read_only}' \
  docs/m2/evidence/import-s2-host-20270101.json
```

**Critères #16.** Le schéma, les runbooks ETL/restore, la Data Card et le
bilan ont été livrés dans les PR relues. Restent la présentation collective
du parcours, le reçu rempli avec les preuves montrées et la revue de ce
reçu dans #16. Consigner la version effectivement montrée dans la fiche
ci-dessous. L’évaluation indépendante et les cycles automatiques relèvent
des suivis #13 et #77.

## Reçu à compléter après la séance

| Champ | Valeur à consigner |
|---|---|
| Début et fin UTC, présentateur, participants/reviewer | À renseigner |
| Commit présenté, version du candidat et SHA-256 du manifeste montrés | À renseigner |
| Mode de présentation, références des preuves réellement montrées | À renseigner |
| Génération, résultats d’import/rejeu, contrôle de doublons présenté | À renseigner |
| Preuve de restauration présentée, résultat et limites expliquées | À renseigner |
| Écarts, questions, décision et référence de la revue dans #16 | À renseigner |

Référence pour la comparaison du manifeste du candidat
cloudlab-lab-api-20261227-candidate-v1 :
`356711682ae6ac1c5bac8b56ea7ebc3be984ccacad43c1c9df2f38118f2d403d`.
