"""Preuve reproductible : coupure reseau SILENCIEUSE de la connexion du worker (paquets jetes, ni RST ni FIN).

Ce que le script PROUVE (code de sortie 0 seulement si tout est vrai) :
1. la requete du worker echoue par une vraie erreur de connexion (psycopg.OperationalError),
   jamais par une reponse ;
2. PostgreSQL ferme la session morte (son pid disparait de pg_stat_activity), donc libere le verrou ;
3. le worker reprend son verrou avec une NOUVELLE session (autre pid), et pg_locks le confirme ;
4. les regles de pare-feu ajoutees sont toutes retirees a la fin (verifie par iptables -S).

Garanties de nettoyage du pare-feu (review M1 sur #67) :
- chaque regle porte le commentaire "aiops-netsplit" : on retrouve les notres a coup sur ;
- retrait garanti sur erreur, sur Ctrl+C et sur SIGTERM / SIGHUP (convertis en exception) ;
- une regle est enregistree AVANT d'etre ajoutee : un echec au milieu de l'ajout est nettoye aussi ;
- au demarrage, les regles laissees par un essai tue brutalement (kill -9) sont retirees ;
  "--cleanup" fait seulement ce nettoyage.

Avant le correctif pg_resilience : requete bloquee > 150 s et verrou jamais repris.
Apres : erreur en ~30 s et verrou repris en ~35 s.

Linux + root (iptables sur l'interface lo), base de TEST uniquement :
  cd api && sudo AIOPS_TEST_DATABASE_URL=postgresql://...@127.0.0.1:5432/aiops \
       PYTHONPATH=src .venv/bin/python ../scripts/m4/netsplit_check.py --limit 150
"""

import argparse
import contextlib
import os
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time

MARK = "aiops-netsplit"


class Interrupted(BaseException):
    """Signal d'arret recu (SIGTERM, SIGHUP) : traite comme Ctrl+C, le nettoyage s'execute."""


def _raise_interrupted(signum, _frame):
    raise Interrupted(f"signal {signum}")


class Firewall:
    """Regles DROP sur l'interface lo pour UNE connexion locale, toujours retirees."""

    def __init__(self, run=subprocess.run) -> None:
        self.run = run
        self.added: list[list[str]] = []
        self.clean = False

    @staticmethod
    def rule(port: int, direction: str) -> list[str]:
        return ["-i", "lo", "-p", "tcp", f"--{direction}", str(port),
                "-m", "comment", "--comment", f"{MARK}:{port}", "-j", "DROP"]

    def listed(self) -> list[str]:
        out = self.run(["iptables", "-S", "INPUT"], capture_output=True, text=True, check=True)
        return [line for line in out.stdout.splitlines() if MARK in line]

    def purge_leftovers(self) -> int:
        """Retire les regles marquees laissees par un essai precedent tue brutalement."""
        leftovers = self.listed()
        for line in leftovers:
            args = shlex.split(line)
            if args[:2] == ["-A", "INPUT"]:
                self.run(["iptables", "-D", "INPUT", *args[2:]], check=False)
        return len(leftovers)

    def add(self, port: int) -> None:
        for direction in ("sport", "dport"):
            rule = self.rule(port, direction)
            self.added.append(rule)           # enregistree AVANT : un echec ici est nettoye aussi
            self.run(["iptables", "-I", "INPUT", *rule], check=True)

    def remove_all(self) -> bool:
        for rule in reversed(self.added):
            self.run(["iptables", "-D", "INPUT", *rule], check=False)
        self.added.clear()
        return not self.listed()

    @contextlib.contextmanager
    def cut(self, port: int):
        """Coupe la connexion pendant le bloc ; retrait garanti quoi qu'il arrive."""
        previous = {}
        for name in ("SIGTERM", "SIGHUP"):
            sig = getattr(signal, name, None)
            if sig is not None:
                previous[sig] = signal.signal(sig, _raise_interrupted)
        try:
            self.add(port)
            yield self
        finally:
            self.clean = self.remove_all()
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def backend_pid(conn) -> int:
    row = conn.execute("SELECT pg_backend_pid() AS pid").fetchone()
    return row["pid"] if isinstance(row, dict) else row[0]


