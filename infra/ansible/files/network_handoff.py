"""Join already-finished per-node evidence locally; never imports or assigns labels."""
import argparse
from datetime import datetime
import fcntl
import json
import math
from pathlib import Path
from uuid import UUID

from data.datasets.run_importer import parse_run_directory
from infra.ansible.files.healthy_host import atomic, atomic_text, digest


def finish_locked(root):
    root = Path(root)
    if root.is_symlink() or str(UUID(root.name)) != root.name:
        raise ValueError('fresh canonical UUID directory required')
    if (root / 'run.finished.ndjson').exists():
        raise FileExistsError('terminal evidence is immutable')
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
    atomic(root / 'config.json', config)
    atomic(root / 'run.started.ndjson', {**start, 'config_hash': digest(root / 'config.json')})
    atomic_text(root / 'timeline.ndjson', ''.join(json.dumps(e,sort_keys=True)+'\n' for e in events))
    end = max(r['end_utc'] for r in records.values())
    duration = (datetime.fromisoformat(end.replace('Z','+00:00')) -
                datetime.fromisoformat(start['start_utc'].replace('Z','+00:00'))).total_seconds()
    if duration <= 0:
        raise ValueError('invalid chronology')
    parse_run_directory(root)  # Validate startup/config before exposing terminal metadata.
    evidence = {str(p.relative_to(root)):digest(p) for p in root.rglob('*') if p.is_file()
                and not p.name.startswith('.') and p.name not in ('evidence.json','SHA256SUMS')}
    atomic(root / 'evidence.json', {'files_sha256': evidence, 'qualified': False})
    # The sole M2 terminal publisher, after both cleanup proofs and immutable source hashes.
    atomic(root / 'run.finished.ndjson', {'run_id':root.name,'end_utc':end,
        'duration_s':math.ceil(duration),'status':'completed' if success else 'failed_or_interrupted',
        'exit_code':0 if success else 1,'config_hash':digest(root / 'config.json'),
        'evidence_sha256':digest(root / 'evidence.json')})
    record = parse_run_directory(root)
    atomic_text(root / 'SHA256SUMS', ''.join(digest(p)+'  '+str(p.relative_to(root))+'\n'
                for p in sorted(root.rglob('*')) if p.is_file() and not p.name.startswith('.') and p.name != 'SHA256SUMS'))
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
