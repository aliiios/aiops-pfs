"""Bounded native node2 CPU/RAM experiments; production services are never changed."""
import argparse
import array
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import math
import mmap
import multiprocessing
import os
from pathlib import Path
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import urllib.request
from uuid import UUID

try:
    from infra.ansible.files import healthy_host as shared
except ModuleNotFoundError:
    # The reviewed root-owned sidecar is staged with this isolated-mode script.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import healthy_host as shared

MIB = 1024**2
ROOT = Path('/srv/aiops/data/runs')
STATE = Path('/var/lib/aiops-host-pressure')
PENDING = STATE / 'pending.json'
LOCK = Path('/run/lock/aiops-lab-scenario.lock')
PROFILE = Path('/usr/local/share/aiops-host-pressure/host-profile.json')
CGROUP = Path('/sys/fs/cgroup')
PROC = Path('/proc')
RUNTIME = Path('/run')
SERVICES = ('aiops-s3-lab-api-1', 'aiops-exporters-node-exporter-1',
            'aiops-exporters-cadvisor-1')
METRIC = {'cpu': 'cpu_pct', 'ram': 'ram_pct'}
atomic, append, utc, digest = shared.atomic, shared.append, shared.utc, shared.digest


def command(*args):
    return subprocess.check_output(args, text=True, timeout=12).strip()


def canonical_uuid(value):
    if str(UUID(value)) != value:
        raise ValueError('canonical UUID required')
    return value


def names(run_id):
    canonical_uuid(run_id)
    return ('aiops-host-experiment-' + run_id + '.service',
            'aiops-host-load-' + run_id + '.service',
            'aiops-host-recovery-' + run_id)


def memory():
    fields = {line.split(':')[0]: int(line.split()[1]) * 1024
              for line in Path('/proc/meminfo').read_text().splitlines()
              if line.split(':')[0] in {'MemTotal', 'MemAvailable', 'SwapFree'}}
    if len(fields) != 3 or not 0 < fields['MemAvailable'] <= fields['MemTotal']:
        raise ValueError('invalid host memory counters')
    return fields


def budget(mode, cpus, mem, cpu_percent=50, ram_mib=8192):
    if mode not in METRIC or len(cpus) < 4 or len(cpus) > 256:
        raise ValueError('known mode and native host with 4..256 CPUs required')
    reserve = max(4096 * MIB, math.ceil(.25 * mem['MemTotal']))
    free_cores = max(2, math.ceil(.25 * len(cpus)))
    if not 10 <= cpu_percent <= 75 or not 256 <= ram_mib <= 32768:
        raise ValueError('CPU 10..75 percent, RAM 256..32768 MiB hard bounds')
    workers = math.floor(len(cpus) * cpu_percent / 100)
    if workers < 1 or workers > min(64, len(cpus) - free_cores):
        raise ValueError('CPU worker cap/reserved cores would be violated')
    allocation = ram_mib * MIB if mode == 'ram' else 0
    # Both payload and supervisor have independent cgroup limits.
    limit = allocation + 128 * MIB if mode == 'ram' else 512 * MIB
    if mem['MemAvailable'] - limit - 256 * MIB < reserve:
        raise ValueError('insufficient memory after payload, supervisor and reserve')
    if mode == 'ram' and not .01 <= allocation / mem['MemTotal'] <= .40:
        raise ValueError('RAM must produce 1..40 percentage points of host signal')
    return {'mode': mode, 'cpus': list(cpus[:workers]) if mode == 'cpu' else list(cpus),
            'workers': workers if mode == 'cpu' else 0,
            'cpu_quota_pct': workers * 100 if mode == 'cpu' else 25,
            'planned_cpu_delta_pct': 100 * workers / len(cpus) if mode == 'cpu' else 0,
            'allocation_bytes': allocation, 'payload_memory_max': limit,
            'memory_reserve_bytes': reserve, 'reserved_cpu_count': free_cores,
            'planned_ram_delta_pct': 100 * allocation / mem['MemTotal']}


