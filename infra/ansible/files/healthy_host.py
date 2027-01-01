"""Passive host evidence collection and explicit controller-side M2 handoff."""
import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import shlex
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from uuid import UUID

ROOT = Path('/srv/aiops/data/host-runs')
LOCK = Path('/run/lock/aiops-lab-scenario.lock')
ASSET = Path('/usr/local/share/aiops-host/host-profile.json')
CGROUP = Path('/sys/fs/cgroup')
PROC = Path('/proc')
RUNS = Path('/srv/aiops/data/runs')
SHUTDOWN_WAITER = Path('/usr/share/unattended-upgrades/unattended-upgrade-shutdown')
CRON_DIRS = (Path('/etc/cron.d'), Path('/var/spool/cron/crontabs'))
CRONTAB = Path('/etc/crontab')
METRICS = ('cpu_pct','ram_pct','disk_pct','net_rx_Bps','net_tx_Bps','net_err_ps','uptime_s')
HOSTS = {'s1.host':('node0','10.10.1.1'), 's2.host':('node1','10.10.1.2'), 's3.host':('node2','10.10.1.3')}
CONFLICT = re.compile(r'(cpu.pressure|ram.pressure|disk.saturation|container.failure|network.degradation|'
                      r'aiops.*experiment|aiops.*recovery|deploy.lab|network.acl.*apply|'
                      r'apt.daily|unattended.upgrade|fstrim|maintenance|\breboot\b|\bshutdown\b|\bpoweroff\b|pg_restore|pg_ctl|docker (?:compose.*(?:up|down|restart)|restart|stop|kill))', re.I)
PENDING = ('/run/aiops-traffic-maintenance/lease.json', '/run/aiops-traffic-maintenance/releasing.json',
           '/var/lib/aiops-traffic-maintenance/lease.json', '/var/lib/aiops-traffic-maintenance/releasing.json',
           '/var/lib/aiops-disk-scenario/pending.json', '/var/lib/aiops-lab-release/pending.json',
           '/srv/aiops/backup/prometheus/pending')


def utc():
    return datetime.now(timezone.utc).isoformat().replace('+00:00','Z')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_text(path, text):
    fd,name=tempfile.mkstemp(prefix='.'+path.name+'-',dir=path.parent)
    temporary=Path(name)
    try:
        with os.fdopen(fd,'w') as out:
            out.write(text);out.flush();os.fsync(out.fileno())
        os.replace(temporary,path)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:temporary.unlink(missing_ok=True)


def atomic(path, data):
    atomic_text(path,json.dumps(data,sort_keys=True)+'\n')


def append(path, data):
    with path.open('a') as out:
        out.write(json.dumps(data,sort_keys=True)+'\n');out.flush();os.fsync(out.fileno())


def command(*args):
    return subprocess.check_output(args,text=True,timeout=8,
                                   env={**os.environ,'LC_ALL':'C'}).strip()


def unit_properties(unit):
    text = command('systemctl', 'show', unit,
                   '--property=Id,LoadState,ActiveState,SubState,MainPID,ControlGroup,TasksCurrent,Triggers')
    fields = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    if (fields.get('Id') != unit or not fields.get('LoadState')
            or not fields.get('ActiveState') or not fields.get('SubState')):
        raise ValueError('unknown unit state')
    return fields


def conflict_name(unit):
    # systemd escapes '-' in instance/slice names; never inspect Description.
    name = re.sub(r'\\x([0-9a-fA-F]{2})', lambda m: chr(int(m[1], 16)), unit)
    return bool(CONFLICT.search(name))


def cgroup_empty(fields):
    group = fields['ControlGroup']
    if not group:
        return fields.get('MainPID') == '0'
    if fields.get('MainPID', '0') != '0':
        return False
    if not group.startswith('/') or '..' in Path(group).parts:
        raise ValueError('unsafe cgroup identity')
    root = CGROUP.resolve(strict=True)
    path = (root / group.lstrip('/')).resolve(strict=True)
    if not group.startswith('/') or path == root or not path.is_relative_to(root):
        raise ValueError('unsafe cgroup identity')
    events = dict(line.split() for line in (path / 'cgroup.events').read_text().splitlines())
    return (events.get('populated') == '0' and not (path / 'cgroup.procs').read_text().strip()
            and fields.get('TasksCurrent') == '0')


