"""Node2 progressive host-disk experiment; no mount or metric-contract changes."""
import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import stat
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from uuid import UUID

MIB = 1024**2
ROOT = Path('/srv/aiops/data/runs')
PENDING = Path('/var/lib/aiops-disk-scenario/pending.json')
LOCK = Path('/run/lock/aiops-lab-scenario.lock')
MOUNT = Path('/srv/aiops')
APP = 'aiops-s3-lab-api-1'
IMAGE = 'grafana/k6:1.8.2'
PAYLOAD = 'disk-saturation.payload'


def utc():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def command(*args):
    return subprocess.check_output(args, text=True, timeout=15).strip()


def atomic(path, data):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w') as out:
        out.write(json.dumps(data, sort_keys=True) + '\n')
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def append(path, data):
    with path.open('a') as out:
        out.write(json.dumps(data, sort_keys=True) + '\n')


def capacity(path=MOUNT):
    s = os.statvfs(path)
    return {'size_bytes': s.f_blocks*s.f_frsize, 'available_bytes': s.f_bavail*s.f_frsize,
            'disk_pct': 100*(1-s.f_bavail/s.f_blocks)}


def budget(s, max_mib, growth_s, target_pct=None):
    if not 1 <= max_mib <= 8192 or not 900 <= growth_s <= 1800:
        raise ValueError('payload/ramp outside hard limits')
    reserve = max(16*1024*MIB, math.ceil(.15*s['size_bytes']))
    ceiling = min(max_mib*MIB, int(.02*s['size_bytes']), s['available_bytes']-reserve)
    amount = ceiling if target_pct is None else math.ceil(
        (target_pct-s['disk_pct'])/100*s['size_bytes'])
    if target_pct is not None and (not math.isfinite(target_pct) or not 1 <= target_pct <= 82):
        raise ValueError('invalid target utilization')
    if amount <= 0 or amount > ceiling or amount/growth_s > 8*MIB:
        raise ValueError('requested target exceeds capacity, reserve or rate budget')
    if 100*amount/s['size_bytes'] < 1:
        raise ValueError('budget cannot produce operational minimum 1 percentage point')
    if s['disk_pct'] + 100*amount/s['size_bytes'] > 82:
        raise ValueError('would exceed 82 percent safety cutoff')
    return amount, reserve


def health():
    with urllib.request.urlopen('http://10.10.1.3:8081/health', timeout=3) as response:
        if response.status != 200:
            raise RuntimeError('application health degraded')


def sample(run, expected_device):
    if os.stat(MOUNT).st_dev != expected_device or not os.path.ismount(MOUNT):
        raise RuntimeError('monitored mount identity changed')
    health()
    s = capacity()
    with urllib.request.urlopen('http://10.10.1.3:9100/metrics', timeout=3) as response:
        lines = [line.decode().strip() for line in response
                 if line.startswith((b'node_filesystem_size_bytes{', b'node_filesystem_avail_bytes{'))
                 and b'mountpoint="/srv/aiops"' in line]
    sizes = [float(x.rsplit(' ', 1)[1]) for x in lines if x.startswith('node_filesystem_size_bytes')]
    free = [float(x.rsplit(' ', 1)[1]) for x in lines if x.startswith('node_filesystem_avail_bytes')]
    if len(sizes) != 1 or len(free) != 1 or sizes[0] != s['size_bytes']:
        raise RuntimeError('ambiguous/mismatched canonical exporter filesystem')
    s.update(utc=utc(), exporter_disk_pct=100*(1-free[0]/sizes[0]), exporter_lines=lines)
    append(run/'disk-utilization.ndjson', s)
    return s


def phase(run, name, operation):
    start = utc()
    append(run/'timeline.ndjson', {'event': name+'_started', 'timestamp_utc': start})
    complete = False
    try:
        operation()
        complete = True
    finally:
        end = utc()
        append(run/'timeline.ndjson', {'event': name+'_finished', 'timestamp_utc': end})
        record = {'phase':name,'start_utc':start,'end_utc':end,'complete':complete}
        append(run/'phases.ndjson', record)
        append(run/'timeline.ndjson', record)


def remove_payload(run):
    p = run/PAYLOAD
    if p.exists() or p.is_symlink():
        info = p.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise RuntimeError('unsafe payload: manual recovery required')
        p.unlink()


