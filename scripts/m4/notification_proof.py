"""Preuve de notification de bout en bout (issue #30) - vrais logiciels, environnement jetable.

Chaine prouvee, sans rien simuler cote M4 :
  resultats ML (role aiops_ml) -> worker M4 (ouvre l'incident) -> API M4 /metrics
  -> Prometheus (regles alerts/rules/incidents.yml de main, inchangees)
  -> Alertmanager (alerts/alertmanager.yml de main, seules les adresses changent)
  -> webhook prive de l'API (jeton) -> table notifications, rattachee au bon incident.
Avec --with-resolve : retour a la normale -> le WORKER resout l'incident -> Alertmanager envoie
"resolved" -> recu enregistre, et l'incident n'a jamais ete ferme par la notification.

Tout tourne dans un dossier temporaire : PostgreSQL jetable (initdb, port libre, migrations
001 -> 005 de main), comptes de service avec mots de passe aleatoires, jetons aleatoires.
Rien n'est envoye hors de la machine ; rien n'est garde a la fin (sauf --keep). Aucun secret
n'est ecrit dans la preuve ni dans le journal.

Usage (Linux, depuis api/) :
  uv run python ../scripts/m4/notification_proof.py \
      --prometheus /chemin/prometheus --alertmanager /chemin/alertmanager \
      [--pg-bin /usr/lib/postgresql/17/bin] [--with-resolve] \
      [--evidence ../docs/m4/evidence/notification-proof.json]
Code de sortie : 0 si TOUTES les verifications passent, 1 sinon, 130 si interrompu.
"""

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import yaml

REPO = Path(__file__).resolve().parents[2]
TARGET = "s3.host"          # cible du catalogue de M2 (hote : pas de sonde HTTP)
METRIC = "cpu_pct"
INCIDENT_TYPE = f"anomaly:{METRIC}"


# ---------------------------------------------------------------- outils


def now() -> datetime:
    return datetime.now(UTC)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def log(msg: str) -> None:
    print(f"[{now().strftime('%H:%M:%S')}] {msg}", flush=True)


def wait_until(what: str, check, timeout: float, every: float = 2.0):
    end = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < end:
        try:
            value = check()
            if value:
                return value
        except Exception as exc:  # noqa: BLE001 - on reessaie jusqu'au delai
            last_error = exc
        time.sleep(every)
    raise TimeoutError(f"{what} : rien apres {timeout:.0f} s" + (f" ({last_error!r})" if last_error else ""))


def first_line(cmd: list[str]) -> str | None:
    """Premiere ligne de sortie ; None si la commande echoue (jamais un message d'erreur pris pour
    une valeur, ex. git refusant un depot appartenant a un autre utilisateur)."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return (out.stdout or out.stderr).strip().split("\n")[0]


def git_modified() -> bool | None:
    out = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True, text=True,
                         check=False)
    return bool(out.stdout.strip()) if out.returncode == 0 else None


def secret_file(path: Path, value: str) -> Path:
    path.write_text(value, encoding="utf-8")
    path.chmod(0o600)
    return path


class Stack:
    """Processus lances et nettoyage garanti (Ctrl+C, erreur, signal d'arret)."""

    def __init__(self, work: Path, keep: bool) -> None:
        self.work, self.keep = work, keep
        self.procs: list[tuple[str, subprocess.Popen]] = []
        self.pg_ctl: list[str] | None = None

    def start(self, name: str, cmd: list[str], env: dict | None = None) -> subprocess.Popen:
        out = open(self.work / f"{name}.log", "wb")  # noqa: SIM115 - ferme avec le processus
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)
        self.procs.append((name, proc))
        return proc

    def stop(self) -> None:
        for _, proc in reversed(self.procs):
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        for _, proc in self.procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
        if self.pg_ctl:
            subprocess.run([*self.pg_ctl, "stop", "-m", "fast"], capture_output=True, check=False)
        if not self.keep:
            shutil.rmtree(self.work, ignore_errors=True)

    def alive(self) -> None:
        for name, proc in self.procs:
            if proc.poll() is not None:
                tail = (self.work / f"{name}.log").read_text(errors="replace")[-1500:]
                raise RuntimeError(f"{name} s'est arrete (code {proc.returncode}) :\n{tail}")


# ---------------------------------------------------------------- etapes


