"""Route /metrics : etat des incidents au format Prometheus (contrat M4 -> M1, p.12 du plan).

Metriques :
  aiops_incident_active{target_id, type, severity} = 1  pour chaque incident open ou unknown
  aiops_source_up = 1 si la source de donnees est lisible et valide, 0 sinon

Regles de conception :
  - labels STABLES uniquement : le statut (open/unknown) n'est PAS un label, sinon un
    passage open -> unknown creerait une nouvelle serie (fausse resolution + nouvelle alerte) ;
  - les valeurs sont calculees a chaque lecture (pas d'etat garde en memoire) ;
  - /metrics repond toujours 200 : si la source est cassee, aiops_source_up = 0 et AUCUNE
    serie d'incident n'est publiee. Une absence de serie ne doit donc jamais etre lue
    comme une guerison : la regle d'alerte surveille aussi aiops_source_up.
"""

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily

from aiops_api.deps import get_repository
from aiops_api.repositories.fixture_repository import SourceUnavailableError

router = APIRouter(tags=["metrics"])

ACTIVE_STATUSES = ("open", "unknown")


class IncidentCollector:
    def collect(self):
        source_up = GaugeMetricFamily(
            "aiops_source_up", "1 if the incident data source is readable and valid"
        )
        active = GaugeMetricFamily(
            "aiops_incident_active",
            "1 for each active (open or unknown) incident",
            labels=["target_id", "type", "severity"],
        )
        try:
            incidents = get_repository().list_incidents()
        except SourceUnavailableError:
            source_up.add_metric([], 0)
            yield source_up
            yield active
            return
        source_up.add_metric([], 1)
        for inc in incidents:
            if inc.status in ACTIVE_STATUSES:
                active.add_metric([inc.target_id, inc.type, inc.severity], 1)
        yield source_up
        yield active


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    registry = CollectorRegistry()
    registry.register(IncidentCollector())
    return Response(content=generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