def idle_shutdown_waiter(pid, argv):
    script = SHUTDOWN_WAITER
    if (len(argv) != 3 or argv[1:] != [str(script), '--wait-for-signal']
            or argv[0] != '/usr/bin/python3'):
        return False
    fields = unit_properties('unattended-upgrades.service')
    if (fields['ActiveState'] != 'active' or fields['SubState'] != 'running'
            or fields.get('MainPID') != str(pid)):
        return False
    proc = PROC / str(pid)
    if (proc.stat().st_uid != 0 or (proc / 'exe').resolve(strict=True)
            != Path('/usr/bin/python3').resolve(strict=True)):
        return False
    info = script.stat()
    if info.st_uid != 0 or info.st_mode & 0o022:
        return False
    root = CGROUP.resolve(strict=True)
    group = fields.get('ControlGroup', '')
    path = (root / group.lstrip('/')).resolve(strict=True)
    if not group.startswith('/') or path == root or not path.is_relative_to(root):
        return False
    # The exact supervised waiter may have threads, but no other processes.
    return (path / 'cgroup.procs').read_text().split() == [str(pid)]


def timer_remaining(unit):
    # Read numeric D-Bus microseconds: no locale/timezone or human-timespan parsing.
    obj = shlex.split(command('busctl', '--system', 'call', 'org.freedesktop.systemd1',
                             '/org/freedesktop/systemd1', 'org.freedesktop.systemd1.Manager',
                             'GetUnit', 's', unit))
    if len(obj) != 2 or obj[0] != 'o' or not obj[1].startswith('/org/freedesktop/systemd1/unit/'):
        raise ValueError('unknown timer object')
    lines = command('busctl', '--system', 'get-property', 'org.freedesktop.systemd1', obj[1],
                    'org.freedesktop.systemd1.Timer',
                    'NextElapseUSecRealtime', 'NextElapseUSecMonotonic').splitlines()
    if len(lines) != 2:
        raise ValueError('missing timer clocks')
    deadlines = []
    for line, now in zip(lines, (time.time(), time.clock_gettime(time.CLOCK_MONOTONIC))):
        parts = line.split()
        if len(parts) != 2 or parts[0] != 't' or not parts[1].isdigit():
            raise ValueError('invalid timer clock')
        value = int(parts[1])
        if not 0 <= value <= 2**64 - 1:
            raise ValueError('invalid timer range')
        if value not in (0, 2**64 - 1):
            deadlines.append(value / 1_000_000 - now)
    if not deadlines:
        raise ValueError('timer deadline unknown')
    return min(deadlines)


def systemd_conflicts(horizon_s):
    findings = []
    for line in command('systemctl', 'list-units', '--all', '--no-legend', '--plain', '--no-pager').splitlines():
        parts = line.split()
        if len(parts) < 4:
            raise ValueError('unparseable unit inventory')
        unit, loaded, active, sub = parts[:4]
        relevant = conflict_name(unit)
        if not relevant and not (unit.endswith('.timer') and active not in ('inactive', 'failed')):
            continue
        try:
            fields = unit_properties(unit)
            if (loaded != fields['LoadState'] or loaded not in ('loaded', 'not-found')
                    or (loaded != 'loaded' and (active, sub) != ('inactive', 'dead'))):
                raise ValueError('unit load state uncertain')
            if unit.endswith('.timer'):
                triggers = fields.get('Triggers', '').split()
                if not triggers:
                    raise ValueError('timer trigger unknown')
                relevant = relevant or any(conflict_name(t) for t in triggers)
                if not relevant:
                    # Ordinary timers may fire between list-units and show.
                    # Classify their verified identity/triggers before comparing
                    # volatile states; known/hidden conflicts still fail closed.
                    continue
            if (active, sub) != (fields['ActiveState'], fields['SubState']):
                raise ValueError('unit state changed during inspection')
            if active in ('inactive', 'failed'):
                if unit.endswith('.target') and sub == 'dead':
                    continue  # Targets have no processes/cgroup; queued jobs are checked below.
                if unit.endswith('.timer') and sub == 'dead':
                    if not triggers:
                        raise ValueError('timer trigger unknown')
                    if all((state := unit_properties(t))['ActiveState'] in ('inactive', 'failed')
                           and cgroup_empty(state) for t in triggers):
                        continue
                elif cgroup_empty(fields):
                    continue
            if unit.endswith('.slice') and active == 'active' and fields.get('ControlGroup') and cgroup_empty(fields):
                continue
            if unit == 'unattended-upgrades.service':
                pid = int(fields.get('MainPID', '0'))
                argv = (PROC / str(pid) / 'cmdline').read_bytes().decode().rstrip('\0').split('\0')
                if idle_shutdown_waiter(pid, argv):
                    continue
            if unit.endswith('.timer') and active == 'active' and sub == 'waiting':
                if not triggers:
                    raise ValueError('timer trigger unknown')
                for trigger in triggers:
                    state = unit_properties(trigger)
                    if state['ActiveState'] not in ('inactive', 'failed') or not cgroup_empty(state):
                        raise ValueError('timer trigger active or uncertain')
                if timer_remaining(unit) > horizon_s:
                    continue
                reason = 'timer_due_within_window'
            else:
                reason = 'active_workload'
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            reason = 'inspection_uncertain'
        findings.append({'surface': 'systemd', 'unit': unit, 'reason': reason})
    for line in command('systemctl', 'list-jobs', '--no-legend', '--no-pager').splitlines():
        parts = line.split()
        if len(parts) < 4 or not parts[0].isdigit():
            raise ValueError('unparseable job inventory')
        unit = parts[1]
        if conflict_name(unit) or any(name in unit for name in
                                      ('docker.service', 'containerd.service', 'prometheus',
                                       'postgres', 'node-exporter', 'cadvisor', 'unattended-upgrades')):
            findings.append({'surface': 'systemd', 'unit': unit, 'reason': 'queued_job'})
    return findings