def start_postgres(stack: Stack, pg_bin: Path) -> tuple[int, str]:
    data, port = stack.work / "pg", free_port()
    admin_pw = secrets.token_hex(16)
    pwfile = secret_file(stack.work / "admin_pw", admin_pw)
    subprocess.run([str(pg_bin / "initdb"), "-D", str(data), "-U", "aiops_admin", "--auth=scram-sha-256",
                    f"--pwfile={pwfile}", "-E", "UTF8", "--locale=C"], check=True, capture_output=True)
    pwfile.unlink()
    stack.pg_ctl = [str(pg_bin / "pg_ctl"), "-D", str(data), "-l", str(stack.work / "postgres.log")]
    subprocess.run([*stack.pg_ctl, "start", "-w", "-o",
                    f"-p {port} -c listen_addresses=127.0.0.1 -k {stack.work}"], check=True, capture_output=True)
    admin = f"postgresql://aiops_admin:{admin_pw}@127.0.0.1:{port}/postgres"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute("CREATE DATABASE aiops OWNER aiops_admin")
    return port, admin_pw


def apply_schema(admin_url: str) -> list[str]:
    files = [*sorted((REPO / "data" / "migrations").glob("00*.sql")), REPO / "data" / "catalog" / "seed_targets.sql"]
    with psycopg.connect(admin_url, autocommit=True) as conn:
        for f in files:
            conn.execute(f.read_text(encoding="utf-8"))
    return [str(f.relative_to(REPO)) for f in files]


def create_service_logins(admin_url: str) -> dict[str, str]:
    """Comptes de connexion comme en production : un par service, mot de passe aleatoire."""
    passwords = {}
    with psycopg.connect(admin_url, autocommit=True) as conn:
        for login, group in (("aiops_api_svc", "aiops_api"), ("aiops_ml_svc", "aiops_ml")):
            pw = secrets.token_hex(16)
            conn.execute(f"CREATE ROLE {login} LOGIN PASSWORD '{pw}' IN ROLE {group}")
            passwords[login] = pw
    return passwords


def prometheus_config(work: Path, api_port: int, am_port: int) -> Path:
    """Job aiops-api et regles pris dans main ; seules les adresses sont reecrites."""
    main_cfg = yaml.safe_load((REPO / "monitoring" / "prometheus" / "prometheus.yml").read_text())
    job = next(j for j in main_cfg["scrape_configs"] if j["job_name"] == "aiops-api")
    for sc in job["static_configs"]:
        sc["targets"] = [f"127.0.0.1:{api_port}"]
    shutil.copy(REPO / "alerts" / "rules" / "incidents.yml", work / "incidents.yml")
    cfg = {
        "global": main_cfg["global"],
        "rule_files": [str(work / "incidents.yml")],
        "alerting": {"alertmanagers": [{"static_configs": [{"targets": [f"127.0.0.1:{am_port}"]}]}]},
        "scrape_configs": [job],
    }
    path = work / "prometheus.yml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return path


def alertmanager_config(work: Path, api_port: int, token_file: Path) -> Path:
    cfg = yaml.safe_load((REPO / "alerts" / "alertmanager.yml").read_text())
    for receiver in cfg["receivers"]:
        for hook in receiver.get("webhook_configs", []):
            hook["url"] = f"http://127.0.0.1:{api_port}/internal/v1/notifications"
            hook["http_config"]["authorization"]["credentials_file"] = str(token_file)
    path = work / "alertmanager.yml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return path


def write_ml_result(ml_url: str, window: datetime, anomalous: bool) -> bool:
    """Comme le moteur ML : un resultat par fenetre fermee, ecrit avec le role aiops_ml."""
    score = 0.9 if anomalous else 0.1
    with psycopg.connect(ml_url) as conn:
        cur = conn.execute(
            """INSERT INTO analysis_results (result_id, target_id, window_end, future_ts, model_version,
                   kind, metric, method, unit, quality, score, threshold, horizon_s, is_anomaly)
               VALUES (%s, %s, %s, %s, 'notification-proof', 'anomaly', %s, 'isolation_forest', 'score',
                       'valid', %s, 0.5, 0, %s)
               ON CONFLICT DO NOTHING""",
            (uuid.uuid4(), TARGET, window, window, METRIC, score, score >= 0.5))
        return cur.rowcount == 1


# ---------------------------------------------------------------- scenario


