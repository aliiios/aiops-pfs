"""Preuve reproductible : coupure reseau SILENCIEUSE de la connexion du worker (paquets jetes, ni RST ni FIN).

Mesure (1) le temps avant que la requete du worker echoue, (2) le temps avant que le worker reprenne
son verrou avec une nouvelle connexion (ce qu'il fait chaque minute en production).
Avant le correctif pg_resilience : requete bloquee > 150 s et verrou jamais repris (session morte cote serveur).
Apres : erreur en ~30 s et verrou repris en ~35 s.

Linux + root (iptables sur l'interface lo), base de TEST uniquement :
  cd api && sudo AIOPS_TEST_DATABASE_URL=postgresql://...@127.0.0.1:5432/aiops \
       PYTHONPATH=src .venv/bin/python ../scripts/m4/netsplit_check.py --limit 150
Code de sortie 0 = reprise du worker dans la limite.
"""

import argparse
import os
import socket
import subprocess
import sys
import threading
import time

import psycopg
from psycopg.conninfo import make_conninfo

from aiops_api.repositories.incident_store import WorkerLockError
from aiops_api.repositories.postgres_incident_store import PostgresIncidentStore


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--limit", type=float, default=150, help="duree max de la mesure (s)")
    args = parser.parse_args()
    admin_url = os.environ.get("AIOPS_TEST_DATABASE_URL")
    if not admin_url:
        sys.exit("AIOPS_TEST_DATABASE_URL non defini")
    if os.geteuid() != 0:
        sys.exit("root requis (iptables)")

    store = PostgresIncidentStore(make_conninfo(admin_url, options="-c role=aiops_api"))
    store.acquire_lock()
    sock = socket.socket(fileno=store._connection().pgconn.socket)
    port = sock.getsockname()[1]
    sock.detach()  # ne pas fermer le descripteur de la connexion du worker
    rules = [["-i", "lo", "-p", "tcp", "--sport", str(port), "-j", "DROP"],
             ["-i", "lo", "-p", "tcp", "--dport", str(port), "-j", "DROP"]]
    for rule in rules:
        subprocess.run(["iptables", "-I", "INPUT", *rule], check=True)
    print(f"connexion du worker (port local {port}) coupee en silence")
    t0 = time.monotonic()
    result: dict = {}

    def worker_query() -> None:
        try:
            store.get_cursor()
            result["query"] = ("reponse", time.monotonic() - t0)
        except psycopg.Error as exc:
            result["query"] = (f"erreur {type(exc).__name__}", time.monotonic() - t0)

    threading.Thread(target=worker_query, daemon=True).start()
    reacquired = None
    try:
        while time.monotonic() - t0 < args.limit and reacquired is None:
            if "query" in result:
                try:
                    store.acquire_lock()  # nouvelle connexion, comme le worker a l'iteration suivante
                    reacquired = time.monotonic() - t0
                except (WorkerLockError, psycopg.Error):
                    pass
            time.sleep(1)
    finally:
        for rule in rules:
            subprocess.run(["iptables", "-D", "INPUT", *rule], check=False)
    query = result.get("query")
    print("requete du worker :", f"{query[0]} apres {query[1]:.0f} s" if query
          else f"TOUJOURS BLOQUEE apres {args.limit:.0f} s")
    print("reprise du worker :", f"verrou repris apres {reacquired:.0f} s" if reacquired
          else f"PAS de reprise en {args.limit:.0f} s (le worker resterait en standby)")
    return 0 if reacquired is not None else 1


if __name__ == "__main__":
    sys.exit(main())
