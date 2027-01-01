"""Kernel-backed syntax checking in an empty network namespace; never installs rules."""
import subprocess
from pathlib import Path
from infra.ansible.files import network_acl as n
from infra.ansible.files.network_integration import nft_policy

for host in n.HOSTS:
    for approved in (False, True):
        text = n.render(host, 'br-012345abcdef' if host == 'node2' else None,
                        1234 if host == 'node2' and approved else None)
        if host == 'node0' and approved:
            text = text.replace('  ip saddr 10.10.1.3 drop',
                                '  ip saddr 10.10.1.3 tcp dport 22 return\n  ip saddr 10.10.1.3 drop')
        subprocess.run(['unshare', '--net', 'nft', '--check', '-f', '-'],
                       input=text, text=True, check=True, timeout=20)
subprocess.run(['unshare', '--net', 'nft', '--check', '-f', '-'],
               input=nft_policy(), text=True, check=True, timeout=20)
print('All six ACL variants and restricted proxy INPUT policy pass nft --check; no rules applied')

subprocess.run(['unshare','--net','nft','--check','-f','-'], input=(Path(__file__).resolve().parents[2]/'monitoring/ml-worker/metrics.nft').read_text(), text=True, check=True, timeout=20)
print('Scoped ML metrics policy passes nft --check in an isolated namespace')