def conflicts(horizon_s=21720):
    # Default covers the maximum supported six-hour collection plus startup slack.
    if not math.isfinite(horizon_s) or not 0 <= horizon_s <= 21720:
        raise ValueError('invalid conflict horizon')
    findings = systemd_conflicts(horizon_s)
    for name in PENDING:
        if Path(name).exists():findings.append({'surface':'pending','path':name})
    for directory in CRON_DIRS:
        if directory.exists():
            for path in directory.iterdir():
                if path.is_file() and any(CONFLICT.search(l) for l in path.read_text().splitlines() if l.strip() and not l.lstrip().startswith('#')):
                    findings.append({'surface':'cron','path':str(path)})
    crontab=CRONTAB
    if crontab.is_file() and any(CONFLICT.search(l) for l in crontab.read_text().splitlines() if l.strip() and not l.lstrip().startswith('#')):
        findings.append({'surface':'cron','path':str(crontab)})
    for path in PROC.iterdir():
        if path.name.isdigit() and int(path.name)!=os.getpid():
            try:
                argv=(path/'cmdline').read_bytes().decode(errors='replace').rstrip('\0').split('\0')
            except FileNotFoundError:
                continue  # A process which exited before its arguments were read.
            if CONFLICT.search(' '.join(argv)):
                try:
                    idle = idle_shutdown_waiter(int(path.name), argv)
                    reason = 'active_workload'
                except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                    idle = False
                    reason = 'inspection_uncertain'
                if not idle:
                    findings.append({'surface':'process','pid':int(path.name),'reason':reason})
    runs=RUNS
    if runs.is_dir():
        for path in runs.iterdir():
            try:
                if str(UUID(path.name))!=path.name:continue
            except ValueError:continue
            start=path/'run.started.ndjson';end=path/'run.finished.ndjson'
            if path.is_symlink() or not start.is_file():
                findings.append({'surface':'unresolved_run','run_id':path.name});continue
            record=json.loads(start.read_text())
            if not end.is_file() and record.get('scenario') not in ('healthy_variable','healthy_low_extended'):
                findings.append({'surface':'unfinished_fault','run_id':path.name})
    return findings


def read_profile(path, expected_sha):
    if path.is_symlink() or digest(path)!=expected_sha:
        raise ValueError('profile snapshot mismatch')
    profile=json.loads(path.read_text())
    contract=profile['contract']
    if (contract['schema_version']!=1 or contract['aggregation']['window_s']!=60
            or contract['aggregation']['expected_samples']!=4 or contract['aggregation']['minimum_samples']!=3
            or contract['prometheus']['scrape_interval_s']!=15 or contract['prometheus']['evaluation_interval_s']!=15):
        raise ValueError('unsupported sampling contract')
    targets={t['target_id']:t for t in contract['targets']}
    for target,(host,ip) in HOSTS.items():
        if targets[target]['hostname']!=host or targets[target]['private_ip']!=ip or targets[target]['metric_profile']!='host':
            raise ValueError('target contract mismatch')
    if tuple(profile['contract']['metric_profiles']['host']['required_metrics'])!=METRICS:
        raise ValueError('host metric contract changed')
    if profile['rules']['groups'][0]['interval']!='15s':raise ValueError('unsupported producer interval')
    if {r['record'] for r in profile['rules']['groups'][0]['rules']}!={'aiops:'+m for m in METRICS}:
        raise ValueError('producer inventory changed')
    return profile


