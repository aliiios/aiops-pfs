"""Selection de la methode ML operationnelle (M4) -- logique pure.

Probleme (review M1, PR #39) : pour une meme cle (target_id, type) et une meme
fenetre, le worker ML (M3) ecrit UN resultat PAR METHODE (ex. static + mad +
isolation_forest, ou persistence + linear). Garder "le dernier recu" rendait
la decision dependante de l'ordre d'arrivee.

Regle (docs/m4/incident-lifecycle.md, section "Selection de methode") :
  1. on parcourt la liste de priorite du type (kind) ;
  2. on prend la PREMIERE methode qui a au moins un resultat exploitable
     (classify() != "missing") pour cette fenetre ;
  3. si cette methode a plusieurs resultats (plusieurs model_version),
     "abnormal" l'emporte (prudence) ;
  4. aucune methode exploitable -> "missing" (jamais "normal") ;
  5. une methode absente de la liste est ignoree (journalisee).
Le resultat ne depend JAMAIS de l'ordre de la liste recue.
"""

import logging
from collections.abc import Iterable, Mapping

from aiops_api.models.result import AnalysisResult
from aiops_api.services.incident_lifecycle import Signal, classify

log = logging.getLogger("aiops.method_selection")

# Methodes produites par le worker ML (M3, PR #49), de la plus fiable a la plus simple.
DEFAULT_METHOD_PRIORITY: Mapping[str, tuple[str, ...]] = {
    "anomaly": ("isolation_forest", "mad", "static"),
    "forecast": ("linear", "persistence"),
}


def _sort_key(result: AnalysisResult) -> str:
    return str(result.result_id)


def select_signal(
    results: Iterable[AnalysisResult],
    priority: Mapping[str, tuple[str, ...]] = DEFAULT_METHOD_PRIORITY,
) -> tuple[Signal, AnalysisResult | None]:
    """Choisit le signal d'une cle pour une fenetre, et le resultat retenu (ou None)."""
    results = sorted(results, key=_sort_key)  # independance vis-a-vis de l'ordre recu
    if not results:
        return "missing", None

    kinds = {r.kind for r in results}
    if len(kinds) != 1:
        raise ValueError(f"results of one episode must share the same kind, got {sorted(kinds)}")
    allowed = priority.get(results[0].kind, ())

    ignored = sorted({r.method for r in results if r.method not in allowed})
    if ignored:
        log.warning("ignoring unknown ML methods %s for kind=%s", ignored, results[0].kind)

    for method in allowed:
        usable = [
            (r, sig)
            for r in results
            if r.method == method and (sig := classify(r)) != "missing"
        ]
        if not usable:
            continue
        abnormal = [r for r, sig in usable if sig == "abnormal"]
        if abnormal:
            return "abnormal", abnormal[0]
        return "normal", usable[0][0]

    return "missing", None
