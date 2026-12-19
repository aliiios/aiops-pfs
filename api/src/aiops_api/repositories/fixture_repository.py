"""Reserve de donnees basee sur des fichiers JSON d'exemple (fixtures).

Plus tard (J4), une autre reserve lira PostgreSQL avec les memes methodes.
"""

import json
from pathlib import Path

from pydantic import ValidationError

from aiops_api.models.incident import Incident
from aiops_api.models.result import AnalysisResult


class SourceUnavailableError(Exception):
    """La source de donnees ne peut pas etre lue (fichier absent ou invalide)."""


class FixtureRepository:
    def __init__(self, fixtures_dir: Path) -> None:
        self.fixtures_dir = fixtures_dir

    def is_available(self) -> bool:
        return (self.fixtures_dir / "results.json").is_file() and (
            self.fixtures_dir / "incidents.json"
        ).is_file()

    def _load_items(self, filename: str) -> list[dict]:
        path = self.fixtures_dir / filename
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SourceUnavailableError(f"cannot read {filename}") from exc
        return data.get("items", [])

    def list_results(self) -> list[AnalysisResult]:
        try:
            return [AnalysisResult.model_validate(i) for i in self._load_items("results.json")]
        except ValidationError as exc:
            raise SourceUnavailableError("invalid results.json") from exc

    def list_incidents(self) -> list[Incident]:
        try:
            return [Incident.model_validate(i) for i in self._load_items("incidents.json")]
        except ValidationError as exc:
            raise SourceUnavailableError("invalid incidents.json") from exc
