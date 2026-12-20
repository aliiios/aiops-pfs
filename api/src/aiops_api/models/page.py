"""Enveloppe commune des listes renvoyees par l'API (p.11 du plan)."""

from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = None
    schema_version: int = 1
