"""Test de charge de l'API AIOps (issue #28) : p95 et taux d'erreurs par route.

Usage (depuis api/, ou toute machine ayant httpx) :
  python ../scripts/m4/load_test.py --base-url http://127.0.0.1:8000 \
      --read-token-file /srv/aiops/secrets/aiops_read_token \
      --duration 60 --concurrency 20 --out load-report.json

Par defaut, AUCUNE ecriture : seules les routes de lecture et les sondes sont chargees.
--include-webhook (+ --webhook-token-file) ajoute POST /internal/v1/notifications, qui ECRIT de
vraies lignes dans la table notifications (alertname=AIOpsLoadTest) : base de test uniquement.

Les jetons sont lus dans des FICHIERS : jamais en argument (visible dans `ps`) ni affiches.
Codes de sortie : 0 = objectifs tenus, 1 = objectif manque (p95 ou erreurs), 2 = mauvais usage.
Une "erreur" = exception reseau, delai depasse, ou code HTTP different du code attendu.
"""

import argparse
import asyncio
import json
import math
import random
import sys
import time
import uuid
from pathlib import Path

import httpx


def read_secret(path: str | None) -> str | None:
    if not path:
        return None
    value = Path(path).read_text(encoding="utf-8").strip()
    if not value:
        sys.exit(f"fichier de jeton vide : {path}")
    return value


def percentile(sorted_values: list[float], p: float) -> float:
    if not sorted_values:
        return float("nan")
    k = max(0, math.ceil(p / 100 * len(sorted_values)) - 1)
    return sorted_values[k]


def build_scenarios(read: str | None, webhook: str | None) -> list[tuple[str, int, callable]]:
    """(nom, poids, fabrique de requete) ; la fabrique renvoie (methode, url, kwargs, code attendu)."""
    rh = {"Authorization": f"Bearer {read}"} if read else {}
    wh = {"Authorization": f"Bearer {webhook}"} if webhook else {}
    targets = ["s1.host", "s2.host", "s3.host", "s3.lab-api"]

    def alert():
        fp = uuid.uuid4().hex                      # alerte unique : pas de faux doublon
        return {"version": "4", "groupKey": f"load-{fp}", "status": "firing", "receiver": "aiops",
                "alerts": [{"status": "firing", "fingerprint": fp,
                            "labels": {"alertname": "AIOpsLoadTest", "target_id": "s1.host"},
                            "startsAt": "2026-12-25T10:00:00Z"}]}

    scenarios = [
        ("GET /health", 1, lambda: ("GET", "/health", {}, 200)),
        ("GET /ready", 1, lambda: ("GET", "/ready", {}, 200)),
        ("GET /metrics", 1, lambda: ("GET", "/metrics", {}, 200)),
    ]
    if read:
        scenarios += [
            ("GET /api/v1/results", 4, lambda: ("GET", "/api/v1/results",
                {"headers": rh, "params": {"target_id": random.choice(targets), "limit": 100}}, 200)),
            ("GET /api/v1/incidents", 3, lambda: ("GET", "/api/v1/incidents",
                {"headers": rh, "params": {"limit": 50}}, 200)),
            ("GET /api/v1/results (sans jeton)", 1, lambda: ("GET", "/api/v1/results", {}, 401)),
        ]
    if webhook:
        scenarios.append(("POST /internal/v1/notifications", 1, lambda: (
            "POST", "/internal/v1/notifications", {"headers": wh, "json": alert()}, 200)))
    return scenarios


async def worker(client, scenarios, weights, deadline, samples):
    while time.monotonic() < deadline:
        name, _, make = random.choices(scenarios, weights=weights)[0]
        method, url, kwargs, expected = make()
        start = time.perf_counter()
        try:
            r = await client.request(method, url, **kwargs)
            ok, detail = r.status_code == expected, str(r.status_code)
        except httpx.HTTPError as exc:
            ok, detail = False, type(exc).__name__
        samples.setdefault(name, []).append(((time.perf_counter() - start) * 1000, ok, detail))


