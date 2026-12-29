"""Offline verification of the fixed M1 evidence bundle; no server or DB calls."""
import csv
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))
from data.datasets.run_importer import parse_run_directory  # noqa: E402


def load(name):
    return json.loads((HERE / name).read_text())


def dt(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    checks = (HERE / 'SHA256SUMS').read_text().splitlines()
    covered = set()
    for line in checks:
        expected, name = line.split(maxsplit=1)
        path = (HERE / name).resolve()
        require(path.parent == HERE, 'Unsafe checksum path')
        require(sha(path.read_bytes()) == expected, 'Checksum mismatch: ' + name)
        covered.add(name)
    require(covered == {p.name for p in HERE.iterdir() if p.is_file() and p.name != 'SHA256SUMS'},
            'Incomplete checksum inventory')
    sources = load('boundaries-and-sources.json')
    for name, expected in sources['upstream_files_sha256'].items():
        require(sha((ROOT / name).read_bytes()) == expected, 'Upstream changed: ' + name)
    policy = sources['preserved']
    require(policy['train_end'] == '2026-12-21T15:00:00Z', 'Train boundary changed')
    require(policy['validation_end'] == '2026-12-26T20:30:00Z', 'Validation boundary changed')
    require(policy['embargo_s'] == 660, 'Embargo changed')
    require(set(policy['held_out_uuids']) == {
        '2700cd26-a3c4-4b08-821e-f51d113391e1',
        '5eb08ed8-d77d-4823-b887-3cb6d3b7fb07',
        '0cc0105c-8a19-4e34-9480-89b24985d7ba',
        '4b48f2ad-b56a-4e34-8711-272f8514303b'}, 'Held-out set changed')
    require(policy['cf6c_excluded'] == '88cf4ab0-130c-464b-80b0-e3dc54e69e1e', 'CF6C changed')
    runs = load('new-healthy-runs.json')['runs']
    require(len(runs) == len({r['run_id'] for r in runs}) == 17, 'Run inventory changed')
    expected_artifacts = {'continuous.js', 'compose.resolved.yml', 'config.json',
                          'run.started.ndjson', 'run.finished.ndjson', 'k6-summary.log'}
    with tempfile.TemporaryDirectory() as tmp:
        for run in runs:
            path = Path(tmp) / run['run_id']
            path.mkdir()
            require(set(run['artifacts_sha256']) == expected_artifacts, 'Artifact inventory changed')
            for name, text in run['source_metadata_utf8'].items():
                require(name in {'run.started.ndjson', 'run.finished.ndjson', 'config.json'}, 'Unexpected metadata')
                require(sha(text.encode()) == run['artifacts_sha256'][name], 'Metadata digest mismatch')
                (path / name).write_text(text)
            parsed = parse_run_directory(path)
            require(parsed.status == 'done' and parsed.target_id == 's3.lab-api'
                    and parsed.scenario == 'healthy_variable' and parsed.config_hash == run['config_hash'],
                    'M2 parser disagrees')
            config = json.loads(run['source_metadata_utf8']['config.json'])
            require(config['script_sha256'] == run['artifacts_sha256']['continuous.js']
                    and config['compose_sha256'] == run['artifacts_sha256']['compose.resolved.yml'],
                    'Snapshot fingerprints disagree')
            require(not run['qualified'] and run['approval_status'] == 'pending_M2_M3'
                    and run['dataset_partition'] is None, 'Evidence assigned qualification')
            require(not run['known_same_target_overlap_ids'], 'Known overlapping run')
            require(run['k6']['http_req_failed_count'] == 0 and run['k6']['dropped_iterations'] == 0,
                    'k6 failure or drop')
            require(parsed.start_utc > dt(policy['validation_end']), 'Unexpected chronological position')
    refs = list(csv.DictReader((HERE / 'host-reference-intervals.csv').open()))
    upstream = list(csv.DictReader((ROOT / 'docs/m1/evidence/host-healthy-20261228/intervals.csv').open()))
    selected = {r['reference_run_id']: r for r in upstream
                if r['all_hosts_all_metrics_ge95'] == 'True' and not r['potential_conflicting_run_ids']}
    require(len(selected) == 146 and len(refs) == 438, 'Reference inventory changed')
    keys = {(r['reference_app_uuid'], r['target_id']) for r in refs}
    require(keys == {(uuid, target) for uuid in selected for target in ['s1.host', 's2.host', 's3.host']},
            'Host reference join changed')
    counts = list(csv.DictReader((HERE / 'window-counts.csv').open()))
    require(len(counts) == 455, 'Window inventory changed')
    count_map = {(r['cohort'], r['target'], r['id']): r for r in counts}
    inputs = load('sql-inputs.json')
    require(len(inputs) == 455, 'SQL input inventory changed')
    for i in inputs:
        row = count_map[i['cohort'], i['target_id'], i['reference_id']]
        start, end = dt(i['start_utc']), dt(i['end_utc'])
        first = (start + timedelta(seconds=119, microseconds=999999)).replace(second=0, microsecond=0)
        last = end.replace(second=0, microsecond=0)
        expected = max(0, int((last - first).total_seconds() // 60) + 1)
        require(int(row['expected']) == expected, 'UTC window denominator mismatch')
        require(sum(int(row[k]) for k in ['valid', 'partial', 'missing', 'absent']) == expected,
                'Quality categories do not partition expected windows')
    for row in refs:
        source = selected[row['reference_app_uuid']]
        require(row['start_utc'] == source['start_utc'] and row['end_utc'] == source['end_utc']
                and row['reference_app_config_hash'] == source['reference_config_hash'], 'Reference rewritten')
        require(row['qualified'] == 'False' and not row['dataset_partition'], 'Host qualified or assigned')
        require(not row['known_fault_artifact_overlap_ids'], 'Known fault overlap')
        require(int(row['valid']) >= .95 * int(row['expected']), 'Host interval below 95% valid')
        require(int(row['complete_host']) == int(row['valid']), 'Incomplete host values')
        count = count_map['host-reuse', row['target_id'], row['reference_app_uuid']]
        require(all(int(row[k]) == int(count[k]) for k in ['expected', 'valid', 'partial', 'missing', 'absent', 'complete_host']),
                'Host count mismatch')
    totals = {t: sum(int(r['valid']) for r in refs if r['target_id'] == t)
              for t in ['s1.host', 's2.host', 's3.host']}
    require(totals == {'s1.host': 8618, 's2.host': 8605, 's3.host': 8618}, 'Host totals changed')
    require(sum(r['qualification_windows']['valid'] for r in runs) == 1003, 'New-run total changed')
    require(sum(r['k6']['http_reqs'] for r in runs) == 398301, 'k6 total changed')
    partial = load('s2-partial-windows.json')['rows']
    require(len(partial) == 13 and len({r['window_end'] for r in partial}) == 13, 'Partial-window inventory changed')
    require(all(r['quality'] == 'partial' and r['counts']['cpu_pct'] < 3 for r in partial), 'Partial CPU count changed')
    require(sorted(r['counts']['cpu_pct'] for r in partial) == [1] + [2] * 12,
            'Partial CPU count distribution changed')
    require(sum(int(r['known_fault_service_events']) > 0 for r in refs) == 4
            and sum(int(r['known_fault_service_events_in_full_windows']) > 0 for r in refs) == 1,
            'Cleanup-boundary cautions changed')
    for host in ['node0', 'node1', 'node2']:
        provenance = load('host-provenance-' + host + '.json')
        require(not provenance['qualified'], 'Host provenance promoted to qualification')
        require(all(c['running'] and c['restarts'] == 0 for c in provenance['containers']), 'Exporter identity changed')
        require(not provenance['package_maintenance']['apt_transactions']
                and not provenance['package_maintenance']['dpkg_changes'], 'Package activity changed')
    legacy = load('legacy-ad39e3fc.json')
    require(sha(legacy['record_utf8'].encode()) == legacy['artifacts']['run.ndjson']['sha256'], 'Legacy record hash mismatch')
    raw = subprocess.check_output(['git', 'show', legacy['matching_script_git_commit'] + ':' + legacy['matching_script_path']], cwd=ROOT)
    require(sha(raw) == json.loads(legacy['record_utf8'])['config_hash'], 'Legacy script hash mismatch')
    require(not any(legacy['canonical_records_present']) and not legacy['qualified']
            and not legacy['remediation_applied'], 'Legacy evidence rewritten/promoted')
    print('PASS: 17 runs / 102 artifact fingerprints / 1,003 valid windows / 398,301 requests; '
          '438 host-reference rows; 13 partial windows preserved; policy and legacy provenance verified.')


if __name__ == '__main__':
    main()
