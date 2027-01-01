"""Disposable CI service inspection/flock smoke; never runs pressure or lab services."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from lab.scenarios import host_pressure as h


@unittest.skipUnless(os.geteuid() == 0 and Path('/run/systemd/system').is_dir()
                     and Path('/sys/fs/cgroup/cgroup.controllers').is_file()
                     and shutil.which('systemd-run'), 'root, systemd and cgroup v2 required')
class PayloadServiceContext(unittest.TestCase):
    def test_cpu_and_ram_keep_private_isolation_and_receive_the_same_lock(self):
        # No CPU children or RAM mappings: inspect real limits and transfer one FD.
        for mode in ('cpu', 'ram'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='aiops-payload-test-',dir='/run') as tmp:
                stage=Path(tmp);stage.chmod(0o755);run_id=str(uuid4());unit=h.names(run_id)[1]
                self.assertEqual(h.properties(unit).get('LoadState'),'not-found')
                for name,source in [('host_pressure.py',Path(h.__file__)),('healthy_host.py',Path(h.shared.__file__))]:
                    path=stage/name;path.write_bytes(source.read_bytes());path.chmod(0o644)
                cpu=sorted(os.sched_getaffinity(0))[0]
                quota=100 if mode=='cpu' else 25
                limit=(512 if mode=='cpu' else 384)*h.MIB
                smoke=stage/'inspect.py'
                smoke.write_text('''import os,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
import host_pressure as h
run_id,mode,limit,quota,cpu=sys.argv[1:]
h.LOCK=Path(__file__).parent/'scenario.lock'
props=h.payload_properties(run_id)
h.verify_limits(props,int(limit),int(quota),[int(cpu)] if mode=='cpu' else None)
fd=h.receive_lease(run_id)
try:
    h.atomic(Path(os.environ['RUNTIME_DIRECTORY'])/'ready.json',{'pid':os.getpid(),'properties':props,'mode':mode})
    time.sleep(10)
finally:os.close(fd)
''');smoke.chmod(0o644)
                directory=Path('/run')/('aiops-host-load-'+run_id)
                args=['systemd-run','--no-block','--collect','--unit='+unit,
                      '--property=Type=exec','--property=DynamicUser=yes',
                      '--property=ProtectSystem=strict','--property=ProtectHome=yes',
                      '--property=PrivateDevices=yes','--property=PrivateTmp=yes',
                      '--property=PrivateNetwork=yes','--property=RestrictAddressFamilies=AF_UNIX',
                      '--property=CapabilityBoundingSet=','--property=NoNewPrivileges=yes',
                      '--property=CPUQuota='+str(quota)+'%','--property=MemoryMax='+str(limit),
                      '--property=MemorySwapMax=0','--property=TasksMax=80',
                      '--property=KillMode=control-group','--property=RuntimeMaxSec=15',
                      '--property=TimeoutStopSec=3','--property=RuntimeDirectory='+directory.name,
                      '--property=RuntimeDirectoryMode=0700']
                if mode=='cpu':args.append('--property=AllowedCPUs='+str(cpu))
                parent=None;started=False
                try:
                    with patch.object(h,'LOCK',stage/'scenario.lock'):
                        parent=h.LOCK.open('a');fcntl.flock(parent,fcntl.LOCK_EX|fcntl.LOCK_NB)
                        with h.lease_server(run_id) as listener:
                            listener.settimeout(6)
                            started=True  # Cleanup also covers lost submission acknowledgement.
                            subprocess.run(args+['/usr/bin/python3','-IB',str(smoke),run_id,mode,str(limit),str(quota),str(cpu)],
                                           check=True,capture_output=True,text=True,timeout=10)
                            until=time.monotonic()+5
                            props=h.properties(unit)
                            while int(props.get('MainPID','0'))<=0 and time.monotonic()<until:
                                time.sleep(.05);props=h.properties(unit)
                            pid=int(props['MainPID']);self.assertGreater(pid,0)
                            h.transfer_lease(listener,parent.fileno(),pid)
                        ready=directory/'ready.json';until=time.monotonic()+5
                        while not ready.exists() and time.monotonic()<until:time.sleep(.05)
                        record=json.loads(ready.read_text())
                        self.assertEqual(record['pid'],pid);self.assertEqual(record['mode'],mode)
                        self.assertEqual(record['properties']['ControlGroup'],props['ControlGroup'])
                        parent.close();parent=None
                        with h.LOCK.open('a') as other:
                            with self.assertRaises(BlockingIOError):fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
                finally:
                    # Address only our newly allocated unit; never stop another service.
                    if started and h.properties(unit).get('LoadState')!='not-found':
                        subprocess.run(['systemctl','stop',unit],check=True,capture_output=True,timeout=8)
                    if parent is not None:parent.close()
                with (stage/'scenario.lock').open('a') as other:
                    fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
