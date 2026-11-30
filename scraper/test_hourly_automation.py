import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from hourly_automation import Ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.ledger = Ledger(Path(self.directory.name) / "automation.sqlite")
        self.addCleanup(self.ledger.close)

    def row(self, pipeline="phone-official-catalog", slot=1000):
        with sqlite3.connect(self.ledger.db_path) as db:
            return db.execute(
                "SELECT status, captured, delivered, attempts, error, result "
                "FROM jobs WHERE pipeline=? AND slot=?",
                (pipeline, slot),
            ).fetchone()

    def test_claim_first_time_only(self):
        self.assertTrue(self.ledger.claim("phone-official-catalog", 1000))
        self.assertFalse(self.ledger.claim("phone-official-catalog", 1000))
        self.assertTrue(self.ledger.claim("phone-official-catalog", 1001))
        self.assertTrue(self.ledger.claim("other-pipeline", 1000))

    def test_finish_records_outcome(self):
        self.assertTrue(self.ledger.claim("phone-official-catalog", 1000))
        self.ledger.finish(
            "phone-official-catalog", 1000, "success",
            captured=20, delivered=20,
            result={"production": True, "run_id": "moto-g85:1000"},
        )
        status, captured, delivered, attempts, error, raw = self.row()
        self.assertEqual(status, "success")
        self.assertEqual((captured, delivered), (20, 20))
        self.assertIsNone(error)
        self.assertEqual(
            json.loads(raw), {"production": True, "run_id": "moto-g85:1000"})

    def test_finished_slot_never_reclaimed(self):
        self.ledger.claim("phone-official-catalog", 1000)
        self.ledger.finish("phone-official-catalog", 1000, "success")
        self.assertFalse(self.ledger.claim("phone-official-catalog", 1000))

    def test_interrupted_slot_never_reclaimed(self):
        # Mirrors phone_production.main(): running jobs are marked
        # interrupted at startup and must never run again.
        self.ledger.claim("phone-official-catalog", 1000)
        with self.ledger.db:
            self.ledger.db.execute(
                "UPDATE jobs SET status='interrupted', finished=?, "
                "error='process_interruption_no_blind_replay' "
                "WHERE pipeline='phone-official-catalog' AND status='running'",
                (1234567,),
            )
        self.assertFalse(self.ledger.claim("phone-official-catalog", 1000))

    def test_finish_unknown_slot_is_noop(self):
        self.ledger.finish("phone-official-catalog", 9999, "failed",
                           error="capture_failed_no_blind_replay")
        self.assertIsNone(self.row(slot=9999))

    def test_finish_partial_fields_preserve_others(self):
        self.ledger.claim("phone-official-catalog", 1000)
        self.ledger.finish("phone-official-catalog", 1000, "delivery_pending",
                           captured=20)
        self.ledger.finish("phone-official-catalog", 1000, "success",
                           delivered=20)
        status, captured, delivered, attempts, error, raw = self.row()
        self.assertEqual(status, "success")
        self.assertEqual((captured, delivered), (20, 20))

    def test_finish_attempts_zero_is_recorded(self):
        # attempts=0 must not be dropped by a falsy check (paused guard).
        self.ledger.claim("phone-official-catalog", 1000)
        self.ledger.finish("phone-official-catalog", 1000, "paused",
                           attempts=0, error="thermal_or_disk_guard")
        status, captured, delivered, attempts, error, raw = self.row()
        self.assertEqual((status, attempts, error),
                         ("paused", 0, "thermal_or_disk_guard"))


if __name__ == "__main__":
    unittest.main()