def raw_sample(target):
    with urllib.request.urlopen('http://'+HOSTS[target][1]+':9100/metrics',timeout=4) as response:
        selected=[]
        for raw in response:
            line=raw.decode().strip()
            if (line.startswith('node_cpu_seconds_total{') and 'mode="idle"' in line or
                line.startswith(('node_memory_MemAvailable_bytes ','node_memory_MemTotal_bytes ','node_boot_time_seconds ')) or
                line.startswith(('node_filesystem_avail_bytes{','node_filesystem_size_bytes{')) and 'mountpoint="/srv/aiops"' in line or
                line.startswith(('node_network_receive_bytes_total{','node_network_transmit_bytes_total{',
                                 'node_network_receive_errs_total{','node_network_transmit_errs_total{'))
                and re.search(r'device="(?:enp6s0f0|enp129s0f0)"',line)):
                if not math.isfinite(float(line.rsplit(' ',1)[1])):raise ValueError('nonfinite source sample')
                selected.append(line)
    families={line.split('{')[0].split(' ')[0] for line in selected}
    required={'node_cpu_seconds_total','node_memory_MemAvailable_bytes','node_memory_MemTotal_bytes',
              'node_filesystem_avail_bytes','node_filesystem_size_bytes','node_network_receive_bytes_total',
              'node_network_transmit_bytes_total','node_network_receive_errs_total','node_network_transmit_errs_total','node_boot_time_seconds'}
    if not required<=families:raise ValueError('missing host source family')
    return {'utc':utc(),'source':'node-exporter raw counters/gauges, not canonical recording samples','lines':selected}


def host_identity():
    disk=os.statvfs('/srv/aiops')
    if disk.f_bavail*disk.f_frsize<1024**3:raise ValueError('insufficient evidence storage reserve')
    return {'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text(),
            'device':os.stat('/srv/aiops').st_dev}


def guard(run, identity, profile_sha, horizon_s=21720):
    host_identity()  # Also enforces the minimal evidence-write reserve.
    if Path('/proc/sys/kernel/random/boot_id').read_text()!=identity['boot_id']:
        raise ValueError('host reboot')
    if not os.path.ismount('/srv/aiops') or os.stat('/srv/aiops').st_dev!=identity['device']:
        raise ValueError('mount identity changed')
    if digest(ASSET)!=profile_sha:raise ValueError('producer/contract snapshot changed')
    findings=conflicts(horizon_s)
    append(run/'conflict-checks.ndjson',{'utc':utc(),'findings':findings})
    if findings:raise ValueError('conflicting fault/maintenance or unresolved evidence')


def finish_locked(run, code, reason):
    if ROOT.is_symlink() or run.is_symlink():raise ValueError('unsafe run path')
    finished=run/'run.finished.ndjson'
    if finished.exists() or not (run/'run.started.ndjson').exists():return
    start=json.loads((run/'run.started.ndjson').read_text())
    if start['run_id']!=run.name:raise ValueError('run identity mismatch')
    end=utc();elapsed=(datetime.fromisoformat(end.replace('Z','+00:00'))-
                      datetime.fromisoformat(start['start_utc'].replace('Z','+00:00'))).total_seconds()
    if elapsed<=0:raise ValueError('invalid final interval')
    files={p.name:digest(p) for p in run.iterdir() if p.is_file() and not p.name.startswith('.') and p.name not in ('evidence.json','run.finished.ndjson')}
    atomic(run/'evidence.json',{'files_sha256':files,'qualification':'pending M2/M3','partitions_assigned':False})
    atomic(finished,{'run_id':start['run_id'],'end_utc':end,'duration_s':max(1,math.ceil(elapsed)),
                    'status':'completed' if code==0 else 'failed_or_interrupted','exit_code':code,
                    'config_hash':start['config_hash'],'outcome_reason':reason,
                    'evidence_sha256':digest(run/'evidence.json')})



def supervisor(run_id):
    text=command('systemctl','show','aiops-healthy-host-'+run_id+'.service',
                 '--property=Id,MainPID,LoadState,CPUQuotaPerSecUSec,MemoryMax,RuntimeMaxUSec,KillMode')
    fields=dict(line.split('=',1) for line in text.splitlines())
    if fields.get('LoadState')!='loaded' or fields.get('MainPID')!=str(os.getpid()) or fields.get('KillMode')!='control-group':
        raise ValueError('collection requires its supervised transient unit')
    return fields


