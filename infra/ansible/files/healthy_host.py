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
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from uuid import UUID

ROOT = Path('/srv/aiops/data/host-runs')
LOCK = Path('/run/lock/aiops-lab-scenario.lock')
ASSET = Path('/usr/local/share/aiops-host/host-profile.json')
METRICS = ('cpu_pct','ram_pct','disk_pct','net_rx_Bps','net_tx_Bps','net_err_ps','uptime_s')
HOSTS = {'s1.host':('node0','10.10.1.1'), 's2.host':('node1','10.10.1.2'), 's3.host':('node2','10.10.1.3')}
CONFLICT = re.compile(r'(cpu.pressure|ram.pressure|disk.saturation|container.failure|network.degradation|'
                      r'aiops.*experiment|aiops.*recovery|deploy.lab|network.acl.*apply|'
                      r'apt.daily|unattended.upgrade|fstrim|maintenance|\breboot\b|\bshutdown\b|\bpoweroff\b|pg_restore|pg_ctl|docker (?:compose.*(?:up|down|restart)|restart|stop|kill))', re.I)
PENDING = ('/var/lib/aiops-disk-scenario/pending.json', '/var/lib/aiops-lab-release/pending.json',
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


def conflicts():
    findings=[]
    for args in (('systemctl','list-units','--all','--no-legend','--plain','--no-pager'),
                 ('systemctl','list-jobs','--no-legend','--no-pager')):
        for line in command(*args).splitlines():
            fields=line.split()
            critical_job=('list-jobs' in args and len(fields)>2 and
                          any(name in fields[1] for name in ('docker.service','containerd.service','prometheus','postgres','node-exporter','cadvisor')))
            if critical_job or CONFLICT.search(line) and ('list-jobs' in args or len(fields)<3 or fields[2] not in ('inactive','failed')):
                findings.append({'surface':'systemd','unit':fields[0]})
    for name in PENDING:
        if Path(name).exists():findings.append({'surface':'pending','path':name})
    for directory in (Path('/etc/cron.d'),Path('/var/spool/cron/crontabs')):
        if directory.exists():
            for path in directory.iterdir():
                if path.is_file() and any(CONFLICT.search(l) for l in path.read_text().splitlines() if l.strip() and not l.lstrip().startswith('#')):
                    findings.append({'surface':'cron','path':str(path)})
    crontab=Path('/etc/crontab')
    if crontab.is_file() and any(CONFLICT.search(l) for l in crontab.read_text().splitlines() if l.strip() and not l.lstrip().startswith('#')):
        findings.append({'surface':'cron','path':str(crontab)})
    for path in Path('/proc').iterdir():
        if path.name.isdigit() and int(path.name)!=os.getpid():
            try:
                args=(path/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
                if CONFLICT.search(args):findings.append({'surface':'process','pid':int(path.name)})
            except FileNotFoundError:pass
    runs=Path('/srv/aiops/data/runs')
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


def guard(run, identity, profile_sha):
    host_identity()  # Also enforces the minimal evidence-write reserve.
    if Path('/proc/sys/kernel/random/boot_id').read_text()!=identity['boot_id']:
        raise ValueError('host reboot')
    if not os.path.ismount('/srv/aiops') or os.stat('/srv/aiops').st_dev!=identity['device']:
        raise ValueError('mount identity changed')
    if digest(ASSET)!=profile_sha:raise ValueError('producer/contract snapshot changed')
    findings=conflicts()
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
            or any(p['findings'] or not -5<=time.time()-datetime.fromisoformat(p['utc'].replace('Z','+00:00')).timestamp()<=120 for p in probes)):
        raise ValueError('fresh conflict-free three-host preflight required')
    if command('hostname','-s')!=HOSTS[args.target][0] or not os.path.ismount('/srv/aiops'):
        raise ValueError('host identity or SSD mount mismatch')
    unit=supervisor(args.run_id)
    profile=read_profile(ASSET,args.profile_sha)
    if any(p.is_dir() and (p/'run.started.ndjson').exists() and not (p/'run.finished.ndjson').exists() for p in ROOT.iterdir()):
        raise ValueError('unfinished host observation requires explicit recovery')
    if conflicts():raise ValueError('preflight conflict')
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
            guard(run,identity,args.profile_sha)
            append(run/'source-samples.ndjson',raw_sample(args.target))
            time.sleep(min(15,max(0,until-time.monotonic())))
        guard(run,identity,args.profile_sha)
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
        findings=conflicts()
        print(json.dumps({'host':command('hostname','-s'),'utc':utc(),'findings':findings}))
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
