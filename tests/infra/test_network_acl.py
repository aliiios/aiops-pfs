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
