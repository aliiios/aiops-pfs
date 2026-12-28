"""Nettoyage garanti du pare-feu du script scripts/m4/netsplit_check.py (review M1 sur #67).

Ces tests n'ont besoin ni de root ni d'iptables : un faux iptables garde les regles en memoire.
La coupure reelle (root + iptables + PostgreSQL) se lance a part avec le script lui-meme.
"""

import importlib.util
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "m4" / "netsplit_check.py"
spec = importlib.util.spec_from_file_location("netsplit_check", SCRIPT)
ns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ns)


class FakeIptables:
    """Chaine INPUT en memoire ; peut echouer au n-ieme ajout."""

    def __init__(self, rules=None, fail_on_insert: int | None = None) -> None:
        self.rules: list[list[str]] = list(rules or [])
        self.inserts = 0
        self.fail_on_insert = fail_on_insert

    def __call__(self, cmd, check=False, capture_output=False, text=False):
        assert cmd[0] == "iptables" and cmd[2] == "INPUT"
        action, rule = cmd[1], cmd[3:]
        if action == "-S":
            out = "-P INPUT ACCEPT\n" + "".join(
                "-A INPUT " + " ".join(f'"{a}"' if " " in a else a for a in r) + "\n" for r in self.rules)
            return subprocess.CompletedProcess(cmd, 0, out, "")
        if action == "-I":
            self.inserts += 1
            if self.inserts == self.fail_on_insert:
                if check:
                    raise subprocess.CalledProcessError(1, cmd)
                return subprocess.CompletedProcess(cmd, 1, "", "")
            self.rules.insert(0, rule)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if action == "-D":
            if rule in self.rules:
                self.rules.remove(rule)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if check:
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "")
        raise AssertionError(cmd)


OTHER = ["-i", "eth0", "-p", "tcp", "--dport", "22", "-j", "ACCEPT"]   # regle de quelqu'un d'autre


def test_rules_are_marked_and_removed_after_a_normal_run():
    ipt = FakeIptables([OTHER])
    fw = ns.Firewall(run=ipt)
    with fw.cut(41000):
        assert len(ipt.rules) == 3 and all(ns.MARK in " ".join(r) for r in ipt.rules[:2])
    assert ipt.rules == [OTHER] and fw.clean


def test_failure_while_adding_the_second_rule_removes_the_first():
    ipt = FakeIptables(fail_on_insert=2)
    fw = ns.Firewall(run=ipt)
    with pytest.raises(subprocess.CalledProcessError):
        with fw.cut(41000):
            pytest.fail("le bloc ne doit pas s'executer")
    assert ipt.rules == [] and fw.clean


def test_ctrl_c_during_the_cut_removes_the_rules():
    ipt = FakeIptables()
    fw = ns.Firewall(run=ipt)
    with pytest.raises(KeyboardInterrupt):
        with fw.cut(41000):
            raise KeyboardInterrupt
    assert ipt.rules == [] and fw.clean


@pytest.mark.skipif(sys.platform == "win32", reason="signaux POSIX")
@pytest.mark.parametrize("sig", ["SIGTERM", "SIGHUP"])
def test_stop_signal_during_the_cut_removes_the_rules_and_restores_handlers(sig):
    ipt = FakeIptables()
    fw = ns.Firewall(run=ipt)
    number = getattr(signal, sig)
    before = signal.getsignal(number)
    with pytest.raises(ns.Interrupted):
        with fw.cut(41000):
            os.kill(os.getpid(), number)
            signal.pause() if hasattr(signal, "pause") else None
    assert ipt.rules == [] and fw.clean
    assert signal.getsignal(number) is before


def test_leftovers_of_a_killed_run_are_purged_and_others_kept():
    ipt = FakeIptables([ns.Firewall.rule(40000, "sport"), OTHER, ns.Firewall.rule(40000, "dport")])
    fw = ns.Firewall(run=ipt)
    assert fw.purge_leftovers() == 2
    assert ipt.rules == [OTHER] and fw.listed() == []


def test_unclean_end_is_reported():
    ipt = FakeIptables()
    fw = ns.Firewall(run=ipt)
    with fw.cut(41000):
        ipt.rules.append(ns.Firewall.rule(42000, "sport"))   # regle marquee restee en place
    assert fw.clean is False
