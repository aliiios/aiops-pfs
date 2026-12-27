"""Sonde HTTP reelle (Blackbox exporter via Prometheus) pour la resolution des incidents.

Pour une fenetre W (60 s, de W-60s a W) et une cible :
- '*.host'      -> "not_applicable" (pas de sonde HTTP sur un hote) ;
- application   -> a l'instant W, sur la minute [W-60s, W] :
      min_over_time(probe_success{...}[1m])
        and count_over_time(probe_success{...}[1m]) >= MIN_SAMPLES
    1                         -> "ok"      (toutes les sondes de la minute ont reussi)
    0                         -> "failed"  (au moins un echec pendant la minute)
    aucune serie / erreur     -> "unknown" (Prometheus injoignable, lent, Blackbox absent,
                                            OU trop peu d'echantillons dans la minute)

Couverture (review M1 sur #53) : avec un scrape toutes les 15 s, une minute contient
normalement 4 sondes. min_over_time seul renverrait 1 avec UNE seule sonde reussie sur
4 attendues. On exige donc au moins MIN_SAMPLES (3 par defaut : une sonde manquee
toleree) ; en dessous, Prometheus ne renvoie aucune serie -> "unknown".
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

BLACKBOX_JOB = "blackbox"
SERIES = 'probe_success{{job="blackbox", target_id="{target_id}"}}'
QUERY = "min_over_time({s}[1m]) and count_over_time({s}[1m]) >= {n}"
MIN_SAMPLES = 3  # sur 4 attendues (scrape 15 s, fenetre 60 s)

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
        min_samples: int = MIN_SAMPLES,
    ) -> None:
        if min_samples < 1:
            raise ValueError("min_samples must be >= 1")
        self.query_url = prometheus_url.rstrip("/") + "/api/v1/query"
        self.targets_url = prometheus_url.rstrip("/") + "/api/v1/targets"
        self.timeout = timeout
        self.fetch = fetch
        self.min_samples = min_samples

    def query_for(self, target_id: str) -> str:
        series = SERIES.format(target_id=target_id)
        return QUERY.format(s=series, n=self.min_samples)

    def __call__(self, target_id: str, window: datetime | None = None) -> Probe:
        if target_id.endswith(".host"):
            return "not_applicable"
        if window is None or not _valid_target_id(target_id):
            return "unknown"
        params = {"query": self.query_for(target_id), "time": f"{window.timestamp():.3f}"}
        try:
            body = self.fetch(self.query_url, params, self.timeout)
        except (OSError, urllib.error.URLError, ValueError) as exc:
            log.warning("probe query failed for %s at %s: %r", target_id, window, exc)
            return "unknown"
        return self.interpret(body, target_id, window)

    def configured_targets(self) -> set[str]:
        """target_id des cibles que Blackbox sonde, d'apres la CONFIGURATION de Prometheus
        (/api/v1/targets, job "blackbox"), sans dependre d'aucun resultat ML (review M1 sur #64).
        Leve une exception si Prometheus ne repond pas correctement (l'appelant la gere)."""
        body = self.fetch(self.targets_url, {"state": "active"}, self.timeout)
        if not isinstance(body, dict) or body.get("status") != "success":
            raise ValueError("unexpected answer from /api/v1/targets")
        found = set()
        for target in body.get("data", {}).get("activeTargets", []):
            labels = target.get("labels", {}) if isinstance(target, dict) else {}
            target_id = labels.get("target_id")
            if (labels.get("job") == BLACKBOX_JOB and isinstance(target_id, str)
                    and _valid_target_id(target_id) and not target_id.endswith(".host")):
                found.add(target_id)
        return found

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
