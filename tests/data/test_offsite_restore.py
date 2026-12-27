"""Static safety checks for independent offsite PostgreSQL restoration."""

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RESTORE = ROOT / "data" / "backup" / "restore_postgres.sh"


class TestOffsiteRestore(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.script = RESTORE.read_text(encoding="utf-8")

    def test_restore_script_has_valid_bash_syntax(self):
        result = subprocess.run(
            ["bash", "-n", str(RESTORE)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_s2_remains_the_default_source(self):
        self.assertIn('RESTORE_SOURCE="${2:-s2}"', self.script)

    def test_offsite_mode_copies_the_local_encrypted_archive(self):
        self.assertIn(
            'cp -- "$LOCAL_BACKUP/backup.tar.gpg"',
            self.script,
        )
        self.assertIn(
            'log "PASS: Independent offsite archive checksum"',
            self.script,
        )

    def test_ssh_is_only_required_for_s2_mode(self):
        self.assertIn(
            'if [[ "$RESTORE_SOURCE" == "s2" ]]; then\n'
            '    command -v ssh',
            self.script,
        )
        self.assertIn(
            'if [[ "$RESTORE_SOURCE" == "s2" ]]; then\n'
            '    SSH=(',
            self.script,
        )

    def test_report_records_the_actual_restore_source(self):
        self.assertIn('"$RESTORE_SOURCE" \\', self.script)
        self.assertIn('"s2": "cloudlab-s2-encrypted-backup"', self.script)
        self.assertIn('"offsite": "workstation-offsite-replica"', self.script)
        self.assertIn('"source": source_names[restore_source]', self.script)

    def test_both_sources_share_the_same_integrity_and_restore_path(self):
        self.assertIn(
            '[[ "$ACTUAL_DIGEST" == "$EXPECTED_DIGEST" ]]',
            self.script,
        )
        self.assertIn(
            'gpg \\\n    --homedir "$GPG_HOME" \\\n    --decrypt',
            self.script,
        )
        self.assertIn(
            'docker run \\\n        --detach \\\n        --rm',
            self.script,
        )


if __name__ == "__main__":
    unittest.main()
