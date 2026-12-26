"""Regression tests using synthetic cgroup counters and storage-free mappings."""

import io
import signal
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from lab.scenarios import ram_pressure as ram


class TestParameters(unittest.TestCase):
    def test_defaults(self):
        args = ram.parse_args(["--duration", "1"])
        self.assertEqual((args.duration, args.allocation_mib, args.cutoff_mib), (1, 180, 230))

    def test_custom_limits(self):
        args = ram.parse_args("--duration 300 --allocation-mib 1 --cutoff-mib 100".split())
        self.assertEqual((args.duration, args.allocation_mib, args.cutoff_mib), (300, 1, 100))

    def test_invalid_parameters(self):
        for command in (
            "", "--duration 0", "--duration 301", "--duration x",
            "--duration 1 --allocation-mib 0", "--duration 1 --allocation-mib 181",
            "--duration 1 --allocation-mib -2", "--duration 1 --allocation-mib 1.5",
            "--duration 1 --cutoff-mib 180", "--duration 1 --cutoff-mib 231",
            "--duration 1 --cutoff-mib 0", "--duration 1 --bad",
        ):
            with self.subTest(command=command), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    ram.parse_args(command.split())
                self.assertEqual(error.exception.code, 2)


class FakeMapping:
    """Check consecutive page writes without storing any page contents."""

    def __init__(self, size):
        self.size = size
        self.next_offset = 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def __setitem__(self, offset, value):
        if self.closed or offset != self.next_offset or offset >= self.size or value != 1:
            raise AssertionError("Unexpected page write")
        self.next_offset += ram.mmap.PAGESIZE


class TestRamPressure(unittest.TestCase):
    def setUp(self):
        self.files = {
            "cgroup": "0::/\n",
            "memory.max": str(256 * ram.MIB),
            "memory.current": str(14 * ram.MIB),
            "memory.swap.current": "0",
            "memory.events": "low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\noom_group_kill 0",
            "memory.swap.events": "high 0\nmax 0\nfail 0",
        }
        self.blocks = []
        self.args = ram.parse_args("--duration 1 --allocation-mib 9".split())
        self.cutoff = 230 * ram.MIB
        self.enterContext(patch.object(Path, "read_text", lambda p: self.files[p.name]))
        self.enterContext(patch.object(ram, "log"))
        self.enterContext(patch.object(ram, "mmap"))
        ram.mmap.PAGESIZE = 4096
        ram.mmap.MAP_PRIVATE = 2
        ram.mmap.MAP_ANONYMOUS = 32
        ram.mmap.mmap.side_effect = self.allocate
        self.clock = self.enterContext(patch.object(ram, "time"))
        self.clock.monotonic.side_effect = [0, 0, 0, 1]

    def allocate(self, fd, size, flags):
        self.assertEqual((fd, flags), (-1, 34))
        self.assertTrue(0 < size <= 4 * ram.MIB)
        block = FakeMapping(size)
        self.blocks.append(block)
        return block

    def tearDown(self):
        for block in self.blocks:
            self.assertTrue(block.closed)
            self.assertEqual(block.next_offset, block.size)

    def test_unsafe_readings(self):
        for name, value in (
            ("memory.max", "max"), ("memory.max", str(128 * ram.MIB)),
            ("memory.current", str(226 * ram.MIB)), ("memory.current", "-1"),
            ("memory.current", "invalid"), ("memory.swap.current", "4096"),
            ("memory.events", ""), ("memory.swap.events", "high 0"),
        ):
            with self.subTest(name=name, value=value), patch.dict(self.files, {name: value}):
                with self.assertRaises((RuntimeError, ValueError)):
                    ram.check(self.cutoff, upcoming=4 * ram.MIB)

    def test_event_increments(self):
        _, baseline = ram.check(self.cutoff)
        for name, keys in (
            ("memory.events", ("high", "max", "oom", "oom_kill", "oom_group_kill")),
            ("memory.swap.events", ("high", "max", "fail")),
        ):
            for key in keys:
                value = self.files[name].replace(f"{key} 0", f"{key} 1")
                with self.subTest(name=name, key=key), patch.dict(self.files, {name: value}):
                    with self.assertRaisesRegex(RuntimeError, "events changed"):
                        ram.check(self.cutoff, baseline)

    def test_preflight_rejects_full_target_at_cutoff(self):
        self.files["memory.current"] = str(221 * ram.MIB)
        with self.assertRaisesRegex(RuntimeError, "Cutoff"):
            ram.run(self.args, lambda: False)
        self.assertFalse(self.blocks)

    def test_completion_and_partial_chunk(self):
        ram.run(self.args, lambda: False)
        self.assertEqual([b.size for b in self.blocks], [4 * ram.MIB, 4 * ram.MIB, ram.MIB])
        self.assertEqual(self.clock.sleep.call_count, 3)

    def test_graceful_interrupt(self):
        ram.run(self.args, lambda: bool(self.blocks))
        self.assertEqual(len(self.blocks), 1)

    def test_swap_during_ramp(self):
        self.clock.sleep.side_effect = lambda _: self.files.update({"memory.swap.current": "4096"})
        with self.assertRaisesRegex(RuntimeError, "Swap"):
            ram.run(self.args, lambda: False)
        self.assertEqual(len(self.blocks), 1)

    def test_projected_cutoff_during_ramp(self):
        def increase_usage(_):
            self.files["memory.current"] = str(227 * ram.MIB)

        self.clock.sleep.side_effect = increase_usage
        with self.assertRaisesRegex(RuntimeError, "Cutoff"):
            ram.run(self.args, lambda: False)
        self.assertEqual(len(self.blocks), 1)

    def test_oom_during_hold(self):
        def trigger_oom(_):
            if len(self.blocks) == 3:
                self.files["memory.events"] = self.files["memory.events"].replace("oom 0", "oom 1")

        self.clock.sleep.side_effect = trigger_oom
        with self.assertRaisesRegex(RuntimeError, "events changed"):
            ram.run(self.args, lambda: False)
        self.assertEqual(len(self.blocks), 3)

    def test_allocation_error(self):
        def fail_next_mapping(_):
            ram.mmap.mmap.side_effect = MemoryError

        self.clock.sleep.side_effect = fail_next_mapping
        with self.assertRaises(MemoryError):
            ram.run(self.args, lambda: False)
        self.assertEqual(len(self.blocks), 1)

    def test_sigterm_cleanup_and_exit_code(self):
        handlers = {}
        self.enterContext(patch.object(signal, "signal", side_effect=handlers.__setitem__))
        self.enterContext(patch.object(ram, "parse_args", return_value=self.args))
        self.clock.sleep.side_effect = lambda _: handlers[signal.SIGTERM](signal.SIGTERM, None)
        self.assertEqual(ram.main(), 128 + signal.SIGTERM)
        self.assertEqual(len(self.blocks), 1)


if __name__ == "__main__":
    unittest.main()
