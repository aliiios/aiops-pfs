"""Run with pg_virtualenv python3 test_read.py. Only session-local fixtures are used."""
import json
from pathlib import Path
import subprocess
import unittest

HERE = Path(__file__).resolve().parent
REGISTRY = HERE.parents[1] / "j10-drafts/test.draft.json"
IDS = [r["run_id"] for r in json.loads(REGISTRY.read_text())["candidates"]]
APPROVED = json.loads((HERE / "catalog.json").read_text())["runs"][0]["run_id"]


def query(registry=None):
    args = ["psql", "-XqAt", "-v", "ON_ERROR_STOP=1"]
    if registry is not None:
        args += ["-v", "heldout_ids=" + registry]
    # Qualify fixture lookup via a session-local search_path; never read real tables.
    fixture = f"""
    CREATE TEMP TABLE experiment_runs(run_id uuid, target_id text, start_utc timestamptz, end_utc timestamptz);
    CREATE TEMP TABLE features(target_id text, window_end timestamptz);
    SET search_path TO pg_temp, pg_catalog;
    INSERT INTO experiment_runs VALUES
      ('{APPROVED}','s3.lab-api','2026-12-21 10:00Z','2026-12-21 10:04Z'),
      ('{IDS[0]}','s3.lab-api','2026-12-21 10:01Z','2026-12-21 10:02Z');
    INSERT INTO features VALUES ('s3.lab-api','2026-12-21 10:01Z'), ('s3.lab-api','2026-12-21 10:02Z');
    """
    return subprocess.run(args, input=fixture + (HERE / "read.sql").read_text(),
                          text=True, capture_output=True)


class RegistryGuard(unittest.TestCase):
    def test_refusal_before_any_output(self):
        cases = {
            "absent": None, "empty": "[]", "syntax": "[", "wrong type": "{}",
            "null": "null", "null member": json.dumps(IDS[:3] + [None]),
            "short": json.dumps(IDS[:3]), "extra": json.dumps(IDS + [APPROVED]),
            "duplicate": json.dumps(IDS[:3] + IDS[:1]),
            "malformed UUID": json.dumps(IDS[:3] + ["invalid"]),
            "wrong UUID": json.dumps(IDS[:3] + [APPROVED]),
        }
        for name, value in cases.items():
            with self.subTest(name=name):
                result = query(value)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout.strip(), "")

    def test_valid_set_excludes_only_the_overlapping_fixture_window(self):
        for ids in (IDS, IDS[::-1]):
            result = query(json.dumps(ids))
            self.assertEqual(result.returncode, 0, "valid registry refused")
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual([r["feature"]["window_end"] for r in rows if "feature" in r],
                             ["2026-12-21T10:01:00+00:00"])


if __name__ == "__main__":
    unittest.main()
