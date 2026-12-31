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

STATE = Path('/var/lib/aiops-traffic-maintenance')
RUNS = Path('/srv/aiops/data/runs')
LEASE = STATE / 'lease.json'
CURRENT = STATE / 'current.json'
RELEASING = STATE / 'releasing.json'
RECONCILED = STATE / 'reconciled.json'
ASSET = Path('/usr/local/share/aiops-traffic-maintenance')
PROC = Path('/proc')
BOOT = PROC / 'sys/kernel/random/boot_id'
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
        if lease or releasing and (not releasing.get('admission_open')
                or releasing.get('restoration_boot') != BOOT.read_text().strip()):
            return 75
        if read(CURRENT):
            raise ValueError('unreconciled admission; never overwrite')
        if command('docker', 'ps', '--filter', 'name=aiops-k6-', '--format', '{{.Names}}'):
            raise ValueError('existing generator: refuse overlapping manual admission')
        atomic(CURRENT, {'run_id': run_id, 'parent': parent, 'parent_start': process_start(parent),
                         'boot': BOOT.read_text().strip()})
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


def transport():
    # Use the exact existing #77 selector, including CF6C and metadata audit flags.
    try:
        from infra.ansible.files import m2_sync
        return m2_sync
    except ModuleNotFoundError:
        import importlib.util
        spec = importlib.util.spec_from_file_location('m2_transport', ASSET / 'm2_sync.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        return module


def consumer(folder):
    # No connection/import function is called. The isolated staged M2 module is
    # identical to the reviewed producer's consumer, not a handwritten validator.
    code = ("import sys,json;from dataclasses import asdict;"
            "sys.path.insert(0,sys.argv[1]);"
            "from data.datasets.ground_truth_worker import validate_complete_run;"
            "r=validate_complete_run(__import__('pathlib').Path(sys.argv[2]));"
            "assert r is not None;print(json.dumps(asdict(r),default=str,sort_keys=True))")
    return json.loads(command(str(ASSET / 'venv/bin/python'), '-IB', '-c', code, str(ASSET), str(folder)))


def hashes(folder):
    result = {}
    for file in sorted(folder.iterdir()):
        if file.is_symlink() or not file.is_file() or file.stat().st_nlink != 1:
            raise ValueError('unsafe evidence member')
        fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NOATIME)
        with os.fdopen(fd, 'rb') as stream:
            result[file.name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return result


def inventory_rows():
    if RUNS.is_symlink():
        raise ValueError('unsafe source root')
    rows = {}; selector = transport()
    with tempfile.TemporaryDirectory(dir=STATE) as temporary:
        batch = Path(temporary) / 'batch'; batch.mkdir()
        for folder in sorted(RUNS.iterdir()):
            try:
                identifier(folder.name)
            except ValueError:
                continue
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError('unsafe run directory')
            if not (folder / 'run.finished.ndjson').exists():
                if (folder / 'run.started.ndjson').exists():
                    raise ValueError('unfinished canonical run; no stable handoff')
                rows[folder.name] = {'classification': 'legacy', 'canonical_terminal': False,
                                     'transport_path': None, 'files': hashes(folder)}
                continue
            fd = os.open(folder, selector.DIRECTORY)
            try:
                try:
                    selector.capture(fd, folder.name, batch)
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError('M1 transport rejected metadata') from error
            finally:
                os.close(fd)
            audit = (batch / '.audit' / folder.name).is_dir()
            snapshot = batch / '.audit' / folder.name if audit else batch / folder.name
            row = {'classification': 'audit-only' if audit else 'importable',
                   'canonical_terminal': True,
                   'transport_path': ('.audit/' if audit else '') + folder.name,
                   'files': hashes(snapshot)}
            if not audit:
                row['m2_record'] = consumer(snapshot)  # Raises on ANY real M2 rejection.
            rows[folder.name] = row
    return rows


def inventory(token, output, reboot_review=False):
    identifier(token)
    with locked():
        lease = read(LEASE)
        if lease is None and reboot_review:
            # Release durably writes this intent before deleting lease.json.
            # After reboot it is the authoritative hold, even when admission
            # had already opened on the previous boot. Normal inventory must
            # never use a release intent as an active pilot lease.
            intent = read(RELEASING)
            if intent and intent['boot'] != BOOT.read_text().strip():
                lease = intent
        reviewing = bool(reboot_review and lease and lease['boot'] != BOOT.read_text().strip())
        if not lease or lease['token'] != token or read(CURRENT) or (not reviewing and not active(lease)):
            raise ValueError('active matching lease and completed admitted run required')
        if reviewing:
            sender_idle()
        if command('docker', 'ps', '--filter', 'name=aiops-k6-', '--format', '{{.Names}}'):
            raise ValueError('generator still active')
        sender = subprocess.run(['systemctl', 'is-active', 'aiops-m2-sync.service'],
                                text=True, capture_output=True, timeout=10)
        if sender.returncode not in (0, 3) or sender.stdout.strip() not in ('inactive', 'failed'):
            raise ValueError('sender still active')
        with SCENARIO_LOCK.open('a') as scenario:
            fcntl.flock(scenario, fcntl.LOCK_EX | fcntl.LOCK_NB)
            before = inventory_rows(); after = inventory_rows()
        if before != after or (not reviewing and not active(lease)):
            raise ValueError('inventory changed or lease expired')
        data = {'token': token, 'deadline_utc': lease['deadline_utc'], 'runs': before,
                'purpose': 'reboot_review_only' if reviewing else 'supervised_pilot',
                'boot': BOOT.read_text().strip(),
                'inventory_sha256': inventory_digest(before),
                'classifications': {kind: sorted(k for k,v in before.items() if v['classification']==kind)
                                    for kind in ('importable','audit-only','legacy')}}
        # Published outside the experimental root; refuse any reuse/overwrite.
        if output.resolve().is_relative_to(RUNS.resolve()) or output.exists() or output.is_symlink():
            raise ValueError('fresh non-evidence destination required')
        atomic(output, data, replace=False)
        return data


def process_start(pid):
    # PID reuse must never make a dead preparer's replacement look like its owner.
    text = (PROC / str(pid) / 'stat').read_text()
    return text.rsplit(')', 1)[1].split()[19]


def parent_alive(current):
    if current['boot'] != BOOT.read_text().strip():
        return False
    try:
        return process_start(current['parent']) == current['parent_start']
    except FileNotFoundError:
        return False


def recover_preparation_locked(current, own_parent=None):
    run_id = identifier(current['run_id']); folder = RUNS / run_id
    if own_parent is None:
        if parent_alive(current):
            raise ValueError('preparing parent is still alive; do not interrupt')
    elif (current['parent'] != own_parent or not parent_alive(current)):
        raise ValueError('foreign preparation cleanup')
    if folder.is_symlink() or (folder / 'run.started.ndjson').exists() or (folder / 'run.finished.ndjson').exists():
        raise ValueError('canonical or unsafe evidence requires explicit run recovery')
    if command('docker', 'ps', '--filter', 'name=aiops-k6-', '--format', '{{.Names}}'):
        raise ValueError('generator still active; preparation cannot be cleared')
    # Fail closed on any process with this UUID/path in its open references.
    for proc in PROC.iterdir():
        if not proc.name.isdigit() or int(proc.name) in (os.getpid(), own_parent):
            continue
        try:
            links = [proc / 'cwd', proc / 'root'] + list((proc / 'fd').iterdir())
            for link in links:
                try:
                    target = os.readlink(link)
                except FileNotFoundError:
                    continue
                if str(folder) in target:
                    raise ValueError('another process references preparation evidence')
            if run_id.encode() in (proc / 'cmdline').read_bytes():
                raise ValueError('another process references preparation UUID')
        except FileNotFoundError:
            continue
    before = hashes(folder) if folder.exists() else {}
    if folder.exists() and hashes(folder) != before:
        raise ValueError('preparation evidence is changing')
    receipt = STATE / ('preparation-recovery-' + run_id + '.json')
    data = {'run_id': run_id, 'admission': current, 'files': before,
            'reason': 'preparation_ended_without_canonical_start', 'no_terminal_created': True}
    if receipt.exists():
        if read(receipt) != data:
            raise ValueError('preparation recovery receipt differs')
    else:
        atomic(receipt, data, replace=False)
    CURRENT.unlink(); fsync_dir(STATE)
    return data


def recover_preparation(run_id, parent=None):
    with locked():
        current = read(CURRENT)
        if not current or current['run_id'] != identifier(run_id):
            raise ValueError('no matching admission')
        return recover_preparation_locked(current, parent)


def inventory_digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def sender_idle():
    for unit, wanted in [('aiops-m2-sync.timer', 'disabled'), ('aiops-m2-sync.service', None)]:
        fields = dict(l.split('=',1) for l in command('systemctl','show',unit,
            '-p','LoadState','-p','ActiveState','-p','UnitFileState').splitlines())
        if fields.get('LoadState') != 'loaded' or fields.get('ActiveState') != 'inactive' or (wanted and fields.get('UnitFileState') != wanted):
            raise ValueError('sender scheduling/service must be loaded, disabled and idle')


def reconcile_reboot(token, receipt):
    """Explicit M2 handoff, not automatic restoration or a renewed pilot lease."""
    with locked():
        lease = read(LEASE) or read(RELEASING)
        if not lease or lease['token'] != identifier(token) or read(CURRENT):
            raise ValueError('matching durable lease and reconciled admission required')
        sender_idle()
        data = read(receipt)
        now = datetime.now(timezone.utc)
        stamp = datetime.fromisoformat(data['observed_utc'].replace('Z','+00:00'))
        if (data['token'] != token or data['node2_boot'] != BOOT.read_text().strip()
                or not 0 <= (now-stamp).total_seconds() <= 120
                or not data['m2_approval_ref'].strip()
                or data['node0_importer_timer'] != {'ActiveState':'inactive','UnitFileState':'disabled'}
                or data['node0_importer_service'] != 'inactive'
                or data['generation']['state'] != 'complete'
                or str(UUID(data['generation']['sync_id'])) != data['generation']['sync_id']):
            raise ValueError('fresh M2 batch/generation and importer shutdown proof required')
        rows = inventory_rows()
        if (datetime.now(timezone.utc)-stamp).total_seconds() > 120:
            raise ValueError('M2 shutdown proof expired during source validation')
        if data['approved_source_inventory_sha256'] != inventory_digest(rows):
            raise ValueError('M2-approved frozen inventory differs')
        proof = {'token':token,'boot':BOOT.read_text().strip(),
                 'receipt_sha256':hashlib.sha256(receipt.read_bytes()).hexdigest(),
                 'inventory_sha256':inventory_digest(rows),'m2_approval_ref':data['m2_approval_ref']}
        atomic(RECONCILED,proof)
        return proof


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
        current_boot = BOOT.read_text().strip()
        restoring_current_boot = bool(intent and intent.get('admission_open')
                                      and intent.get('restoration_boot') == current_boot)
        if (lease or intent)['boot'] != current_boot and not restoring_current_boot:
            proof = read(RECONCILED)
            if (not proof or proof['token'] != token or proof['boot'] != current_boot
                    or proof['inventory_sha256'] != inventory_digest(inventory_rows())):
                raise ValueError('reboot: M2 batch and both schedules must be reconciled first')
        current = read(CURRENT)
        if current and not parent_alive(current):
            recover_preparation_locked(current)
        if not intent:
            atomic(RELEASING, lease)
        command('systemctl', 'disable', '--now', 'aiops-m2-sync.timer')
        LEASE.unlink(missing_ok=True); fsync_dir(STATE)
        atomic(RELEASING, {**(lease or intent), 'admission_open': True, 'restoration_boot': current_boot})
        command('systemctl', 'start', SERVICE)
        RELEASING.unlink(); fsync_dir(STATE)
        return {'released': True, 'normal_traffic': 'start_requested', 'active_run_never_stopped': True}


def status():
    with locked():
        lease = read(LEASE)
        return {'lease': lease, 'before_deadline': active(lease), 'current': read(CURRENT)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['request', 'admit', 'complete', 'inventory', 'release', 'status', 'recover-preparation', 'reconcile-reboot'])
    p.add_argument('--token'); p.add_argument('--deadline'); p.add_argument('--run-id')
    p.add_argument('--reboot-review', action='store_true'); p.add_argument('--m2-receipt', type=Path); p.add_argument('--parent', type=int); p.add_argument('--output', type=Path)
    args = p.parse_args()
    if socket.gethostname().split('.')[0] != 'node2' or os.geteuid() != 0:
        raise ValueError('root on node2 only')
    if args.action in ('admit','complete') and args.parent != os.getppid():
        raise ValueError('admission lifecycle must come from its own shell parent')
    if args.action == 'admit':
        raise SystemExit(admit(args.run_id, args.parent))
    if args.action == 'complete':
        complete(args.run_id, args.parent); return
    if args.action == 'recover-preparation':
        if args.parent is not None and args.parent != os.getppid():
            raise ValueError('cleanup must come from its own shell parent')
        print(json.dumps(recover_preparation(args.run_id,args.parent))); return
    data = {'reconcile-reboot': lambda: reconcile_reboot(args.token,args.m2_receipt), 'request': lambda: request(args.token, args.deadline),
            'inventory': lambda: inventory(args.token, args.output,args.reboot_review),
            'release': lambda: release(args.token), 'status': status}[args.action]()
    print(json.dumps(data, sort_keys=True))


if __name__ == '__main__':
    main()