def summarize(samples: dict, elapsed: float) -> dict:
    report = {}
    for name, rows in sorted(samples.items()):
        lat = sorted(r[0] for r in rows)
        errors = [r[2] for r in rows if not r[1]]
        report[name] = {
            "requests": len(rows), "errors": len(errors),
            "error_rate_pct": round(100 * len(errors) / len(rows), 3),
            "error_codes": {c: errors.count(c) for c in sorted(set(errors))},
            "p50_ms": round(percentile(lat, 50), 1), "p95_ms": round(percentile(lat, 95), 1),
            "p99_ms": round(percentile(lat, 99), 1), "max_ms": round(lat[-1], 1),
            "rps": round(len(rows) / elapsed, 1),
        }
    allrows = [r for rows in samples.values() for r in rows]
    lat = sorted(r[0] for r in allrows)
    errs = sum(1 for r in allrows if not r[1])
    report["TOTAL"] = {"requests": len(allrows), "errors": errs,
                       "error_rate_pct": round(100 * errs / max(1, len(allrows)), 3),
                       "p50_ms": round(percentile(lat, 50), 1), "p95_ms": round(percentile(lat, 95), 1),
                       "p99_ms": round(percentile(lat, 99), 1), "max_ms": round(lat[-1], 1) if lat else None,
                       "rps": round(len(allrows) / elapsed, 1)}
    return report


async def main_async(args) -> int:
    read = read_secret(args.read_token_file)
    webhook = read_secret(args.webhook_token_file) if args.include_webhook else None
    scenarios = build_scenarios(read, webhook)
    weights = [s[1] for s in scenarios]
    limits = httpx.Limits(max_connections=args.concurrency, max_keepalive_connections=args.concurrency)
    samples: dict = {}
    async with httpx.AsyncClient(base_url=args.base_url, timeout=args.timeout, limits=limits) as client:
        # Echauffement : verifie que l'API repond avant de mesurer.
        try:
            (await client.get("/health")).raise_for_status()
        except httpx.HTTPError as exc:
            print(f"API injoignable sur {args.base_url} : {type(exc).__name__}", file=sys.stderr)
            return 2
        start = time.monotonic()
        deadline = start + args.duration
        await asyncio.gather(*(worker(client, scenarios, weights, deadline, samples)
                               for _ in range(args.concurrency)))
        elapsed = time.monotonic() - start
    report = summarize(samples, elapsed)
    meta = {"base_url": args.base_url, "duration_s": args.duration, "concurrency": args.concurrency,
            "include_webhook": args.include_webhook,
            "objective_p95_ms": args.max_p95_ms, "objective_error_rate_pct": args.max_error_rate_pct}
    print(f"{'route':42} {'req':>7} {'err%':>6} {'p50':>7} {'p95':>7} {'p99':>7} {'max':>7} {'rps':>7}")
    for name, r in report.items():
        print(f"{name:42} {r['requests']:>7} {r['error_rate_pct']:>6} {r['p50_ms']:>7} "
              f"{r['p95_ms']:>7} {r['p99_ms']:>7} {r['max_ms']:>7} {r['rps']:>7}")
    for name, r in report.items():
        if r.get("error_codes"):
            print(f"  erreurs {name}: {r['error_codes']}")
    total = report["TOTAL"]
    passed = total["p95_ms"] <= args.max_p95_ms and total["error_rate_pct"] <= args.max_error_rate_pct
    print(f"\nObjectifs : p95 <= {args.max_p95_ms} ms et erreurs <= {args.max_error_rate_pct} % -> "
          + ("TENUS" if passed else "MANQUES"))
    if args.out:
        Path(args.out).write_text(json.dumps({"meta": meta, "routes": report, "passed": passed},
                                             indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if passed else 1


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--base-url", default="http://127.0.0.1:8000")
    p.add_argument("--read-token-file")
    p.add_argument("--webhook-token-file")
    p.add_argument("--include-webhook", action="store_true",
                   help="ajoute le webhook, qui ECRIT dans notifications (base de test uniquement)")
    p.add_argument("--duration", type=float, default=60)
    p.add_argument("--concurrency", type=int, default=20)
    p.add_argument("--timeout", type=float, default=5)
    p.add_argument("--max-p95-ms", type=float, default=300)
    p.add_argument("--max-error-rate-pct", type=float, default=1.0)
    p.add_argument("--out")
    args = p.parse_args()
    if args.duration <= 0 or args.concurrency <= 0:
        p.error("--duration et --concurrency doivent etre > 0")
    if args.include_webhook and not args.webhook_token_file:
        p.error("--include-webhook demande --webhook-token-file")
    if not args.read_token_file:
        print("attention : sans --read-token-file, seules les sondes /health /ready /metrics sont chargees",
              file=sys.stderr)
    sys.exit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
