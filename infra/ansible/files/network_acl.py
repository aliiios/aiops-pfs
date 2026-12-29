"""Scoped M1 lab/core ACL transaction. No mutation in plan mode."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import subprocess
import time
import tempfile

STATE = Path('/var/lib/aiops-network-acl')
TABLE = 'aiops_m1'
HOSTS = {'node0': '10.10.1.1', 'node1': '10.10.1.2', 'node2': '10.10.1.3'}
HELPER = '/usr/local/lib/aiops_network_acl.py'


def run(*args, text=None):
    return subprocess.check_output(args, input=text, text=True, timeout=20)


def render(host, bridge=None, sync_uid=None):
    if host not in HOSTS:
        raise ValueError('unknown host')
    if sync_uid is not None and (host != 'node2' or type(sync_uid) is not int or sync_uid <= 0):
        raise ValueError('invalid dedicated sender UID')
    if host == 'node2' and not re.fullmatch(r'br-[0-9a-f]{12}', bridge or ''):
        raise ValueError('require inspected lab bridge')
    chains = {name: [] for name in ('input', 'output', 'forward')}
    # Replies are allowed, but never an existing lab-initiated ORIGINAL flow.
    reply = 'ct state established,related ct direction reply return'
    if host == 'node2':
        for name in ('output', 'forward'):
            chains[name].append(reply)
        if sync_uid is not None:
            chains['output'].append(f'ip daddr 10.10.1.1 tcp dport 22 meta skuid {sync_uid} return')
        for ip in ('10.10.1.1', '10.10.1.2'):
            chains['output'].append(f'ip daddr {ip} drop')
            # Before Docker MASQUERADE: containers cannot borrow the host exception.
            chains['forward'].append(f'ip daddr {ip} drop')
    else:
        chains['input'].append(reply)
        # Core cannot distinguish SNATed lab packets from host packets. Node2's
        # source guard is mandatory and must be deployed/verified first.
        if host == 'node0' and sync_uid is not None:
            raise ValueError('sender UID belongs only on node2')
        # SSH exception handled by a separately approved receiver rule below.
        chains['input'].append('ip saddr 10.10.1.3 drop')
        chains['forward'].append(reply)
        chains['forward'].append(
            f'ip saddr 10.10.1.3 ct original ip daddr {HOSTS[host]} drop')
    body = [f'table inet {TABLE} {{']
    for name, rules in chains.items():
        body += [f' chain {name} {{', f'  type filter hook {name} priority -10; policy accept;']
        body += ['  ' + rule for rule in rules]
        body += [' }']
    return '\n'.join(body + ['}', ''])


def policy(config):
    allowed = {'host', 'sync_exception_approved'}
    if set(config) != allowed or type(config['sync_exception_approved']) is not bool:
        raise ValueError('invalid policy keys')
    host = config['host']
    bridge = None
    uid = None
    if host == 'node2':
        network = json.loads(run('docker', 'network', 'inspect', 'aiops-s3_default'))[0]
        if network['Driver'] != 'bridge' or network.get('EnableIPv6') or network.get('Internal'):
            raise ValueError('unexpected lab network')
        bridge = network.get('Options', {}).get('com.docker.network.bridge.name') or 'br-' + network['Id'][:12]
        if not Path('/sys/class/net', bridge).is_dir():
            raise ValueError('missing lab bridge')
        if config['sync_exception_approved']:
            account = pwd.getpwnam('aiops-sync')
            if account.pw_shell != '/usr/sbin/nologin':
                raise ValueError('sender must be a dedicated non-login identity')
            uid = account.pw_uid
    result = render(host, bridge, uid)
    if host == 'node0' and config['sync_exception_approved']:
        result = result.replace('  ip saddr 10.10.1.3 drop',
                                '  ip saddr 10.10.1.3 tcp dport 22 return\n  ip saddr 10.10.1.3 drop')
        key = Path('/var/lib/aiops-ingest/.ssh/authorized_keys')
        expected = 'restrict,from="10.10.1.3",command="umask 027 && exec /usr/bin/rrsync -wo -no-del -munge /srv/aiops/m2/incoming" ssh-ed25519 '
        for path in (key, key.parent, key.parent.parent):
            if path.is_symlink() or path.stat().st_uid != 0 or path.stat().st_mode & 0o022:
                raise ValueError('receiver SSH policy is not root controlled')
        lines = [line for line in key.read_text().splitlines() if line and not line.startswith('#')]
        if len(lines) != 1 or not lines[0].startswith(expected):
            raise ValueError('restricted receiver SSH policy not verified')
    return result


def preflight(config):
    if run('hostname', '-s').strip() != config['host']:
        raise ValueError('host identity mismatch')
    run('mountpoint', '-q', '/srv/aiops')
    if not config['sync_exception_approved']:
        if config['host'] == 'node2' and run('systemctl', 'show', 'aiops-m2-sync.service', '--property=LoadState', '--value').strip() == 'loaded':
            raise ValueError('existing M2 sender requires approved exception')
        if config['host'] == 'node0':
            try:
                pwd.getpwnam('aiops-ingest')
            except KeyError:
                pass
            else:
                raise ValueError('existing receiver requires approved exception')
    addresses = json.loads(run('ip', '-j', 'address', 'show'))
    found = {a['local'] for i in addresses for a in i['addr_info']}
    if HOSTS[config['host']] not in found:
        raise ValueError('private IP missing')
    # Unknown IPv6 core identities are never guessed. Fail closed operationally
    # until a separately reviewed dual-stack policy exists or IPv6 is disabled.
    for item in addresses:
        if item['ifname'] != 'lo':
            disabled = Path('/proc/sys/net/ipv6/conf', item['ifname'], 'disable_ipv6')
            if not disabled.exists() or disabled.read_text().strip() != '1':
                raise ValueError('IPv6 active: reviewed dual-stack ACL required')
    run('iptables', '-w', '-S', 'DOCKER-USER')
    if config['host'] == 'node0':
        if run('systemctl', 'is-active', 'aiops-m2-pg-firewall.service').strip() != 'active':
            raise ValueError('M2 PostgreSQL firewall unavailable')
    return policy(config)


def snapshot():
    tables = json.loads(run('nft', '-j', 'list', 'tables'))['nftables']
    exists = any(t.get('table', {}).get('family') == 'inet' and
                 t.get('table', {}).get('name') == TABLE for t in tables)
    return run('nft', 'list', 'table', 'inet', TABLE) if exists else ''


def replace(current, desired):
    return (f'delete table inet {TABLE}\n' if current else '') + desired


def canonical(text):
    return re.sub(r'\s+', ' ', text).strip()



def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish_state(path, state):
    """Never truncate the recovery pointer; rename only a complete durable JSON."""
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', suffix='.tmp', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(state, stream, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def rollback(state):
    current = snapshot()
    run('nft', '-f', '-', text=replace(current, state['before']))
    run('systemctl', 'stop', state['unit'] + '.timer')
    (STATE / 'pending.json').unlink()
    sync_directory(STATE)


def transaction(action, config=None, token=None):
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if STATE.is_symlink() or STATE.stat().st_uid != 0 or STATE.stat().st_mode & 0o077:
        raise ValueError('unsafe state directory')
    with (STATE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if action == 'rollback' else fcntl.LOCK_NB))
        pending = STATE / 'pending.json'
        if action in ('rollback', 'confirm'):
            accepted = STATE / 'accepted.json'
            if accepted.exists():
                committed = json.loads(accepted.read_text())
                committed_token = committed.get('token')
                if isinstance(committed_token, str) and secrets.compare_digest(committed_token, token or ''):
                    # Recover an accepted rename interrupted before its directory
                    # fsync. Only after durability is ensured is rollback a no-op.
                    # This runs under the same lock as promotion and application.
                    sync_directory(STATE)
                    print('ALREADY CONFIRMED: no rule changes')
                    return
            state = json.loads(pending.read_text())
            if not secrets.compare_digest(state['token'], token or ''):
                raise ValueError('wrong transaction token')
            if action == 'rollback':
                rollback(state)
            else:
                if time.time() >= state['deadline']:
                    raise ValueError('confirmation deadline expired; rollback required')
                # Confirmation cannot bless drift or an obsolete rule generation.
                if canonical(snapshot()) != canonical(state['after']):
                    raise ValueError('runtime drift before confirmation')
                # Keep the rollback deadline armed until durable promotion.
                # Failed rename leaves pending intact; an interrupted accepted
                # rename is recognized/re-synced by the independent timer.
                os.replace(pending, accepted)
                sync_directory(STATE)
                run('systemctl', 'stop', state['unit'] + '.timer')
            return
        if pending.exists():
            raise ValueError('pending transaction: restore or confirm first')
        desired = preflight(config)
        before = snapshot()
        accepted = STATE / 'accepted.json'
        digest = hashlib.sha256(desired.encode()).hexdigest()
        if accepted.exists():
            prior = json.loads(accepted.read_text())
            if canonical(before) != canonical(prior['after']):
                raise ValueError('owned table drift')
            if prior['digest'] == digest:
                print('UNCHANGED')
                return
        elif before:
            raise ValueError('unmanaged table already exists')
        run('nft', '--check', '-f', '-', text=replace(before, desired))
        token = secrets.token_hex(16)
        state = {'before': before, 'after': '', 'digest': digest, 'token': token,
                 'unit': 'aiops-network-rollback-' + token, 'deadline': time.time() + 120}
        # Root-only durable state exists before arming a rollback deadline.
        publish_state(pending, state)
        try:
            run('systemd-run', '--unit=' + state['unit'], '--on-active=120s',
                '--timer-property=AccuracySec=1s', '/usr/bin/python3', '-IB', HELPER, 'rollback', '--token', token)
            run('nft', '-f', '-', text=replace(before, desired))
            state['after'] = snapshot()
            publish_state(pending, state)
        except BaseException:
            rollback(state)
            raise
        print('PENDING verification; confirm within 120 seconds with --token ' + token)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('plan', 'apply', 'rollback', 'confirm'))
    parser.add_argument('--config', type=Path)
    parser.add_argument('--token')
    args = parser.parse_args()
    config = json.loads(args.config.read_text()) if args.config else None
    if args.action == 'plan':
        desired = preflight(config)
        run('nft', '--check', '-f', '-', text=replace(snapshot(), desired))
        print(desired)
    else:
        if os.geteuid() != 0:
            raise ValueError('root required')
        transaction(args.action, config, args.token)


if __name__ == '__main__':
    main()
