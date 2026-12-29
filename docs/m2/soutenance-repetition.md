# Répétition de soutenance M2

Depuis la racine de ce worktree :

```bash
M2_DEMO_PYTHON="$HOME/Projects/aiops-pfs/.venv/bin/python" \
  bash docs/m2/demo/rehearse.sh
```

Pré-requis locaux : image Docker `postgres:17` en cache, Docker,
`jq` et le venv ETL existant. Le script crée sa propre source PostgreSQL
et sa propre destination de restauration. Les deux sont sans réseau et
sans port hôte, et communiquent par sockets Unix dans un répertoire
temporaire privé. Le serveur HTTP de fixture écoute sur le loopback de
la station, sur un port éphémère. Il ne dépend pas de CloudLab.
Le script arrête les deux conteneurs jetables et conserve les petits
artefacts synthétiques dans le répertoire de preuve affiché.

| Temps | Ce que je montre | Résultat de la répétition |
|---|---|---|
| 0:00–0:35 | La réponse HTTP Prometheus fixture traverse le vrai client M2, puis la normalisation des fenêtres | 20 requêtes, CPU 38,5 sur la fixture, counts 4/2/0, et CPU NULL pour la fenêtre absente |
| 0:35–1:00 | Le curseur transactionnel et deux relectures du même lot | Curseur 01:00 UTC, 240 clés distinctes, 238 valid, 1 partial, 1 missing, zéro ligne modifiée au rejeu |
| 1:00–1:30 | Le dry-run, l’export local et le contrôle manifest/CSV | Train 7, validation 8, test 8, 37 exclusions, embargo 660 s, huit SHA-256, refus d’écraser la version |
| 1:30–2:00 | La base source est arrêtée et le dump synthétique est relu sur une base distincte | Trois checksums d’archive, huit empreintes de tables, 240 features, 3 runs, 1 curseur et grants concordants |

[Rapport de répétition synthétique](evidence/soutenance-synthetique-20261227.json).
[Guide de soutenance initial](soutenance-m2.md).
[Fiche d’explication du code](soutenance-code-m2.md).

## Repli sans CloudLab

Si Docker local est disponible, exécuter la répétition ci-dessus à
l’identique. Si aucun service ne peut être lancé, afficher les trois
preuves versionnées avec ces commandes :

```bash
jq '{synthetic,etl,dataset,restore}' docs/m2/evidence/soutenance-synthetique-20261227.json
jq '{revision,samples,read_only_sql}' docs/m2/evidence/etl-s1-20261227.json
jq '{backup_id,restored_table_counts,rpo_s,rto_s}' \
  docs/m2/evidence/restore-offsite-20261226T210000Z-1846003.json
```

Présenter la première sortie comme répétition sur fixtures, la deuxième
comme observation S1 datée et la troisième comme restauration hors site
du 26 décembre. L’archive chiffrée et sa liste SHA-256 étaient présentes
sur le poste lors de cette préparation. La preuve hors site antérieure
porte les résultats RPO/RTO. La répétition synthétique illustre l’intégrité,
les rôles et le rétablissement du curseur.