def properties(unit):
    return dict(line.split('=', 1) for line in command(
        'systemctl', 'show', unit,
        '--property=Id,MainPID,LoadState,ActiveState,ControlGroup').splitlines())


def payload_properties(run_id):
    # The private, AF_UNIX-only payload must not depend on the host system bus.
    # Its cgroup comes from the kernel; the privileged supervisor independently
    # authenticates this exact unit's MainPID before transferring the same flock.
    unit = names(run_id)[1]
    rows = (PROC / 'self/cgroup').read_text().splitlines()
    if len(rows) != 1 or not rows[0].startswith('0::'):
        raise ValueError('native unified payload cgroup required')
    group = rows[0][3:]
    if (not group.startswith('/') or '..' in Path(group).parts
            or Path(group).name != unit):
        raise ValueError('payload is not its supervised unit cgroup')
    result = {'Id': unit, 'MainPID': str(os.getpid()), 'ControlGroup': group}
    cgroup(result)  # Refuse missing, root, symlink-escaped or foreign hierarchy.
    return result


def cgroup(props):
    path = (CGROUP / props['ControlGroup'].lstrip('/')).resolve()
    if not path.is_relative_to(CGROUP) or path == CGROUP or not path.is_dir():
        raise ValueError('dedicated cgroup v2 required')
    return path


def cpu_set(text):
    values = set()
    for item in text.strip().split(','):
        ends = list(map(int, item.split('-')))
        if len(ends) == 1:
            values.add(ends[0])
        elif len(ends) == 2 and 0 <= ends[0] <= ends[1] < 256:
            values.update(range(ends[0], ends[1] + 1))
        else:
            raise ValueError('invalid effective cpuset')
    return values


def verify_limits(props, memory_max, cpu_quota_pct, allowed=None):
    path = cgroup(props)
    quota, period = (path / 'cpu.max').read_text().split()
    if (quota == 'max' or int(period) <= 0 or int(quota) <= 0
            or abs(int(quota) / int(period) - cpu_quota_pct / 100) > .00001
            or int((path / 'memory.max').read_text()) != memory_max
            or (path / 'memory.swap.max').read_text().strip() != '0'):
        raise ValueError('actual cgroup limits disagree with reviewed bounds')
    if allowed is not None and cpu_set((path / 'cpuset.cpus.effective').read_text()) != set(allowed):
        raise ValueError('payload CPU set differs from reviewed allocation')
    return path


def service_identity():
    result = {}
    for name in SERVICES:
        info = json.loads(command('docker', 'inspect', name))[0]
        if (not info['State']['Running'] or info['State'].get('OOMKilled')
                or info['State'].get('Health', {}).get('Status', 'healthy') != 'healthy'):
            raise ValueError('normal service unavailable')
        result[name] = {'id': info['Id'], 'image': info['Image'],
                        'started': info['State']['StartedAt'], 'restarts': info['RestartCount']}
    if command('systemctl', 'is-active', 'aiops-traffic.service') != 'active':
        raise ValueError('existing normal traffic must remain active')
    with urllib.request.urlopen('http://10.10.1.3:8081/health', timeout=3) as response:
        if response.status != 200:
            raise ValueError('application health degraded')
    return result


def findings(run_id=None):
    own = set()
    if run_id:
        supervisor, _, recovery = names(run_id)
        own = {supervisor, recovery + '.service', recovery + '.timer'}
    result = [f for f in shared.conflicts()
              if not (f['surface'] == 'systemd' and f.get('unit') in own)
              and not (f['surface'] == 'unfinished_fault' and f.get('run_id') == run_id)]
    if PENDING.exists():
        state = json.loads(PENDING.read_text())
        if state.get('run_id') != run_id:
            result.append({'surface': 'host_pressure_pending'})
    return result


def check_probes(probes):
    if (not isinstance(probes, list) or len(probes) != 3
            or {p['host'] for p in probes} != {'node0', 'node1', 'node2'}
            or any(p['findings'] or not -5 <= time.time() - datetime.fromisoformat(
                p['utc'].replace('Z', '+00:00')).timestamp() <= 120 for p in probes)):
        raise ValueError('fresh conflict-free three-host coordination probes required')


