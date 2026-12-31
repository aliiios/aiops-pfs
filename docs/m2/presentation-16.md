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
