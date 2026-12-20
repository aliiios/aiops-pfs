
"""Tests for UTC-aligned ETL scheduling."""

import unittest

from data.etl.scheduler import (
    next_tick_after,
    delay_after_cycle,
)


class TestScheduler(unittest.TestCase):

    def test_next_tick(self):
        self.assertEqual(
            next_tick_after(138, 18),
            198,
        )

    def test_before_tick(self):
        self.assertEqual(
            next_tick_after(130, 18),
            138,
        )

    def test_no_schedule_drift(self):
        delay = delay_after_cycle(
            started_at=138,
            finished_at=140,
            interval_s=60,
            align_second=18,
        )

        self.assertEqual(delay, 58)

    def test_overdue_cycle(self):
        delay = delay_after_cycle(
            started_at=138,
            finished_at=200,
            interval_s=60,
            align_second=18,
        )

        self.assertEqual(delay, 0)

    def test_backlog(self):
        delay = delay_after_cycle(
            started_at=138,
            finished_at=140,
            interval_s=60,
            align_second=18,
            backlog=True,
        )

        self.assertEqual(delay, 1)

    def test_unaligned_mode(self):
        delay = delay_after_cycle(
            started_at=138,
            finished_at=140,
            interval_s=60,
        )

        self.assertEqual(delay, 60)

    def test_invalid_alignment(self):
        with self.assertRaises(ValueError):
            next_tick_after(138, 10)


if __name__ == "__main__":
    unittest.main()