def canonical_preflight(data):
    values = {}
    for name in ('cpu_pct', 'ram_pct'):
        row = data[name]
        labels = row['metric']
        stamp, value = row['value']
        if (labels.get('__name__') != 'aiops:' + name or labels.get('target_id') != 's3.host'
                or not 0 <= time.time() - float(stamp) <= 60
                or not math.isfinite(float(value)) or not 0 <= float(value) <= 100):
            raise ValueError('fresh canonical s3.host CPU/RAM samples required')
        values[name] = float(value)
    return values


def plan(args):
    if command('hostname', '-s') != 'node2' or not os.path.ismount('/srv/aiops'):
        raise ValueError('native node2 and persistent SSD required')
    if not all(300 <= s <= 1800 for s in (args.baseline_s, args.pressure_s, args.recovery_s)):
        raise ValueError('each phase must be 300..1800 seconds')
    if not args.coordination_ref.strip():
        raise ValueError('M1/M2/M3 coordination reference required')
    check_probes(args.global_preflight)
    if ROOT.is_symlink() or not ROOT.is_dir() or findings(args.run_id):
        raise ValueError('conflict or unresolved metadata; never bypass admission')
    shared.read_profile(PROFILE, args.profile_sha)
    if digest(Path(__file__).resolve()) != args.worker_sha or digest(Path(shared.__file__).resolve()) != args.helper_sha:
        raise ValueError('staged worker/helper differs from reviewed checkout')
    current = canonical_preflight(args.canonical_preflight)
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != os.cpu_count():
        raise ValueError('native whole-host CPU identity required')
    mem = memory()
    limits = budget(args.mode, cpus, mem, args.cpu_percent, args.ram_mib)
    if current['cpu_pct'] + limits['planned_cpu_delta_pct'] > 80 or current['cpu_pct'] > 70:
        raise ValueError('insufficient current host CPU headroom')
    service_identity()
    shared.raw_sample('s3.host')
    return {'limits': limits, 'initial_memory': mem, 'identity': shared.host_identity(),
            'cpus': cpus, 'canonical_before': current}


def traffic_runs(run_id):
    result = []
    for path in ROOT.iterdir():
        if path.name == run_id or not (path / 'run.started.ndjson').is_file():
            continue
        data = json.loads((path / 'run.started.ndjson').read_text())
        if data.get('target_id') == 's3.lab-api' and not (path / 'run.finished.ndjson').exists():
            result.append(path.name)
    return sorted(result)


def pressure_memory():
    values = {}
    for line in Path('/proc/pressure/memory').read_text().splitlines():
        kind, *fields = line.split()
        values[kind] = float(dict(field.split('=') for field in fields)['avg10'])
    if (not all(math.isfinite(values.get(k, math.inf)) for k in ('full', 'some'))
            or values['full'] > .5 or values['some'] > 5):
        raise ValueError('memory PSI safety cutoff')
    return values


