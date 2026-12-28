# Lot #87 — plan d’import M2

Le lot proposé est limité à cinq UUID au head `925def2`. Le manifeste
a pour SHA-256
`ad099bd0cd0bc7b7ef91d6727b72d00f265a4e027d98005ac3318cf8cca3495b`.
Les cinq fichiers de preuve de la PR et les 38 artefacts source S3 sont conformes aux SHA-256 déclarés.
Les cinq enregistrements start/finish concordent avec les statuts, UUID, intervalles UTC et startup config hashes publiés. Les cinq UUID sont distincts de l’inventaire #79. La
[requête PostgreSQL en lecture seule](evidence/run-qualification-readonly.sql)
a confirmé leur absence à 02:58:24 UTC le 28 décembre. Le
[contrôle SQL](evidence/pr87-live-readonly-20261228.csv) conserve leurs
windows et qualifications par phase.

| UUID | Scénario | État des features |
|---|---|---|
| `216aa51b-be5a-4797-afb5-98d41a8a9986` | container_failure | 10 valid et 6 partial sur 16. Fault 0 valid sur 4, baseline 4/4, recovery 4/4. |
| `f2bd2a8f-2489-4e26-ba93-a043dc13fe26` | healthy_variable | 59/59 valides. |
| `a65e3ca0-b65c-4585-8c34-d99e70297078` | healthy_variable | 59/59 valides. |
| `987ce58d-b898-4b3d-9b2f-a62209d54023` | healthy_variable | 60/60 valides. |
| `41087981-974a-415f-9fd1-7b65075bd52f` | healthy_variable | 59/59 valides. |

Les quatre runs sains arrivent après les bornes de train et validation
actuelles. Leur couverture persistée de 237/237 est un diagnostic de
qualité, avec approbations encore attendues. Conserver le held-out et les
bornes. Le premier run sain chevauche de quelques secondes la fin du
run container_failure. Conserver les intervalles originaux et recalculer
le chevauchement après import.

Le container_failure est une preuve de panne applicative. Le profil cible
reste `lab_api`. Les quatre fenêtres de panne sont partielles et
inutilisables pour un modèle qui exige des features valides complètes.
Laisser les labels hors ML en attendant une expérience répétée avec
signal exploitable ou une décision explicite de M3 sur l’évaluation
d’abstention. Les NULL et les statuts partial restent intacts. CF6C
demeure exclu et n’appartient pas à ce lot.

## Après autorisation explicite d’écriture

1. Figer l’inventaire exact ci-dessus dans un staging privé avec writer
   unique et vérifier à nouveau la génération, les checksums, les
   config hashes et les statuts `completed` / exit 0 avec
   `parse_run_directory`. Exclure CF6C et tout UUID supplémentaire.
   Conserver les sources et la copie prévalidée.
2. Vérifier un backup S1 récent et ses checksums. Confirmer dans un
   dry-run READ ONLY que les cinq UUID sont absents, le profil cible
   activé et le lot identique.
3. Dans une seule transaction et avec sérialisation de la précondition,
   relire les UUID, arrêter si un run existe ou si le lot diffère,
   puis appeler `RunRepository.upsert_many` sous le compte ingest.
   Vérifier 5 insertions, 0 mise à jour et 5 statuts done avant commit.
   Toute divergence entraîne rollback.
4. Rejouer uniquement le même snapshot après commit. Attendre 5 inchangés,
   0 insertion et 0 mise à jour, puis vérifier en lecture seule le profil,
   les phases et les totaux. Consigner le reçu sans secret. L’import
   ground truth laisse le catalogue d’approbations intact.

## Exécution autorisée à 03:07 UTC

Le snapshot privé a été préparé à partir des 38 empreintes source
et les 16 fichiers de métadonnées ont été revérifiés côté importeur.
Le backup `aiops-20261228T030000Z-2294339` a passé les vérifications
S1 et le checksum du chiffré sur S2. La précondition READ ONLY de
03:06 UTC puis le contrôle sous verrou ont confirmé 0/5 UUID présents.

La transaction a inséré les cinq UUID, sans mise à jour. Le rejeu
après commit a confirmé cinq inchangés. S1 compte 178 runs done et
5 aborted. CF6C et les trois fins postérieures au snapshot sont
restés hors de la transaction et absents lors de la vérification.
Les fichiers sources et les preuves de staging ont été conservés.

La [lecture par phase après commit](evidence/pr87-post-import-readonly-20261228.csv)
retrouve les quatre fenêtres fault partielles et aucun chevauchement
sur les fenêtres entières inspectées, même si deux intervalles se
touchent sur quelques secondes. Le catalogue S1 conserve ses quatre
approbations historiques. Le container_failure reste factuel et hors
ML. Les bornes, l’embargo 660 s et les quatre UUID held-out restent
inchangés. [Reçu d’import](evidence/import-5-pr87-s1-20261228.json).

## Fins attestées après le snapshot #87

À 03:01 UTC, trois marqueurs supplémentaires completed/exit 0 ont été
lus sur S3. Ils restent hors du lot #87 et attendent des preuves
complètes avant qualification.

- `83e5b1b0-1d20-436a-bbba-2e30eb85f5c6` à `2026-12-28T00:32:13Z`.
- `c5cfc930-6989-4821-8f71-7736b00788a1` à `2026-12-28T01:32:19Z`.
- `53e11178-f344-4093-9995-a5822b9d762c` à `2026-12-28T02:32:26Z`.
