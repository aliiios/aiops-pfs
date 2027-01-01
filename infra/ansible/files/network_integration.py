"""Two-node probe routing orchestration; the fault engine is M3's pinned controller.

No network changes happen at import. All mutations require explicit Ansible gates.
Role completion is separate from the immutable, controller-side M2 handoff.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import subprocess
import sys
import time
from urllib.parse import urlparse, urlencode
from uuid import UUID

if __name__ == '__main__':
    directory = Path(__file__).resolve().parent
    if directory != Path('/usr/local/share/aiops-network'):
        raise RuntimeError('run only the reviewed staged integration path')
    sys.path.insert(0, str(directory))

try:
    from infra.ansible.files import healthy_host as guard, prometheus_deploy as prom
except ModuleNotFoundError:
    import healthy_host as guard
    import prometheus_deploy as prom

STATE = Path('/var/lib/aiops-network-integration')
RUNS = Path('/srv/aiops/data/network-runs')
CODE = Path('/usr/local/share/aiops-network')
PRIVATE = Path('/var/lib/aiops-network-proxy')
TABLE = 'aiops_network_proxy'
DIRECT = 'http://10.10.1.3:8081/health'
PROXY = 'http://10.10.1.3:18081/health'
USER = 'aiops-network'
PROFILES = {'pilot': (60, 60, 60), 'scientific': (600, 600, 600)}


def utc():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(*argv, timeout=90, check=True, data=None):
    result = subprocess.run([str(a) for a in argv], input=data, text=True,
                            capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError('command failed: ' + str(argv[0]))
    return result.stdout.strip()


@contextmanager
def locked(path, wait=0):
    with path.open('a') as stream:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise RuntimeError('competing owner holds lock')
                time.sleep(.2)
        yield


def checked(config):
    if str(UUID(config['run_id'])) != config['run_id'] or config['profile'] not in PROFILES:
        raise ValueError('invalid UUID/profile')
    if (config['source_ip'] != '10.10.1.1' or config['delay_ms'] != 250
            or not config['coordination_ref'].strip()
            or config['phases'] != list(PROFILES[config['profile']])):
        raise ValueError('unreviewed endpoint/profile/coordination')
    return config


def config_for(run_id):
    if str(UUID(run_id)) != run_id:
        raise ValueError('canonical UUID required')
    path = STATE / run_id / 'config.json'
    if path.is_symlink():
        raise ValueError('unsafe configuration')
    return checked(json.loads(path.read_text()))


def paths(config):
    return RUNS / config['run_id'], PRIVATE / config['run_id']


def name(config, kind):
    return 'aiops-network-experiment-' + config['run_id'] + '-' + kind


def unit(config, kind):
    return name(config, kind) + '.service'


def properties(service):
    return dict(line.split('=', 1) for line in run('systemctl', 'show', service,
                '--property=Id,MainPID,ActiveState,SubState').splitlines() if '=' in line)


def assert_role(config, role):
    if config.get('role') != role or run('hostname', '-s') != {'core':'node0','lab':'node2'}[role]:
        raise RuntimeError('wrong role/host')


def own_supervisor(config, role):
    assert_role(config, role)
    state = properties(unit(config, role))
    if state.get('Id') != unit(config, role) or state.get('MainPID') != str(os.getpid()):
        raise RuntimeError('requires bounded supervised unit')


def conflicts(config):
    current_host = guard.host_identity()
    if config.get('initial_host_identity') is not None and current_host != config['initial_host_identity']:
        raise RuntimeError('boot/storage identity changed')
    own = {unit(config, k) for k in ('lab', 'core', 'controller', 'lab-recover', 'core-recover')}
    own |= {name(config, k) + '.timer' for k in ('lab-recover', 'core-recover')}
    findings = [f for f in guard.conflicts(sum(config['phases']) + 240)
                if not (f['surface'] == 'systemd' and f.get('unit') in own)]
    for path in STATE.iterdir():
        if path.is_dir() and path.name != config['run_id'] and not (path / 'final.json').exists():
            findings.append({'surface': 'network_pending', 'run_id': path.name})
    if findings:
        # Keep the exact finding before cleanup publishes immutable role evidence.
        # Do not copy process arguments or unit descriptions into diagnostics.
        message = ('fault/maintenance/legacy conflict; never bypass admission: '
                   + json.dumps(findings, sort_keys=True))
        root, _ = paths(config)
        if root.is_dir() and not (root / 'role-final.json').exists():
            try:
                event(config, event='admission_blocked', findings=findings,
                      horizon_s=sum(config['phases']) + 240)
            except OSError as exc:
                raise RuntimeError(message + '; conflict evidence write failed') from exc
        raise RuntimeError(message)


def verify_sources(config):
    for relative, expected in config['source_sha256'].items():
        if sha(CODE / relative) != expected:
            raise RuntimeError('staged dependency drift')
    if not callable(getattr(guard, 'timer_remaining', None)):
        raise RuntimeError('requires reviewed PR #109 guard')


def identity(role):
    containers = ['aiops-s1-prometheus-1', 'aiops-s1-blackbox-1', 'aiops-m2-s1-etl-1',
                  'aiops-m2-s1-postgres-1'] if role == 'core' else [
                  'aiops-s3-lab-api-1', 'aiops-exporters-node-exporter-1', 'aiops-exporters-cadvisor-1']
    result = {}
    for container in containers:
        data = json.loads(run('docker', 'inspect', '--format',
                          '{"id":{{json .Id}},"started":{{json .State.StartedAt}},'
                          '"restarts":{{json .RestartCount}},"running":{{json .State.Running}}}', container))
        if not data['running']:
            raise RuntimeError('required normal service down')
        result[container] = data
    if role == 'lab' and run('systemctl', 'is-active', 'aiops-traffic.service') != 'active':
        raise RuntimeError('normal traffic not active')
    return result


def controller(config, operation, *arguments):
    _, private = paths(config)
    result = json.loads(run('runuser', '-u', USER, '--', '/usr/bin/python3', '-EsB', '-m',
        'lab.scenarios.network.control', '--socket', private / 'control.sock',
        '--run-id', config['run_id'], operation, *arguments, timeout=8))
    if not result.get('ok') or result.get('run_id') != config['run_id']:
        raise RuntimeError('M3 controller rejected command')
    return result


def controller_ready(config):
    try:
        state = controller(config, 'status')
        return state['phase'] == 'baseline' and state['delay_ms'] == 0
    except (OSError, RuntimeError, ValueError, KeyError):
        return False  # Bounded startup retry only; phase-command failures still abort.


def nft_policy():
    # Host INPUT only: no changes to SSH, forwarding, PostgreSQL or core ACLs.
    return ('table inet ' + TABLE + ' {\n chain input {\n'
            ' type filter hook input priority -10; policy accept;\n'
            ' ip daddr 10.10.1.3 tcp dport 18081 ip saddr != 10.10.1.1 drop\n }\n}\n')


def nft_current():
    text = run('nft', '-j', 'list', 'tables')
    if not any(t.get('table', {}).get('name') == TABLE for t in json.loads(text)['nftables']):
        return None
    return run('nft', '-y', '-s', 'list', 'table', 'inet', TABLE)


def normalized_nft(text):
    return re.sub(r'[\s;]+', '', text)


def route_text(text):
    marker = '      - source_labels: [__param_target]\n        target_label: instance\n'
    if text.count(marker) != 1 or PROXY in text:
        raise ValueError('unreviewed original relabel layout')
    return text.replace(marker, marker +
        '\n      - source_labels: [target_id]\n        regex: s3[.]lab-api\n'
        '        target_label: __param_target\n        replacement: ' + PROXY + '\n', 1)


def target_probe(expected, after):
    targets = [t for t in prom.targets() if t['labels'].get('job') == 'blackbox'
               and t['labels'].get('target_id') == 's3.lab-api']
    if len(targets) != 1:
        return False
    t = targets[0]
    stamp = datetime.fromisoformat(t['lastScrape'].replace('Z', '+00:00')).timestamp()
    from urllib.parse import parse_qs
    if not (t['labels']['instance'] == DIRECT and t['health'] == 'up' and not t.get('lastError')
            and parse_qs(urlparse(t['scrapeUrl']).query).get('target') == [expected]
            and after < stamp <= time.time() and time.time() - stamp < 60):
        return False
    # Exporter UP alone does not prove the probed HTTP endpoint is healthy.
    data = prom.api('query?' + urlencode({'query': 'probe_success{job="blackbox",target_id="s3.lab-api"}[60s]'}))
    if data['resultType'] != 'matrix' or len(data['result']) != 1 or not data['result'][0].get('values'):
        return False
    sampled_at, value = data['result'][0]['values'][-1]
    return after < float(sampled_at) <= time.time() and time.time()-float(sampled_at) < 60 and float(value) == 1


def event(config, **record):
    guard.append(paths(config)[0] / 'timeline.ndjson', {'utc': utc(), **record})


def prepare(config, role):
    checked(config)
    expected_host = {'core': 'node0', 'lab': 'node2'}[role]
    if run('hostname', '-s') != expected_host:
        raise RuntimeError('wrong target host')
    if not os.path.ismount('/srv/aiops'):
        raise RuntimeError('dedicated storage missing')
    verify_sources(config)
    conflicts(config)
    guard.host_identity()
    record = STATE / config['run_id']
    record.mkdir(mode=0o700)  # Refuse existing UUIDs; never overwrite partial evidence.
    root, _ = paths(config)
    root.mkdir(mode=0o700)
    config = {**config, 'role': role, 'initial_identity': identity(role),
              'initial_host_identity': guard.host_identity()}
    guard.atomic(record / 'config.json', config)
    guard.atomic(root / 'config.json', config)
    guard.atomic(record / 'prepared.json', {'utc': utc(), 'role': role})


def submitted(config, role):
    assert_role(config, role)
    if published(config):
        raise RuntimeError('completed UUID cannot be resubmitted')
    admission = STATE / config['run_id'] / ('submitted-' + role)
    admission.mkdir(mode=0o700)  # Exclusive: reject overlapping direct submissions.
    guard.atomic(admission / 'intent.json', {'run_id': config['run_id'], 'utc': utc()})
    total = sum(config['phases'])
    helper = CODE / 'network_integration.py'
    # Arm independent recovery BEFORE any controller/firewall/routing mutation.
    run('systemd-run', '--unit=' + name(config, role + '-recover'), '--on-active=' + str(total + (600 if role == 'lab' else 360)),
        '--timer-property=AccuracySec=1s', '/usr/bin/python3', '-IB', helper,
        'recover-' + role, '--run-id', config['run_id'])
    run('systemd-run', '--no-block', '--collect', '--unit=' + name(config, role),
        '--property=Type=exec', '--property=RuntimeMaxSec=' + str(total + (540 if role == 'lab' else 300)),
        '--property=TimeoutStopSec=45', '--property=KillMode=control-group',
        '--property=CPUQuota=20%', '--property=MemoryMax=256M', '--property=UMask=0077',
        '--property=ExecStopPost=/usr/bin/python3 -IB ' + str(helper) + ' recover-' + role +
        ' --run-id ' + config['run_id'], '/usr/bin/python3', '-IB', helper,
        'run-' + role, '--run-id', config['run_id'])


def published(config):
    state = STATE / config['run_id']
    terminal = paths(config)[0] / 'role-final.json'
    if terminal.exists():
        receipt = json.loads(terminal.read_text())
        if receipt['run_id'] != config['run_id'] or receipt['role'] != config['role']:
            raise RuntimeError('terminal identity mismatch')
        if not (state / 'final.json').exists():
            guard.atomic(state / 'final.json', receipt)
        return True
    return False


def final_role(config, success, proof):
    state = STATE / config['run_id']
    root, _ = paths(config)
    if published(config):
        return
    receipt = {'run_id': config['run_id'], 'role': config['role'], 'end_utc': utc(),
               'success': success, 'proof': proof,
               'files_sha256': {p.name: sha(p) for p in root.iterdir() if p.is_file()}}
    guard.atomic(root / 'role-final.json', receipt)
    guard.atomic(state / 'final.json', receipt)
    run('systemctl', 'stop', name(config, config['role'] + '-recover') + '.timer', check=False)


def lab_cleanup(config, success=False):
    state = STATE / config['run_id']
    root, private = paths(config)
    if published(config):
        return
    try:
        controller(config, 'cancel')
        controller(config, 'stop')
    except (OSError, RuntimeError, ValueError, KeyError):
        pass  # An independent recovery can still stop a broken/missing controller.
    run('systemctl', 'stop', unit(config, 'controller'), timeout=20, check=False)
    props = properties(unit(config, 'controller'))
    if props.get('ActiveState') not in ('inactive', 'failed') or props.get('MainPID', '0') != '0':
        raise RuntimeError('controller shutdown unverified')
    listener = run('ss', '-Hln', 'sport = :18081')
    if listener:
        raise RuntimeError('proxy listener still present')
    journal = private / 'controller.ndjson'
    journal_ok = False
    if journal.exists():
        shutil.copyfile(journal, root / 'controller.ndjson')
        try:
            last = json.loads(journal.read_text().splitlines()[-1])
            journal_ok = last['run_id'] == config['run_id'] and last['event'] == 'controller_stopped' and last['state']['delay_ms'] == 0
        except (IndexError, ValueError, KeyError):
            pass
    success = success and journal_ok
    policy = state / 'firewall.json'
    current = nft_current()
    if current is not None:
        if not policy.exists() or normalized_nft(current) != json.loads(policy.read_text())['policy']:
            raise RuntimeError('firewall drift; refuse unrelated removal')
        run('nft', 'delete', 'table', 'inet', TABLE)
    if nft_current() is not None:
        raise RuntimeError('scoped firewall not removed')
    if identity('lab') != config['initial_identity']:
        raise RuntimeError('normal lab service identity changed')
    event(config, event='lab_cleanup_verified')
    final_role(config, success, {'controller_stopped': True, 'proxy_listener_absent': True,
                               'scoped_acl_removed': True, 'normal_identity_unchanged': True})


def lab_run(config):
    own_supervisor(config, 'lab')
    total = sum(config['phases'])
    root, private = paths(config)
    with locked(guard.LOCK):
        success = False
        try:
            verify_sources(config)
            conflicts(config)
            if nft_current() is not None or run('ss', '-Hln', 'sport = :18081'):
                raise RuntimeError('proxy port or owned ACL already in use')
            private.mkdir(mode=0o700)
            account = pwd.getpwnam(USER)
            os.chown(private, account.pw_uid, account.pw_gid)
            run('nft', '--check', '-f', '-', data=nft_policy())
            guard.atomic(STATE / config['run_id'] / 'firewall.json',
                         {'policy': normalized_nft(nft_policy())})
            run('nft', '-f', '-', data=nft_policy())
            if normalized_nft(nft_current()) != normalized_nft(nft_policy()):
                raise RuntimeError('installed ACL differs from reviewed policy')
            run('systemd-run', '--no-block', '--collect', '--unit=' + name(config, 'controller'),
                '--property=User=' + USER, '--property=Group=' + USER,
                '--property=WorkingDirectory=' + str(CODE), '--property=UMask=0077',
                '--property=NoNewPrivileges=yes', '--property=ProtectSystem=strict',
                '--property=ProtectHome=yes', '--property=PrivateTmp=yes',
                '--property=ReadWritePaths=' + str(private), '--property=CapabilityBoundingSet=',
                '--property=CPUQuota=10%', '--property=MemoryMax=128M',
                '--property=TasksMax=24', '--property=TimeoutStopSec=10',
                '--property=RuntimeMaxSec=' + str(total + 600),
                '/usr/bin/python3', '-EsB', '-m', 'lab.scenarios.network.control',
                '--socket', private / 'control.sock', '--run-id', config['run_id'],
                'start', '--journal', private / 'controller.ndjson', '--session-s', str(total + 600))
            prom.wait_for(lambda: controller_ready(config))
            guard.atomic(STATE / config['run_id'] / 'ready.json', {'run_id': config['run_id'], 'utc': utc()})
            end = time.monotonic() + 120
            go = STATE / config['run_id'] / 'go.json'
            while not go.exists():
                if time.monotonic() > end:
                    raise RuntimeError('routing activation barrier timed out')
                time.sleep(.5)
            receipt = json.loads(go.read_text())
            age = time.time() - datetime.fromisoformat(receipt['utc'].replace('Z', '+00:00')).timestamp()
            if receipt['run_id'] != config['run_id'] or not 0 <= age < 30:
                raise RuntimeError('stale/wrong routing activation')
            start = utc()
            guard.atomic(root / 'run.started.ndjson', {'run_id': config['run_id'], 'target_id': 's3.lab-api',
                         'scenario': 'network_degradation', 'start_utc': start, 'status': 'running',
                         'config_hash': sha(root / 'config.json'), 'expected_symptoms': ['latency_increase']})
            for phase, duration in zip(('baseline', 'fault', 'recovery'), config['phases']):
                if phase == 'fault':
                    answer = controller(config, 'arm', '--delay-ms', '250', '--duration-s', str(duration))
                    event(config, event='controller_arm_ack', state=answer)
                    if answer['phase'] != 'fault' or answer['delay_ms'] != 250:
                        raise RuntimeError('fault arm not acknowledged')
                end = time.monotonic() + duration
                event(config, event='phase_start', phase=phase)
                while time.monotonic() < end:
                    conflicts(config)
                    answer = controller(config, 'status')
                    if answer['phase'] != phase and not (phase == 'fault' and answer['phase'] == 'recovery' and end-time.monotonic() < 2):
                        raise RuntimeError('controller phase disagreement')
                    time.sleep(min(5, max(0, end-time.monotonic())))
                event(config, event='phase_end', phase=phase)
            if controller(config, 'status')['delay_ms'] != 0:
                raise RuntimeError('fault did not automatically expire')
            event(config, event='fault_expiry_verified')
            # Keep the zero-delay proxy alive while node0 restores and verifies the original path.
            end = time.monotonic() + 180
            while time.monotonic() < end:
                conflicts(config)
                if controller(config, 'status')['delay_ms'] != 0:
                    raise RuntimeError('recovery delay nonzero')
                time.sleep(min(5, max(0, end-time.monotonic())))
            success = True
        finally:
            lab_cleanup(config, success)


def core_snapshot(config):
    root = STATE / config['run_id'] / 'snapshot'
    root.mkdir(mode=0o700)
    shutil.copytree(prom.LIVE / prom.PROM, root / prom.PROM)
    for path in (prom.COMPOSE, prom.BLACKBOX):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(prom.LIVE / path, root / path)
    if prom.manifest(root) != config['baseline_sha256']:
        raise RuntimeError('monitoring configuration drift')
    prom.validate(root)
    guard.atomic(root / 'manifest.json', prom.manifest(root))
    for path in root.rglob('*'):
        if path.is_file():
            with path.open('rb') as stream:os.fsync(stream.fileno())
    return root


def core_restore(config, success=False):
    state = STATE / config['run_id']
    if published(config):
        return
    snapshot = state / 'snapshot'
    pending = state / 'routing-pending.json'
    if pending.exists():
        ticket = json.loads(pending.read_text())
        prom.verify_snapshot(snapshot)
        now = prom.manifest(prom.LIVE)
        if now not in (ticket['baseline_sha256'], ticket['candidate_sha256']):
            raise RuntimeError('unrelated monitoring drift; snapshot retained for manual recovery')
        previous = prom.healthy_scrapes()
        prom.activate(snapshot, ticket['container'], True, previous)
        loaded_at = prom.reload_metrics()[1]
        prom.wait_for(lambda: target_probe(DIRECT, loaded_at))
        if identity('core') != config['initial_identity']:
            raise RuntimeError('core container/TSDB identity changed')
        event(config, event='original_probe_restored', fresh_original_probe=True)
        final_role(config, success, {'original_probe_fresh': True, 'baseline_sha256': prom.manifest(prom.LIVE),
                                    'normal_identity_unchanged': True})
        pending.unlink()
    else:
        # No activation was attempted; never publish a successful experiment.
        final_role(config, False, {'activation_not_started': True})


def core_run(config):
    own_supervisor(config, 'core')
    total = sum(config['phases'])
    with locked(guard.LOCK), locked(prom.BACKUPS / '.lock'):
        success = False
        try:
            verify_sources(config)
            conflicts(config)
            if (prom.BACKUPS / 'pending').exists() or not prom.layout_ok(True) or prom.api('alerts')['alerts']:
                raise RuntimeError('monitoring unhealthy/pending deployment')
            snapshot = core_snapshot(config)
            candidate = STATE / config['run_id'] / 'candidate'
            shutil.copytree(snapshot, candidate)
            path = candidate / prom.PROM / prom.CONFIG
            guard.atomic_text(path, route_text(path.read_text()))
            path.chmod(0o644)
            # The snapshot manifest applies to snapshot only, not the modified candidate.
            prom.validate(candidate)
            container = prom.compose(prom.LIVE, 'ps', '--all', '--quiet', 'prometheus')
            image = json.loads(prom.compose(prom.LIVE, 'config', '--format', 'json'))['services']['prometheus']['image']
            prom.check_container(container, image)
            guard.atomic(STATE / config['run_id'] / 'routing-pending.json',
                         {'container': container, 'baseline_sha256': prom.manifest(snapshot),
                          'candidate_sha256': prom.manifest(candidate)})
            previous = prom.healthy_scrapes()
            prom.activate(candidate, container, True, previous)
            loaded_at = prom.reload_metrics()[1]
            prom.wait_for(lambda: target_probe(PROXY, loaded_at))
            activated = utc()
            guard.atomic(STATE / config['run_id'] / 'ready.json', {'run_id': config['run_id'], 'utc': activated})
            event(config, event='proxy_routing_active')
            end = time.monotonic() + total + 60
            while time.monotonic() < end:
                conflicts(config)
                if not prom.layout_ok(True) or not target_probe(PROXY, time.time() - 60) or not prom.etl_scrape_fresh(time.time() - 60):
                    raise RuntimeError('monitoring/proxy/ETL health lost')
                query = '{__name__=~"aiops:(latency_ms|availability)",target_id="s3.lab-api"}[60s]'
                samples = prom.api('query?' + urlencode({'query': query}))
                if (samples['resultType'] != 'matrix' or len(samples['result']) != 2
                        or {v['metric']['__name__'] for v in samples['result']} != {'aiops:latency_ms','aiops:availability'}
                        or any(not v.get('values') or time.time()-float(v['values'][-1][0]) > 60
                               or not math.isfinite(float(v['values'][-1][1])) for v in samples['result'])):
                    raise RuntimeError('canonical latency/availability evidence missing')
                guard.append(paths(config)[0] / 'monitoring.ndjson',
                             {'utc': utc(), 'targets': prom.targets(), 'rules_healthy': True,
                              'query': query, 'canonical_recording_samples': samples['result']})
                time.sleep(min(5, max(0, end-time.monotonic())))
            success = True
        finally:
            core_restore(config, success)


def recover(config, role):
    assert_role(config, role)
    if published(config):
        return
    # Independent deadline/ExecStopPost; only kill the exact UUID-owned supervisor.
    main = properties(unit(config, role)).get('MainPID', '0')
    if main not in ('0', str(os.getpid())):
        run('systemctl', 'kill', '--kill-whom=main', '--signal=SIGKILL', unit(config, role), check=False)
    with locked(guard.LOCK, wait=30):
        if role == 'core':
            with locked(prom.BACKUPS / '.lock', wait=30):core_restore(config)
        else:lab_cleanup(config)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'submit', 'run-lab', 'run-core', 'recover-lab', 'recover-core'])
    parser.add_argument('--role', choices=['core', 'lab'])
    parser.add_argument('--config', type=Path)
    parser.add_argument('--run-id')
    args = parser.parse_args()
    os.chdir(CODE)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: (_ for _ in ()).throw(InterruptedError('interrupted')))
    if args.action == 'prepare':
        prepare(checked(json.loads(args.config.read_text())), args.role)
        return
    config = config_for(args.run_id)
    if args.action == 'submit':submitted(config, args.role)
    elif args.action.startswith('recover-'):recover(config, args.action[8:])
    elif args.action == 'run-lab':lab_run(config)
    else:core_run(config)


if __name__ == '__main__':
    main()