def run(args) -> dict:
    work = Path(tempfile.mkdtemp(prefix="aiops-notif-proof-"))
    work.chmod(0o700)
    stack = Stack(work, args.keep)
    previous = {s: signal.signal(s, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
                for s in (signal.SIGTERM, signal.SIGHUP)}
    checks: list[dict] = []
    timeline: dict[str, str] = {}

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        log(("OK     " if ok else "ECHEC  ") + name + (f" - {detail}" if detail else ""))

    def mark(event: str) -> None:
        timeline[event] = now().isoformat(timespec="seconds")

    try:
        log(f"dossier jetable : {work}")
        pg_port, admin_pw = start_postgres(stack, Path(args.pg_bin))
        admin_url = f"postgresql://aiops_admin:{admin_pw}@127.0.0.1:{pg_port}/aiops"
        schema = apply_schema(admin_url)
        logins = create_service_logins(admin_url)
        api_url = f"postgresql://aiops_api_svc:{logins['aiops_api_svc']}@127.0.0.1:{pg_port}/aiops"
        ml_url = f"postgresql://aiops_ml_svc:{logins['aiops_ml_svc']}@127.0.0.1:{pg_port}/aiops"
        db_file = secret_file(work / "database_url", api_url)
        webhook_token = secret_file(work / "webhook_token", secrets.token_hex(32))
        read_token_value = secrets.token_hex(32)
        read_token = secret_file(work / "read_token", read_token_value)
        log(f"PostgreSQL jetable pret (port {pg_port}), schema : {len(schema)} fichiers de main")

        api_port, prom_port, am_port = free_port(), free_port(), free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("AIOPS_")}
        env.update({"AIOPS_DATABASE_URL_FILE": str(db_file), "AIOPS_WEBHOOK_TOKEN_FILE": str(webhook_token),
                    "AIOPS_READ_TOKEN_FILE": str(read_token),
                    "PROMETHEUS_URL": f"http://127.0.0.1:{prom_port}", "PYTHONPATH": str(REPO / "api" / "src")})
        stack.start("api", [sys.executable, "-m", "uvicorn", "aiops_api.main:app", "--host", "127.0.0.1",
                            "--port", str(api_port), "--no-server-header"], env)
        stack.start("prometheus", [args.prometheus, f"--config.file={prometheus_config(work, api_port, am_port)}",
                                   f"--storage.tsdb.path={work / 'tsdb'}",
                                   f"--web.listen-address=127.0.0.1:{prom_port}"])
        stack.start("alertmanager", [args.alertmanager,
                                     f"--config.file={alertmanager_config(work, api_port, webhook_token)}",
                                     f"--storage.path={work / 'am'}", f"--web.listen-address=127.0.0.1:{am_port}",
                                     "--cluster.listen-address="])
        http = httpx.Client(timeout=5)
        read = {"Authorization": f"Bearer {read_token_value}"}
        wait_until("API prete", lambda: http.get(f"http://127.0.0.1:{api_port}/ready").status_code == 200, 60)
        wait_until("Prometheus pret", lambda: http.get(f"http://127.0.0.1:{prom_port}/-/ready").status_code == 200, 60)
        wait_until("Alertmanager pret", lambda: http.get(f"http://127.0.0.1:{am_port}/-/ready").status_code == 200, 60)
        stack.alive()
        rules = http.get(f"http://127.0.0.1:{prom_port}/api/v1/rules").json()["data"]["groups"]
        loaded = sorted(r["name"] for g in rules for r in g["rules"])
        check("Prometheus charge les 3 regles M4 de main", loaded == sorted(
            ["AIOpsApiDown", "AIOpsIncidentActive", "AIOpsIncidentSourceDown"]), ", ".join(loaded))
        mark("stack_ready")

        # Webhook protege : sans jeton -> 401 ; jeton de lecture -> 403 (#28).
        sample = {"version": "4", "groupKey": "proof", "status": "firing", "receiver": "aiops-api", "alerts": []}
        hook = f"http://127.0.0.1:{api_port}/internal/v1/notifications"
        codes = (http.post(hook, json=sample).status_code, http.post(hook, json=sample, headers=read).status_code)
        check("webhook refuse sans jeton (401) et avec le jeton de lecture (403)", codes == (401, 403), str(codes))

        # Worker M4 reel, en continu, avec la sonde Prometheus reelle.
        stack.start("worker", [sys.executable, "-m", "aiops_api.worker", "--interval", "5"], env)
        phase = {"anomalous": True}
        written: dict[datetime, bool] = {}  # fenetre -> anormale ?

        def feed_ml() -> None:
            """Le ML ecrit la fenetre W (minute finie a W) a W+30 s, comme en production."""
            t = now()
            window = t.replace(second=0, microsecond=0)
            for w in (window - timedelta(minutes=1), window):
                if w not in written and t >= w + timedelta(seconds=30):
                    write_ml_result(ml_url, w, phase["anomalous"])
                    written[w] = phase["anomalous"]

        def incident(status: str | None = None):
            feed_ml()
            stack.alive()
            r = http.get(f"http://127.0.0.1:{api_port}/api/v1/incidents", params={"target_id": TARGET}, headers=read)
            r.raise_for_status()
            items = [i for i in r.json()["items"] if i["type"] == INCIDENT_TYPE]
            return next((i for i in items if status is None or i["status"] == status), None)

        def db_notifications(alertname: str):
            with psycopg.connect(admin_url) as conn:
                return conn.execute(
                    "SELECT incident_id::text, status, alert_key, received_at, payload->>'status' "
                    "FROM notifications WHERE payload->'alert'->'labels'->>'alertname' = %s ORDER BY received_at",
                    (alertname,)).fetchall()

        log("ML -> anomalie sur s3.host ; attente de l'incident ouvert par le worker")
        opened = wait_until("incident ouvert par le worker", lambda: incident("open"), 240, 3)
        mark("incident_opened")
        check("le worker ouvre l'incident a partir des resultats ML", True,
              f"{opened['incident_id']} type={opened['type']} severity={opened['severity']}")

        def firing():
            feed_ml()
            alerts = http.get(f"http://127.0.0.1:{prom_port}/api/v1/alerts").json()["data"]["alerts"]
            return next((a for a in alerts if a["labels"].get("alertname") == "AIOpsIncidentActive"
                         and a["state"] == "firing" and a["labels"].get("target_id") == TARGET), None)

        alert = wait_until("alerte Prometheus AIOpsIncidentActive", firing, 120, 3)
        mark("prometheus_firing")
        labels = alert["labels"]
        check("Prometheus declenche AIOpsIncidentActive pour la bonne cible et le bon type",
              labels.get("type") == INCIDENT_TYPE and labels.get("target_id") == TARGET,
              f"target_id={labels.get('target_id')} type={labels.get('type')} severity={labels.get('severity')}")

        def received_firing():
            feed_ml()
            return [n for n in db_notifications("AIOpsIncidentActive") if n[1] == "firing"]

        rows = wait_until("notification firing recue par l'API", received_firing, 180, 3)
        mark("notification_firing_stored")
        check("Alertmanager livre au webhook et l'API enregistre la notification", len(rows) >= 1,
              f"{len(rows)} recu(s) firing")
        check("la notification est rattachee au bon incident", rows[0][0] == opened["incident_id"],
              f"notifications.incident_id={rows[0][0]}")
        after = incident("open")
        fields = ("status", "opened_at", "resolved_at", "severity")
        same = after is not None and all(after[k] == opened[k] for k in fields)
        check("le recu firing ne modifie pas l'incident (statut, dates, severite identiques)", same)

        if args.with_resolve:
            phase["anomalous"] = False
            log("ML -> retour a la normale ; le worker doit resoudre apres 3 minutes saines")
            resolved = wait_until("incident resolu par le worker", lambda: incident("resolved"), 420, 5)
            mark("incident_resolved_by_worker")
            last_abnormal = max(w for w, bad in written.items() if bad)
            resolved_at = datetime.fromisoformat(resolved["resolved_at"])
            check("le worker resout l'incident a la 3e fenetre saine consecutive (ni avant, ni apres)",
                  resolved_at == last_abnormal + timedelta(minutes=3),
                  f"derniere fenetre anormale={last_abnormal:%H:%M} resolved_at={resolved_at:%H:%M}")

            def received_resolved():
                feed_ml()
                return [n for n in db_notifications("AIOpsIncidentActive") if n[1] == "resolved"]

            log("attente du recu 'resolved' (Alertmanager l'envoie au prochain group_interval, <= 5 min)")
            res_rows = wait_until("notification resolved recue", received_resolved, 420, 5)
            mark("notification_resolved_stored")
            check("le recu resolved est enregistre et rattache au meme incident",
                  res_rows[0][0] == opened["incident_id"], f"{len(res_rows)} recu(s) resolved")
            seen_resolved = datetime.fromisoformat(timeline["incident_resolved_by_worker"])
            check("l'incident etait deja resolu par le worker AVANT le recu resolved (jamais par la notification)",
                  seen_resolved <= res_rows[0][3],
                  f"resolution observee={seen_resolved.isoformat()} "
                  f"recu={res_rows[0][3].isoformat(timespec='seconds')}")

        with psycopg.connect(admin_url) as conn:
            totals = dict(conn.execute(
                "SELECT 'incidents', count(*) FROM incidents UNION ALL "
                "SELECT 'incident_events', count(*) FROM incident_events UNION ALL "
                "SELECT 'notifications', count(*) FROM notifications").fetchall())
            events = [r[0] for r in conn.execute(
                "SELECT event FROM incident_events WHERE incident_id = %s ORDER BY ts, event_id",
                (opened["incident_id"],)).fetchall()]
            receipts = conn.execute(
                "SELECT count(*) FILTER (WHERE status = 'firing'), count(*) FILTER (WHERE status = 'resolved'),"
                " count(*) FILTER (WHERE incident_id IS DISTINCT FROM %s) FROM notifications",
                (opened["incident_id"],)).fetchone()
        expected = (1, 1 if args.with_resolve else 0, 0)
        check("recus en base : exactement 1 firing" + (" + 1 resolved" if args.with_resolve else "")
              + ", tous rattaches a cet incident", tuple(receipts) == expected,
              f"(firing, resolved, autres)={tuple(receipts)}")
        logs = "".join((work / f"{n}.log").read_text(errors="replace") for n, _ in stack.procs)
        leaked = [name for name, value in (("mot de passe aiops_api_svc", logins["aiops_api_svc"]),
                                            ("jeton webhook", webhook_token.read_text()),
                                            ("jeton lecture", read_token_value)) if value in logs]
        check("aucun secret dans les journaux des 5 processus", not leaked, ", ".join(leaked) or "0 trouve")
        stack.alive()
        result = {
            "proof": "M4 end-to-end notification (issue #30)",
            "generated_utc": now().isoformat(timespec="seconds"),
            "versions": {
                "prometheus": first_line([args.prometheus, "--version"]),
                "alertmanager": first_line([args.alertmanager, "--version"]),
                "postgresql": first_line([str(Path(args.pg_bin) / "postgres"), "--version"]),
                "git_commit": first_line(["git", "-C", str(REPO), "rev-parse", "HEAD"]),
                "git_worktree_modified": git_modified(),
            },
            "inputs_from_repository": [*schema, "alerts/rules/incidents.yml", "alerts/alertmanager.yml",
                                       "monitoring/prometheus/prometheus.yml (job aiops-api)"],
            "target": TARGET, "incident_type": INCIDENT_TYPE,
            "incident_id": opened["incident_id"],
            "incident_events": events,
            "timeline_utc": timeline,
            "prometheus_alert_labels": {k: v for k, v in labels.items()},
            "row_counts": totals,
            "label_note": ("Sur une alerte d'incident, seuls target_id, type et severity decrivent la cible "
                           "touchee ; host_id, service_id, kind, env, job et instance viennent du job de "
                           "scrape et identifient l'API (s1.aiops-api)."),
            "checks": checks,
        }
        dumped = json.dumps(result)
        check("aucun secret dans le fichier de preuve",
              not any(v in dumped for v in (*logins.values(), webhook_token.read_text(), read_token_value, admin_pw)))
        result["passed"] = all(c["ok"] for c in checks)
        return result
    finally:
        for s, h in previous.items():
            signal.signal(s, h)
        stack.stop()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--prometheus", required=True)
    p.add_argument("--alertmanager", required=True)
    p.add_argument("--pg-bin", default=os.environ.get("PG_BIN", "/usr/lib/postgresql/17/bin"))
    p.add_argument("--with-resolve", action="store_true", help="prouver aussi la resolution (+5 a 9 min)")
    p.add_argument("--evidence", help="fichier JSON de preuve a ecrire (sans aucun secret)")
    p.add_argument("--keep", action="store_true", help="garder le dossier jetable (debogage)")
    args = p.parse_args()
    for tool in (args.prometheus, args.alertmanager, str(Path(args.pg_bin) / "initdb")):
        if not Path(tool).is_file():
            p.error(f"introuvable : {tool}")
    if os.geteuid() == 0:
        p.error("ne pas lancer en root : initdb (PostgreSQL) le refuse ; utiliser un compte normal")
    try:
        result = run(args)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b"").decode(errors="replace")[-800:]
        log(f"ARRET : {Path(exc.cmd[0]).name} a echoue (code {exc.returncode}) : {detail}")
        return 1
    except KeyboardInterrupt:
        log("ARRET : interrompu (Ctrl+C ou signal d'arret) ; environnement jetable nettoye")
        return 130
    except (TimeoutError, RuntimeError) as exc:
        log(f"ARRET : {exc}")
        return 1
    if args.evidence:
        Path(args.evidence).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        log(f"preuve ecrite : {args.evidence}")
    log("PREUVE DE NOTIFICATION : " + ("TOUT OK" if result["passed"] else "ECHEC"))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
