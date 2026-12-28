# M2 — synchronisation et import du ground truth

Pour CloudLab, le sender M1 de #77 est intégré. Suivre les unités,
chemins et points d’arrêt de la [validation coordonnée](m1-validation-post-deploiement.md#synchronisation-des-runs).
La section « Sender node-2 » ci-dessous documente le module générique M2.

## Portée

Ce mécanisme transporte uniquement `config.json`, `run.started.ndjson`,
`run.finished.ndjson` et `timeline.ndjson` de node-2 vers un staging privé
sur node-0. Il n’envoie ni résumés k6, journaux de service, dumps, ni secrets.
Les sources node-2 ne sont jamais supprimées. Les fichiers invalides sont
copiés dans la quarantaine privée du staging; la source reste conservée.

Le sender publie d’abord un état `.sync-state.json` `syncing`, pousse les
métadonnées avec `rsync --delay-updates`, puis publie l’état `complete` en
dernier. Le worker node-0 ignore le staging tant que l’état n’est pas
`complete` ou que le nombre de répertoires UUID reçu ne correspond pas au
compte annoncé. Le worker copie les fichiers autorisés dans un snapshot
éphémère, compare les empreintes avant/après copie, puis relit l’état et le
`sync_id`. Un changement de génération, un hash de copie différent ou un
inventaire incohérent invalide le snapshot avant toute connexion/import
PostgreSQL. Le snapshot reste isolé jusqu’à la fin de la validation et de
l’upsert. Les répertoires sans `run.finished.ndjson` restent en attente. Les
erreurs de validation sont mises en quarantaine sans contenu dans les logs.
Le worker réutilise `parse_run_directory` et `RunRepository`; l’upsert de tous
les runs valides est une transaction et le rejeu reste idempotent.

## Sender node-2

Le compte d’exécution doit recevoir `AIOPS_GROUND_TRUTH_DESTINATION` dans son
fichier d’environnement protégé, au format `user@node-0:/chemin/absolu`.
La destination doit être le répertoire dédié
`/srv/aiops/m2/ground-truth/incoming/`. Ne pas mettre de clé, mot de passe,
jeton ou commande de shell dans cette variable.

Une fois le code disponible sur node-2, exécuter :

```sh
python3 -m data.datasets.sync_run_metadata \
  --source /srv/aiops/data/runs \
  --destination "$AIOPS_GROUND_TRUTH_DESTINATION"
```

Le sender utilise SSH en mode batch avec la configuration/clé du compte
d’exécution existante. Il ne désactive pas la validation host-key et n’utilise
pas `rsync --delete`. Les tentatives réseau sont bornées à trois. Le timer
proposé sur node-2 est à définir par M1 avec le compte et le rythme du
producteur; aucun timer node-2 n’est fourni ou activé par M2.

## Préparation infrastructure demandée à M1

Avant toute installation, M1 doit confirmer :

1. Le compte node-2 qui exécutera le sender et son chemin de déploiement du
   module Python.
2. Un compte/clé node-0 dédié au push, limité par une commande rsync de type
   `rrsync` en écriture au seul staging `incoming`; aucune shell interactive,
   forwarding, suppression, ni accès aux autres répertoires. Transmettre la
   configuration et les fingerprints hors du dépôt et sans secret dans le
   chat.
3. Le propriétaire/groupe du staging. Le worker container est lancé avec
   l’UID/GID local `rssp` pour lire les fichiers mode 0700; aucun changement
   ACL n’est requis par le code.
4. Le répertoire textfile collector node-exporter déjà configuré, ou le
   mécanisme de collecte approuvé. `ground_truth.prom` n’est utile à Prometheus
   qu’une fois ce chemin collecté.
5. La confirmation que le spool source contient les quatre fichiers de
   métadonnées attendus et le nombre de run directories à synchroniser.

M2 ne change ni permissions SSH, ni firewall, ni comptes/services partagés.

## Worker node-0 et systemd

`aiops-m2-ground-truth-import.service` et `.timer` sont des fichiers suivis,
pas une installation. Le service lance un conteneur ETL ponctuel sur le réseau
Docker existant, passe les identifiants via `.env.m2.s1` protégé, monte le
staging en lecture seule et n’accorde à PostgreSQL que `aiops_ingest_svc`.
Le worker utilise un verrou `flock`, un délai de retry PostgreSQL borné, une
quarantaine et une publication atomique des métriques textfile.

Après coordination M1 et autorisation CloudLab séparée, l’opérateur pourra
installer les deux unités, contrôler syntaxe/permissions, puis activer le
timer. Ne pas utiliser `enable --now` avant cette validation.

## Métriques et journaux

Le textfile contient :

- `aiops_ground_truth_sync_complete` et l’heure de dernière sync complète;
- runs prêts, en attente, quarantaine et backlog d’import;
- inserts, mises à jour et inchangés du dernier lot;
- erreur du dernier import, dernière tentative et dernier succès.

Chaque exécution émet un objet JSON sans identifiant de run, DSN, secret,
contenu de fichier ou message d’exception brut. Le fichier métrique est écrit
dans un temporaire puis remplacé atomiquement.

## Vérification locale

Les tests du sender stubberont `rsync`; les tests du worker utiliseront un
répertoire temporaire et des doubles PostgreSQL. Couvrir au minimum : réseau
indisponible, PostgreSQL indisponible, retries bornés, concurrent worker,
marker `syncing`, marker/inventaire incomplet, transfert partiel, doublon,
config hash incohérent, quarantaine sans suppression de source et rejeu
idempotent.

Le worker n’étiquette pas les runs pour le ML. Sans approbation externe avec
preuve et config hash, un run reste hors training/validation/test. M1 a
identifié CF6C (`88cf4ab0-130c-464b-80b0-e3dc54e69e1e`); le sender le garde
sous `.audit/<uuid>` hors inventaire actif et le splitter M2 l’exclut aussi
par défaut. Ses métadonnées restent conservées pour audit. Tout autre scénario
ambigu reste exclu jusqu’à décision M1/M3.

## CloudLab audit, 27 December

No transfer/import timer or incoming inbox was observed. The existing staging root is mode 0700, owned by `rssp:rssp`. #77 at `2f33fe9` conflicts with main in the shared CI workflow. See the [22 pending runs](dataset-readiness-20261227.md) for the source verification.

### Après l’import ponctuel de 20:26 UTC

L’inbox reste absent et aucune unité sender/worker n’est installée dans
les contrôles S1/S3. L’import autorisé a utilisé un snapshot ponctuel
privé avec validation par le parseur M2 et transaction verrouillée.
Il n’a créé aucun service, timer, compte ni ACL.

Pour la mise en service, M1 résout le conflit CI de #77, confirme le compte
de transport et la clé d’hôte, puis prépare l’inbox restreint. Avec M2,
contrôler les droits du conteneur lecteur, effectuer une génération
ponctuelle et vérifier le marqueur, l’inventaire et le résultat du rejeu.
Activer les timers seulement après validation de ces étapes et de
l’autorisation CloudLab.
