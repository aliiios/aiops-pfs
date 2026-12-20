
#!/usr/bin/env bash
#
# AIOps M2 - Offline PostgreSQL backup verification.
#
# Usage:
#   verify_backup.sh /path/to/backup-directory

set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
    echo "Usage: $0 BACKUP_DIRECTORY" >&2
    exit 2
fi

exec python3 - "$1" <<'PY'
import hashlib
import json
import re
import stat
import sys

from datetime import datetime, timedelta
from pathlib import Path


EXPECTED_FILES = {
    "database.dump",
    "database.toc",
    "globals.sql",
    "manifest.json",
    "SHA256SUMS",
}

PAYLOAD_FILES = {
    "database.dump",
    "database.toc",
    "globals.sql",
}

CHECKSUM_FILES = PAYLOAD_FILES | {"manifest.json"}

REQUIRED_TABLES = {
    "public.targets",
    "public.features",
    "public.cursors",
    "public.analysis_results",
    "public.experiment_runs",
    "public.incidents",
    "public.notifications",
    "public.incident_events",
}


class BackupVerificationError(Exception):
    pass


def require(condition, message):

    if not condition:
        raise BackupVerificationError(message)


def sha256_file(path):

    digest = hashlib.sha256()

    with path.open("rb") as stream:

        for chunk in iter(
            lambda: stream.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)

    return digest.hexdigest()


def parse_utc(value, field):

    require(
        isinstance(value, str),
        f"Invalid timestamp: {field}",
    )

    try:

        parsed = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

    except ValueError as exc:

        raise BackupVerificationError(
            f"Invalid timestamp: {field}"
        ) from exc

    require(
        parsed.utcoffset() == timedelta(0),
        f"Timestamp must be UTC: {field}",
    )

    return parsed


def unique_json_keys(pairs):

    result = {}

    for key, value in pairs:

        require(
            key not in result,
            f"Duplicate JSON key: {key}",
        )

        result[key] = value

    return result


def verify_files(root):

    require(
        root.is_dir() and not root.is_symlink(),
        "Backup directory missing or invalid",
    )

    require(
        stat.S_IMODE(root.stat().st_mode) & 0o077 == 0,
        "Backup directory is accessible to other users",
    )

    actual_files = {
        path.name for path in root.iterdir()
    }

    require(
        actual_files == EXPECTED_FILES,
        "Unexpected or missing backup files: "
        f"{sorted(actual_files ^ EXPECTED_FILES)}",
    )

    for name in sorted(EXPECTED_FILES):

        path = root / name

        metadata = path.lstat()

        require(
            stat.S_ISREG(metadata.st_mode),
            f"Not a regular file: {name}",
        )

        require(
            metadata.st_size > 0,
            f"Empty file: {name}",
        )

        require(
            stat.S_IMODE(metadata.st_mode) & 0o077 == 0,
            f"Insecure permissions: {name}",
        )

    print("PASS: Backup files and permissions")


def load_checksums(root):

    checksums = {}

    lines = (
        root / "SHA256SUMS"
    ).read_text(
        encoding="utf-8"
    ).splitlines()

    for line in lines:

        match = re.fullmatch(
            r"([0-9a-f]{64})  ([A-Za-z0-9._-]+)",
            line,
        )

        require(
            match is not None,
            "Invalid SHA256SUMS entry",
        )

        digest, name = match.groups()

        require(
            name in CHECKSUM_FILES,
            f"Unexpected checksum filename: {name}",
        )

        require(
            name not in checksums,
            f"Duplicate checksum entry: {name}",
        )

        checksums[name] = digest

    require(
        set(checksums) == CHECKSUM_FILES,
        "Incomplete checksum list",
    )

    return checksums


def verify_checksums(root):

    checksums = load_checksums(root)

    for name, expected in sorted(
        checksums.items()
    ):

        actual = sha256_file(root / name)

        require(
            actual == expected,
            f"Checksum mismatch: {name}",
        )

        print(f"PASS: SHA-256 {name}")


def load_manifest(root):

    manifest = json.loads(
        (root / "manifest.json").read_text(
            encoding="utf-8"
        ),
        object_pairs_hook=unique_json_keys,
    )

    require(
        isinstance(manifest, dict),
        "Manifest must be a JSON object",
    )

    return manifest


