"""Producer rules retain the M2/M3 v1 input contract; health is operational."""
from pathlib import Path
import unittest

import yaml

from data.etl.catalog import load_catalog
from ml.src.input_validation import PROFILE_METRICS


class RecordingContractTest(unittest.TestCase):
    def test_profile_names_and_labels_match_m2_and_m3(self):
        catalog = load_catalog()
        for profile, filename in (("host", "host.yml"), ("lab_api", "lab.yml")):
            rules = yaml.safe_load((Path("monitoring/prometheus/rules") / filename).read_text())
            records = {r["record"] for g in rules["groups"] for r in g["rules"]}
            required = catalog.profiles[profile].required_metrics
            self.assertEqual(set(required), set(PROFILE_METRICS[profile]))
            self.assertEqual(records, {catalog.metrics[n].prometheus_name for n in required})
            for g in rules["groups"]:
                self.assertEqual(g["interval"], "15s")
                for r in g["rules"]:
                    self.assertIn('up{', r["expr"])
                    if profile == "lab_api":
                        self.assertEqual(r["labels"]["target_id"], "s3.lab-api")
                        self.assertEqual(r["labels"]["host_id"], "s3")

    def test_operational_series_never_enter_feature_profiles(self):
        catalog = load_catalog()
        health = yaml.safe_load(Path("monitoring/prometheus/rules/health.yml").read_text())
        names = {r["record"] for g in health["groups"] for r in g["rules"]}
        self.assertTrue(names.isdisjoint(m.prometheus_name for m in catalog.metrics.values()))
        expected = health["groups"][0]["rules"][0]["expr"]
        for target in catalog.targets:
            self.assertIn('"' + target + '"', expected)
