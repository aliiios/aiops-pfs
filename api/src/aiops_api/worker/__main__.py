"""Lancement du worker en mode developpement (fixtures, sonde simulee).

    cd api ; uv run python -m aiops_api.worker --once
"""

import argparse
import logging
import time
from datetime import datetime, timezone

from aiops_api.deps import get_repository
from aiops_api.repositories.incident_store import InMemoryIncidentStore
from aiops_api.worker.incident_worker import IncidentWorker


def main() -> None:
    parser = argparse.ArgumentParser(description="AIOps incident worker (dev)")
    parser.add_argument("--once", action="store_true", help="une seule iteration puis arret")
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    repo = get_repository()
    worker = IncidentWorker(
        fetch_results=lambda window: repo.list_results(),
        store=InMemoryIncidentStore(),
    )
    while True:
        now = datetime.now(timezone.utc)
        changes = worker.run_once(now)
        logging.info("window=%s changes=%d", worker.last_processed_window, len(changes))
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
