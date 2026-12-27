# Validation sauvegarde et restauration M2

## État

La procédure complète, les contrôles de droits et les scripts versionnés sont
portés par la PR [#62](https://github.com/aliiios/aiops-pfs/pull/62), encore
ouverte et non fusionnée. Ce document consigne les résultats déjà vérifiés;
il ne remplace pas la procédure d’exploitation de cette PR.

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
