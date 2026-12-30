"""Opt-in, local-only, expiring HTTP 503 gate; never controls /metrics."""
import argparse
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time
from uuid import UUID

STATE = Path('/tmp/aiops-application-degradation')
MAX_SECONDS = 630


def enabled():
    return os.environ.get('AIOPS_ALLOW_DEGRADATION') == '1'


def boot():
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def read():
    path = STATE / 'gate.json'
    try:
        if STATE.is_symlink() or path.is_symlink():
            raise ValueError('unsafe gate path')
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd) as stream:
            s = os.fstat(stream.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_size > 2048:
                raise ValueError('unsafe gate file')
            value = json.load(stream)
        if (str(UUID(value['run_id'])) != value['run_id'] or value['version'] != 1
                or not all(type(value[k]) in (float, int) and math.isfinite(value[k])
                           for k in ('start', 'deadline'))
                or not 0 < value['deadline'] - value['start'] <= MAX_SECONDS):
            raise ValueError('invalid gate')
        return value
    except FileNotFoundError:
        return None


def active():
    # Invalid, expired, rebooted or disabled injection always restores HTTP service.
    # The supervisor independently rejects invalid/unknown state, never calls it success.
    if not enabled():
        return False
    try:
        value = read()
        return bool(value and value['boot'] == boot()
                    and value['start'] <= time.monotonic() < value['deadline'])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def status():
    return {'enabled': enabled(), 'active': active(), 'state': read()}


def control(action, run_id, seconds=0):
    if str(UUID(run_id)) != run_id or not enabled():
        raise ValueError('canonical UUID and explicitly enabled lab gate required')
    STATE.mkdir(mode=0o700, exist_ok=True)
    s = STATE.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077:
        raise ValueError('private gate directory required')
    # Serialize both direct manual executions and recovery under a local lock.
    import fcntl
    with (STATE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        value = read()
        if action == 'clear':
            if value and value['run_id'] != run_id:
                raise ValueError('foreign recovery refused')
            # A durable tombstone fences a delayed Docker exec arm from this run.
            fd, name = tempfile.mkstemp(dir=STATE)
            try:
                with os.fdopen(fd, 'w') as out:
                    json.dump({'run_id': run_id}, out); out.flush(); os.fsync(out.fileno())
                os.replace(name, STATE / 'cancelled.json')
            finally:
                Path(name).unlink(missing_ok=True)
            (STATE / 'gate.json').unlink(missing_ok=True)
        elif action == 'arm':
            if (type(seconds) is not int or not 1 <= seconds <= MAX_SECONDS or value
                    or (STATE / 'cancelled.json').exists() and
                    json.loads((STATE / 'cancelled.json').read_text())['run_id'] == run_id):
                raise ValueError('bounded duration and empty gate required; no rearm/retry')
            start = time.monotonic()
            value = {'version': 1, 'run_id': run_id, 'boot': boot(),
                     'start': start, 'deadline': start + seconds}
            fd, name = tempfile.mkstemp(dir=STATE)
            try:
                with os.fdopen(fd, 'w') as out:
                    json.dump(value, out); out.flush(); os.fsync(out.fileno())
                os.replace(name, STATE / 'gate.json')
            finally:
                Path(name).unlink(missing_ok=True)
        else:
            raise ValueError('unknown gate action')
        fd = os.open(STATE, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return status()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['status', 'arm', 'clear'])
    parser.add_argument('--run-id')
    parser.add_argument('--seconds', type=int, default=0)
    args = parser.parse_args()
    print(json.dumps(status() if args.action == 'status' else
                     control(args.action, args.run_id, args.seconds)))
