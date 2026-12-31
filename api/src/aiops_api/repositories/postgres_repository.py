"""Reserve de donnees PostgreSQL (lecture) pour l'API.

Memes methodes que FixtureRepository : les routes et les services ne changent pas.
Regle inchangee : base injoignable, droit manquant ou ligne invalide
-> SourceUnavailableError (HTTP 503), JAMAIS une fausse liste vide.
"""

from datetime import datetime

import psycopg
from psycopg.rows import dict_row
from pydantic import ValidationError

from aiops_api.models.incident import Incident
from aiops_api.models.result import AnalysisResult
from aiops_api.repositories import live_queries
from aiops_api.repositories.fixture_repository import SourceUnavailableError
from aiops_api.repositories.pg_resilience import resilient_conninfo

_RESULT_COLUMNS = (
    "result_id, target_id, window_end, future_ts, kind, metric, method, score, threshold, "
    "value, unit, horizon_s, eta_s, model_version, quality, is_anomaly, breach_predicted"
)
_INCIDENT_COLUMNS = (
    "incident_id, target_id, type, severity, status, reason, opened_at, updated_at, "
    "resolved_at, result_id, reopen_count, flapping"
)


API_STATEMENT_TIMEOUT_MS = 10_000


class PostgresRepository:
    def __init__(self, conninfo: str, connect_timeout: int = 3) -> None:
        # Une requete HTTP ne doit jamais rester bloquee sur une base injoignable.
        self.conninfo = resilient_conninfo(conninfo, API_STATEMENT_TIMEOUT_MS)
        self.connect_timeout = connect_timeout

    def _fetch(self, sql: str, params: dict | None = None) -> list[dict]:
        try:
            with psycopg.connect(
                self.conninfo, connect_timeout=self.connect_timeout, row_factory=dict_row
            ) as conn:
                return conn.execute(sql, params).fetchall()
        except psycopg.Error as exc:
            raise SourceUnavailableError(f"database error: {type(exc).__name__}") from exc

    def is_available(self) -> bool:
        try:
            self._fetch("SELECT 1 FROM analysis_results LIMIT 1")
            self._fetch("SELECT 1 FROM incidents LIMIT 1")
        except SourceUnavailableError:
            return False
        return True

    def query_results(
        self, target_id: str | None, kind: str | None, limit: int
    ) -> list[AnalysisResult]:
        """Filtre, tri et limite EN SQL : jamais toute la table en memoire."""
        rows = self._fetch(
            f"""SELECT {_RESULT_COLUMNS} FROM analysis_results
                WHERE (%(t)s::text IS NULL OR target_id = %(t)s::text)
                  AND (%(k)s::text IS NULL OR kind = %(k)s::text)
                ORDER BY window_end DESC, result_id
                LIMIT %(n)s""",
            {"t": target_id, "k": kind, "n": limit},
        )
        return self._validate_results(rows)

    def query_incidents(
        self, target_id: str | None, status: str | None, limit: int
    ) -> list[Incident]:
        rows = self._fetch(
            f"""SELECT {_INCIDENT_COLUMNS} FROM incidents
                WHERE (%(t)s::text IS NULL OR target_id = %(t)s::text)
                  AND (%(s)s::text IS NULL OR status = %(s)s::text)
                ORDER BY opened_at DESC, incident_id
                LIMIT %(n)s""",
            {"t": target_id, "s": status, "n": limit},
        )
        return self._validate_incidents(rows)

    def list_results(self) -> list[AnalysisResult]:
        rows = self._fetch(f"SELECT {_RESULT_COLUMNS} FROM analysis_results")
        return self._validate_results(rows)

    def list_results_for_window(self, window_end: datetime) -> list[AnalysisResult]:
        rows = self._fetch(
            f"SELECT {_RESULT_COLUMNS} FROM analysis_results WHERE window_end = %(w)s",
            {"w": window_end},
        )
        return self._validate_results(rows)

    def list_app_targets(self) -> set[str]:
        """Applications activees du catalogue (table targets de M2) : tout sauf les hotes."""
        rows = self._fetch(
            "SELECT target_id FROM targets WHERE enabled AND kind <> 'host' ORDER BY target_id"
        )
        return {r["target_id"] for r in rows}

    def list_incidents(self) -> list[Incident]:
        rows = self._fetch(f"SELECT {_INCIDENT_COLUMNS} FROM incidents")
        return self._validate_incidents(rows)

    def live_rows(self) -> tuple[dict, list[AnalysisResult]]:
        """Lignes brutes de la vue "En direct" (voir live_queries)."""
        raw = live_queries.live_rows(self.conninfo, self.connect_timeout)
        return raw, self._validate_results(raw.pop("ml_recent"))

    def db_stats(self) -> dict:
        return live_queries.db_stats(self.conninfo, self.connect_timeout)

    def episode_rows(self, days: int) -> dict:
        return live_queries.episode_rows(self.conninfo, self.connect_timeout, days)

    def history_rows(self, target_id: str, hours: int, until=None) -> dict:
        return live_queries.history_rows(self.conninfo, self.connect_timeout, target_id, hours, until)

    @staticmethod
    def _validate_incidents(rows: list[dict]) -> list[Incident]:
        try:
            return [Incident.model_validate(r) for r in rows]
        except ValidationError as exc:
            raise SourceUnavailableError("invalid row in incidents") from exc

    @staticmethod
    def _validate_results(rows: list[dict]) -> list[AnalysisResult]:
        try:
            return [AnalysisResult.model_validate(r) for r in rows]
        except ValidationError as exc:
            raise SourceUnavailableError("invalid row in analysis_results") from exc
