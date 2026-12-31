# Profil host — critères prospectifs à convenir avec M3

Avant la collecte, convenir avec M1/M3 des cibles, scénarios, répétitions, provenance de la charge et rôle futur de la cohorte. Les bornes train/validation actuelles précèdent ces observations. Proposer une décision prospective séparée avant tout usage scientifique.

- M1 fournit trois UUID distincts, un par host, les bornes UTC réelles, la configuration et son SHA-256, les attestations d’absence de maintenance et de chevauchement, les marqueurs terminaux et le reçu de remise.
- M2 contrôle les sept familles canoniques : ≥95 % des échantillons par famille, minimum trois observations utilisables sur quatre par minute complète. Mesurer séparément les fenêtres SQL valides/attendues (≥95 % par cible), le lag p95 (≤90 s sur slots complets), les valeurs partielles, absentes et le stale (>120 s). Conserver les instants et les dénominateurs.
- M2/M3 décident par UUID du profil, de l’utilisation et des exclusions. La collecte saine couvre la charge normale ; les fautes requièrent leurs propres phases et preuves de récupération. Garder l’embargo de 660 s, les partitions existantes et les quatre UUID réservés. Toute nouvelle cohorte destinée à un autre découpage exige un accord explicite.

[Protocole host M1](../m1/healthy-host-collection.md) · [Mesures ETL M2](etl-healthy-validation.md)