def cleanup_locked(run_id, exit_code=None):
    if not PENDING.exists():
        return
    state = json.loads(PENDING.read_text())
    if state['run_id'] != run_id:
        raise RuntimeError('pending run mismatch')
    run = ROOT/run_id
    if run.is_symlink() or not run.is_dir():
        raise RuntimeError('unsafe run path')
    finished = run/'run.finished.ndjson'
    if finished.is_symlink():
        raise RuntimeError('unsafe terminal record')
    if finished.exists():
        if not finished.is_file():raise RuntimeError('invalid terminal record')
        # Publication means cleanup/outcome verification already completed.
        # M2 can snapshot every transferable file immediately: retries must
        # only clear the external recovery pointer, never mutate run evidence.
        PENDING.unlink()
        return
    remove_payload(run)
    container = 'aiops-k6-experiment-'+run_id
    # Inspect names only; never delete another run or application container.
    names = command('docker', 'ps', '-a', '--format', '{{.Names}}').splitlines()
    if container in names:
        logs = subprocess.check_output(['docker','logs',container], text=True, stderr=subprocess.STDOUT, timeout=15)
        (run/'k6-summary.log').write_text(logs)
        command('docker', 'rm', '-f', container)
    health()
    if state['traffic_was_active']:
        command('systemctl', 'start', 'aiops-traffic.service')
        command('systemctl', 'is-active', 'aiops-traffic.service')
    append(run/'timeline.ndjson', {'event': 'cleanup_verified', 'timestamp_utc': utc()})
    if not finished.exists():
        # Only a fully verified outcome is persisted, after cleanup. ExecStopPost
        # can replay it if interrupted between this journal and the atomic rename.
        if 'completion' not in state:
            code = 143 if exit_code is None else exit_code
            start = json.loads((run/'run.started.ndjson').read_text())
            end = utc()
            elapsed = (datetime.fromisoformat(end.replace('Z','+00:00'))
                       - datetime.fromisoformat(start['start_utc'].replace('Z','+00:00'))).total_seconds()
            if elapsed <= 0:
                raise RuntimeError('invalid final UTC interval')
            state['completion'] = dict(run_id=run_id, end_utc=end, duration_s=max(1, math.ceil(elapsed)),
                status='completed' if code == 0 else 'failed_or_interrupted',
                exit_code=code, config_hash=start['config_hash'])
            atomic(PENDING, state)
        # All callers hold the same scenario flock. Never replace a published
        # terminal record; M2 may already have captured its bytes.
        atomic(finished, state['completion'])
    PENDING.unlink()


def progressive_write(run, amount, reserve, growth_s, probe):
    begun = time.monotonic(); allocated = 0
    with (run/PAYLOAD).open('xb', buffering=0) as stream:
        while allocated < amount:
            elapsed = time.monotonic()-begun
            if elapsed > growth_s+60:
                raise RuntimeError('write budget could not finish ramp on time')
            current = probe()
            due = min(amount, int(amount*min(1,elapsed/growth_s)))
            length = min(4*MIB, max(0,due-allocated))
            if current['available_bytes']-length < reserve or current['disk_pct'] >= 82:
                raise RuntimeError('free-space reserve/cutoff reached')
            if length:
                written = stream.write(b'\0'*length)
                if written != length: raise RuntimeError('short disk write')
                os.fsync(stream.fileno()); allocated += written
                append(run/'writes.ndjson', {'utc':utc(),'allocated_bytes':allocated})
            time.sleep(max(.5, length/(8*MIB)))


