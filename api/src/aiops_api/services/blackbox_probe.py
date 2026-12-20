"""Sonde HTTP reelle (Blackbox exporter via Prometheus) pour la resolution des incidents.

Pour une fenetre W (60 s, de W-60s a W) et une cible :
- '*.host'      -> "not_applicable" (pas de sonde HTTP sur un hote) ;
- application   -> min_over_time(probe_success{job="blackbox", target_id="..."}[1m]) a l'instant W :
    1                         -> "ok"      (toutes les sondes de la minute ont reussi)
    0                         -> "failed"  (au moins un echec pendant la minute)
    aucune serie / erreur     -> "unknown" (Prometheus injoignable, lent, Blackbox absent...)
Jamais "ok" sans preuve : toute incertitude donne "unknown", qui bloque la resolution.

La question porte sur la fenetre elle-meme (parametre time=W), pas sur "maintenant" :
une fenetre rattrapee apres une panne est jugee sur ce qui s'est passe pendant cette fenetre.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime
from typing import Any

from aiops_api.services.incident_lifecycle import Probe

log = logging.getLogger("aiops.blackbox_probe")

QUERY = 'min_over_time(probe_success{{job="blackbox", target_id="{target_id}"}}[1m])'

Fetch = Callable[[str, dict[str, str], float], dict[str, Any]]


# Prometheus est interne (meme serveur / reseau prive) : on IGNORE tout proxy systeme
# (HTTP_PROXY, reglages Windows), qui ferait echouer ou detourner la requete.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_get_json(url: str, params: dict[str, str], timeout: float) -> dict[str, Any]:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    with _OPENER.open(full, timeout=timeout) as response:  # noqa: S310 - URL de configuration
        return json.loads(response.read().decode("utf-8"))


def _valid_target_id(target_id: str) -> bool:
    # Les target_id du catalogue : lettres, chiffres, '.', '-', '_' (pas d'injection PromQL)
    return bool(target_id) and all(c.isalnum() or c in ".-_" for c in target_id)


class PrometheusProbe:
    def __init__(
        self,
        prometheus_url: str,
        timeout: float = 3.0,
        fetch: Fetch = _http_get_json,
    ) -> None:
        self.query_url = prometheus_url.rstrip("/") + "/api/v1/query"
        self.timeout = timeout
        self.fetch = fetch

    def __call__(self, target_id: str, window: datetime | None = None) -> Probe:
        if target_id.endswith(".host"):
            return "not_applicable"
        if window is None or not _valid_target_id(target_id):
            return "unknown"
        params = {"query": QUERY.format(target_id=target_id), "time": f"{window.timestamp():.3f}"}
        try:
            body = self.fetch(self.query_url, params, self.timeout)
        except (OSError, urllib.error.URLError, ValueError) as exc:
            log.warning("probe query failed for %s at %s: %r", target_id, window, exc)
            return "unknown"
        return self.interpret(body, target_id, window)

    @staticmethod
    def interpret(body: dict[str, Any], target_id: str, window: datetime) -> Probe:
        if not isinstance(body, dict) or body.get("status") != "success":
            return "unknown"
        result = body.get("data", {}).get("result", [])
        if len(result) != 1:
            if len(result) > 1:
                log.warning("several probe series for %s at %s: unknown", target_id, window)
            return "unknown"
        try:
            value = float(result[0]["value"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            return "unknown"
        if value == 1.0:
            return "ok"
        if value == 0.0:
            return "failed"
        return "unknown"
