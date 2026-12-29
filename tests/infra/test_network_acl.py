"""Offline ACL policy and transaction regressions; never call a real firewall."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from infra.ansible.files import network_acl as n


class PolicyTests(unittest.TestCase):
    def test_lab_host_exception_never_allows_forwarded_containers(self):
        text = n.render('node2', 'br-012345abcdef', 1234)
        out = text.split(' chain output {')[1].split(' chain forward {')[0]
        forward = text.split(' chain forward {')[1]
        self.assertIn('meta skuid 1234 return', out)
        self.assertNotIn('skuid', forward)
        self.assertNotIn('iifname', forward)  # Alternate Docker bridges cannot bypass.
        for ip in ('10.10.1.1', '10.10.1.2'):
            self.assertIn('ip daddr ' + ip + ' drop', out)
            self.assertIn('ip daddr ' + ip + ' drop', forward)
        self.assertLess(out.index('tcp dport 22'), out.index('ip daddr 10.10.1.1 drop'))

    def test_preexisting_lab_initiated_sessions_are_not_exempted(self):
        for host in n.HOSTS:
            text = n.render(host, 'br-012345abcdef' if host == 'node2' else None)
            self.assertNotIn('ct state established,related return', text)
            self.assertIn('ct state established,related ct direction reply return', text)

    def test_post_dnat_filter_matches_original_private_destination(self):
        for host in ('node0', 'node1'):
            text = n.render(host)
            self.assertIn('ct original ip daddr ' + n.HOSTS[host] + ' drop', text)
            self.assertIn('ip saddr 10.10.1.3 drop', text)
            self.assertNotIn('flush ruleset', text)
            self.assertNotIn('5432', text)  # M2 filtering remains independently authoritative.
            self.assertNotIn('172.20.', text)  # Internal M2/M4 flows untouched.

    def test_policy_validation_rejects_injection_or_privileged_sender(self):
        for host, bridge, uid in [('other', None, None), ('node2', 'x"; drop', None),
                                  ('node2', 'br-012345abcdef', 0), ('node0', None, 123)]:
            with self.subTest(host=host, bridge=bridge, uid=uid), self.assertRaises(ValueError):
                n.render(host, bridge, uid)

    def test_no_sender_exception_by_default(self):
        self.assertNotIn('tcp dport 22', n.render('node2', 'br-012345abcdef'))
        with self.assertRaises(ValueError):
            n.policy({'host': 'node0', 'sync_exception_approved': 'yes'})
        with self.assertRaises((ValueError, FileNotFoundError)):
            n.policy({'host': 'node0', 'sync_exception_approved': True})
        self.assertNotIn('tcp dport 22', n.render('node1'))

    def test_atomic_replacement_never_flushes_other_owners(self):
        self.assertEqual(n.replace('', 'new'), 'new')
        self.assertEqual(n.replace('old', ''), 'delete table inet aiops_m1\n')


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'state'
        self.patches = [patch.object(n, 'STATE', self.root),
                        patch.object(n, 'preflight', return_value='desired'),
                        patch.object(n, 'snapshot', side_effect=['', 'installed']),
                        patch.object(n, 'run', return_value='')]
        # Files belong to the test user; the state ownership check is separately exercised.
        for p in self.patches: p.start(); self.addCleanup(p.stop)
        self.root.mkdir(mode=0o700)
        self.config = {'host': 'node2', 'sync_exception_approved': False}

    def apply(self):
        # Mock stat owner only on the test state directory, never production paths.
        original = Path.stat
        def stat(path, *a, **kw):
            result = original(path, *a, **kw)
            if path == self.root:
                values = list(result); values[4] = 0
                return __import__('os').stat_result(values)
            return result
        with patch.object(Path, 'stat', stat):
            n.transaction('apply', self.config)

    def test_rollback_armed_before_rule_mutation_and_confirm_checks_drift(self):
        self.apply()
        calls = n.run.call_args_list
        self.assertEqual(calls[0].args[:2], ('nft', '--check'))
        self.assertEqual(calls[1].args[0], 'systemd-run')
        self.assertEqual(calls[2].args[:2], ('nft', '-f'))
        state = json.loads((self.root / 'pending.json').read_text())
        self.assertEqual(state['before'], '')
        self.assertEqual(state['after'], 'installed')
        n.snapshot.side_effect = None; n.snapshot.return_value = 'drift'
        with self.assertRaisesRegex(ValueError, 'drift'):
            self.invoke('confirm', state['token'])
        self.assertTrue((self.root / 'pending.json').exists())

    def invoke(self, action, token):
        original = Path.stat
        def stat(path, *a, **kw):
            result = original(path, *a, **kw)
            if path == self.root:
                values = list(result); values[4] = 0
                return __import__('os').stat_result(values)
            return result
        with patch.object(Path, 'stat', stat): n.transaction(action, token=token)

    def test_failed_application_restores_only_owned_table(self):
        n.run.side_effect = ['', '', RuntimeError('apply failed'), '', '']
        n.snapshot.side_effect = ['', 'partial']
        with self.assertRaisesRegex(RuntimeError, 'apply failed'):
            self.apply()
        self.assertFalse((self.root / 'pending.json').exists())
        self.assertEqual(n.run.call_args_list[3].kwargs['text'], 'delete table inet aiops_m1\n')

    def test_confirm_and_idempotent_second_apply(self):
        self.apply()
        state = json.loads((self.root / 'pending.json').read_text())
        n.snapshot.side_effect = None; n.snapshot.return_value = 'installed'
        self.invoke('confirm', state['token'])
        self.assertFalse((self.root / 'pending.json').exists())
        n.run.reset_mock()
        self.apply()
        n.run.assert_not_called()

    def test_expired_confirmation_and_wrong_token_fail_closed(self):
        self.apply()
        state = json.loads((self.root / 'pending.json').read_text())
        with self.assertRaises(ValueError): self.invoke('confirm', 'wrong')
        with patch.object(n.time, 'time', return_value=state['deadline'] + 1):
            with self.assertRaisesRegex(ValueError, 'expired'):
                self.invoke('confirm', state['token'])
        self.assertTrue((self.root / 'pending.json').exists())

    def test_failed_rollback_retains_recovery_pointer(self):
        self.apply()
        state = json.loads((self.root / 'pending.json').read_text())
        n.snapshot.side_effect = None; n.snapshot.return_value = 'partial'
        n.run.side_effect = RuntimeError('restore failed')
        with self.assertRaises(RuntimeError): self.invoke('rollback', state['token'])
        self.assertTrue((self.root / 'pending.json').exists())

    def test_atomic_state_interruption_leaves_recoverable_previous_configuration(self):
        # Test every publication boundary after a timer has been armed. No real
        # nft/systemd operation occurs; rollback reads the on-disk recovery pointer.
        for point in ('file_fsync', 'replace', 'directory_fsync'):
            with self.subTest(point=point):
                self.root.joinpath('accepted.json').write_text(json.dumps({'after':'previous','digest':'old'}))
                n.snapshot.side_effect=['previous','installed']
                n.run.reset_mock();self.apply()
                pending=self.root/'pending.json'
                old=json.loads(pending.read_text());new=dict(old,after='updated snapshot')
                if point=='file_fsync':
                    context=patch.object(n.os,'fsync',side_effect=InterruptedError('write interrupted'))
                elif point=='replace':
                    context=patch.object(n.os,'replace',side_effect=InterruptedError('rename interrupted'))
                else:
                    context=patch.object(n,'sync_directory',side_effect=InterruptedError('directory sync interrupted'))
                with context,self.assertRaises(InterruptedError):n.publish_state(pending,new)
                state=json.loads(pending.read_text())
                self.assertEqual(state['before'],'previous')
                self.assertEqual(state['token'],old['token'])
                self.assertEqual(state['after'],'updated snapshot' if point=='directory_fsync' else 'installed')
                n.snapshot.side_effect=None;n.snapshot.return_value='partially activated'
                n.run.reset_mock()
                self.invoke('rollback',old['token'])
                self.assertEqual(n.run.call_args_list[0].kwargs['text'],
                                 'delete table inet aiops_m1\nprevious')
                self.assertFalse(pending.exists())

    def test_initial_state_failure_precedes_timer_and_any_rule_application(self):
        n.snapshot.side_effect=['']
        with patch.object(n.os,'fsync',side_effect=OSError('disk sync failed')):
            with self.assertRaises(OSError):self.apply()
        self.assertFalse((self.root/'pending.json').exists())
        self.assertEqual(len(n.run.call_args_list),1)
        self.assertEqual(n.run.call_args.args[:2],('nft','--check'))

    def test_state_mode_durability_and_publication_order(self):
        pending=self.root/'pending.json';state={'before':'previous'}
        actual_replace=n.os.replace;actual_fsync=n.os.fsync;events=[]
        def replace(source,target):
            self.assertFalse(pending.exists())
            self.assertEqual(json.loads(Path(source).read_text()),state)
            self.assertEqual(Path(source).stat().st_mode & 0o777,0o600)
            events.append('replace');return actual_replace(source,target)
        def fsync(fd):
            events.append('fsync');return actual_fsync(fd)
        with patch.object(n.os,'replace',side_effect=replace),patch.object(n.os,'fsync',side_effect=fsync):
            n.publish_state(pending,state)
        self.assertEqual(events,['fsync','replace','fsync'])
        self.assertEqual(pending.stat().st_mode & 0o777,0o600)
        self.assertEqual(list(self.root.glob('*.tmp')),[])

    def test_killed_partial_writer_does_not_damage_independent_rollback(self):
        import multiprocessing
        import os
        import signal
        self.root.joinpath('accepted.json').write_text(json.dumps({'after':'previous','digest':'old'}))
        n.snapshot.side_effect=['previous','installed'];self.apply()
        pending=self.root/'pending.json';old=pending.read_bytes()
        state=json.loads(old)
        def killed_writer():
            def interrupted_dump(value,stream,**kwargs):
                stream.write('{"before":');stream.flush()
                os.kill(os.getpid(),signal.SIGKILL)
            with patch.object(n.json,'dump',side_effect=interrupted_dump):
                n.publish_state(pending,dict(state,after='new snapshot'))
        child=multiprocessing.get_context('fork').Process(target=killed_writer)
        child.start();child.join(5)
        if child.is_alive():
            child.kill();child.join();self.fail('state writer exceeded test deadline')
        self.assertEqual(child.exitcode,-signal.SIGKILL)
        self.assertEqual(pending.read_bytes(),old)
        self.assertTrue(list(self.root.glob('.pending.json-*.tmp')))
        n.snapshot.side_effect=None;n.snapshot.return_value='installed';n.run.reset_mock()
        self.invoke('rollback',state['token'])
        self.assertEqual(n.run.call_args_list[0].kwargs['text'],'delete table inet aiops_m1\nprevious')
        self.assertFalse(pending.exists())

    def test_failed_confirmation_promotion_keeps_timer_and_recovery_pointer(self):
        self.apply();pending=self.root/'pending.json'
        state=json.loads(pending.read_text());before=pending.read_bytes()
        n.snapshot.side_effect=None;n.snapshot.return_value='installed';n.run.reset_mock()
        with patch.object(n.os,'replace',side_effect=OSError('promotion failed')):
            with self.assertRaises(OSError):self.invoke('confirm',state['token'])
        n.run.assert_not_called()  # In particular, timer stop never ran.
        self.assertEqual(pending.read_bytes(),before)
        self.invoke('rollback',state['token'])
        self.assertEqual(n.run.call_args_list[0].args[:2],('nft','-f'))
        self.assertFalse(pending.exists())

    def test_confirmation_commits_directory_before_disarming_timer(self):
        self.apply();state=json.loads((self.root/'pending.json').read_text())
        n.snapshot.side_effect=None;n.snapshot.return_value='installed';n.run.reset_mock()
        real_sync=n.sync_directory;events=[]
        def sync(path):
            self.assertTrue((self.root/'accepted.json').exists())
            n.run.assert_not_called()
            real_sync(path);events.append('durable')
        def stop(*args,**kwargs):
            self.assertEqual(events,['durable']);events.append('stop')
        with patch.object(n,'sync_directory',side_effect=sync):
            n.run.side_effect=stop
            self.invoke('confirm',state['token'])
        self.assertEqual(events,['durable','stop'])

    def test_interrupted_confirm_after_rename_is_recovered_without_rollback(self):
        self.apply();state=json.loads((self.root/'pending.json').read_text())
        n.snapshot.side_effect=None;n.snapshot.return_value='installed';n.run.reset_mock()
        with patch.object(n,'sync_directory',side_effect=InterruptedError('killed before directory fsync')):
            with self.assertRaises(InterruptedError):self.invoke('confirm',state['token'])
        n.run.assert_not_called()
        self.assertFalse((self.root/'pending.json').exists())
        accepted=(self.root/'accepted.json').read_bytes()
        with patch.object(n,'sync_directory',wraps=n.sync_directory) as sync:
            self.invoke('rollback',state['token'])
            sync.assert_called_once_with(self.root)
        n.run.assert_not_called()
        self.assertEqual((self.root/'accepted.json').read_bytes(),accepted)
        self.invoke('confirm',state['token'])
        n.run.assert_not_called()

    def test_interrupted_timer_stop_cannot_undo_durably_confirmed_transaction(self):
        self.apply();state=json.loads((self.root/'pending.json').read_text())
        n.snapshot.side_effect=None;n.snapshot.return_value='installed';n.run.reset_mock()
        n.run.side_effect=InterruptedError('killed before stopping timer')
        with self.assertRaises(InterruptedError):self.invoke('confirm',state['token'])
        self.assertTrue((self.root/'accepted.json').exists())
        n.run.side_effect=None;n.run.reset_mock()
        self.invoke('rollback',state['token'])
        n.run.assert_not_called()

    def test_old_confirmed_timer_never_rolls_back_new_pending_generation(self):
        self.apply();old=json.loads((self.root/'pending.json').read_text())
        n.snapshot.side_effect=None;n.snapshot.return_value='installed'
        self.invoke('confirm',old['token'])
        newer=dict(old,token='different-new-token',after='new rules')
        n.publish_state(self.root/'pending.json',newer)
        before=(self.root/'pending.json').read_bytes();n.run.reset_mock()
        self.invoke('rollback',old['token'])
        n.run.assert_not_called()
        self.assertEqual((self.root/'pending.json').read_bytes(),before)
