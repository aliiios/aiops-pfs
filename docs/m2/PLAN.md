# Plan et conformité M2 — AIOps Niveau 1

## Acceptation au 30 décembre 2026

**Incrément du 1er janvier.** Le [reçu S2](evidence/import-s2-host-20270101.json)
confirme l’import factuel et le rejeu d’un run host. Sur son intervalle,
59/59 fenêtres SQL valides et 59 observations de lag ETL avec p95 à 0 s
ont été mesurées. L’accord prospectif et les décisions J10 restent requis.
La [préparation host](construction-host.md) et la [fiche #16](presentation-16.md)
décrivent les prochaines validations.

Les lots 1, 2, 3, 5 et 6 ont une livraison acceptée (#10–12, #14–15).
Sur les quatre runs sains lab-api de #87, PostgreSQL conserve 237/237 fenêtres valides et le journal donne un lag p95 de 0 s. Les 128/177 ci-dessous décrivent une période antérieure. La [mesure datée](cloudlab-validation-20261228.md) donne les dénominateurs et la définition du lag.

Le [reçu #111](evidence/ground-truth-first-import-20261230.json) établit le passage ponctuel réel et son rejeu. Le [preflight #114](sync-activation-preflight-20261230.md) documente le relais et les 13 métriques worker et 2 sender. Les prochains critères sont la qualification J10 du lot 4 et la [présentation du lot 7](presentation-16.md).

**Preuves d’infrastructure à obtenir avec M1**
- Sur S1, rapprocher limites CPU/mémoire effectives, montage et capacité du volume des budgets PDF PostgreSQL (3 vCPU, 8 Go, 40 Go) et ETL (1 vCPU, 2 Go, 2 Go). Dater le relevé et consigner tout écart accepté.
- Sur une période saine prospective, attester cible, UUID, phases UTC et absence de maintenance. Pour host, conserver les sept séries et les fenêtres partielles. Mesurer ensuite couverture SQL et lag par cible.
- Pour les deux cycles #77, consigner créneau UTC, arrêt du producteur, inventaire figé, backup commun S1/S2, générations, reçus, compteurs et état final des timers. L’autorisation conditionnelle porte sur 22 UUID et 66 empreintes. Le créneau et la stabilité du lot doivent être reconfirmés.

## Référence et état historique au 27 décembre 2026

 La référence est le PDF ENSA Marrakech du 18 décembre
2026, 21 pages, disponible dans `~/Projects/aiops-context/`. SHA-256
`3c0a279029f01281613082613502a2f5a28a8a605ac246c23d3a3d3f33c449a3`.
Les seuils de la page 18 sont des objectifs d’ingénierie initiaux.

## Sept lots P0

| Lot et durée (p. 6) | Mise en œuvre et preuve | Écart pour l’acceptation |
|---|---|---|
| 1 — Contrats SQL/JSON, 8 h | Migrations 001–005, fixtures SQL/JSON, vues et privilèges. #42, #43, #57 et correctif counts #74 intégrés. Contrats p. 10–12 et smoke SQL isolé passé. | #80 ajoute les contrôles M4 au restore. Revue consommateur requise pour les changements de contrat. |
| 2 — Client Prometheus, 10 h | Requête `query_range`, step 60 s, fenêtres UTC fermées, retry et timeout bornés, NULL et absence explicites. #47/#58 intégrées. Les cycles S1 confirment la dépendance Prometheus active. | Couverture saine par cible à reproduire sur des périodes approuvées. |
| 3 — ETL transactionnel, 10 h | Normalisation, qualités, lots bornés, upsert et cursor atomiques. Test d’interruption/reprise sur PostgreSQL jetable réussi. Sur S1, 40 836 clés uniques pour 40 836 lignes et counts cohérents. | Sain historique 128/177 (72,32 %), sous 95 %. Le p95 d’exploitation après déploiement est décrit dans l’audit ETL. Il reste à le mesurer sur des runs sains vérifiés. |
| 4 — Ground truth et splits, 8 h | Import et rejeu transactionnels testés, #75 intégrée. Dataset pilote immuable, manifest v1, CSV, SHA-256, data card et dictionnaire. 8/8 sommes sur S2 lors de l’audit. CF6C exclu des futurs splits. | Gel J10 en attente. Le candidat d’intégration a 77 fenêtres. Les 22 nouveaux runs ont été importés, puis rejoués sans modification. Le catalogue d’approbations ML demeure inchangé. |
| 5 — Rétention, backup et DR, 8 h | #62 intégrée. Backup S1 et copies S2 et poste vérifiés. Restore du 26 décembre isolée avec 8 tables et 2 cursors. RPO 1 315,519 s ≤ 3 600 et RTO 10 s ≤ 900 pour cette simulation. Disque et DB locaux jetables répétés. | Valider en revue #80 et maintenir la surveillance des timers. Le scénario disque valide le quota du tmpfs et le scénario DB valide la reconnexion et la persistance. |
| 6 — Image, santé et tests, 6 h | #76 intégrée. S1 à `0c8917a`, HTTP 200 sur les deux endpoints internes, seuil stale configuré à 120 s et testé localement. Suites data, SQL et PostgreSQL réussies. | M1 configure et vérifie le scrape partagé. Le test du stale est local. |
| 7 — Documentation et démo, 6 h | Runbooks, data card, bilan individuel, preuve JSON et déroulé de deux minutes. Revue M2 du manifeste M1 #79. | Revue de la livraison #16 et démonstration collective. |

## Jalons J8 à J14 (p. 14–20)

- **J8** — Disque 81,25 % sur tmpfs de 32 Mio, retour à 0 %. PostgreSQL
  jetable récupéré avec 3/3 lignes et checksum identique. Reprise ETL testée
  séparément.
- **J9** — Copie S2 et hors CloudLab vérifiées. Restauration isolée datée
  avec RPO/RTO conservés.
- **J10** — Transactions, import et rejeu testés. Gel du test indépendant
  en attente des approbations par run et du protocole M1/M3.
- **J11–J12** — Rétention, grants, runbooks, data card et migrations intégrés.
  Suivi M4 dans #80. Maintenir les migrations v1 compatibles.
- **J13–J14** — [Bilan individuel](individual-report.md),
  [preuves ETL](etl-operational-audit-20261227.md),
  [restore](backup_restore_validation.md) et [soutenance](soutenance-m2.md).

## Dépendances de livraison

- **M1** — Scrape `etl:9108`, intégration de #77 et staging à writer unique.
  Le runbook repose sur le compte restreint, le chemin et les droits validés
  par M1.
- **M1/M3** — Approbations, profils/scénarios, phases, bornes de temps,
  embargo et seuils du gel. Confirmer les intervalles sains nécessaires à la
  mesure d’exploitation.
- **M4** — Revue #80 sur les droits API et la RLS après restauration.

Les volumes, datasets complets, dumps et secrets restent hors Git.
Les travaux de Niveau 1 conservent l’architecture et les interfaces v1.

## Suite du 27 décembre, 20:26 UTC

[Import S1](evidence/import-22-s1-20261227.json) terminé. Les 49
fenêtres absentes précèdent le premier lot borné à 60 fenêtres.
[Avec les mesures ETL récentes](etl-operational-audit-20261227.md),
la couverture saine prouvée demeure 128/177 et le lag p95 sur des
runs sains approuvés reste à mesurer. Le scrape ETL et le staging
automatisé dépendent de M1. Le gel J10 dépend des validations M1/M3.

## Qualification J10 et clôture #15

[#15 est clôturée](https://github.com/aliiios/aiops-pfs/issues/15#issuecomment-8129964112)
pour l’observabilité ETL M2. Le scrape partagé garde son propriétaire M1.
La [qualification J10](j10-qualification-20261227.md) propose neuf runs
à qualifier pour un sous-ensemble lab_api et indique les collectes
manquantes pour #70. Le [protocole sain](etl-healthy-validation.md) fixe
la mesure des seuils PDF sur des périodes qualifiées.


## Point de déploiement ground truth du 29 décembre

Le lot ground truth est prêt pour le premier transfert. #77 est
installée côté M1. Le worker #75 et ses unités sont installés sur S1
et la sonde Compose a validé les montages et la connexion READ ONLY.
L’acceptation opérationnelle exige encore une génération conforme,
un dry-run rapproché de PostgreSQL, une autorisation SQL et un rejeu
sans modification. Les timers restent désactivés. L’export textfile
vers Prometheus dépend de la fenêtre de maintenance M1. Le gel J10
reste indépendant. [Procédure et reçu](m1-validation-post-deploiement.md).