def guard(run, config, payload=False):
    identity = shared.host_identity()
    if (identity != config['admission']['identity'] or digest(PROFILE) != config['profile_source_sha256']
            or digest(Path(__file__).resolve()) != config['worker_sha256']
            or digest(Path(shared.__file__).resolve()) != config['helper_sha256']):
        raise ValueError('boot/mount/profile identity changed')
    if sorted(os.sched_getaffinity(0)) != config['admission']['cpus']:
        raise ValueError('CPU topology changed')
    observed = findings(run.name)
    append(run / 'conflict-checks.ndjson', {'utc': utc(), 'findings': observed})
    if observed or service_identity() != config['services']:
        raise ValueError('conflict or normal service changed')
    mem = memory()
    if (mem['MemAvailable'] < config['admission']['limits']['memory_reserve_bytes']
            or mem['SwapFree'] < config['admission']['initial_memory']['SwapFree'] - 64 * MIB):
        raise ValueError('memory reserve or host swap cutoff')
    psi = pressure_memory()
    raw = shared.raw_sample('s3.host')
    previous = config.get('_cpu_counters')
    counters = [int(v) for v in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]
    # /proc/stat is a local safety check; never rename it as a canonical recording.
    total, idle = sum(counters), counters[3]
    cpu = None
    if previous and total > previous[0]:
        cpu = 100 * (1 - (idle - previous[1]) / (total - previous[0]))
        if cpu > 85:
            raise ValueError('85-percent whole-host CPU safety cutoff')
    config['_cpu_counters'] = (total, idle)
    detail = {'utc': utc(), 'host_memory': mem, 'memory_psi': psi,
              'local_cpu_pct_not_canonical': cpu, 'raw_exporter': raw,
              'concurrent_app_run_ids': traffic_runs(run.name)}
    if payload:
        props = properties(names(run.name)[1])
        if props.get('ActiveState') != 'active':
            raise ValueError('payload stopped unexpectedly')
        limits = config['admission']['limits']
        path = verify_limits(props, limits['payload_memory_max'], limits['cpu_quota_pct'],
                             limits['cpus'] if config['mode'] == 'cpu' else None)
        events = dict(line.split() for line in (path / 'memory.events').read_text().splitlines())
        if any(int(events.get(k, '0')) for k in ('max', 'oom', 'oom_kill')) or int((path / 'memory.swap.current').read_text()):
            raise ValueError('payload memory/swap event')
        detail['payload_memory_events'] = events
        detail['payload_cgroup'] = {'identity': props, 'cpu_max': (path / 'cpu.max').read_text().strip(),
                                    'memory_max': (path / 'memory.max').read_text().strip(),
                                    'memory_swap_max': (path / 'memory.swap.max').read_text().strip()}
    append(run / 'source-samples.ndjson', detail)


def observe(run, config, seconds, payload=False):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        guard(run, config, payload)
        time.sleep(min(5, max(0, end - time.monotonic())))


def phase(run, name, operation):
    start = utc()
    append(run / 'timeline.ndjson', {'event': name + '_started', 'timestamp_utc': start})
    complete = False
    try:
        operation()
        complete = True
    finally:
        end = utc()
        chronological = datetime.fromisoformat(end.replace('Z', '+00:00')) >= datetime.fromisoformat(start.replace('Z', '+00:00'))
        complete = complete and chronological
        record = {'phase': name, 'start_utc': start, 'end_utc': end, 'complete': complete}
        append(run / 'phases.ndjson', record)
        append(run / 'timeline.ndjson', {'event': name + '_finished', 'timestamp_utc': end,
                                       'complete': complete})
        if not chronological:
            raise ValueError('UTC clock moved backwards during phase')


def stop_payload(run_id):
    unit = names(run_id)[1]
    props = properties(unit)
    if props.get('LoadState') == 'not-found':
        return
    if props.get('Id') != unit:
        raise ValueError('payload identity mismatch')
    command('systemctl', 'stop', unit)
    if properties(unit).get('ActiveState') not in ('inactive', 'failed'):
        raise ValueError('payload still active; retain recovery state')


def lease_path(run_id):
    return LOCK.parent / ('aiops-host-lock-' + canonical_uuid(run_id) + '.sock')


@contextmanager
def lease_server(run_id):
    path = lease_path(run_id)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))  # Never unlink/adopt another socket.
        try:
            path.chmod(0o666)  # Peer PID authentication below gates descriptor access.
            listener.listen(1)
            listener.settimeout(30)
            yield listener
        finally:
            path.unlink(missing_ok=True)


