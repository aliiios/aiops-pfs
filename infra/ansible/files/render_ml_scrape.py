"""Render an explicit candidate; never edits the source or contacts Prometheus."""

import argparse
from pathlib import Path

import yaml


def render(base, job):
    if job.get("job_name") != "ml-worker" or job.get("scrape_interval") != "15s":
        raise ValueError("Unexpected ML scrape contract")
    if any(j["job_name"] == "ml-worker" for j in base["scrape_configs"]):
        raise ValueError("ML scrape already exists; reconcile rather than duplicate")
    return {**base, "scrape_configs": [*base["scrape_configs"], job]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--job", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    data = render(yaml.safe_load(a.base.read_text()), yaml.safe_load(a.job.read_text()))
    with a.output.open("x") as f:
        yaml.safe_dump(data, f, sort_keys=False)
