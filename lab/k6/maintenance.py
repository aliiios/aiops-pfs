"""Node2 traffic admission leases. No experiment is signalled or rewritten."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import tempfile
import time
from uuid import UUID

STATE = Path('/run/aiops-traffic-maintenance')
RUNS = Path('/srv/aiops/data/runs')
LEASE = STATE / 'lease.json'
CURRENT = STATE / 'current.json'
RELEASING = STATE / 'releasing.json'
BOOT = Path('/proc/sys/kernel/random/boot_id')
SCENARIO_LOCK = Path('/run/lock/aiops-lab-scenario.lock')
SERVICE = 'aiops-traffic.service'
HELPER = '/srv/aiops/project/lab/k6/maintenance.py'
FILES = ('config.json', 'run.started.ndjson', 'run.finished.ndjson', 'timeline.ndjson')


def command(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def identifier(value):
    if str(UUID(value)) != value:
        raise ValueError('canonical UUID required')
    return value


def atomic(path, value, replace=True):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(value, out, sort_keys=True); out.write('\n'); out.flush(); os.fsync(out.fileno())
        if replace:
            os.replace(name, path)
        else:
            os.link(name, path)
        fsync_dir(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path):
    if path.is_symlink():
        raise ValueError('symlink control state refused')
    return json.loads(path.read_text()) if path.exists() else None


@contextmanager
def locked():
    STATE.mkdir(mode=0o700, exist_ok=True)
    if STATE.is_symlink() or STATE.stat().st_uid != os.geteuid() or STATE.stat().st_mode & 0o077:
        raise ValueError('private owned control directory required')
    fd = os.open(STATE / 'lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def active(lease):
    return bool(lease and lease['boot'] == BOOT.read_text().strip()
                and time.monotonic() < lease['monotonic_deadline'])


def timer(token):
    return 'aiops-traffic-maintenance-release-' + identifier(token)


def deadline_from_timer(token):
    name = timer(token)
    if command('systemctl', 'is-active', name + '.timer') != 'active':
        raise ValueError('independent restoration timer must be armed first')
    obj = shlex.split(command('busctl', '--system', 'call', 'org.freedesktop.systemd1',
                             '/org/freedesktop/systemd1', 'org.freedesktop.systemd1.Manager',
                             'GetUnit', 's', name + '.timer'))
    if len(obj) != 2 or obj[0] != 'o':
        raise ValueError('unknown timer object')
    value = command('busctl', '--system', 'get-property', 'org.freedesktop.systemd1', obj[1],
                    'org.freedesktop.systemd1.Timer', 'NextElapseUSecRealtime').split()
    if len(value) != 2 or value[0] != 't':
        raise ValueError('unknown restoration deadline')
    invocation = command('systemctl', 'show', name + '.service', '-p', 'ExecStart', '--value')
    if ('/usr/bin/python3 -IB ' + HELPER + ' release --token ' + token) not in invocation:
        raise ValueError('unrecognized independent restoration command')
    return int(value[1]) / 1000000


def request(token, deadline):
    identifier(token)
    expected = datetime.fromisoformat(deadline.replace('Z', '+00:00'))
    if expected.utcoffset().total_seconds() != 0:
        raise ValueError('UTC deadline required')
    seconds = expected.timestamp() - time.time()
    if not 60 <= seconds <= 7200:
        raise ValueError('restoration deadline must be 60..7200s ahead')
    with locked():
        if read(LEASE) or read(RELEASING):
            raise ValueError('existing lease requires release; no extension')
        if abs(deadline_from_timer(token) - expected.timestamp()) > 1:
            raise ValueError('restoration timer and lease deadline differ')
        if (command('systemctl', 'is-active', SERVICE) != 'active'
                or command('systemctl', 'is-enabled', SERVICE) != 'enabled'):
            raise ValueError('normal traffic must already be enabled/active')
        lease = {'token': token, 'deadline_utc': deadline, 'boot': BOOT.read_text().strip(),
                 'monotonic_deadline': time.monotonic() + seconds,
                 'admitted_run': read(CURRENT)}
        atomic(LEASE, lease)
        return lease


def admit(run_id, parent):
    identifier(run_id)
    with locked():
        lease = read(LEASE)
        # Even expired/rebooted leases remain closed until explicit restoration.
        # The independent release unit starts traffic; timeout cannot silently bypass a failed release.
        releasing = read(RELEASING)
        if lease or releasing and not releasing.get('admission_open'):
            return 75
        if read(CURRENT):
            raise ValueError('unreconciled admission; never overwrite')
        if command('docker', 'ps', '--filter', 'name=aiops-k6-', '--format', '{{.Names}}'):
            raise ValueError('existing generator: refuse overlapping manual admission')
        atomic(CURRENT, {'run_id': run_id, 'parent': parent, 'boot': BOOT.read_text().strip()})
    return 0


def complete(run_id, parent):
    with locked():
        current = read(CURRENT)
        if not current or (current['run_id'], current['parent']) != (identifier(run_id), parent):
            raise ValueError('foreign admission completion')
        folder = RUNS / run_id
        if folder.is_symlink():
            raise ValueError('unsafe evidence directory')
        terminal = folder / 'run.finished.ndjson'
        record = json.loads(terminal.read_text())
        if record['run_id'] != run_id or record['status'] not in ('completed', 'failed_or_interrupted'):
            raise ValueError('terminal evidence not verified')
        with terminal.open('rb') as stream:
            os.fsync(stream.fileno())
        fsync_dir(folder)
        CURRENT.unlink(); fsync_dir(STATE)


def inventory_rows():
    rows = {}
    for folder in sorted(RUNS.iterdir()):
        try:
            identifier(folder.name)
        except ValueError:
            continue
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError('unsafe run directory')
        if (folder / 'run.started.ndjson').exists() and not (folder / 'run.finished.ndjson').exists():
            raise ValueError('unfinished canonical run; no stable handoff')
        files = {}
        for name in FILES:
            file = folder / name
            if file.is_symlink():
                raise ValueError('unsafe metadata')
            if file.exists():
                files[name] = hashlib.sha256(file.read_bytes()).hexdigest()
        if (folder / 'run.finished.ndjson').exists():
            start = json.loads((folder / 'run.started.ndjson').read_text())
            end = json.loads((folder / 'run.finished.ndjson').read_text())
            if start['run_id'] != folder.name or end['run_id'] != folder.name:
                raise ValueError('run identity mismatch')
            if end['status'] not in ('completed', 'failed_or_interrupted') or (
                    end['status'] == 'completed' and end['exit_code'] != 0):
                raise ValueError('invalid terminal status')
            for record in (start, end):
                sha = record.get('config_hash')
                if sha and sha != 'unknown' and files.get('config.json') != sha:
                    raise ValueError('configuration checksum mismatch')
        if not files:
            # Legacy noncanonical evidence is recorded as excluded, never moved or imported.
            for file in sorted(folder.iterdir()):
                if file.is_symlink() or not file.is_file():
                    raise ValueError('unsafe legacy evidence')
                files[file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
        rows[folder.name] = {'canonical_terminal': (folder / 'run.finished.ndjson').exists(), 'files': files}
    return rows


def inventory(token, output):
    identifier(token)
    with locked():
        lease = read(LEASE)
        if not active(lease) or lease['token'] != token or read(CURRENT):
            raise ValueError('active matching lease and completed admitted run required')
        if command('docker', 'ps', '--filter', 'name=aiops-k6-', '--format', '{{.Names}}'):
            raise ValueError('generator still active')
        sender = subprocess.run(['systemctl', 'is-active', 'aiops-m2-sync.service'],
                                text=True, capture_output=True, timeout=10)
        if sender.returncode not in (0, 3) or sender.stdout.strip() not in ('inactive', 'failed'):
            raise ValueError('sender still active')
        with SCENARIO_LOCK.open('a') as scenario:
            fcntl.flock(scenario, fcntl.LOCK_EX | fcntl.LOCK_NB)
            before = inventory_rows(); after = inventory_rows()
        if before != after or not active(lease):
            raise ValueError('inventory changed or lease expired')
        data = {'token': token, 'deadline_utc': lease['deadline_utc'], 'runs': before,
                'inventory_sha256': hashlib.sha256(json.dumps(before, sort_keys=True,
                    separators=(',', ':')).encode()).hexdigest()}
        # Published outside the experimental root; refuse any reuse/overwrite.
        if output.resolve().is_relative_to(RUNS.resolve()) or output.exists() or output.is_symlink():
            raise ValueError('fresh non-evidence destination required')
        atomic(output, data, replace=False)
        return data


def release(token):
    identifier(token)
    with locked():
        lease, intent = read(LEASE), read(RELEASING)
        if lease and lease['token'] != token:
            return {'released': False}
        if not lease and (not intent or intent['token'] != token):
            return {'released': False}
        # Durable intent makes SIGKILL between opening admission and starting the
        # service recoverable by the independently retrying restoration unit.
        if not intent:
            atomic(RELEASING, lease)
        command('systemctl', 'disable', '--now', 'aiops-m2-sync.timer')
        LEASE.unlink(missing_ok=True); fsync_dir(STATE)
        atomic(RELEASING, {**(lease or intent), 'admission_open': True})
        command('systemctl', 'start', SERVICE)
        RELEASING.unlink(); fsync_dir(STATE)
        return {'released': True, 'normal_traffic': 'start_requested', 'active_run_never_stopped': True}


def status():
    with locked():
        lease = read(LEASE)
        return {'lease': lease, 'before_deadline': active(lease), 'current': read(CURRENT)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['request', 'admit', 'complete', 'inventory', 'release', 'status'])
    p.add_argument('--token'); p.add_argument('--deadline'); p.add_argument('--run-id')
    p.add_argument('--parent', type=int); p.add_argument('--output', type=Path)
    args = p.parse_args()
    if socket.gethostname().split('.')[0] != 'node2' or os.geteuid() != 0:
        raise ValueError('root on node2 only')
    if args.action == 'admit':
        raise SystemExit(admit(args.run_id, args.parent))
    if args.action == 'complete':
        complete(args.run_id, args.parent); return
    data = {'request': lambda: request(args.token, args.deadline),
            'inventory': lambda: inventory(args.token, args.output),
            'release': lambda: release(args.token), 'status': status}[args.action]()
    print(json.dumps(data, sort_keys=True))


if __name__ == '__main__':
    main()
