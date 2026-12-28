"""Lancement du worker d'incidents.

    cd api ; uv run python -m aiops_api.worker --once

- AIOPS_DATABASE_URL defini -> lit analysis_results et ecrit incidents /
  incident_events / cursors dans PostgreSQL (reprise apres redemarrage) ;
- sinon                     -> fixtures JSON + stockage en memoire (dev).
- PROMETHEUS_URL defini     -> sonde Blackbox reelle (resolution des incidents d'application) ;
  sinon les applications restent "unknown" (jamais de resolution sans preuve).
"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone

from aiops_api import log_redaction
from aiops_api.deps import get_database_url, get_repository
from aiops_api.repositories.incident_store import InMemoryIncidentStore, WorkerLockError
from aiops_api.repositories.postgres_incident_store import PostgresIncidentStore
from aiops_api.repositories.postgres_repository import PostgresRepository
from aiops_api.services.blackbox_probe import PrometheusProbe
from aiops_api.worker.incident_worker import IncidentWorker, ProbeFn, default_probe


def build_probe() -> ProbeFn:
    """PROMETHEUS_URL defini -> vraie sonde Blackbox ; sinon sonde prudente (unknown)."""
    url = os.environ.get("PROMETHEUS_URL")
    return PrometheusProbe(url) if url else default_probe


def build_worker() -> IncidentWorker:
    database_url = get_database_url()
    probe = build_probe()
    # Applications a surveiller (disponibilite) : configuration Blackbox de Prometheus et
    # catalogue des cibles, jamais deduites des seuls resultats ML (review M1 sur #64).
    blackbox_targets = [probe.configured_targets] if isinstance(probe, PrometheusProbe) else []
    if database_url is not None:
        repo = PostgresRepository(database_url)
        return IncidentWorker(
            fetch_results=repo.list_results_for_window,
            store=PostgresIncidentStore(database_url),
            probe=probe,
            app_target_sources=[*blackbox_targets, repo.list_app_targets],
        )
    fixtures = get_repository()
    return IncidentWorker(
        fetch_results=lambda window: fixtures.list_results(),
        store=InMemoryIncidentStore(),
        probe=probe,
        app_target_sources=blackbox_targets,
    )


# Codes de sortie de --once (utiles en script / CI) : 0 = fenetre traitee.
EXIT_FAILED = 1   # iteration en echec (rien n'est ecrit : ROLLBACK)
EXIT_LOCKED = 2   # un autre worker tient le verrou (rien n'est ecrit)


def main() -> None:
    parser = argparse.ArgumentParser(description="AIOps incident worker")
    parser.add_argument("--once", action="store_true", help="une seule iteration puis arret")
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    log_redaction.install()   # aucun mot de passe ni jeton dans les journaux (issue #28)
    log_redaction.install_excepthook()  # meme une erreur non rattrapee passe par le filtre
    worker = build_worker()
    while True:
        now = datetime.now(timezone.utc)
        try:
            changes = worker.run_once(now)
            logging.info("window=%s changes=%d", worker.last_processed_window, len(changes))
        except WorkerLockError:
            # Un autre worker tient le verrou : on reste en attente (standby), sans rien ecrire.
            logging.warning("standby: another incident worker is running")
            if args.once:
                sys.exit(EXIT_LOCKED)
        except Exception:
            # Rien n'est ecrit pour cette fenetre (rollback) ; le worker continue.
            # Une fenetre ratee casse la serie de fenetres normales consecutives :
            # la resolution est retardee, jamais avancee.
            logging.exception("worker iteration failed")
            if args.once:
                # Code de sortie seulement : la trace est deja dans le journal FILTRE. Relancer
                # l'exception la ferait afficher par Python sur stderr, sans filtre (secrets).
                sys.exit(EXIT_FAILED)
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
