"""Read-only canonical collection into a NEW local handoff, never producer files."""
import argparse
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path

from data.datasets.run_importer import parse_run_directory
from infra.ansible.files.healthy_host import atomic, atomic_text, digest, read_profile
from infra.ansible.files.healthy_host_handoff import reserve_destination, retrieve, assess


def validate(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError('unsafe producer bundle')
    required = {'run.started.ndjson', 'run.finished.ndjson', 'config.json', 'profile.json',
                'evidence.json', 'phases.ndjson', 'timeline.ndjson', 'source-samples.ndjson',
                'conflict-checks.ndjson', 'outcome.json', 'host_pressure.py', 'healthy_host.py'}
    for name in required:
        path = root / name
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 64 * 1024**2:
            raise ValueError('unsafe or missing producer evidence')
    run = parse_run_directory(root)
    if run.target_id != 's3.host' or run.scenario not in ('cpu_pressure', 'ram_pressure') or run.end_utc is None:
        raise ValueError('finished s3.host pressure evidence required')
    finish = json.loads((root / 'run.finished.ndjson').read_text())
    if digest(root / 'evidence.json') != finish['evidence_sha256']:
        raise ValueError('evidence manifest mismatch')
    manifest = json.loads((root / 'evidence.json').read_text())
    if not required - {'evidence.json', 'run.finished.ndjson'} <= set(manifest['files_sha256']):
        raise ValueError('incomplete evidence inventory')
    for name, sha in manifest['files_sha256'].items():
        path = root / name
        if Path(name).name != name or path.is_symlink() or not path.is_file() or digest(path) != sha:
            raise ValueError('producer evidence changed')
    config = json.loads((root / 'config.json').read_text())
    if (digest(root / 'config.json') != run.config_hash or config['target_id'] != 's3.host'
            or config['scenario'] != run.scenario or config['labels_assigned'] or config['partitions_assigned']):
        raise ValueError('configuration/provenance mismatch')
    if (digest(root / 'host_pressure.py') != config['worker_sha256']
            or digest(root / 'healthy_host.py') != config['helper_sha256']):
        raise ValueError('worker/helper snapshot mismatch')
    profile = read_profile(root / 'profile.json', config['profile_sha256'])
    phases = [json.loads(line) for line in (root / 'phases.ndjson').read_text().splitlines()]
    expected = ['baseline', 'ramp', 'fault', 'release', 'recovery']
    if [p['phase'] for p in phases] != expected[:len(phases)]:
        raise ValueError('duplicate or out-of-order phases')
    if run.status == 'done' and (len(phases) != 5 or not all(p['complete'] for p in phases)):
        raise ValueError('successful run has incomplete phases')
    previous = run.start_utc
    for phase in phases:
        start = datetime.fromisoformat(phase['start_utc'].replace('Z', '+00:00'))
        end = datetime.fromisoformat(phase['end_utc'].replace('Z', '+00:00'))
        if not previous <= start <= end <= run.end_utc:
            raise ValueError('phase boundary outside run chronology')
        previous = end
    return run, profile, phases


def prepare(root, output, destination='node0'):
    run, profile, phases = validate(root)
    if output.name != run.run_id or output.resolve().is_relative_to(root.resolve()):
        raise ValueError('new independent UUID handoff destination required')
    reserve_destination(output)  # UUID basename; exclusive, preserves any prior handoff.
    response = retrieve(run, destination)
    reports = []
    for phase in phases:
        if phase['phase'] not in ('baseline', 'fault', 'recovery') or not phase['complete']:
            continue
        subrun = replace(run, start_utc=datetime.fromisoformat(phase['start_utc'].replace('Z', '+00:00')),
                         end_utc=datetime.fromisoformat(phase['end_utc'].replace('Z', '+00:00')))
        reports.append({'phase': phase['phase'], **assess(subrun, profile, response)})
    report = {'run_id': run.run_id, 'target_id': run.target_id, 'scenario': run.scenario,
              'source_evidence_sha256': digest(root / 'evidence.json'), 'phases': reports,
              'technical_coverage_pass': run.status == 'done' and len(reports) == 3
                  and all(p['technical_coverage_pass'] for p in reports),
              'qualified': False, 'labels_assigned': False, 'partitions_assigned': False,
              'approval': 'pending M2/M3; exclude ramp/release and review concurrent app runs'}
    atomic(output / 'canonical-samples.json', response)
    atomic(output / 'handoff.json', report)
    atomic_text(output / 'SHA256SUMS', ''.join(digest(output / n) + '  ' + n + '\n'
                                             for n in ['canonical-samples.json', 'handoff.json']))
    return report


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--s1-ssh-destination', default='node0')
    args = parser.parse_args()
    print(json.dumps(prepare(args.run_dir, args.output_dir, args.s1_ssh_destination), indent=2))


if __name__ == '__main__':
    main()
