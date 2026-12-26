"""Transactional persistence of experimental runs."""

from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from data.datasets.run_importer import (
    ExperimentRun,
    UNKNOWN_CONFIG_HASH,
)


TERMINAL_STATUSES = {"done", "aborted"}


class RunConflictError(ValueError):
    """Conflicting metadata for an existing run."""


@dataclass(frozen=True)
class RunWriteResult:
    inserted: int
    updated: int
    unchanged: int


class RunRepository:
    """Persist experiment runs without destructive replays."""

    def __init__(self, connection: psycopg.Connection):
        self.connection = connection

    def upsert_many(
        self,
        runs: list[ExperimentRun],
    ) -> RunWriteResult:

        inserted = 0
        updated = 0
        unchanged = 0

        with self.connection.transaction():

            for run in runs:
                action = self._upsert_one(run)

                if action == "inserted":
                    inserted += 1

                elif action == "updated":
                    updated += 1

                else:
                    unchanged += 1

        return RunWriteResult(
            inserted=inserted,
            updated=updated,
            unchanged=unchanged,
        )

    def _upsert_one(
        self,
        run: ExperimentRun,
    ) -> str:

        if run.status not in {
            "running", "done", "aborted"
        }:
            raise RunConflictError(
                f"Unsupported run status: {run.status}"
            )

        with self.connection.cursor() as cursor:

            cursor.execute(
                """
                INSERT INTO public.experiment_runs (
                    run_id,
                    target_id,
                    scenario,
                    start_utc,
                    end_utc,
                    expected_symptoms,
                    status,
                    config_hash
                )
                VALUES (
                    %s, %s, %s, %s,
                    %s, %s, %s, %s
                )
                ON CONFLICT (run_id)
                DO NOTHING
                RETURNING run_id
                """,
                (
                    run.run_id,
                    run.target_id,
                    run.scenario,
                    run.start_utc,
                    run.end_utc,
                    Jsonb(run.expected_symptoms),
                    run.status,
                    run.config_hash,
                ),
            )

            if cursor.fetchone() is not None:
                return "inserted"

            # Serialize concurrent changes to this run.
            cursor.execute(
                """
                SELECT
                    target_id,
                    scenario,
                    start_utc,
                    end_utc,
                    expected_symptoms,
                    status,
                    config_hash
                FROM public.experiment_runs
                WHERE run_id = %s
                FOR UPDATE
                """,
                (run.run_id,),
            )

            existing = cursor.fetchone()

            if existing is None:
                raise RunConflictError(
                    f"Run disappeared: {run.run_id}"
                )

            (
                target_id,
                scenario,
                start_utc,
                end_utc,
                symptoms,
                status,
                config_hash,
            ) = existing

            # Identity and experimental metadata are immutable.
            if (
                target_id != run.target_id
                or scenario != run.scenario
                or start_utc != run.start_utc
                or symptoms != run.expected_symptoms
            ):
                raise RunConflictError(
                    f"Conflicting metadata: {run.run_id}"
                )

            # Never replace a known hash with an unknown value.
            if run.config_hash != UNKNOWN_CONFIG_HASH:

                if config_hash == UNKNOWN_CONFIG_HASH:
                    config_hash = run.config_hash

                elif config_hash != run.config_hash:
                    raise RunConflictError(
                        f"Conflicting configuration hash: "
                        f"{run.run_id}"
                    )

            # A late start record cannot reopen a finished run.
            if status in TERMINAL_STATUSES:

                if run.status == "running":
                    new_status = status
                    new_end = end_utc

                elif (
                    run.status != status
                    or run.end_utc != end_utc
                ):
                    raise RunConflictError(
                        f"Conflicting terminal state: "
                        f"{run.run_id}"
                    )

                else:
                    new_status = status
                    new_end = end_utc

            elif status == "running":
                new_status = run.status
                new_end = run.end_utc

            else:
                raise RunConflictError(
                    f"Unsupported existing status: {status}"
                )

            if (
                new_status == status
                and new_end == end_utc
                and config_hash == existing[6]
            ):
                return "unchanged"

            cursor.execute(
                """
                UPDATE public.experiment_runs
                SET
                    status = %s,
                    end_utc = %s,
                    config_hash = %s
                WHERE run_id = %s
                """,
                (
                    new_status,
                    new_end,
                    config_hash,
                    run.run_id,
                ),
            )

            return "updated"