def collect(args):
    if args.target not in HOSTS or not 900<=args.duration_s<=21600 or not args.coordination_ref.strip():
        raise ValueError('invalid target, bounded duration or coordination reference')
    probes=args.global_preflight
    if (not isinstance(probes,list) or len(probes)!=3
            or {p['host'] for p in probes}!={v[0] for v in HOSTS.values()}
            or any(p.get('horizon_s', 0) < args.duration_s + 120 or p['findings'] or not -5<=time.time()-datetime.fromisoformat(p['utc'].replace('Z','+00:00')).timestamp()<=120 for p in probes)):
        raise ValueError('fresh conflict-free three-host preflight required')
    if command('hostname','-s')!=HOSTS[args.target][0] or not os.path.ismount('/srv/aiops'):
        raise ValueError('host identity or SSD mount mismatch')
    unit=supervisor(args.run_id)
    profile=read_profile(ASSET,args.profile_sha)
    if any(p.is_dir() and (p/'run.started.ndjson').exists() and not (p/'run.finished.ndjson').exists() for p in ROOT.iterdir()):
        raise ValueError('unfinished host observation requires explicit recovery')
    if conflicts(args.duration_s + 120):raise ValueError('preflight conflict')
    identity=host_identity()
    raw_sample(args.target)  # Fail before admitting a run if required sources are missing.
    run=ROOT/args.run_id;run.mkdir(mode=0o700)
    atomic(run/'profile.json',profile)
    config={'run_id':args.run_id,'target_id':args.target,'metric_profile':'host',
            'scenario':'healthy_variable','observation_only':True,'duration_s':args.duration_s,
            'cadence_s':15,'coordination_ref':args.coordination_ref,'global_preflight':probes,'identity':identity,
            'profile_source_sha256':args.profile_sha,'profile_sha256':digest(run/'profile.json'),
            'collector_sha256':digest(Path(__file__)),'required_metrics':METRICS,'supervisor':unit,
            'guard_scope':'known systemd/process/cron/pending/run surfaces; operator-declared maintenance-free window',
            'labels_assigned':False,'partitions_assigned':False}
    (run/'source-samples.ndjson').touch(mode=0o600)
    (run/'conflict-checks.ndjson').touch(mode=0o600)
    atomic(run/'config.json',config)
    atomic(run/'run.started.ndjson',{'run_id':args.run_id,'target_id':args.target,'scenario':'healthy_variable',
           'start_utc':utc(),'status':'running','config_hash':digest(run/'config.json'),'expected_symptoms':[]})
    code=1;reason='collector_failure'
    try:
        until=time.monotonic()+args.duration_s
        while time.monotonic()<until:
            guard(run,identity,args.profile_sha,max(0,math.ceil(until-time.monotonic()))+120)
            append(run/'source-samples.ndjson',raw_sample(args.target))
            time.sleep(min(15,max(0,until-time.monotonic())))
        guard(run,identity,args.profile_sha,max(0,math.ceil(until-time.monotonic()))+120)
        code=0;reason='passive_observation_finished_not_qualification'
    except InterruptedError:
        code=143;reason='interrupted';raise
    finally:
        finish_locked(run,code,reason)


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('action',choices=('collect','interrupt','probe'))
    parser.add_argument('--run-id')
    parser.add_argument('--target',choices=tuple(HOSTS))
    parser.add_argument('--duration-s',type=int,default=3600)
    parser.add_argument('--profile-sha',default='')
    parser.add_argument('--coordination-ref',default='')
    parser.add_argument('--global-preflight',type=json.loads)
    args=parser.parse_args()
    if args.action=='probe':
        if command('hostname','-s') not in {v[0] for v in HOSTS.values()} or not os.path.ismount('/srv/aiops'):
            raise ValueError('unknown host or missing SSD')
        host_identity()
        if not 900 <= args.duration_s <= 21600:raise ValueError('invalid probe duration')
        findings=conflicts(args.duration_s + 120)
        print(json.dumps({'host':command('hostname','-s'),'utc':utc(),
                          'horizon_s':args.duration_s + 120,'findings':findings}))
        if findings:raise ValueError('global admission conflicts')
        return
    if not args.run_id:parser.error('run UUID required')
    if str(UUID(args.run_id))!=args.run_id:parser.error('canonical UUID required')
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):
        signal.signal(sig,lambda *_:(_ for _ in ()).throw(InterruptedError('signal')))
    with LOCK.open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.action=='interrupt':finish_locked(ROOT/args.run_id,143,'supervisor_interruption')
        else:collect(args)


if __name__=='__main__':main()
