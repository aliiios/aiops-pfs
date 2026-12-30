"""Reserve de donnees basee sur des fichiers JSON d'exemple (fixtures).

Plus tard (J4), une autre reserve lira PostgreSQL avec les memes methodes.
Regle : une source absente, illisible ou mal formee leve SourceUnavailableError
(-> HTTP 503). Elle ne produit JAMAIS une fausse liste vide.
"""

import json
from pathlib import Path

from pydantic import ValidationError

from aiops_api.models.incident import Incident
from aiops_api.models.result import AnalysisResult


class SourceUnavailableError(Exception):
    """La source de donnees est absente, illisible ou mal formee."""


class FixtureRepository:
    def __init__(self, fixtures_dir: Path) -> None:
        self.fixtures_dir = fixtures_dir

    def is_available(self) -> bool:
        """Pret seulement si les deux sources sont lisibles ET valides."""
        try:
            self.list_results()
            self.list_incidents()
        except SourceUnavailableError:
            return False
        return True

    def _load_items(self, filename: str) -> list:
        path = self.fixtures_dir / filename
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SourceUnavailableError(f"cannot read {filename}") from exc
        if not isinstance(data, dict) or "items" not in data:
            raise SourceUnavailableError(f"{filename}: missing 'items'")
        items = data["items"]
        if not isinstance(items, list):
            raise SourceUnavailableError(f"{filename}: 'items' must be a list")
        return items

    def list_results(self) -> list[AnalysisResult]:
        try:
            return [AnalysisResult.model_validate(i) for i in self._load_items("results.json")]
        except ValidationError as exc:
            raise SourceUnavailableError("invalid results.json") from exc

    def query_results(
        self, target_id: str | None, kind: str | None, limit: int
    ) -> list[AnalysisResult]:
        items = self.list_results()
        if target_id is not None:
            items = [r for r in items if r.target_id == target_id]
        if kind is not None:
            items = [r for r in items if r.kind == kind]
        items.sort(key=lambda r: r.window_end, reverse=True)
        return items[:limit]

    def query_incidents(
        self, target_id: str | None, status: str | None, limit: int
    ) -> list[Incident]:
        items = self.list_incidents()
        if target_id is not None:
            items = [i for i in items if i.target_id == target_id]
        if status is not None:
            items = [i for i in items if i.status == status]
        items.sort(key=lambda i: i.opened_at, reverse=True)
        return items[:limit]

    def list_incidents(self) -> list[Incident]:
        try:
            return [Incident.model_validate(i) for i in self._load_items("incidents.json")]
        except ValidationError as exc:
            raise SourceUnavailableError("invalid incidents.json") from exc

    def live_rows(self):
        """Les fichiers d'exemple n'ont pas de mesures par minute : vue reservee a PostgreSQL."""
        raise SourceUnavailableError("live view requires PostgreSQL")

    def history_rows(self, target_id: str, hours: int, until=None):
        raise SourceUnavailableError("history view requires PostgreSQL")

    def db_stats(self):
        raise SourceUnavailableError("database statistics require PostgreSQL")

    def episode_rows(self, days: int):
        raise SourceUnavailableError("episodes require PostgreSQL")
