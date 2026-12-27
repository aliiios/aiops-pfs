# Validation sauvegarde et restauration M2

## État

La procédure complète, les contrôles de droits et les scripts versionnés sont
intégrés par la [PR #62](https://github.com/aliiios/aiops-pfs/pull/62) à `0c8917a`. Voir le [runbook](backup_restore.md).

## Preuve de restauration indépendante

Preuve `restore-offsite-20261226T210000Z-1846003.json`, backup
`aiops-20261226T210000Z-1846003` :

- SHA-256 du backup vérifié avant restauration.
- Restauration dans une destination isolée indépendante de CloudLab.
- 8 tables restaurées et vérifiées; 35 336 feature rows.
- 2 cursors restaurés et concordants.
- Rôles/privilèges applicatifs vérifiés; secrets exclus du rapport.
- RPO mesuré : 1 315.519 s (21 min 55.519 s), inférieur à l’objectif Niveau 1
  de 3 600 s.
- RTO mesuré : 10 s, inférieur à l’objectif de 900 s.

Le timer offsite de workstation est activé d’après la dernière vérification
consignée. Le timer de synchronisation/import ground truth sur CloudLab reste
non installé et non activé. Les backups et les données sources sont conservés.

## Contrôles avant toute restauration ultérieure

1. Identifier le fichier backup et son manifest sans afficher de secrets.
2. Vérifier l’ensemble des SHA-256 avant toute extraction.
3. Utiliser une base/destination isolée explicitement nommée; ne pas restaurer
   par-dessus une base active.
4. Comparer inventaire et nombres de tables, feature rows, cursors et grants.
5. Noter heure UTC de début/fin, source backup, RPO, RTO et code de sortie.
6. Préserver backup source et rapports; aucune suppression automatique n’est
   autorisée par ce runbook.

## Limites

Cette preuve mesure une restauration indépendante pour un snapshot et ne
démontre pas à elle seule la restauration de chaque période, la persistance
après reboot de tous les timers, ni un RPO/RTO récurrent. Aucun test de panne
ou de restauration n’est autorisé sur la production CloudLab par cette
documentation.

## Audit du 27 décembre

`aiops-20261227T193000Z-2161734`, snapshot 19:30:00.497366 UTC.
S1 : 4/4 SHA-256, 8 tables, 40 736 features, métadonnées cursors et
en-tête d’archive validés. S2 et poste : `sha256sum -c SHA256SUMS`
valide sur la copie chiffrée. Backup, réplication et offsite ont
terminé avec le code 0 à 19:30:01, 19:55:00 et 19:47:07 UTC.
Les entrées filtrées du journal consultées étaient de priorité 5 ou 6.

La [PR #80](https://github.com/aliiios/aiops-pfs/pull/80) ajoute les
contrôles du compte API et de la RLS. La requête passe sur PostgreSQL 17
jetable à partir des migrations 001–005. Elle rejette un grant DELETE API
excédentaire ou une RLS désactivée. Syntaxe Bash, rétention 6/6 et offsite
6/6 ont réussi. La preuve complète de restauration du 26 décembre est
antérieure à ce suivi.

Le SELECT de #80 a aussi renvoyé vrai sur les droits effectifs de S1
dans une transaction PostgreSQL READ ONLY. Les cinq checks du head
`3d3e33e` ont passé. La revue M4 est demandée.