def main(argv=None) -> int:
    import psycopg
    from psycopg.conninfo import make_conninfo

    from aiops_api.repositories.incident_store import WorkerLockError
    from aiops_api.repositories.postgres_incident_store import WORKER_LOCK_KEY, PostgresIncidentStore

    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--limit", type=float, default=150, help="duree max de la mesure (s)")
    parser.add_argument("--cleanup", action="store_true", help="retirer seulement les regles restantes")
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        sys.exit("root requis (iptables)")
    firewall = Firewall()
    leftovers = firewall.purge_leftovers()
    if leftovers:
        print(f"{leftovers} regle(s) d'un essai precedent retiree(s)")
    if args.cleanup:
        return 0 if not firewall.listed() else 1
    admin_url = os.environ.get("AIOPS_TEST_DATABASE_URL")
    if not admin_url:
        sys.exit("AIOPS_TEST_DATABASE_URL non defini")

    store = PostgresIncidentStore(make_conninfo(admin_url, options="-c role=aiops_api"))
    try:
        store.acquire_lock()
    except WorkerLockError:
        print("verrou du worker deja tenu (worker en marche ou essai precedent) : reessayer dans 1 min")
        return 2
    old_pid = backend_pid(store._connection())
    sock = socket.socket(fileno=store._connection().pgconn.socket)
    port = sock.getsockname()[1]
    sock.detach()  # ne pas fermer le descripteur de la connexion du worker
    result: dict = {}
    reacquired = None
    try:
        with firewall.cut(port):
            print(f"connexion du worker (pid {old_pid}, port local {port}) coupee en silence")
            t0 = time.monotonic()

            def worker_query() -> None:
                try:
                    store.get_cursor()
                    result["query"] = ("reponse", None, time.monotonic() - t0)
                except psycopg.Error as exc:
                    result["query"] = ("erreur", type(exc), time.monotonic() - t0)

            threading.Thread(target=worker_query, daemon=True).start()
            while time.monotonic() - t0 < args.limit and reacquired is None:
                if "query" in result:
                    try:
                        store.acquire_lock()  # nouvelle connexion, comme le worker au tour suivant
                        reacquired = time.monotonic() - t0
                    except (WorkerLockError, psycopg.Error):
                        pass
                time.sleep(1)
    except (KeyboardInterrupt, Interrupted):
        print("interrompu : regles de pare-feu retirees" if firewall.clean else "interrompu : VERIFIER iptables")
        return 130

    checks: list[tuple[bool, str]] = []
    query = result.get("query")
    real_failure = bool(query) and query[0] == "erreur" and issubclass(query[1], psycopg.OperationalError)
    if query and query[1]:
        label = f"{query[1].__name__} apres {query[2]:.0f} s"
    elif query:
        label = "REPONSE (la coupure n'a pas eu lieu)"
    else:
        label = f"TOUJOURS BLOQUEE apres {args.limit:.0f} s"
    checks.append((real_failure, "requete du worker : " + label))
    if reacquired is not None:
        new_pid = backend_pid(store._connection())
        with psycopg.connect(admin_url, connect_timeout=5) as admin:
            old_alive = admin.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (old_pid,)).fetchone()[0]
            holders = [r[0] for r in admin.execute(
                "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1 "
                "AND ((classid::bigint << 32) | objid::bigint) = %s", (WORKER_LOCK_KEY,))]
        checks.append((not old_alive, f"session morte (pid {old_pid}) fermee par PostgreSQL"))
        checks.append((new_pid != old_pid and holders == [new_pid],
                       f"verrou repris apres {reacquired:.0f} s par une nouvelle session (pid {new_pid})"))
    else:
        checks.append((False, f"PAS de reprise du verrou en {args.limit:.0f} s (standby)"))
    checks.append((firewall.clean, "regles de pare-feu toutes retirees"))
    store.close()
    for ok, text in checks:
        print(("  OK    " if ok else "  ECHEC ") + text)
    return 0 if all(ok for ok, _ in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