def transfer_lease(listener, lease_fd, expected_pid):
    if lease_fd is None or expected_pid <= 0:
        raise ValueError('live supervisor lock and owned payload PID required')
    with listener.accept()[0] as connection:
        pid, _, _ = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if pid != expected_pid:
            raise ValueError('lock recipient is not the owned payload')
        connection.sendmsg([b'L'], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', [lease_fd]))])


def receive_lease(run_id):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(30)
        connection.connect(str(lease_path(run_id)))
        text, ancillary, flags, _ = connection.recvmsg(1, socket.CMSG_SPACE(array.array('i').itemsize),
                                                      socket.MSG_CMSG_CLOEXEC)
        descriptors = []
        for level, kind, data in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                values = array.array('i');values.frombytes(data)
                descriptors.extend(values)
        if text != b'L' or flags & socket.MSG_CTRUNC or len(descriptors) != 1:
            for fd in descriptors:
                os.close(fd)
            raise ValueError('invalid shared scenario lock transfer')
        descriptor = descriptors[0]
        actual, expected = os.fstat(descriptor), LOCK.lstat()
        if (not stat.S_ISREG(actual.st_mode) or not stat.S_ISREG(expected.st_mode)
                or (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino)):
            os.close(descriptor)
            raise ValueError('transferred descriptor is not the shared scenario lock')
        return descriptor


def start_payload(run, config, lease_fd=None):
    if lease_fd is None:
        raise ValueError('payload must retain the actual scenario flock')
    supervisor, load, _ = names(run.name)
    limits = config['admission']['limits']
    args = ['systemd-run', '--no-block', '--collect', '--unit=' + load,
            '--property=Type=exec', '--property=BindsTo=' + supervisor,
            '--property=After=' + supervisor, '--property=DynamicUser=yes',
            '--property=KillMode=control-group', '--property=TimeoutStopSec=10',
            '--property=RuntimeMaxSec=' + str(config['pressure_s'] + 150),
            '--property=CPUQuota=' + str(limits['cpu_quota_pct']) + '%',
            '--property=MemoryMax=' + str(limits['payload_memory_max']),
            '--property=MemorySwapMax=0', '--property=OOMPolicy=kill',
            '--property=TasksMax=80', '--property=Nice=10',
            '--property=ProtectSystem=strict', '--property=ProtectHome=yes',
            '--property=PrivateDevices=yes', '--property=PrivateTmp=yes',
            '--property=PrivateNetwork=yes', '--property=CapabilityBoundingSet=',
            '--property=NoNewPrivileges=yes', '--property=RestrictAddressFamilies=AF_UNIX',
            '--property=RuntimeDirectory=aiops-host-load-' + run.name,
            '--property=RuntimeDirectoryMode=0700']
    if config['mode'] == 'cpu':
        args.append('--property=AllowedCPUs=' + ','.join(map(str, limits['cpus'])))
    with lease_server(run.name) as listener:
        command(*args, '/usr/bin/python3', '-IB', str(Path(__file__).resolve()), 'payload',
                '--run-id', run.name, '--mode', config['mode'], '--pressure-s', str(config['pressure_s']),
                '--workers', str(limits['workers']), '--allocation-bytes', str(limits['allocation_bytes']))
        until = time.monotonic() + 15
        props = properties(load)
        while int(props.get('MainPID', '0')) <= 0:
            if props.get('ActiveState') == 'failed' or time.monotonic() >= until:
                raise ValueError('payload supervisor did not start')
            time.sleep(.1)
            props = properties(load)
        transfer_lease(listener, lease_fd, int(props['MainPID']))
    ready = RUNTIME / ('aiops-host-load-' + run.name) / 'ready.json'
    end = time.monotonic() + 120
    while time.monotonic() < end:
        guard(run, config, True)
        if ready.is_file() and not ready.is_symlink():
            record = json.loads(ready.read_text())
            props = properties(load)
            if (record.get('run_id') != run.name or record.get('pid') != int(props['MainPID'])
                    or record.get('mode') != config['mode']
                    or record.get('allocation_bytes') != limits['allocation_bytes']):
                raise ValueError('payload readiness mismatch')
            atomic(run / 'payload-ready.json', record)
            return
        time.sleep(2)
    raise ValueError('bounded payload ramp timed out')


def terminal(run, code):
    start = json.loads((run / 'run.started.ndjson').read_text())
    end = utc()
    elapsed = (datetime.fromisoformat(end.replace('Z', '+00:00')) -
               datetime.fromisoformat(start['start_utc'].replace('Z', '+00:00'))).total_seconds()
    if elapsed <= 0:
        raise ValueError('invalid final UTC interval')
    return {'run_id': run.name, 'end_utc': end, 'duration_s': max(1, math.ceil(elapsed)),
            'status': 'completed' if code == 0 else 'failed_or_interrupted',
            'exit_code': code, 'config_hash': start['config_hash'],
            'evidence_sha256': digest(run / 'evidence.json')}


def cleanup_locked(run_id, code=143):
    if not PENDING.exists():
        return
    state = json.loads(PENDING.read_text())
    if state['run_id'] != run_id:
        raise ValueError('different pending run')
    run = ROOT / canonical_uuid(run_id)
    if ROOT.is_symlink() or run.is_symlink() or not run.is_dir():
        raise ValueError('unsafe recovery evidence path')
    finished = run / 'run.finished.ndjson'
    if finished.is_symlink():
        raise ValueError('unsafe terminal record')
    if finished.is_file():
        # M2 can already transfer all evidence. Never append/rewrite after this point.
        if json.loads(finished.read_text()) != state.get('completion'):
            raise ValueError('published record differs from durable outcome')
        PENDING.unlink()
        return
    stop_payload(run_id)
    service_identity()  # Verification only: never start/restart normal services.
    if 'completion' not in state:
        if code == 0 and state.get('verified_phases') is not True:
            raise ValueError('unverified success prohibited')
        append(run / 'timeline.ndjson', {'event': 'cleanup_verified', 'timestamp_utc': utc()})
        atomic(run / 'outcome.json', {'exit_code': code, 'verified_phases': state.get('verified_phases', False),
                                    'failure_type': state.get('failure_type',
                                        'supervisor_interrupted_or_lost' if code == 143 else None)})
        if any(p.is_symlink() for p in run.iterdir()):
            raise ValueError('symlink in private evidence')
        files = {p.name: digest(p) for p in run.iterdir()
                 if p.is_file() and not p.name.startswith('.') and p.name not in ('evidence.json', 'run.finished.ndjson')}
        atomic(run / 'evidence.json', {'files_sha256': files, 'labels_assigned': False,
                                     'partitions_assigned': False, 'approval': 'pending M2/M3'})
        state['completion'] = terminal(run, code)
        atomic(PENDING, state)
    evidence = json.loads((run / 'evidence.json').read_text())
    if (any(Path(name).name != name or (run / name).is_symlink()
            for name in evidence['files_sha256'])
            or digest(run / 'evidence.json') != state['completion']['evidence_sha256']
            or any(digest(run / name) != sha for name, sha in evidence['files_sha256'].items())):
        raise ValueError('finalized evidence changed; manual recovery required')
    atomic(finished, state['completion'])
    PENDING.unlink()


def execute(args, lease_fd=None):
    admission = plan(args)
    supervisor, _, recovery = names(args.run_id)
    props = properties(supervisor)
    if props.get('Id') != supervisor or props.get('MainPID') != str(os.getpid()):
        raise ValueError('supervised execution only')
    verify_limits(props, 256 * MIB, 10)
    if PENDING.exists():
        raise ValueError('recover prior pending evidence first')
    run = ROOT / args.run_id
    run.mkdir(mode=0o700)  # Exclusive UUID, never adopt or overwrite evidence.
    for name in ('timeline.ndjson', 'phases.ndjson', 'source-samples.ndjson', 'conflict-checks.ndjson'):
        (run / name).touch(mode=0o600)
    atomic(run / 'profile.json', shared.read_profile(PROFILE, args.profile_sha))
    for source in (Path(__file__).resolve(), Path(shared.__file__).resolve()):
        (run / source.name).write_bytes(source.read_bytes())
    config = {k: v for k, v in vars(args).items() if k not in ('action', 'workers', 'allocation_bytes')}
    config.update(target_id='s3.host', metric_profile='host', scenario=METRIC[args.mode].split('_')[0] + '_pressure',
                  metric='aiops:' + METRIC[args.mode], admission=admission, services=service_identity(),
                  profile_source_sha256=args.profile_sha, profile_sha256=digest(run / 'profile.json'),
                  worker_sha256=digest(run / 'host_pressure.py'), helper_sha256=digest(run / 'healthy_host.py'),
                  raw_guard_cadence_s=5, python_version=sys.version,
                  supervisor=props, normal_traffic='unchanged; overlapping app runs require M2 exclusion review',
                  labels_assigned=False, partitions_assigned=False, qualified=False)
    atomic(run / 'config.json', config)
    atomic(PENDING, {'run_id': run.name})
    atomic(run / 'run.started.ndjson', {'run_id': run.name, 'target_id': 's3.host',
           'scenario': config['scenario'], 'start_utc': utc(), 'status': 'running',
           'config_hash': digest(run / 'config.json'), 'expected_symptoms': [METRIC[args.mode] + '_increase']})
    runtime = args.baseline_s + args.pressure_s + args.recovery_s + 300
    code = 1
    try:
        # A separate timer survives supervisor death; payload also has its own
        # RuntimeMaxSec and BindsTo, independent of Python's finally handler.
        command('systemd-run', '--on-active=' + str(runtime + 90) + 's', '--collect',
                '--unit=' + recovery, '--property=CPUQuota=10%', '--property=MemoryMax=256M',
                '--property=RuntimeMaxSec=90', '--property=TimeoutStopSec=15',
                '--property=KillMode=control-group', '/usr/bin/python3', '-IB', str(Path(__file__).resolve()),
                'recover', '--run-id', run.name)
        if command('systemctl', 'is-active', recovery + '.timer') != 'active':
            raise ValueError('independent recovery timer did not arm')
        phase(run, 'baseline', lambda: observe(run, config, args.baseline_s))
        phase(run, 'ramp', lambda: start_payload(run, config, lease_fd))
        phase(run, 'fault', lambda: observe(run, config, args.pressure_s, True))
        phase(run, 'release', lambda: stop_payload(run.name))
        phase(run, 'recovery', lambda: observe(run, config, args.recovery_s))
        guard(run, config)
        state = json.loads(PENDING.read_text())
        state['verified_phases'] = True
        atomic(PENDING, state)
        code = 0
    except BaseException as error:
        code = 143 if isinstance(error, InterruptedError) else 1
        state = json.loads(PENDING.read_text())
        state['failure_type'] = type(error).__name__
        atomic(PENDING, state)
        raise
    finally:
        cleanup_locked(run.name, code)


def busy(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pass


def payload(args):
    # Never invoke outside the reviewed unprivileged, bounded payload unit.
    if os.geteuid() == 0 or not os.environ.get('RUNTIME_DIRECTORY'):
        raise ValueError('unprivileged supervised payload required')
    if command('hostname', '-s') != 'node2':
        raise ValueError('payload restricted to node2')
    directory = RUNTIME / ('aiops-host-load-' + args.run_id)
    if os.environ['RUNTIME_DIRECTORY'] != str(directory):
        raise ValueError('unexpected private runtime directory')
    if not 300 <= args.pressure_s <= 1800 or not 0 <= args.allocation_bytes <= 32768 * MIB:
        raise ValueError('payload hard bound')
    unit = names(args.run_id)[1]
    props = payload_properties(args.run_id)
    if props.get('Id') != unit or props.get('MainPID') != str(os.getpid()):
        raise ValueError('payload is not its supervised unit')
    total_cpus = os.cpu_count()
    if total_cpus is None or total_cpus < 4:
        raise ValueError('native host CPU count required')
    if args.mode == 'cpu' and args.workers > total_cpus - max(2, math.ceil(.25 * total_cpus)):
        raise ValueError('payload would consume reserved host CPUs')
    mem = memory()
    payload_limit = args.allocation_bytes + 128 * MIB if args.mode == 'ram' else 512 * MIB
    if (mem['MemAvailable'] - payload_limit - 256 * MIB < max(4096 * MIB, .25 * mem['MemTotal'])
            or args.allocation_bytes > .40 * mem['MemTotal']):
        raise ValueError('payload reserve check failed')
    verify_limits(props, payload_limit, args.workers * 100 if args.mode == 'cpu' else 25,
                  sorted(os.sched_getaffinity(0)) if args.mode == 'cpu' else None)
    lease_fd = receive_lease(args.run_id)  # Same flock open-file description, not a new lock.
    blocks, children = [], []
    try:
        if args.mode == 'cpu':
            if not 1 <= args.workers <= min(64, len(os.sched_getaffinity(0))) or args.allocation_bytes:
                raise ValueError('invalid CPU payload')
            for _ in range(args.workers):
                child = multiprocessing.get_context('fork').Process(target=busy, args=(args.pressure_s + 120,))
                child.start()
                children.append(child)
        else:
            if args.workers or not 256 * MIB <= args.allocation_bytes:
                raise ValueError('invalid RAM payload')
            allocated = 0
            while allocated < args.allocation_bytes:
                size = min(16 * MIB, args.allocation_bytes - allocated)
                block = mmap.mmap(-1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
                blocks.append(block)
                for offset in range(0, size, mmap.PAGESIZE):
                    block[offset] = 1
                allocated += size
        atomic(directory / 'ready.json', {'run_id': args.run_id, 'pid': os.getpid(),
               'mode': args.mode, 'allocation_bytes': args.allocation_bytes, 'utc': utc()})
        end = time.monotonic() + args.pressure_s + 120
        while time.monotonic() < end:
            if any(not child.is_alive() for child in children):
                raise ValueError('CPU child exited unexpectedly')
            time.sleep(1)
    finally:
        for child in children:
            if child.is_alive():
                child.terminate()
        for child in children:
            child.join(timeout=2)
        for block in blocks:
            block.close()
        os.close(lease_fd)  # Release only after mappings and children are gone.


@contextmanager
def scenario_lock(wait_s=0):
    if LOCK.is_symlink():
        raise ValueError('unsafe scenario lock path')
    with LOCK.open('a') as lock:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.1)
        yield lock.fileno()


def recover(run_id):
    # A dead supervisor can be in ExecStopPost while BindsTo is still settling.
    # Stop ONLY its payload before acquiring the lease that payload is retaining.
    # A live supervisor remains protected from an unsolicited recovery command.
    if PENDING.exists():
        state = json.loads(PENDING.read_text())
        if state['run_id'] != run_id:
            raise ValueError('different pending run')
        if not (ROOT / run_id / 'run.finished.ndjson').exists():
            props = properties(names(run_id)[0])
            if int(props.get('MainPID', '0')) == 0:
                stop_payload(run_id)
    with scenario_lock(wait_s=15):
        cleanup_locked(run_id)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('action', choices=('plan', 'run', 'recover', 'payload'))
    parser.add_argument('--run-id', type=canonical_uuid, required=True)
    parser.add_argument('--mode', choices=tuple(METRIC), default='cpu')
    for name in ('baseline', 'pressure', 'recovery'):
        parser.add_argument('--' + name + '-s', type=int, default=600)
    parser.add_argument('--cpu-percent', type=int, default=50)
    parser.add_argument('--ram-mib', type=int, default=8192)
    parser.add_argument('--workers', type=int, default=0)
    parser.add_argument('--allocation-bytes', type=int, default=0)
    parser.add_argument('--profile-sha', default='')
    parser.add_argument('--worker-sha', default='')
    parser.add_argument('--helper-sha', default='')
    parser.add_argument('--coordination-ref', default='')
    parser.add_argument('--global-preflight', type=json.loads)
    parser.add_argument('--canonical-preflight', type=json.loads)
    args = parser.parse_args()
    def interrupted(*_):
        raise InterruptedError('signal')
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, interrupted)
    if args.action == 'payload':
        payload(args)
        return
    if args.action == 'recover' and command('hostname', '-s') != 'node2':
        raise ValueError('recovery restricted to node2')
    if args.action == 'recover':
        recover(args.run_id)
        return
    with scenario_lock() as lease_fd:
        if args.action == 'plan':
            print(json.dumps(plan(args)))
        else:
            execute(args, lease_fd)


if __name__ == '__main__':
    main()