def execute(args):
    if command('hostname', '-s') != 'node2' or not os.path.ismount(MOUNT):
        raise RuntimeError('node2 mounted SSD required')
    if PENDING.exists():
        raise RuntimeError('pending disk cleanup; recover first')
    state = json.loads(command('docker', 'inspect', APP))[0]
    if (not state['State']['Running'] or state['HostConfig']['NanoCpus'] != 1000000000
            or state['HostConfig']['Memory'] != 256*MIB):
        raise RuntimeError('unexpected app identity or resource limits')
    if any(name.startswith('aiops-k6-experiment-') for name in command('docker','ps','-a','--format','{{.Names}}').splitlines()):
        raise RuntimeError('conflicting or unfinished experiment traffic')
    command('docker', 'image', 'inspect', IMAGE)
    command('systemctl', 'is-active', 'aiops-traffic.service')
    initial = capacity()
    amount, reserve = budget(initial, args.max_mib, args.growth_s, args.target_pct)
    run = ROOT/args.run_id
    run.mkdir(mode=0o700)  # UUID directory must be fresh; never adopt existing evidence.
    device = os.stat(MOUNT).st_dev
    sample(run, device)
    source = Path(__file__).resolve()
    (run/'disk_saturation.py').write_bytes(source.read_bytes())
    k6 = source.parent.parent/'k6/experiment.js'
    (run/'experiment.js').write_bytes(k6.read_bytes())
    config = dict(run_id=args.run_id, scenario='disk_saturation', target_id='s3.host',
        metric='aiops:disk_pct', canonical_preflight=args.canonical_preflight, mountpoint=str(MOUNT), device_id=device,
        initial=initial, payload_bytes=amount, reserve_bytes=reserve,
        baseline_s=900, growth_s=args.growth_s, recovery_s=args.recovery_s,
        target_pct=args.target_pct, sampling_interval_s=60, history_samples=6,
        forecast_horizon_s=300, max_rate_bytes_s=8*MIB, operational_min_delta_pp=1,
        worker_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        k6_sha256=hashlib.sha256(k6.read_bytes()).hexdigest(), app_id=state['Id'],
        app_image=state['Image'], k6_image=json.loads(command('docker','image','inspect',IMAGE))[0]['Id'])
    atomic(run/'config.json', config)
    digest = hashlib.sha256((run/'config.json').read_bytes()).hexdigest()
    atomic(run/'run.started.ndjson', dict(run_id=args.run_id, scenario='disk_saturation',
        target_id='s3.host', start_utc=utc(), status='running', config_hash=digest,
        expected_symptoms=['disk_pct_progressive_increase']))
    PENDING.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic(PENDING, {'run_id':args.run_id,'traffic_was_active':True})
    result = 1
    try:
        command('systemctl', 'stop', 'aiops-traffic.service')
        if 'aiops-k6-continuous' in command('docker','ps','--format','{{.Names}}').splitlines():
            raise RuntimeError('recurring traffic remains active')
        duration = 900+args.growth_s+args.recovery_s+30
        container = 'aiops-k6-experiment-'+args.run_id
        command('docker','run','-d','--pull=never','--restart=no','--name',container,
                '--network','aiops-s3_default','--cpus','0.5','--memory','256m',
                '--cap-drop','ALL','--security-opt','no-new-privileges:true',
                '-v',str(run/'experiment.js')+':/scripts/experiment.js:ro',
                '-e',f'AIOPS_DURATION={duration}s',IMAGE,'run','--quiet','/scripts/experiment.js')
        def observe(seconds):
            end = time.monotonic()+seconds
            while time.monotonic()<end:
                current = sample(run, device)
                if current['available_bytes'] < reserve or current['disk_pct'] > 82:
                    raise RuntimeError('capacity guard reached')
                time.sleep(min(5, max(0, end-time.monotonic())))
        phase(run, 'baseline', lambda: observe(900))
        phase(run, 'fault', lambda: progressive_write(run, amount, reserve, args.growth_s, lambda: sample(run, device)))
        remove_payload(run)
        os.sync()
        before_recovery = capacity()
        if before_recovery['available_bytes'] < initial['available_bytes']-max(256*MIB, amount*.1):
            raise RuntimeError('filesystem did not recover within tolerance')
        phase(run, 'recovery', lambda: observe(args.recovery_s))
        sample(run, device)
        if capacity()['available_bytes'] < initial['available_bytes']-max(256*MIB, amount*.1):
            raise RuntimeError('recovery did not remain within tolerance')
        # Observe k6 exit with a bounded wait; a running/failed load is not a successful run.
        until = time.monotonic()+90
        while time.monotonic()<until:
            info=json.loads(command('docker','inspect',container))[0]['State']
            if not info['Running']:
                if info['ExitCode'] != 0: raise RuntimeError('k6 failed')
                break
            time.sleep(2)
        else: raise RuntimeError('k6 exceeded deadline')
        result = 0
    except InterruptedError:
        result = 143
        raise
    finally:
        cleanup_locked(args.run_id, exit_code=result)


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('action', choices=('run','cleanup','plan'))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--max-mib', type=int, default=6144)
    parser.add_argument('--growth-s', type=int, default=1800)
    parser.add_argument('--recovery-s', type=int, default=600)
    parser.add_argument('--target-pct', type=float)
    parser.add_argument('--canonical-preflight', type=json.loads, default=None)
    args=parser.parse_args()
    if str(UUID(args.run_id)) != args.run_id or not 600<=args.recovery_s<=900:
        parser.error('canonical UUID and recovery 600..900 required')
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):
        signal.signal(sig, lambda *_: (_ for _ in ()).throw(InterruptedError('signal')))
    if args.action == 'plan':
        if command('hostname','-s') != 'node2' or not os.path.ismount(MOUNT):
            raise RuntimeError('node2 mounted SSD required')
        amount, reserve = budget(capacity(), args.max_mib, args.growth_s, args.target_pct)
        print(json.dumps({'payload_bytes':amount,'reserve_bytes':reserve,'capacity':capacity()}))
        return
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action=='cleanup': cleanup_locked(args.run_id)
        else: execute(args)


if __name__=='__main__':
    main()
