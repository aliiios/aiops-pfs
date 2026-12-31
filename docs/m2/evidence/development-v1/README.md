# Reçu de publication — cloudlab-lab-api-development-v1

Le 31 décembre 2026, après dry-run et validation de l’artefact par M2 avec le loader M3, les huit fichiers inventoriés ont été vérifiés aux deux destinations finales, après renommage sans remplacement.

| Copie | Chemin | Vérification UTC |
|---|---|---|
| S1 | /srv/aiops/m2/datasets/cloudlab-lab-api-development-v1 | 18:04:50 |
| S2 | /home/rssp/.local/share/aiops/m2-datasets/cloudlab-lab-api-development-v1 | 18:04:53 |

Manifeste v2, features v1. SHA-256 du manifeste : `ee6605544bc6c990a8c032afd86a5cc292e5718c1f4ff7fd9b9e2f7c83b1ab3c`. SHA-256 de SHA256SUMS : `7f9c5948a8f94a779f7c21eb578a10e1a1822ba2a485bedf34a2fadb377f1343`. Voir [empreintes](published-SHA256SUMS.txt).

**Correction de provenance.** La [revue initiale M1](https://github.com/aliiios/aiops-pfs/pull/119#pullrequestreview-6574855877) transcrivait le suffixe 9ee8-bee9f11053a3. M1 a confirmé la correction à M2, qui l’a relayée dans l’autorisation de publication. Le train contient le seul UUID réel `4f3c97d6-f861-4a00-9ee6-b2912643ad76`, accepté dans la [revue M3](https://github.com/aliiios/aiops-pfs/pull/119#pullrequestreview-6574881618). Le rapprochement a vérifié statut done, cible s3.lab-api, scénario healthy_variable, bornes UTC et config hash du manifeste M1 #79 contre S1. Le hash est `6a661199494c65e676cfa9afa28f8741a94589c7bdf0a396ec0ff164b465e195`. Voir [catalogue des 19 décisions](catalog.json), SHA-256 `55b39dce28ac0e11fcacb6715d05a1b77be7c93bb1be3e2f50119820a80875d8`.

Le run ajoute 59 fenêtres au staging historique à 18 runs. Le résultat publié contient 16 runs train (945 normales), 3 validation (67 normales et 8 anomalies) et 0 test. Les CSV de test ont seulement leurs en-têtes. Embargo 660 s, history 360 s et horizon 300 s. Les deux bornes UTC sont 2026-12-21T15:00Z et 2026-12-26T20:30Z.

## Reproduction privée

1. Extraire data/datasets du commit `765a94b5a21eb08ee4197e44790fea92b2102b68`. Créer une copie dédiée de dataset_exporter.py avec `patch -o data/datasets/development_exporter.py data/datasets/dataset_exporter.py < development-exporter.patch`. Seule la partition test peut être vide ; ses première et dernière fenêtres valent null. Empreinte du module adapté : `d0db5527398dcea76ea74b9b0739265a663693b871b422e71c7890f307d0f488`.
2. Extraire ml/src/{dataset_validation,dataset_loader,input_validation}.py du commit `b2cb6c47db3c393fd4d1ad1707f605dfa2473346`. Placer catalog.json et build.py dans le staging. Utiliser uniquement le snapshot privé de cette construction pour une reproduction octet à octet : un nouvel instant de lecture change le manifeste.
3. Depuis la racine du checkout épinglé, fournir à psql la variable `heldout_ids` obtenue par `jq -ce '[.candidates[].run_id] | select(length == 4 and (unique | length) == 4)' docs/m2/j10-drafts/test.draft.json`. Vérifier le succès de jq avant de passer son résultat avec `-v heldout_ids="$heldout_ids"`. [read.sql](read.sql) produit snapshot.ndjson en transaction repeatable read, read only. Avant toute sortie, read.sql exige les quatre identifiants distincts et vérifie le SHA-256 de leur liste triée contre l’empreinte du registre revu. Une erreur interrompt psql. Les features sont limitées aux minutes entières dans les 19 runs avec exclusion explicite des intersections held-out. Les métadonnées de runs de la période permettent de détecter tout chevauchement. Le build filtre les rampes du catalogue d’entrée ; le splitter écarte transitions et recovery.
4. Exécuter [build.py](build.py) dans un staging neuf avec Python de l’image ETL `sha256:edce9610f52c438ccec93d6599476881c56ae9fe71faca748157b2d34f28c833`, réseau désactivé. Il résume les partitions avant export, vérifie la disjonction, appelle load_verified_development_dataset avec le hash produit et vérifie les huit sommes. L’évaluation finale J10 reste ouverte.
