"""Scientific safeguards for independent profile evaluation."""

from ml.src.dataset_validation import (
    validate_run,
    validate_split_policy,
)
from ml.src.input_validation import TARGET_PROFILES


def verify_holdout_metadata(
    development,
    evaluation,
    *,
    profile,
    approved_run_ids,
):
    """Verify that protected development partitions are unchanged."""

    if profile not in {"host", "lab_api"}:
        raise ValueError("Unsupported evaluation profile")

    for field in (
        "manifest_version",
        "feature_schema_version",
        "format",
        "split_policy",
    ):
        if development[field] != evaluation[field]:
            raise ValueError(f"Dataset policy changed: {field}")

    if development["dataset_version"] == evaluation["dataset_version"]:
        raise ValueError("Independent evaluation requires a new version")

    if (
        development["partitions"]["test"]["row_count"] != 0
        or development["partitions"]["test"]["run_count"] != 0
        or development["partitions"]["test"]["run_ids"]
    ):
        raise ValueError("Expected a development-only dataset")

    for partition in ("train", "validation"):
        if development["partitions"][partition] != evaluation["partitions"][partition]:
            raise ValueError(f"Partition metadata changed: {partition}")

        for filename in ("features.csv", "ground_truth.csv"):
            name = f"{partition}/{filename}"

            if development["files"][name] != evaluation["files"][name]:
                raise ValueError(f"Development file changed: {name}")

    original = {run["run_id"]: run for run in development["runs"]}

    expanded = {run["run_id"]: run for run in evaluation["runs"]}

    if len(original) != len(development["runs"]):
        raise ValueError("Duplicate development runs")

    if len(expanded) != len(evaluation["runs"]):
        raise ValueError("Duplicate evaluation runs")

    if any(
        run["partition"] not in {"train", "validation"} for run in original.values()
    ):
        raise ValueError("Unexpected development partition")

    expanded_development = {
        run_id: run
        for run_id, run in expanded.items()
        if run["partition"] in {"train", "validation"}
    }

    if original != expanded_development:
        raise ValueError("Development run metadata changed")

    test_runs = {
        run_id: run for run_id, run in expanded.items() if run["partition"] == "test"
    }

    approved = set(approved_run_ids)

    if (
        not approved
        or len(approved) != len(approved_run_ids)
        or approved != set(test_runs)
        or approved & set(original)
        or set(expanded) != set(original) | approved
    ):
        raise ValueError("Unauthorized held-out inventory")

    declared = evaluation["partitions"]["test"]

    if (
        set(declared["run_ids"]) != approved
        or len(declared["run_ids"]) != len(approved)
        or declared["run_count"] != len(approved)
        or declared["row_count"] <= 0
    ):
        raise ValueError("Incorrect test partition inventory")

    if set(declared["label_counts"]) != {"normal", "anomaly"} or any(
        count <= 0 for count in declared["label_counts"].values()
    ):
        raise ValueError("Both test classes are required")

    embargo = validate_split_policy(evaluation)

    for run in expanded.values():
        if TARGET_PROFILES.get(run["target_id"]) != profile:
            raise ValueError("Unexpected target profile")

        validate_run(
            run,
            run["partition"],
            evaluation,
            embargo,
        )

    return tuple(sorted(approved))
