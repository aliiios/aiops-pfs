"""Offline orchestration regressions; M3's unchanged controller is a dependency."""
from contextlib import nullcontext
from datetime import datetime, timezone, timedelta
import json
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
from infra.ansible.files import network_integration as n
from infra.ansible.files import network_handoff as h

REPO = Path(__file__).resolve().parents[2]


class NetworkIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for key in ['STATE','RUNS','PRIVATE','CODE']:
            p=self.root/key;p.mkdir();mock=patch.object(n,key,p);mock.start();self.addCleanup(mock.stop)
        self.config = {'run_id':str(uuid4()),'profile':'pilot','phases':[60,60,60],
                       'delay_ms':250,'source_ip':'10.10.1.1','coordination_ref':'reviewed-window',
                       'source_sha256':{},'baseline_sha256':{},'role':'lab','initial_identity':{}}
        (n.STATE/self.config['run_id']).mkdir()
        n.paths(self.config)[0].mkdir()

    def test_controller_startup_socket_race_is_bounded_readiness_not_false_activation(self):
        with patch.object(n,'controller',side_effect=RuntimeError('socket not ready')):
            self.assertFalse(n.controller_ready(self.config))
        with patch.object(n,'controller',return_value={'phase':'fault','delay_ms':250}):
            self.assertFalse(n.controller_ready(self.config))
        with patch.object(n,'controller',return_value={'phase':'baseline','delay_ms':0}):
            self.assertTrue(n.controller_ready(self.config))

    def test_profile_limits_and_source_contract(self):
        self.assertEqual(n.checked(self.config),self.config)
        for key,value in [('source_ip','172.18.0.3'),('delay_ms',500),('phases',[600,601,600]),
                          ('coordination_ref',''),('profile','unbounded')]:
            with self.subTest(key=key),self.assertRaises(ValueError):n.checked({**self.config,key:value})
        self.assertEqual(n.checked({**self.config,'profile':'scientific','phases':[600,600,600]})['phases'],[600]*3)

    def test_route_changes_only_one_request_url_and_preserves_all_labels_and_jobs(self):
        text=(REPO/'monitoring/prometheus/prometheus.yml').read_text()
        after=n.route_text(text)
        injected=('\n      - source_labels: [target_id]\n        regex: s3[.]lab-api\n'
                  '        target_label: __param_target\n        replacement: '+n.PROXY+'\n')
        # All existing jobs, static labels, original instance mapping and rule paths stay byte-identical.
        self.assertEqual(after.count(injected),1)
        self.assertEqual(after.replace(injected,'',1),text)
        self.assertLess(n.route_text(text).index('target_label: instance'),n.route_text(text).index('replacement: '+n.PROXY))
        with self.assertRaises(ValueError):n.route_text(n.route_text(text))
        with self.assertRaises(ValueError):n.route_text(text.replace('target_label: instance','target_label: other'))

    def test_nft_scope_is_only_private_proxy_input_and_no_other_ports(self):
        policy=n.nft_policy()
        self.assertIn('hook input priority -10; policy accept',policy)
        self.assertIn('ip daddr 10.10.1.3 tcp dport 18081 ip saddr != 10.10.1.1 drop',policy)
        for prohibited in ['forward','output','flush','5432','9108','dport 22']:
            self.assertNotIn(prohibited,policy)
        self.assertEqual(n.normalized_nft(policy),n.normalized_nft(policy.replace(';',';\n\t')))

    def test_independent_deadline_is_armed_before_async_supervisor(self):
        with patch.object(n,'assert_role'),patch.object(n,'run',return_value='') as command:
            n.submitted(self.config,'lab')
        calls=[c.args for c in command.call_args_list]
        self.assertIn('--on-active=780',calls[0]);self.assertIn('--no-block',calls[1])
        self.assertIn('--property=RuntimeMaxSec=720',calls[1])
        self.assertTrue(any('ExecStopPost=' in str(arg) for arg in calls[1]))
        full={**self.config,'profile':'scientific','phases':[600]*3}
        with patch.object(n,'assert_role'),patch.object(n,'run') as command:n.submitted(full,'core')
        self.assertIn('--on-active=2160',command.call_args_list[0].args)
        self.assertIn('--property=RuntimeMaxSec=2100',command.call_args_list[1].args)

    def test_overlapping_direct_submissions_cannot_rearm_or_restart(self):
        with patch.object(n,'assert_role'),patch.object(n,'run') as command:
            n.submitted(self.config,'lab')
            count=command.call_count
            with self.assertRaises(FileExistsError):n.submitted(self.config,'lab')
            self.assertEqual(command.call_count,count)

    def test_control_uses_same_unprivileged_identity_and_existing_m3_module(self):
        with patch.object(n,'run',return_value=json.dumps({'ok':True,'run_id':self.config['run_id']})) as command:
            n.controller(self.config,'arm','--delay-ms','250','--duration-s','600')
        args=command.call_args.args
        self.assertEqual(args[:4],('runuser','-u','aiops-network','--'))
        self.assertIn('lab.scenarios.network.control',args)
        self.assertIn('-EsB',args)
        self.assertNotIn('-IB',args)
        self.assertEqual(args[-5:],('arm','--delay-ms','250','--duration-s','600'))
        with patch.object(n,'run',return_value='{"ok":false}'),self.assertRaises(RuntimeError):
            n.controller(self.config,'status')

    def test_conflicts_keep_legacy_and_other_owners_but_exclude_exact_own_units(self):
        findings=[{'surface':'systemd','unit':n.unit(self.config,'lab')},
                  {'surface':'unresolved_run','run_id':'ad39e3fc-4a61-4342-9b0b-4b6a662692b5'}]
        with patch.object(n.guard,'host_identity',return_value={}),patch.object(n.guard,'conflicts',return_value=findings),self.assertRaises(RuntimeError):n.conflicts(self.config)
        with patch.object(n.guard,'host_identity',return_value={}),patch.object(n.guard,'conflicts',return_value=findings[:1]):n.conflicts(self.config)
        other=n.STATE/str(uuid4());other.mkdir()
        with patch.object(n.guard,'host_identity',return_value={}),patch.object(n.guard,'conflicts',return_value=[]),self.assertRaises(RuntimeError):n.conflicts(self.config)

    def pinned_guard(self):
        values=json.loads((REPO/'infra/ansible/vars/network-degradation.yml').read_text())
        source=REPO/'infra/ansible/files/healthy_host.py'
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),values['network_guard_sha256'])
        spec=importlib.util.spec_from_file_location('network_pinned_guard',source)
        guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
        return guard

    def test_actual_network_guard_pin_admits_verified_ordinary_timer_transitions(self):
        guard=self.pinned_guard()
        # Replay the deployed sysstat identity at the 14:10 UTC pilot boundary,
        # plus the previously observed S1 replication timer. No timer allowlist.
        for timer,trigger in [('sysstat-collect.timer','sysstat-collect.service'),
                              ('aiops-m2-replication.timer','aiops-m2-replication.service')]:
            fields={'Id':timer,'LoadState':'loaded','ActiveState':'active','SubState':'running',
                    'MainPID':'0','ControlGroup':'','TasksCurrent':'0','Triggers':trigger}
            with self.subTest(timer=timer),patch.object(n,'guard',guard), \
                 patch.object(guard,'host_identity',return_value={}), \
                 patch.object(guard,'conflicts',side_effect=guard.systemd_conflicts), \
                 patch.object(guard,'command',side_effect=[timer+' loaded active waiting timer','']), \
                 patch.object(guard,'unit_properties',return_value=fields):
                n.conflicts(self.config)
        for path in ('/var/lib/aiops-traffic-maintenance/lease.json',
                     '/var/lib/aiops-traffic-maintenance/releasing.json'):
            self.assertIn(path,guard.PENDING)

    def test_actual_network_guard_pin_still_blocks_fault_and_uncertain_timer_transitions(self):
        guard=self.pinned_guard()
        for timer,trigger in [('apt-daily.timer','apt-daily.service'),
                              ('ordinary.timer','aiops-disk-experiment.service'),
                              ('sysstat-collect.timer','')]:
            fields={'Id':timer,'LoadState':'loaded','ActiveState':'active','SubState':'running',
                    'MainPID':'0','ControlGroup':'','TasksCurrent':'0','Triggers':trigger}
            with self.subTest(timer=timer),patch.object(n,'guard',guard), \
                 patch.object(guard,'host_identity',return_value={}), \
                 patch.object(guard,'conflicts',side_effect=guard.systemd_conflicts), \
                 patch.object(guard,'command',side_effect=[timer+' loaded active waiting timer','']), \
                 patch.object(guard,'unit_properties',return_value=fields), \
                 self.assertRaisesRegex(RuntimeError,'inspection_uncertain'):
                n.conflicts(self.config)

    def test_exact_rejection_is_hashed_before_cleanup_without_synthesizing_completion(self):
        finding={'surface':'systemd','unit':'apt-daily.timer','reason':'timer_due_within_window'}
        with patch.object(n.guard,'host_identity',return_value={}), \
             patch.object(n.guard,'conflicts',return_value=[finding]), \
             self.assertRaisesRegex(RuntimeError,'apt-daily.timer'):
            n.conflicts(self.config)
        root,_=n.paths(self.config)
        record=json.loads((root/'timeline.ndjson').read_text())
        self.assertEqual(record['event'],'admission_blocked')
        self.assertEqual(record['findings'],[finding]);self.assertEqual(record['horizon_s'],420)
        with patch.object(n,'run'):n.final_role(self.config,False,{'cleanup_verified':True})
        final=json.loads((root/'role-final.json').read_text())
        self.assertFalse(final['success'])
        self.assertEqual(final['files_sha256']['timeline.ndjson'],n.sha(root/'timeline.ndjson'))
        self.assertFalse((root/'run.finished.ndjson').exists())

    def test_rejection_remains_fail_closed_when_diagnostic_write_fails(self):
        finding={'surface':'process','pid':123,'reason':'inspection_uncertain'}
        with patch.object(n.guard,'host_identity',return_value={}), \
             patch.object(n.guard,'conflicts',return_value=[finding]), \
             patch.object(n,'event',side_effect=OSError('disk unavailable')), \
             self.assertRaisesRegex(RuntimeError,'inspection_uncertain.*conflict evidence write failed'):
            n.conflicts(self.config)

    def test_rejection_never_changes_terminal_evidence_or_creates_preparation_artifacts(self):
        root,_=n.paths(self.config)
        terminal=root/'role-final.json';terminal.write_text('{"success":false}\n')
        before=(terminal.read_bytes(),terminal.stat().st_mtime_ns)
        finding={'surface':'unresolved_run','run_id':'ad39e3fc-4a61-4342-9b0b-4b6a662692b5'}
        with patch.object(n.guard,'host_identity',return_value={}), \
             patch.object(n.guard,'conflicts',return_value=[finding]),patch.object(n,'event') as event:
            with self.assertRaisesRegex(RuntimeError,'ad39e3fc'):n.conflicts(self.config)
            event.assert_not_called()
            self.assertEqual((terminal.read_bytes(),terminal.stat().st_mtime_ns),before)
            terminal.unlink();root.rmdir()
            with self.assertRaisesRegex(RuntimeError,'ad39e3fc'):n.conflicts(self.config)
            event.assert_not_called();self.assertFalse(root.exists())

    def test_only_fresh_matching_original_instance_is_accepted(self):
        now=datetime.now(timezone.utc)
        t={'labels':{'job':'blackbox','target_id':'s3.lab-api','instance':n.DIRECT},
           'lastScrape':now.isoformat(),'health':'up','lastError':'',
           'scrapeUrl':'http://blackbox:9115/probe?target='+n.PROXY}
        response={'resultType':'matrix','result':[{'values':[[now.timestamp(),'1']]}]}
        with patch.object(n.prom,'targets',return_value=[t]),patch.object(n.prom,'api',return_value=response):
            self.assertTrue(n.target_probe(n.PROXY,now.timestamp()-1))
            response['result'][0]['values'][-1][1]='0'
            self.assertFalse(n.target_probe(n.PROXY,now.timestamp()-1))
            response['result'][0]['values'][-1][1]='1'
            self.assertFalse(n.target_probe(n.DIRECT,now.timestamp()-1))
            t['labels']['instance']=n.PROXY
            self.assertFalse(n.target_probe(n.PROXY,now.timestamp()-1))
            t['labels']['instance']=n.DIRECT;t['lastScrape']=(now-timedelta(seconds=90)).isoformat()
            self.assertFalse(n.target_probe(n.PROXY,now.timestamp()-100))

    def test_role_completion_is_immutable_even_after_state_publication_interruption(self):
        root,_=n.paths(self.config);(root/'timeline.ndjson').write_text('original\n')
        actual=n.guard.atomic
        def write(path,value):
            if path.name=='final.json':raise InterruptedError('crash after role-final publication')
            return actual(path,value)
        with patch.object(n.guard,'atomic',side_effect=write),self.assertRaises(InterruptedError):
            n.final_role(self.config,True,{'cleanup':True})
        terminal=(root/'role-final.json').read_bytes();timeline=(root/'timeline.ndjson').read_bytes()
        with patch.object(n,'run') as command:
            n.lab_cleanup(self.config)
            n.lab_cleanup(self.config)
            command.assert_not_called()
        self.assertEqual((root/'role-final.json').read_bytes(),terminal)
        self.assertEqual((root/'timeline.ndjson').read_bytes(),timeline)
        self.assertTrue((n.STATE/self.config['run_id']/'final.json').exists())

    def test_no_success_publication_before_verified_cleanup(self):
        with patch.object(n,'run',return_value='listener remains'),patch.object(n,'properties',return_value={'ActiveState':'inactive','MainPID':'0'}),self.assertRaises(RuntimeError):
            n.lab_cleanup(self.config,True)
        self.assertFalse((n.paths(self.config)[0]/'role-final.json').exists())

    def test_restore_verifies_snapshot_and_refuses_unrelated_config_drift(self):
        state=n.STATE/self.config['run_id'];(state/'routing-pending.json').write_text(json.dumps({'container':'id','baseline_sha256':{'a':'b'},'candidate_sha256':{'a':'c'}}))
        with patch.object(n.prom,'verify_snapshot') as verify,patch.object(n.prom,'manifest',return_value={'unexpected':'drift'}),patch.object(n.prom,'activate') as activate,self.assertRaises(RuntimeError):
            n.core_restore(self.config)
        verify.assert_called_once();activate.assert_not_called()
        self.assertTrue((state/'routing-pending.json').exists())

    def test_repeated_recovery_never_kills_unrelated_services_or_republishes(self):
        with patch.object(n,'assert_role'),patch.object(n,'properties',return_value={'MainPID':'999'}), \
             patch.object(n,'run') as command,patch.object(n,'locked',return_value=nullcontext()),patch.object(n,'lab_cleanup') as cleanup:
            n.recover(self.config,'lab')
        self.assertEqual(command.call_args.args,('systemctl','kill','--kill-whom=main','--signal=SIGKILL',n.unit(self.config,'lab')))
        cleanup.assert_called_once_with(self.config)

    def test_durable_firewall_intent_precedes_application_and_restore_ticket_precedes_activate(self):
        text=Path(n.__file__).read_text()
        self.assertLess(text.index("'firewall.json',\n                         {'policy'"),text.index("run('nft', '-f', '-'"))
        self.assertLess(text.index("'routing-pending.json',\n                         {'container'"),text.index('prom.activate(candidate'))
        self.assertNotIn('FaultGate(',text)
        self.assertNotIn('LabProxy(',text)

    def test_dependency_and_ansible_gates_are_explicit(self):
        values=json.loads((REPO/'infra/ansible/vars/network-degradation.yml').read_text())
        self.assertEqual(values['network_m3_commit'],'5f0f13a7cc4a879b6a4d2caaf7ef098b748d3801')
        self.assertEqual(len(values['network_m3_sha256']),2)
        stage=(REPO/'infra/ansible/deploy-network-degradation.yml').read_text()
        launch=(REPO/'infra/ansible/launch-network-degradation.yml').read_text()
        self.assertIn('network_stage | default(false)',stage)
        for flag in ['network_launch','network_window_confirmed','network_source_reverified']:
            self.assertIn(flag+' | default(false)',launch)
        self.assertIn('network_m3_sha256',stage);self.assertIn('network_guard_sha256',stage)
        self.assertNotIn('state: started',stage)
        self.assertIn("groups['aiops']",launch)
        self.assertIn('submitted_not_qualified',launch)


    def lifecycle(self, interrupt_apply=False):
        from types import SimpleNamespace
        root, private=n.paths(self.config)
        n.guard.atomic(root/'config.json',self.config)
        clock=[0.0];armed=[None];installed=[False]
        base=datetime.now(timezone.utc).timestamp()
        n.guard.atomic(n.STATE/self.config['run_id']/'go.json',{'run_id':self.config['run_id'],
                       'utc':datetime.fromtimestamp(base,timezone.utc).isoformat()})
        def control(_, operation, *args):
            if operation=='arm':armed[0]=clock[0]
            phase='baseline' if armed[0] is None else ('fault' if clock[0]<armed[0]+60 else 'recovery')
            return {'run_id':self.config['run_id'],'ok':True,'phase':phase,'delay_ms':250 if phase=='fault' else 0}
        commands=[]
        def command(*args,**kwargs):
            commands.append(args)
            if args[:3]==('nft','-f','-'):
                installed[0]=True
                if interrupt_apply:raise InterruptedError('killed immediately after nft commit')
            if args[:3]==('nft','delete','table'):installed[0]=False
            if args[:2]==('systemctl','stop') and args[2]==n.unit(self.config,'controller') and private.exists():
                (private/'controller.ndjson').write_text(json.dumps({'run_id':self.config['run_id'],
                     'event':'controller_stopped','state':{'delay_ms':0}})+'\n')
            return ''
        with patch.object(n,'own_supervisor'),patch.object(n,'verify_sources'),patch.object(n,'conflicts'), \
             patch.object(n,'locked',return_value=nullcontext()),patch.object(n,'identity',return_value={}), \
             patch.object(n,'run',side_effect=command),patch.object(n,'controller',side_effect=control), \
             patch.object(n,'nft_current',side_effect=lambda:n.nft_policy() if installed[0] else None), \
             patch.object(n,'properties',return_value={'ActiveState':'inactive','MainPID':'0'}), \
             patch.object(n.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=0,pw_gid=0)), \
             patch.object(n.os,'chown'),patch.object(n.time,'monotonic',side_effect=lambda:clock[0]), \
             patch.object(n.time,'time',side_effect=lambda:base+clock[0]), \
             patch.object(n.time,'sleep',side_effect=lambda seconds:clock.__setitem__(0,clock[0]+seconds)), \
             patch.object(n,'utc',side_effect=lambda:datetime.fromtimestamp(base+clock[0],timezone.utc).isoformat()), \
             patch.object(n.prom,'wait_for',side_effect=lambda check:self.assertTrue(check())):
            if interrupt_apply:
                with self.assertRaises(InterruptedError):n.lab_run(self.config)
            else:n.lab_run(self.config)
        self.assertFalse(installed[0])
        self.assertFalse((root/'run.finished.ndjson').exists())
        return json.loads((root/'role-final.json').read_text()),commands

    def test_full_local_phase_supervision_reuses_controller_and_cleans_up(self):
        final,commands=self.lifecycle()
        self.assertTrue(final['success'])
        events=[json.loads(line) for line in (n.paths(self.config)[0]/'timeline.ndjson').read_text().splitlines()]
        self.assertEqual([e['phase'] for e in events if e['event']=='phase_start'],['baseline','fault','recovery'])
        controller=[c for c in commands if c[0]=='systemd-run' and 'lab.scenarios.network.control' in c]
        self.assertEqual(len(controller),1)
        self.assertIn('--property=User=aiops-network',controller[0]);self.assertIn('-EsB',controller[0])
        self.assertIn('--property=RuntimeMaxSec=780',controller[0])

    def test_interruption_after_acl_commit_recovers_from_durable_intent(self):
        final,_=self.lifecycle(interrupt_apply=True)
        self.assertFalse(final['success'])
        self.assertTrue(final['proof']['scoped_acl_removed'])

    def test_failed_restore_retains_ticket_and_no_success_record(self):
        state=n.STATE/self.config['run_id']
        (state/'routing-pending.json').write_text(json.dumps({'container':'id','baseline_sha256':{'a':'b'},'candidate_sha256':{'a':'c'}}))
        with patch.object(n.prom,'verify_snapshot'),patch.object(n.prom,'manifest',return_value={'a':'c'}), \
             patch.object(n.prom,'healthy_scrapes',return_value={}),patch.object(n.prom,'activate',side_effect=RuntimeError('reload failure')), \
             self.assertRaises(RuntimeError):n.core_restore(self.config)
        self.assertTrue((state/'routing-pending.json').exists())
        self.assertFalse((n.paths(self.config)[0]/'role-final.json').exists())

    def test_successful_restore_preserves_terminal_and_is_noop_on_retry(self):
        state=n.STATE/self.config['run_id'];config={**self.config,'role':'core'}
        (state/'routing-pending.json').write_text(json.dumps({'container':'id','baseline_sha256':{'a':'b'},'candidate_sha256':{'a':'c'}}))
        with patch.object(n.prom,'verify_snapshot'),patch.object(n.prom,'manifest',return_value={'a':'b'}), \
             patch.object(n.prom,'healthy_scrapes',return_value={}),patch.object(n.prom,'reload_metrics',return_value=(1,0)), \
             patch.object(n.prom,'activate') as activate, \
             patch.object(n.prom,'wait_for',side_effect=lambda check:self.assertTrue(check())), \
             patch.object(n,'target_probe',return_value=True),patch.object(n,'identity',return_value={}),patch.object(n,'run'):
            n.core_restore(config,True)
            before=(n.paths(config)[0]/'role-final.json').read_bytes()
            n.core_restore(config,False)
        activate.assert_called_once()
        self.assertEqual(before,(n.paths(config)[0]/'role-final.json').read_bytes())
        self.assertFalse((state/'routing-pending.json').exists())


class NetworkHandoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/str(uuid4());self.root.mkdir()
        start=datetime(2026,12,29,12,tzinfo=timezone.utc)
        common={'run_id':self.root.name,'profile':'pilot','phases':[60]*3,'source_ip':'10.10.1.1'}
        for role in ['core','lab']:
            directory=self.root/role;directory.mkdir()
            h.atomic(directory/'config.json',{**common,'role':role,'initial_identity':{}})
            if role=='lab':
                h.atomic(directory/'run.started.ndjson',{'run_id':self.root.name,'target_id':'s3.lab-api',
                    'scenario':'network_degradation','start_utc':start.isoformat(),'status':'running',
                    'config_hash':h.digest(directory/'config.json'),'expected_symptoms':['latency_increase']})
                events=[{'event':e,'phase':p,'utc':(start+timedelta(seconds=i*60)).isoformat()}
                        for i,(e,p) in enumerate([('phase_start','baseline'),('phase_end','baseline'),
                        ('phase_start','fault'),('phase_end','fault'),('phase_start','recovery'),('phase_end','recovery')])]
                (directory/'timeline.ndjson').write_text(''.join(json.dumps(e)+'\n' for e in events))
            if role=='lab':
                journal=[{'run_id':self.root.name,'event':'fault_armed','duration_s':60,'state':{'delay_ms':250}},
                         {'run_id':self.root.name,'event':'controller_stopped','state':{'delay_ms':0}}]
                (directory/'controller.ndjson').write_text(''.join(json.dumps(e)+'\n' for e in journal))
            else:
                (directory/'monitoring.ndjson').write_text('{"query":"recording range vector","canonical_recording_samples":[]}\n')
            proof={'original_probe_fresh':True,'normal_identity_unchanged':True,'controller_stopped':True,
                   'proxy_listener_absent':True,'scoped_acl_removed':True}
            h.atomic(directory/'role-final.json',{'run_id':self.root.name,'role':role,'success':True,
                'end_utc':(start+timedelta(seconds=400)).isoformat(),'proof':proof,
                'files_sha256':{p.name:h.digest(p) for p in directory.iterdir()}})

    def test_two_node_cleanup_proofs_publish_single_m2_compatible_record(self):
        result=h.finish(self.root)
        self.assertEqual(result['status'],'done');self.assertFalse(result['qualified'])
        record=h.parse_run_directory(self.root)
        self.assertEqual(record.target_id,'s3.lab-api');self.assertEqual(record.scenario,'network_degradation')
        before=(self.root/'run.finished.ndjson').read_bytes()
        self.assertEqual(h.finish(self.root),result)
        self.assertEqual((self.root/'run.finished.ndjson').read_bytes(),before)

    def test_missing_receipt_or_tampered_evidence_never_exposes_completion(self):
        (self.root/'lab/config.json').write_text('{}')
        with self.assertRaises(ValueError):h.finish(self.root)
        self.assertFalse((self.root/'run.finished.ndjson').exists())
        (self.root/'core/role-final.json').unlink()
        with self.assertRaises(ValueError):h.finish(self.root)

    def test_failed_cleanup_cannot_be_imported_as_success(self):
        path=self.root/'core/role-final.json';record=json.loads(path.read_text())
        record['success']=False;h.atomic(path,record)
        self.assertEqual(h.finish(self.root)['status'],'aborted')

    def test_handoff_is_single_publisher_under_concurrent_attempts(self):
        import fcntl
        with (self.root/'.handoff.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):h.finish(self.root)
        self.assertFalse((self.root/'run.finished.ndjson').exists())

    def test_missing_fault_ack_is_aborted_and_not_qualified(self):
        path=self.root/'lab/controller.ndjson';journal=[{'run_id':self.root.name,'event':'controller_stopped','state':{'delay_ms':0}}]
        path.write_text(''.join(json.dumps(e)+'\n' for e in journal))
        terminal=self.root/'lab/role-final.json';record=json.loads(terminal.read_text())
        record['files_sha256']['controller.ndjson']=h.digest(path);h.atomic(terminal,record)
        self.assertEqual(h.finish(self.root)['status'],'aborted')


    def source_snapshot(self):
        return {str(p.relative_to(self.root)):(p.read_bytes(),p.stat().st_mtime_ns)
                for role in ('core','lab') for p in (self.root/role).iterdir()}

    def assert_checksums(self):
        import hashlib
        import subprocess
        actual = {}
        for line in (self.root/'SHA256SUMS').read_text().splitlines():
            value,name = line.split('  ',1)
            self.assertNotIn(name,actual)
            actual[name] = value
        expected = {name:hashlib.sha256(path.read_bytes()).hexdigest()
                    for name,path in h.public_files(self.root).items() if name!='SHA256SUMS'}
        self.assertEqual(actual,expected)
        self.assertIn('run.finished.ndjson',actual)
        self.assertIn('evidence.json',actual)
        subprocess.run(['sha256sum','-c','SHA256SUMS'],cwd=self.root,
                       capture_output=True,check=True,timeout=10)

    def test_manifest_write_interruption_is_not_importable_and_retry_preserves_evidence(self):
        before = self.source_snapshot()
        write = h.atomic_text
        def interrupt(path,text):
            if path.name=='SHA256SUMS':raise InterruptedError('M2 reproduction: manifest not stored')
            return write(path,text)
        with patch.object(h,'atomic_text',side_effect=interrupt),self.assertRaises(InterruptedError):
            h.finish(self.root)
        self.assertFalse((self.root/'run.finished.ndjson').exists())
        self.assertEqual(h.parse_run_directory(self.root).status,'running')
        self.assertEqual(self.source_snapshot(),before)
        prepared = {name:(path.read_bytes(),path.stat().st_mtime_ns)
                    for name,path in h.public_files(self.root).items()}
        self.assertEqual(h.finish(self.root)['status'],'done')
        self.assert_checksums()
        self.assertEqual(self.source_snapshot(),before)
        for name,value in prepared.items():
            path=self.root/name
            self.assertEqual((path.read_bytes(),path.stat().st_mtime_ns),value)

    def test_all_evidence_and_terminal_checksum_are_synced_before_visibility(self):
        replace = h.os.replace
        sync = h.sync_bundle
        synced = []
        def flush(root,files):
            sync(root,files)
            synced.extend(files)
        def observe(source,destination):
            if Path(destination)==self.root/'run.finished.ndjson':
                self.assertFalse(Path(destination).exists())
                files=h.verify_manifest(self.root,Path(source))
                self.assertEqual(set(files.values())|{self.root/'SHA256SUMS'},set(synced))
                self.assertEqual(h.parse_run_directory(self.root).status,'running')
            return replace(source,destination)
        with patch.object(h,'sync_bundle',side_effect=flush),patch.object(h.os,'replace',side_effect=observe):
            self.assertEqual(h.finish(self.root)['status'],'done')
        self.assert_checksums()

    def test_interrupted_final_rename_replays_without_changing_prepared_manifest(self):
        replace=h.os.replace
        def interrupt(source,destination):
            if Path(destination)==self.root/'run.finished.ndjson':raise InterruptedError('before final rename')
            return replace(source,destination)
        with patch.object(h.os,'replace',side_effect=interrupt),self.assertRaises(InterruptedError):h.finish(self.root)
        self.assertFalse((self.root/'run.finished.ndjson').exists())
        self.assertEqual(h.parse_run_directory(self.root).status,'running')
        before={name:(path.read_bytes(),path.stat().st_mtime_ns)
                for name,path in h.public_files(self.root).items()}
        self.assertEqual(h.finish(self.root)['status'],'done')
        for name,value in before.items():
            path=self.root/name
            self.assertEqual((path.read_bytes(),path.stat().st_mtime_ns),value)
        self.assert_checksums()

    def test_directory_sync_interruption_after_visibility_is_immutable_and_replayable(self):
        sync=h.sync_directory
        def interrupt(path):
            if (self.root/'run.finished.ndjson').exists():raise InterruptedError('after rename before directory fsync')
            return sync(path)
        with patch.object(h,'sync_directory',side_effect=interrupt),self.assertRaises(InterruptedError):h.finish(self.root)
        self.assert_checksums()  # Even this visibility edge exposes a complete bundle.
        before={name:(path.read_bytes(),path.stat().st_mtime_ns)
                for name,path in h.public_files(self.root).items()}
        self.assertEqual(h.finish(self.root)['status'],'done')
        self.assertEqual({name:(path.read_bytes(),path.stat().st_mtime_ns)
                for name,path in h.public_files(self.root).items()},before)

    def test_completed_bundle_with_missing_or_corrupt_checksums_is_not_rewritten(self):
        h.finish(self.root)
        finished=(self.root/'run.finished.ndjson').read_bytes()
        (self.root/'SHA256SUMS').write_text('corrupt\n')
        with self.assertRaises(ValueError):h.finish(self.root)
        self.assertEqual((self.root/'run.finished.ndjson').read_bytes(),finished)
        self.assertEqual((self.root/'SHA256SUMS').read_text(),'corrupt\n')

    def test_failed_flush_cannot_publish_completion(self):
        with patch.object(h,'sync_bundle',side_effect=OSError('fsync failed')),self.assertRaises(OSError):
            h.finish(self.root)
        self.assertFalse((self.root/'run.finished.ndjson').exists())
        self.assertEqual(h.parse_run_directory(self.root).status,'running')
        self.assertEqual(h.finish(self.root)['status'],'done')
        self.assert_checksums()


    @unittest.skipUnless(importlib.util.find_spec('psycopg'), 'M2 worker dependencies required; exercised by Data validation')
    def test_real_m2_consumer_rejects_interrupted_publication_and_accepts_complete_replay(self):
        from data.datasets.ground_truth_worker import validate_complete_run
        write=h.atomic_text
        def interrupt(path,text):
            if path.name=='SHA256SUMS':raise InterruptedError('manifest write interrupted')
            return write(path,text)
        with patch.object(h,'atomic_text',side_effect=interrupt),self.assertRaises(InterruptedError):h.finish(self.root)
        self.assertIsNone(validate_complete_run(self.root))
        self.assertEqual(h.parse_run_directory(self.root).status,'running')
        h.finish(self.root)
        self.assertEqual(validate_complete_run(self.root).status,'done')
        self.assert_checksums()

    def test_killed_publisher_before_terminal_rename_can_be_replayed(self):
        import signal
        import subprocess
        import sys
        child = '''
import os, signal, sys
from pathlib import Path
from infra.ansible.files import network_handoff as h
root = Path(sys.argv[1])
replace = os.replace
def kill_before_terminal(source, destination):
    if Path(destination) == root / 'run.finished.ndjson':
        os.kill(os.getpid(), signal.SIGKILL)
    return replace(source, destination)
h.os.replace = kill_before_terminal
h.finish(root)
'''
        result = subprocess.run([sys.executable,'-B','-c',child,str(self.root)],
                                cwd=REPO,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,-signal.SIGKILL,result.stderr)
        self.assertFalse((self.root/'run.finished.ndjson').exists())
        self.assertEqual(h.parse_run_directory(self.root).status,'running')
        before={name:(path.read_bytes(),path.stat().st_mtime_ns)
                for name,path in h.public_files(self.root).items()}
        self.assertEqual(h.finish(self.root)['status'],'done')
        for name,value in before.items():
            path=self.root/name
            self.assertEqual((path.read_bytes(),path.stat().st_mtime_ns),value)
        self.assert_checksums()


    def test_changed_staged_terminal_cannot_publish_unvalidated_bytes(self):
        validate=h.validated_terminal
        def change_after_validation(root,pending):
            record=validate(root,pending)
            value=json.loads(pending.read_text());value['duration_s']=0
            pending.write_text(json.dumps(value)+'\n')
            return record
        with patch.object(h,'validated_terminal',side_effect=change_after_validation),self.assertRaises(ValueError):
            h.finish(self.root)
        self.assertFalse((self.root/'run.finished.ndjson').exists())
        self.assertEqual(h.parse_run_directory(self.root).status,'running')
        self.assertEqual(h.finish(self.root)['status'],'done')
        self.assert_checksums()