def verify_manifest(root, manifest):

    require(
        type(manifest.get("manifest_version")) is int
        and manifest["manifest_version"] == 1,
        "Unsupported manifest version",
    )

    backup_id = manifest.get("backup_id")

    require(
        isinstance(backup_id, str)
        and re.fullmatch(
            r"aiops-\d{8}T\d{6}Z-\d+",
            backup_id,
        ) is not None,
        "Invalid backup identifier",
    )

    require(
        backup_id == root.name,
        "Backup directory does not match manifest ID",
    )

    require(
        manifest.get("database") == "aiops",
        "Unexpected database",
    )

    require(
        manifest.get("source") == "cloudlab-s1",
        "Unexpected backup source",
    )

    require(
        manifest.get("format") == "postgresql-custom",
        "Unsupported archive format",
    )

    require(
        manifest.get("snapshot_consistent") is True,
        "Backup does not declare a consistent snapshot",
    )

    require(
        manifest.get("role_passwords_included") is False,
        "Role passwords must not be included",
    )

    started = parse_utc(
        manifest.get("started_utc"),
        "started_utc",
    )

    snapshot = parse_utc(
        manifest.get("snapshot_utc"),
        "snapshot_utc",
    )

    completed = parse_utc(
        manifest.get("completed_utc"),
        "completed_utc",
    )

    require(
        started <= snapshot
        and snapshot < completed + timedelta(seconds=1),
        "Invalid backup timestamp ordering",
    )

    duration = manifest.get("duration_s")

    require(
        type(duration) is int and duration >= 0,
        "Invalid backup duration",
    )

    files = manifest.get("files")

    require(
        isinstance(files, dict)
        and set(files) == PAYLOAD_FILES,
        "Invalid manifest file inventory",
    )

    for name in sorted(PAYLOAD_FILES):

        require(
            isinstance(files[name], dict),
            f"Invalid file metadata: {name}",
        )

        expected_size = files[name].get(
            "size_bytes"
        )

        require(
            type(expected_size) is int
            and expected_size > 0,
            f"Invalid declared file size: {name}",
        )

        require(
            (root / name).stat().st_size
            == expected_size,
            f"File size mismatch: {name}",
        )

    print("PASS: Manifest metadata")


def verify_table_counts(manifest):

    counts = manifest.get("table_counts")

    require(
        isinstance(counts, dict),
        "Missing snapshot table counts",
    )

    require(
        REQUIRED_TABLES.issubset(counts),
        "Missing required PostgreSQL tables",
    )

    for table, count in counts.items():

        require(
            type(count) is int and count >= 0,
            f"Invalid row count: {table}",
        )

    print(
        f"PASS: {len(counts)} table counts validated"
    )


def verify_cursors(manifest):

    cursors = manifest.get("cursors")

    require(
        isinstance(cursors, list),
        "Invalid cursor metadata",
    )

    seen_sources = set()

    for cursor in cursors:

        require(
            isinstance(cursor, dict),
            "Invalid cursor entry",
        )

        source = cursor.get("source")

        require(
            isinstance(source, str)
            and bool(source),
            "Invalid cursor source",
        )

        require(
            source not in seen_sources,
            f"Duplicate cursor source: {source}",
        )

        seen_sources.add(source)

        parse_utc(
            cursor.get("committed_until"),
            f"{source}.committed_until",
        )

        parse_utc(
            cursor.get("updated_at"),
            f"{source}.updated_at",
        )

    require(
        len(cursors)
        == manifest["table_counts"]["public.cursors"],
        "Cursor metadata count mismatch",
    )

    print("PASS: Cursor metadata validated")


def verify_archive_header(root):

    with (root / "database.dump").open("rb") as stream:

        header = stream.read(5)

    require(
        header == b"PGDMP",
        "Invalid PostgreSQL custom archive header",
    )

    print("PASS: PostgreSQL archive header")


def main():

    root = Path(sys.argv[1])

    try:

        verify_files(root)

        verify_checksums(root)

        manifest = load_manifest(root)

        verify_manifest(root, manifest)

        verify_table_counts(manifest)

        verify_cursors(manifest)

        verify_archive_header(root)

        print()
        print(json.dumps({
            "event": "backup_verified",
            "backup_id": manifest["backup_id"],
            "snapshot_utc": manifest["snapshot_utc"],
            "duration_s": manifest["duration_s"],
            "tables": len(manifest["table_counts"]),
            "features": manifest["table_counts"][
                "public.features"
            ],
            "verified_files": len(CHECKSUM_FILES),
        }, indent=2))

        print()
        print("ALL BACKUP VERIFICATIONS PASSED")

        return 0

    except (
        BackupVerificationError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:

        print(
            f"ERROR: {exc}",
            file=sys.stderr,
        )

        return 1


if __name__ == "__main__":
    sys.exit(main())
PY
