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
from aiops_api.repositories.fixture_repository import SourceUnavailableError

_RESULT_COLUMNS = (
    "result_id, target_id, window_end, future_ts, kind, metric, method, score, threshold, "
    "value, unit, horizon_s, eta_s, model_version, quality, is_anomaly, breach_predicted"
)
_INCIDENT_COLUMNS = (
    "incident_id, target_id, type, severity, status, reason, opened_at, updated_at, "
    "resolved_at, result_id, reopen_count, flapping"
)


class PostgresRepository:
    def __init__(self, conninfo: str, connect_timeout: int = 3) -> None:
        self.conninfo = conninfo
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

    def list_results(self) -> list[AnalysisResult]:
        rows = self._fetch(f"SELECT {_RESULT_COLUMNS} FROM analysis_results")
        return self._validate_results(rows)

    def list_results_for_window(self, window_end: datetime) -> list[AnalysisResult]:
        rows = self._fetch(
            f"SELECT {_RESULT_COLUMNS} FROM analysis_results WHERE window_end = %(w)s",
            {"w": window_end},
        )
        return self._validate_results(rows)

    def list_incidents(self) -> list[Incident]:
        rows = self._fetch(f"SELECT {_INCIDENT_COLUMNS} FROM incidents")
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
