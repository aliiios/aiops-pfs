# Remise M2 et qualification J10 du 29 décembre 2026

## Lot #104 à réconcilier

L’[inventaire M2 des 17 UUID](evidence/import-plan-17-20261229.csv)
reprend le manifeste de [#104 à c27b171](https://github.com/aliiios/aiops-pfs/pull/104)
(SHA-256 du JSON source
`b02242bd9960dbca33fe8528d654a3d8f6fd63dfb813e95e1f08ebb3e9ae4227`).
Le vérificateur de la PR et les 16 sommes du dossier passent. Le
snapshot SQL M1 de 17:14:37 UTC constate 0/17 UUID, 1 003/1 003
fenêtres ETL valides et les 24 UUID précédents en `done` avec hash
concordant. Les résumés k6 associés totalisent 398 301 requêtes sans
échec. Le relevé initial était limité aux archives par l’accès SSH. Les
contrôles live et le résultat de l’import figurent ci-dessous.

1. Avec accès SSH restauré, relire en lecture seule les 17 UUID sous
   `/srv/aiops/data/runs`. Vérifier les 102 empreintes, la cible,
   les bornes UTC, les fins `completed`/exit 0 et le hash config
   au parseur M2. Les 51 métadonnées transférables sont le config et
   les deux records de cycle de vie. Les 51 autres preuves restent S3.
2. Exécuter la requête SQL READ ONLY sur les 17 UUID et contrôler les
   24 précédents séparément. Demander l’autorisation SQL seulement
   après avoir constaté 0/17 présents et concordance du lot. Conserver
   le snapshot privé exact et s’arrêter à la première divergence.
3. Vérifier un backup S1 récent et sa réplication S2, l’absence de
   writer concurrent et le dry-run du parseur. Après autorisation
   explicite, réutiliser le verrou transactionnel et le dépôt de runs
   du [lot de 24](import-plan-24-20261228.md). Attendre 17 insertions,
   zéro update et zéro conflit, puis 17 inchangés au rejeu sur le même
   snapshot. Exclure CF6C et les 24 déjà importés.
4. Séparer les approvals de l’import factuel. Les 17 runs arrivent
   après les bornes actuelles de train et de validation. Les quatre
   UUID réservés gardent leur affectation.

## Matrice des scénarios

| Famille | Disponible | Preuve requise pour la qualification |
|---|---|---|
| lab_api sain | Trois approbations saines historiques. Cohortes additionnelles techniquement observées. | Approbation par UUID et fenêtre, profil, configuration vérifiée, provenance k6 et absence de conflit. |
| host sain | #100 et #104 apportent des références rétrospectives. #101 fournit la collecte passive revue. | UUID host canonique et attestations de charge et maintenance. Aucun transfert de labels depuis un UUID applicatif. |
| CPU/RAM host | #105 revue sur code, phases et remise canonique. | Cgroups réellement vérifiés, amplitude CPU/RAM mesurée, récupération, phases de 600 s et répétitions convenues. |
| CPU/RAM lab_api | Runs précédents documentés. | Compléter les répétitions indépendantes par partition et préserver les runs host/app distincts. |
| Réseau | Aucun nouveau run qualifié trouvé. | Définir profil, signal, phases, isolation, répétitions et preuves de récupération. |
| Disque host | #96 fusionnée. Une pente sous le seuil est documentée hors exécution live. | Stockage jetable correctement mappé, signal mesuré, continuité et vérité future pour le forecast. |
| Interruption app | #87 documente la panne, avec 0/4 fenêtres fault valides. | Garder les quatre fenêtres partielles et obtenir des répétitions qualifiables. |

Les 146 intervalles de référence par hôte de #104 donnent 8 618
fenêtres attendues par hôte. S2 en a 8 605 valides et 13 partielles :
12 CPU à deux échantillons et une à un. Préserver les exclusions.
Les trois premières limites node2 sont antérieures aux minutes fermées
comptées. La quatrième est dans la minute finissant le 27 décembre à
12:49 UTC. Consigner une exclusion explicite tant que M1/M3 n’ont pas
justifié la fin de l’effet. La continuité des exporters et les sommes
historiques n’établissent aucune approbation host.

## Bornes prospectives à convenir

Proposition UTC pour une **cohorte de collecte distincte**, en attente
d’accord M1/M3. Ces créneaux ne sont pas une affectation J10 et
n’autorisent aucun lancement. Décaler le calendrier si l’accord ou
la maintenance ne le permet pas.

| Rôle proposé après décision | Fenêtre |
|---|---|
| Baseline host passive | 30 décembre 08:00–11:00 |
| Collecte prospective de validation | 30 décembre 12:00–19:00 |
| Collecte prospective réservée | 31 décembre 08:00–15:00 |

Les bornes proposées du calendrier de collecte sont 11:00 et 19:00
UTC le 30 décembre. Elles laissent au moins 660 s entre les blocs.
Pour CPU/RAM, prévoir trois répétitions indépendantes par scénario
dans chaque bloc d’évaluation initial, avec 600 s utiles par phase,
hors ramp/release et retour au calme vérifié. Réserver séparément les
créneaux réseau, disque et interruption après revue de l’isolation.
Sur `s3.host`, sept séries canoniques à vérifier et aucune fenêtre
partielle à promouvoir. Auditer les fenêtres `s3.lab-api` affectées
par la pression host même si le contrôle SQL par cible les laisse
apparaître disjointes. Le forecast requiert six fenêtres consécutives
et la cible à +300 s dans le même segment et la même partition.

La proposition J10 existante reste intacte : fin train le 21 décembre
15:00 UTC, fin validation le 26 décembre 20:30 UTC, embargo 660 s,
quatre UUID held-out et CF6C exclu. M3 doit confirmer leur non-usage
pour le développement avant la remise du manifest épinglé à #97.

## Déploiement et démonstration

#104 contient le reçu M1 du reload du 29 décembre 17:01:01 UTC :
12 cibles UP, 19 règles d’enregistrement saines, trois alertes M4,
conteneur et TSDB inchangés. Cela établit le déploiement observé de
#82/#88 à cette heure. Les 64 mesures de jauge (p95 0 s) appartiennent
au créneau suivant le reload, distinct des runs documentés. Le contrôle à 19:31 UTC confirme le scrape ETL et les sept règles
de santé. #77 reste sans sender, worker, relais, inbox ou timers actifs.
Les collecteurs et cgroups host restent hors de cette vérification. Les fusions seules ne prouvent pas leur déploiement.

Pour #16, #102 est relue par M1/M3/M4 et fusionnée. Le parcours de
démonstration en mode preuves a été contrôlé localement le 29 décembre.
Présenter la [répétition isolée](evidence/soutenance-synthetique-20261227.json)
(240 clés, rejeu zéro modification, huit sommes du dataset de fixture,
huit empreintes SQL restaurées), le
[candidat horodaté](dataset-candidate-20261227.md) et le
[reçu réel de l’import](evidence/import-24-s1-20261228.json).
La [restauration hors site](evidence/restore-offsite-20261226T210000Z-1846003.json)
fournit le RPO de 1 315,519 s et le RTO de 10 s. Le parcours est prêt
pour la remise. La présentation collective et son reçu restent à consigner.


## Import factuel autorisé à 19:32 UTC

Le [reçu](evidence/import-17-s1-20261229.json) fixe le SHA-256 du
manifest et le backup répliqué. Le lot est passé de 0/17 UUID à 17/17
`done` avec zéro conflit et 17 inchangés au rejeu. Les 24 UUID déjà
traités restent concordants. Aucun de ces 17 UUID n’a reçu d’approbation
ML ni d’affectation. La version candidate S2 a été chargée en lecture
avec le head courant de #97. Aucun entraînement ni gel J10.

## Rapprochement par UUID au 30 décembre

La [matrice CSV](evidence/matrice-j10-20261230.csv) couvre l’intégralité de
[l’inventaire du premier transfert](evidence/ground-truth-first-transfer-inventory-20261230.csv).
Le statut SQL est celui du passage confirmé par le reçu #111. La ligne CF6C
désigne l’exclusion du transfert actif. Les 24 et 17 sont déjà compris dans
les 224 inchangés de ce passage. Parmi les huit insertions, cinq sont done et trois aborted.

Les colonnes valides/attendues reprennent les observations datées par UUID :
[qualification-27](evidence/run-qualification-20261227.csv),
[increment-28](evidence/run-qualification-increment-20261228.csv) complété
par les [six runs suivants](evidence/cloudlab-rollout-20261228-2334.json),
et [reconciliation-29](../m1/evidence/reconciliation-20261229/window-counts.csv)
filtré sur new17. Une cellule vide signifie que cette matrice ne fournit pas
de mesure agrégée. Le [relevé #87](evidence/pr87-post-import-readonly-20261228.csv)
conserve aussi les mesures par segment.

Le [catalogue v2](../../data/catalog/approvals/cloudlab-20261220.json) contient
trois approbations saines et une approbation par phases. Les propositions des
brouillons train/validation/test (16/3/4) sont distinctes du split du candidat
d’intégration (10/59/8 fenêtres). Aucune affectation finale J10. Maintenir les
bornes UTC ci-dessus et l’embargo de 660 s. Les quatre UUID du brouillon test
restent réservés jusqu’à confirmation écrite de leur non-exposition par M3.
