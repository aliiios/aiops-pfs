"""Node2-only graceful HTTP interruption, using shared admission and evidence tools."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import shutil
import tempfile
import sys
import time
import urllib.error
import urllib.request
from uuid import UUID

try:
    from infra.ansible.files import healthy_host as shared
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import healthy_host as shared

ROOT = Path('/srv/aiops/data/runs')
PENDING = Path('/var/lib/aiops-application-degradation/pending.json')
ASSET = Path('/usr/local/share/aiops-application-degradation')
CONSUMER_ROOT = ASSET / 'consumer'
CONSUMER_PYTHON = CONSUMER_ROOT / 'venv/bin/python'
CONSUMER_FILES = ('data/datasets/__init__.py', 'data/datasets/ground_truth_worker.py',
                  'data/datasets/run_importer.py', 'data/datasets/run_repository.py',
                  'requirements.txt')
LOCK = shared.LOCK
APP = 'aiops-s3-lab-api-1'
TRAFFIC = 'aiops-traffic.service'
CONTINUOUS = 'aiops-k6-continuous'
METRICS = ('cpu_pct', 'ram_pct', 'availability', 'latency_ms', 'err_pct')
atomic, utc, digest = shared.atomic, shared.utc, shared.digest


def command(*args, timeout=15):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()


def identity():
    data = json.loads(command('docker', 'inspect', APP))[0]
    if (not data['State']['Running'] or data['State']['OOMKilled']
            or data['Config']['Labels'].get('com.docker.compose.project') != 'aiops-s3'
            or data['Config']['Labels'].get('com.docker.compose.service') != 'lab-api'
            or data['HostConfig']['NanoCpus'] != 10**9
            or data['HostConfig']['Memory'] != 256 * 1024**2):
        raise ValueError('running original bounded lab application required')
    return {'id': data['Id'], 'image': data['Image'],
            'started': data['State']['StartedAt'], 'restarts': data['RestartCount']}


def gate(action='status', run_id=None, seconds=0):
    args = ['docker', 'exec', '--user', '65534:65534', APP,
            'python', '-IB', '/app/fault.py', action]
    if run_id:
        args += ['--run-id', run_id]
    if seconds:
        args += ['--seconds', str(seconds)]
    return json.loads(command(*args))


def http(path):
    try:
        with urllib.request.urlopen('http://10.10.1.3:8081' + path, timeout=3) as response:
            return response.status, response.read(65536).decode()
    except urllib.error.HTTPError as response:
        return response.code, response.read(65536).decode()


def raw():
    code, body = http('/metrics')
    values = dict(line.split() for line in body.splitlines() if line and not line.startswith('#'))
    if code != 200 or set(values) != {'app_requests_total', 'app_errors_total'}:
        raise ValueError('real app counters required')
    values = {k: int(v) for k, v in values.items()}
    if not 0 <= values['app_errors_total'] <= values['app_requests_total']:
        raise ValueError('invalid application counters')
    return values


def generators():
    return command('docker', 'ps', '--filter', 'name=aiops-k6-', '--format', '{{.Names}}').splitlines()


def name(run_id):
    if str(UUID(run_id)) != run_id:
        raise ValueError('canonical UUID required')
    return 'aiops-k6-experiment-' + run_id


def unit(run_id):
    name(run_id)
    return 'aiops-app-experiment-' + run_id + '.service'


def conflicts(run_id=None, horizon=2160):
    own = unit(run_id) if run_id else None
    return [x for x in shared.conflicts(horizon)
            if not (x['surface'] == 'systemd' and x.get('unit') == own)
            and not (x['surface'] == 'unfinished_fault' and x.get('run_id') == run_id)]


def canonical(rows):
    if len(rows) != 5:
        raise ValueError('all five unique canonical features required')
    found = set()
    for r in rows:
        metric, (stamp, value) = r['metric'], r['value']
        short = metric['__name__'].removeprefix('aiops:')
        value = float(value)
        if (metric.get('target_id') != 's3.lab-api' or short not in METRICS
                or short in found or not 0 <= time.time() - float(stamp) < 60
                or not math.isfinite(value) or value < 0
                or short in ('cpu_pct', 'ram_pct', 'err_pct') and value > 100
                or short == 'availability' and value != 1):
            raise ValueError('missing, stale, ambiguous or unhealthy canonical features')
        found.add(short)
    return rows


def plan(args):
    name(args.run_id)
    duration = args.baseline_s + args.fault_s + args.recovery_s + 360
    if (socket.gethostname().split('.')[0] != 'node2' or os.geteuid() != 0
            or not os.path.ismount('/srv/aiops') or not args.coordination_ref.strip()
            or not 300 <= args.baseline_s <= 1800 or not 300 <= args.fault_s <= 600
            or not 300 <= args.recovery_s <= 1800):
        raise ValueError('approved native node2 lab, coordination and bounded phases required')
    probes = args.global_preflight
    if (len(probes) != 3 or {p['host'] for p in probes} != {'node0', 'node1', 'node2'}
            or any(p['findings'] or p['horizon_s'] < duration or not -5 <= time.time() -
                   datetime.fromisoformat(p['utc'].replace('Z', '+00:00')).timestamp() <= 120
                   for p in probes)):
        raise ValueError('fresh conflict-free three-host scheduling receipts required')
    host_runs = Path('/srv/aiops/data/host-runs')
    unfinished_host = host_runs.is_symlink() or (host_runs.is_dir() and any(
        p.is_symlink() or p.is_dir() and (p / 'run.started.ndjson').exists()
        and not (p / 'run.finished.ndjson').exists() for p in host_runs.iterdir()))
    other_pending = any(Path(p).exists() for p in [
        '/var/lib/aiops-host-pressure/pending.json', '/var/lib/aiops-container-failure/pending.json',
        '/var/lib/aiops-network-acl/pending.json'])
    if (unfinished_host or other_pending or PENDING.exists() or PENDING.is_symlink() or ROOT.is_symlink()
            or not ROOT.is_dir() or (ROOT / args.run_id).exists()
            or conflicts(args.run_id, duration)):
        raise ValueError('active/uncertain conflict, historical UUID or pending recovery')
    if command('timedatectl', 'show', '-p', 'NTPSynchronized', '--value') != 'yes':
        raise ValueError('UTC clock not synchronized')
    free = os.statvfs(ROOT)
    if free.f_bavail * free.f_frsize < 1024**3:
        raise ValueError('at least 1GiB evidence reserve required')
    current = canonical(args.canonical_preflight)
    required = {'application_degradation.py', 'healthy_host.py', 'application-degradation.js', 'metric.yml', 'lab.yml'}
    paths = {str(ASSET / f) for f in required} | {str(CONSUMER_ROOT / f) for f in CONSUMER_FILES}
    if set(args.assets) != paths:
        raise ValueError('complete source/contract evidence required')
    for file, sha in args.assets.items():
        if Path(file).is_symlink() or digest(Path(file)) != sha:
            raise ValueError('staged source differs from reviewed assets')
    subprocess.check_output(
        [str(CONSUMER_PYTHON), '-IB', '-c',
         'import sys; sys.path.insert(0,sys.argv[1]); '
         'from data.datasets.ground_truth_worker import validate_complete_run',
         str(CONSUMER_ROOT)], text=True, timeout=30)
    info = identity()
    state = gate()
    if not state['enabled'] or state['active'] or state['state'] is not None:
        raise ValueError('reviewed opt-in image and empty local gate required')
    if http('/health')[0] != 200 or generators() != [CONTINUOUS]:
        raise ValueError('normal health and sole continuous generator required')
    command('systemctl', 'is-active', '--quiet', TRAFFIC)
    values = raw()
    image = command('docker', 'image', 'inspect', 'grafana/k6:1.8.2', '--format', '{{.Id}}')
    # Do not capture environment/secrets. Pin the actual application control implementation.
    app_hash = command('docker', 'exec', '--user', '65534:65534', APP, 'python', '-IB', '-c',
                       'import hashlib;print(hashlib.sha256(open("/app/fault.py","rb").read()).hexdigest())')
    if app_hash != args.app_control_sha:
        raise ValueError('application control differs from reviewed image')
    return {'identity': info, 'k6_image': image, 'canonical_before': current,
            'raw_before': values, 'app_control_sha256': app_hash}


def event(folder, what, **extra):
    stamp = utc()
    shared.append(folder / 'timeline.ndjson', {'event': what, 'timestamp_utc': stamp, **extra})
    return stamp


def phase(folder, state, phase_name, seconds):
    expected = 503 if phase_name == 'fault' else 200
    start = event(folder, phase_name + '_started')
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if identity() != state['identity'] or http('/health')[0] != expected:
            raise ValueError('application identity/phase signal changed')
        if generators() != [name(state['run_id'])]:
            raise ValueError('dedicated traffic missing or conflicting')
        shared.append(folder / 'source-samples.ndjson',
                      {'utc': utc(), 'phase': phase_name, 'health_status': expected, **raw()})
        time.sleep(min(5, max(0, deadline - time.monotonic())))
    return {'phase': phase_name, 'start_utc': start,
            'end_utc': event(folder, phase_name + '_finished')}


def recount(log, phases):
    rows = [json.loads(l[3:]) for l in log.splitlines() if l.startswith('AD ')]
    if len(rows) != len({r['iteration'] for r in rows}):
        raise ValueError('duplicate k6 observations')
    result = {}
    for phase_row in phases:
        start, end = (datetime.fromisoformat(phase_row[k].replace('Z', '+00:00')).timestamp() * 1000
                      for k in ('start_utc', 'end_utc'))
        selected = [r for r in rows if start <= r['start_ms'] <= r['end_ms'] <= end]
        expected = 503 if phase_row['phase'] == 'fault' else 200
        starts = sorted(r['start_ms'] for r in selected)
        gap = max(b - a for a, b in zip([start, *starts], [*starts, end]))
        if (len(selected) < (end - start) / 1000 * 2 * .95
                or len(selected) > (end - start) / 1000 * 2 + 2 or gap > 5000
                or sum(r['status'] == expected for r in selected) < len(selected) * .99):
            raise ValueError('insufficient or unexpected phase-specific real HTTP evidence')
        result[phase_row['phase']] = {'attempts': len(selected), 'expected_http': expected,
                                    'matched': sum(r['status'] == expected for r in selected),
                                    'max_gap_ms': gap}
    return result


def validate_terminal(folder, terminal, state=None):
    """Validate actual bytes and the real M2 consumer before making a terminal visible.

    The private view never appears as a completed run in a scanned root. The
    isolated consumer only calls its validator; no database operation is invoked.
    """
    config = folder / 'config.json'
    started = folder / 'run.started.ndjson'
    for file in (config, started, terminal, folder / 'timeline.ndjson'):
        if file.is_symlink() or not file.is_file():
            raise ValueError('unsafe or absent canonical metadata')
    start = json.loads(started.read_text())
    end = json.loads(terminal.read_text())
    actual = digest(config)
    configuration = json.loads(config.read_text())
    if (configuration.get('scenario') != 'application_degradation'
            or configuration.get('target_id') != 's3.lab-api'):
        raise ValueError('configuration scenario/target mismatch')
    for source, sha in configuration.get('assets_sha256', {}).items():
        archived = folder / Path(source).name
        if archived.exists() and (archived.is_symlink() or digest(archived) != sha):
            raise ValueError('archived source hash mismatch')
        if end.get('status') == 'completed' and not archived.is_file():
            raise ValueError('missing archived source')
    if (start.get('config_hash') != actual or end.get('config_hash') != actual
            or start.get('run_id') != folder.name or end.get('run_id') != folder.name
            or start.get('scenario') != 'application_degradation'
            or start.get('target_id') != 's3.lab-api'
            or state is not None and (state.get('config_hash') != actual
                or state.get('run_id') != folder.name
                or state.get('start_utc') != start.get('start_utc'))):
        raise ValueError('configuration or terminal provenance mismatch')
    with tempfile.TemporaryDirectory(prefix='.m2-validation-', dir=folder) as temp:
        view = Path(temp) / folder.name
        view.mkdir(mode=0o700)
        for member in ('config.json', 'run.started.ndjson', 'timeline.ndjson'):
            shutil.copyfile(folder / member, view / member)
        shutil.copyfile(terminal, view / 'run.finished.ndjson')
        code = ('import sys; sys.path.insert(0,sys.argv[1]); '
                'from pathlib import Path; '
                'from data.datasets.ground_truth_worker import validate_complete_run; '
                'run=validate_complete_run(Path(sys.argv[2])); '
                'assert run is not None; print(run.status)')
        result = subprocess.check_output(
            [str(CONSUMER_PYTHON), '-IB', '-c', code, str(CONSUMER_ROOT), str(view)],
            text=True, timeout=30).strip()
        if result != ('done' if end['status'] == 'completed' else 'aborted'):
            raise ValueError('M2 consumer rejected terminal outcome')


def verify_bundle(folder):
    lines = (folder / 'SHA256SUMS').read_text().splitlines()
    listed = [line.split('  ', 1)[1] for line in lines]
    actual = {f.name for f in folder.iterdir() if not f.name.startswith('.') and f.name != 'SHA256SUMS'}
    required = {'config.json', 'run.started.ndjson', 'run.finished.ndjson', 'timeline.ndjson'}
    if len(listed) != len(set(listed)) or set(listed) != actual or not required <= actual:
        raise ValueError('incomplete immutable bundle')
    terminal = json.loads((folder / 'run.finished.ndjson').read_text())
    if terminal['status'] == 'completed' and not {'phases.json', 'phase-results.json',
            'k6-summary.log', 'source-samples.ndjson', 'coordination.json',
            'application_degradation.py', 'healthy_host.py', 'application-degradation.js',
            'metric.yml', 'lab.yml'} <= actual:
        raise ValueError('missing completed evidence')
    for line in (folder / 'SHA256SUMS').read_text().splitlines():
        sha, file = line.split('  ', 1)
        if Path(file).name != file or digest(folder / file) != sha:
            raise ValueError('immutable completion evidence mismatch')
    validate_terminal(folder, folder / 'run.finished.ndjson')


def publish(folder, state, success):
    """Only after cleanup; durable bundle before the sole terminal rename."""
    if (folder / 'run.finished.ndjson').exists():
        verify_bundle(folder)
        return
    required = {'config.json', 'run.started.ndjson', 'timeline.ndjson'}
    if success:
        required |= {'phases.json', 'phase-results.json', 'k6-summary.log', 'source-samples.ndjson',
                     'coordination.json', 'application_degradation.py', 'healthy_host.py',
                     'application-degradation.js', 'metric.yml', 'lab.yml'}
    if any(not (folder / member).is_file() for member in required):
        raise ValueError('incomplete terminal evidence; keep pending')
    end = utc()
    elapsed = (datetime.fromisoformat(end.replace('Z', '+00:00')) -
               datetime.fromisoformat(state['start_utc'].replace('Z', '+00:00'))).total_seconds()
    if elapsed <= 0:
        raise ValueError('clock reversed')
    record = {'run_id': state['run_id'], 'end_utc': end, 'duration_s': max(1, round(elapsed)),
              'status': 'completed' if success else 'failed_or_interrupted',
              'exit_code': 0 if success else 1, 'config_hash': state['config_hash']}
    staged = folder / '.terminal'
    if not staged.exists():
        atomic(staged, record)
    else:
        record = json.loads(staged.read_text())
        if record['run_id'] != state['run_id']:
            raise ValueError('foreign staged completion')
    validate_terminal(folder, staged, state)
    hashes = {}
    for file in sorted(folder.iterdir()):
        if file.name.startswith('.') or file.name == 'SHA256SUMS':
            continue
        if file.is_symlink() or not file.is_file():
            raise ValueError('unsafe evidence member')
        with file.open('rb') as stream:
            os.fsync(stream.fileno())
        hashes[file.name] = digest(file)
    hashes['run.finished.ndjson'] = digest(staged)
    shared.atomic_text(folder / 'SHA256SUMS', ''.join(sha + '  ' + file + '\n'
                                                   for file, sha in sorted(hashes.items())))
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
        os.replace(staged, folder / 'run.finished.ndjson')
        os.fsync(directory)
    finally:
        os.close(directory)
    verify_bundle(folder)


def recover(run_id, success=False):
    name(run_id)
    if not PENDING.exists():
        return
    state = json.loads(PENDING.read_text())
    if state['run_id'] != run_id:
        raise ValueError('foreign recovery refused')
    folder = ROOT / run_id
    if (folder / 'run.finished.ndjson').exists():
        verify_bundle(folder)  # Freeze every transferable byte after publication.
    else:
        # Recovery always precedes evidence publication; a failed restore retains pending.
        if identity() != state['identity']:
            raise ValueError('replacement/restart: refuse foreign application mutation')
        gate('clear', run_id)
        if http('/health')[0] != 200 or gate()['active']:
            raise ValueError('health recovery not verified')
        interrupted_log = None
        traffic = name(run_id)
        listing = command('docker', 'ps', '-a', '--format', '{{.Names}}').splitlines()
        if traffic in listing:
            info = json.loads(command('docker', 'inspect', traffic))[0]
            if (info['Config']['Labels'].get('aiops.run_id') != run_id
                    or info['Image'] != state['k6_image']):
                raise ValueError('foreign traffic container')
            if not (folder / 'k6-summary.log').exists():
                interrupted_log = command('docker', 'logs', traffic)
            command('docker', 'rm', '-f', traffic)
        if state['traffic_pause_intent']:
            command('systemctl', 'start', TRAFFIC, '--job-mode=fail', timeout=70)
            if generators() != [CONTINUOUS]:
                raise ValueError('normal traffic not recovered')
            before = raw()['app_requests_total']
            for _ in range(10):
                time.sleep(1)
                if raw()['app_requests_total'] > before:
                    break
            else:
                raise ValueError('normal requests not recovered')
        if not (folder / 'run.started.ndjson').exists():
            if not state.get('preparation_only') or (folder / '.terminal').exists():
                raise ValueError('uncertain missing start; retain pending for investigation')
            files = {}
            for file in folder.iterdir():
                if file.is_symlink() or not file.is_file():
                    raise ValueError('unsafe interrupted preparation evidence')
                files[file.name] = digest(file)
            if files.get('config.json') != state['config_hash']:
                raise ValueError('interrupted preparation config mismatch')
            receipt = {'run_id': run_id, 'state': 'preparation_recovered_not_started',
                       'files_sha256': files, 'identity': state['identity']}
            path = PENDING.parent / ('preparation-recovery-' + run_id + '.json')
            if path.is_symlink():
                raise ValueError('unsafe preparation recovery receipt')
            if path.exists():
                if json.loads(path.read_text()) != receipt:
                    raise ValueError('preparation recovery receipt mismatch')
            else:
                atomic(path, receipt)
            # No start/terminal/timeline fabrication: retain all preparation bytes.
        elif interrupted_log is not None and not (folder / '.terminal').exists():
            shared.atomic_text(folder / 'k6-interrupted.log', interrupted_log + '\n')
        # A staged terminal was computed after all recovery checks already succeeded.
        # On retry do not append timeline or alter its bound bytes.
        if (folder / 'run.started.ndjson').exists() and not (folder / '.terminal').exists():
            event(folder, 'cleanup_verified', identity=identity(), gate=gate(), counters=raw())
        if (folder / 'run.started.ndjson').exists():
            publish(folder, state, success)
    PENDING.unlink()
    fd = os.open(PENDING.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def run(args):
    details = plan(args)
    folder = ROOT / args.run_id
    folder.mkdir(mode=0o700)  # Never overwrite an existing UUID.
    config = {'scenario': 'application_degradation', 'profile': 'lab_api',
              'target_id': 's3.lab-api', 'baseline_s': args.baseline_s, 'fault_s': args.fault_s,
              'recovery_s': args.recovery_s, 'gate_seconds': args.fault_s + 20,
              'rate': 2, 'coordination_ref': args.coordination_ref,
              'assets_sha256': args.assets, **details}
    atomic(folder / 'config.json', config)
    shared.atomic_text(folder / 'timeline.ndjson', '')
    start = utc()
    state = {'run_id': args.run_id, 'start_utc': start, 'config_hash': digest(folder / 'config.json'),
             **details, 'traffic_pause_intent': False, 'preparation_only': True}
    # Publish recovery intent before any traffic or application mutation.
    atomic(PENDING, state)
    success = False
    try:
        atomic(folder / 'run.started.ndjson',
               {'run_id': args.run_id, 'start_utc': start, 'target_id': 's3.lab-api',
                'scenario': 'application_degradation', 'profile': 'lab_api', 'status': 'running',
                'config_hash': state['config_hash'],
                'expected_symptoms': ['http_503', 'availability_zero', 'measured_error_ratio']})
        atomic(folder / 'coordination.json', args.global_preflight)
        for file in args.assets:
            shared.atomic_text(folder / Path(file).name, Path(file).read_text())
        state.update(preparation_only=False, traffic_pause_intent=True)
        atomic(PENDING, state)  # Durable pause intent before the first service mutation.
        command('systemctl', 'stop', TRAFFIC, timeout=60)
        if generators():
            raise ValueError('overlapping traffic')
        total = args.baseline_s + args.fault_s + args.recovery_s + 180
        command('docker', 'run', '-d', '--pull=never', '--restart=no', '--name', name(args.run_id),
                '--label', 'aiops.run_id=' + args.run_id, '--network', 'aiops-s3_default',
                '--cpus', '0.5', '--memory', '256m', '--cap-drop', 'ALL',
                '--security-opt', 'no-new-privileges:true',
                '--log-opt', 'max-size=10m', '--log-opt', 'max-file=1',
                '-v', str(ASSET / 'application-degradation.js') + ':/scripts/test.js:ro',
                '-e', 'AIOPS_DURATION=' + str(total) + 's', state['k6_image'],
                '--log-format', 'raw', '--log-output', 'stdout', 'run', '--quiet', '/scripts/test.js')
        # Verify actual requests before starting a measured baseline.
        before = raw()['app_requests_total']
        for _ in range(15):
            time.sleep(1)
            if raw()['app_requests_total'] > before:
                break
        else:
            raise ValueError('dedicated requests absent')
        phases = [phase(folder, state, 'baseline', args.baseline_s)]
        armed = gate('arm', args.run_id, args.fault_s + 20)
        if not armed['active'] or armed['state']['run_id'] != args.run_id:
            raise ValueError('fault not confirmed')
        event(folder, 'gate_armed', gate=armed)
        phases.append(phase(folder, state, 'fault', args.fault_s))
        gate('clear', args.run_id)
        event(folder, 'gate_cleared')
        phases.append(phase(folder, state, 'recovery', args.recovery_s))
        atomic(folder / 'phases.json', phases)
        # k6 has a bounded duration and must exit normally to preserve its final summary.
        if command('docker', 'wait', name(args.run_id), timeout=200) != '0':
            raise ValueError('k6 scheduling/exit failure')
        log = command('docker', 'logs', name(args.run_id))
        shared.atomic_text(folder / 'k6-summary.log', log + '\n')
        atomic(folder / 'phase-results.json', recount(log, phases))
        success = True
    finally:
        recover(args.run_id, success)
    return {'run_id': args.run_id, 'status': 'completed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'run', 'recover'])
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--baseline-s', type=int, default=600)
    parser.add_argument('--fault-s', type=int, default=600)
    parser.add_argument('--recovery-s', type=int, default=600)
    parser.add_argument('--coordination-ref', default='')
    parser.add_argument('--global-preflight', type=json.loads, default=[])
    parser.add_argument('--canonical-preflight', type=json.loads, default=[])
    parser.add_argument('--assets', type=json.loads, default={})
    parser.add_argument('--app-control-sha', default='')
    args = parser.parse_args()
    if socket.gethostname().split('.')[0] != 'node2' or os.geteuid() != 0:
        raise ValueError('root on node2 only')
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == 'recover':
            recover(args.run_id)
        else:
            if args.action == 'run':
                expected = command('systemctl', 'show', unit(args.run_id), '-p', 'MainPID', '--value')
                if expected != str(os.getpid()):
                    raise ValueError('bounded systemd supervisor with ExecStopPost required')
                def interrupted(*_):
                    raise InterruptedError('supervisor interrupted')
                for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                    signal.signal(sig, interrupted)
            print(json.dumps(plan(args) if args.action == 'plan' else run(args)))


if __name__ == '__main__':
    main()
