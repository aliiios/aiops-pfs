"""Join already-finished per-node evidence locally; never imports or assigns labels."""
import argparse
from datetime import datetime
import fcntl
import json
import math
import os
import re
import tempfile
from pathlib import Path
from uuid import UUID

from data.datasets.run_importer import parse_run_directory
from infra.ansible.files.healthy_host import atomic, atomic_text, digest


def store_text(path, text):
    if path.is_symlink():
        raise ValueError('symlink at publication path')
    if path.exists() and path.read_bytes() == text.encode():
        return  # Replay preserves already prepared evidence, including its mtime.
    atomic_text(path, text)


def store_json(path, value):
    store_text(path, json.dumps(value, sort_keys=True) + '\n')


def public_files(root):
    result = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root)
        if any(part.startswith('.') for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError('symlink in evidence bundle')
        if path.is_file():
            name = relative.as_posix()
            if not re.fullmatch(r'[A-Za-z0-9_./-]+', name):
                raise ValueError('unsafe checksum filename')
            result[name] = path
    return result


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_bundle(root, files):
    # Fetch/copy completion alone does not guarantee durable source bytes.
    directories = {root, root.parent}
    for path in files:
        with path.open('rb') as stream:
            os.fsync(stream.fileno())
        parent = path.parent
        while parent != root:
            directories.add(parent)
            parent = parent.parent
    for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        sync_directory(directory)


def verify_manifest(root, pending=None):
    manifest = {}
    for line in (root / 'SHA256SUMS').read_text().splitlines():
        expected, separator, name = line.partition('  ')
        if not separator or not re.fullmatch(r'[0-9a-f]{64}', expected) or name in manifest:
            raise ValueError('invalid or duplicate checksum entry')
        manifest[name] = expected
    files = public_files(root)
    files.pop('SHA256SUMS', None)
    if pending is not None:
        files['run.finished.ndjson'] = pending
    if set(manifest) != set(files) or any(digest(path) != manifest[name] for name, path in files.items()):
        raise ValueError('incomplete or inconsistent checksum manifest')
    evidence = json.loads((root / 'evidence.json').read_text())
    expected_evidence = {name: manifest[name] for name in files
                         if name not in ('evidence.json', 'run.finished.ndjson')}
    if evidence['files_sha256'] != expected_evidence:
        raise ValueError('evidence inventory mismatch')
    terminal = json.loads(files['run.finished.ndjson'].read_text())
    if terminal['evidence_sha256'] != manifest['evidence.json']:
        raise ValueError('terminal evidence hash mismatch')
    return files


def validated_terminal(root, pending):
    # Exercise the real M2 parser without exposing its filename in the public run.
    with tempfile.TemporaryDirectory(prefix='.handoff-validation-', dir=root) as directory:
        view = Path(directory) / root.name
        view.mkdir(mode=0o700)
        for name in ('config.json', 'run.started.ndjson'):
            atomic_text(view / name, (root / name).read_text())
        atomic_text(view / 'run.finished.ndjson', pending.read_text())
        return parse_run_directory(view)


def publish_terminal(root, pending):
    files = verify_manifest(root, pending)
    sync_bundle(root, [*files.values(), root / 'SHA256SUMS'])
    # Detect changed bytes after flushing, before exposing the completion marker.
    verify_manifest(root, pending)
    os.replace(pending, root / 'run.finished.ndjson')
    sync_directory(root)  # The rename is the final mutation, then directory fsync.


def finish_locked(root):
    root = Path(root)
    if root.is_symlink() or str(UUID(root.name)) != root.name:
        raise ValueError('fresh canonical UUID directory required')
    if (root / 'run.finished.ndjson').exists():
        files = verify_manifest(root)
        record = parse_run_directory(root)
        sync_bundle(root, [*files.values(), root / 'SHA256SUMS'])
        return {'run_id':record.run_id,'status':record.status,'qualified':False}
    records = {}
    configs = {}
    for role in ('core', 'lab'):
        directory = root / role
        terminal = directory / 'role-final.json'
        if terminal.is_symlink() or not terminal.is_file():
            raise ValueError('both cleanup receipts required')
        record = json.loads(terminal.read_text())
        if record['run_id'] != root.name or record['role'] != role:
            raise ValueError('wrong role or UUID')
        if set(p.name for p in directory.iterdir()) != set(record['files_sha256']) | {'role-final.json'}:
            raise ValueError('incomplete/unexpected source bundle')
        for name, expected in record['files_sha256'].items():
            path = directory / name
            if Path(name).name != name or path.is_symlink() or digest(path) != expected:
                raise ValueError('evidence changed')
        records[role] = record
        configs[role] = json.loads((directory / 'config.json').read_text())
    common = lambda d: {k:v for k,v in d.items() if k not in ('role','initial_identity','initial_host_identity')}
    if common(configs['core']) != common(configs['lab']):
        raise ValueError('launch specifications differ')
    start = json.loads((root / 'lab/run.started.ndjson').read_text())
    if (start['run_id'] != root.name or start['config_hash'] != digest(root / 'lab/config.json')
            or start['target_id'] != 's3.lab-api' or start['scenario'] != 'network_degradation'):
        raise ValueError('startup/configuration mismatch')
    events = [json.loads(line) for line in (root / 'lab/timeline.ndjson').read_text().splitlines()]
    expected = [('phase_start','baseline'),('phase_end','baseline'),('phase_start','fault'),
                ('phase_end','fault'),('phase_start','recovery'),('phase_end','recovery')]
    actual = [(e['event'],e['phase']) for e in events if 'phase' in e]
    journal = [json.loads(line) for line in (root / 'lab/controller.ndjson').read_text().splitlines()]
    armed = [e for e in journal if e['event'] == 'fault_armed']
    controller_ok = (all(e['run_id'] == root.name for e in journal) and len(armed) == 1
                     and armed[0]['duration_s'] == configs['lab']['phases'][1]
                     and armed[0]['state']['delay_ms'] == 250
                     and journal[-1]['event'] == 'controller_stopped'
                     and journal[-1]['state']['delay_ms'] == 0)
    monitoring = [json.loads(line) for line in (root / 'core/monitoring.ndjson').read_text().splitlines()]
    proof = records['core']['proof']
    success = (all(r['success'] for r in records.values()) and actual == expected and controller_ok and bool(monitoring)
               and proof.get('original_probe_fresh') is True
               and proof.get('normal_identity_unchanged') is True
               and all(records['lab']['proof'].get(k) is True for k in
                       ('controller_stopped','proxy_listener_absent','scoped_acl_removed','normal_identity_unchanged')))
    # Configuration records the common launch plus both original hashed source configs.
    config = {**common(configs['lab']), 'source_config_sha256': {r:digest(root / r / 'config.json') for r in records},
              'labels_assigned': False, 'partitions_assigned': False, 'qualification': 'pending M2/M3'}
    store_json(root / 'config.json', config)
    store_json(root / 'run.started.ndjson', {**start, 'config_hash': digest(root / 'config.json')})
    store_text(root / 'timeline.ndjson', ''.join(json.dumps(e,sort_keys=True)+'\n' for e in events))
    end = max(r['end_utc'] for r in records.values())
    duration = (datetime.fromisoformat(end.replace('Z','+00:00')) -
                datetime.fromisoformat(start['start_utc'].replace('Z','+00:00'))).total_seconds()
    if duration <= 0:
        raise ValueError('invalid chronology')
    parse_run_directory(root)  # Validate startup/config before exposing terminal metadata.
    evidence = {name:digest(path) for name, path in public_files(root).items()
                if name not in ('evidence.json', 'SHA256SUMS')}
    store_json(root / 'evidence.json', {'files_sha256': evidence, 'qualified': False})
    pending = root / '.run.finished.pending'
    store_json(pending, {'run_id':root.name,'end_utc':end,
        'duration_s':math.ceil(duration),'status':'completed' if success else 'failed_or_interrupted',
        'exit_code':0 if success else 1,'config_hash':digest(root / 'config.json'),
        'evidence_sha256':digest(root / 'evidence.json')})
    terminal_sha256 = digest(pending)
    record = validated_terminal(root, pending)
    files = public_files(root)
    files.pop('SHA256SUMS', None)
    files['run.finished.ndjson'] = pending
    store_text(root / 'SHA256SUMS', ''.join(
                (terminal_sha256 if name == 'run.finished.ndjson' else digest(path))+'  '+name+'\n'
                for name, path in sorted(files.items())))
    # All bytes, parser validation and checksum durability precede public completion.
    publish_terminal(root, pending)
    return {'run_id':record.run_id,'status':record.status,'qualified':False}


def finish(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('private reserved evidence directory required')
    with (root / '.handoff.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return finish_locked(root)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-dir', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(finish(args.run_dir)))
