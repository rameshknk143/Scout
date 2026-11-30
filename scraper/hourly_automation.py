"""Durable SQLite job ledger shared by the phone workers.

RECONSTRUCTED MODULE — READ BEFORE INSTALLING ON THE PHONE.

``phone_production.py`` imports ``Ledger`` from here, but this module was
never committed to the repo: it lived only on the Moto G85 (under
``/opt/scout``) alongside the hourly runner, so a clean clone could not even
import the phone worker and its tests could not run. This file rebuilds the
module from the exact contract ``phone_production.py`` uses, plus the
behaviour recorded in the Desk notes (single-instance unique slot claim,
uncertain attempts preserved without blind replay, interrupted jobs never
re-run). It is NOT the original phone-local file.

Do NOT install this on the phone blindly. Before any phone install, compare
it against the phone's own copy over authorised ADB
(``/opt/scout/hourly_automation.py`` and the backup under
``/opt/scout/recovery/five-page-20261026``): if the phone copy differs, the
phone copy wins and this file must be updated to match it first. Then verify
on the phone with ``phone_production.py --once`` and a Supabase readback of
``source='phone-spapi'`` rows before letting Supervisor run it unattended.

Contract (everything ``phone_production.py`` relies on):

* ``Ledger(path)`` opens (creating if needed) a SQLite database at ``path``
  and exposes it as ``.db``. ``main()`` runs one UPDATE against ``.db``
  directly, marking ``'running'`` jobs ``'interrupted'`` at startup.
* ``claim(pipeline, slot)`` returns True only the first time a slot is
  seen; any existing row for that pipeline/slot — success, failed, paused
  or interrupted — makes it return False, so a slot is never captured twice.
* ``finish(pipeline, slot, status, ...)`` records the outcome. Only the
  keyword arguments actually passed are overwritten, so a later finish that
  records only a delivery does not wipe an earlier capture count.
"""

import json
import sqlite3
import time
from pathlib import Path


class Ledger:
    """Single-instance, no-blind-replay job ledger backed by SQLite."""

    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db = sqlite3.connect(self.db_path, timeout=15)
        # CREATE TABLE IF NOT EXISTS never alters an existing phone database;
        # on the phone the jobs table already exists with this shape.
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS jobs("
            "pipeline TEXT NOT NULL, slot INTEGER NOT NULL, "
            "status TEXT NOT NULL, started REAL, finished REAL, "
            "attempts INTEGER NOT NULL DEFAULT 0, error TEXT, "
            "captured INTEGER, delivered INTEGER, result TEXT, "
            "PRIMARY KEY(pipeline, slot))"
        )
        self.db.commit()

    def claim(self, pipeline, slot):
        """Claim a slot once. True on first claim, False if already seen."""
        with self.db:
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO jobs(pipeline, slot, status, started) "
                "VALUES(?, ?, 'running', ?)",
                (pipeline, slot, time.time()),
            )
        return cursor.rowcount == 1

    def finish(self, pipeline, slot, status, *, captured=None, delivered=None,
               attempts=None, error=None, result=None):
        """Record the outcome of a claimed slot.

        Only the fields passed in are overwritten. Finishing a slot that was
        never claimed is a no-op (no row is created, no error is raised).
        """
        fields = ["status=?", "finished=?"]
        values = [status, time.time()]
        if captured is not None:
            fields.append("captured=?")
            values.append(captured)
        if delivered is not None:
            fields.append("delivered=?")
            values.append(delivered)
        if attempts is not None:
            fields.append("attempts=?")
            values.append(attempts)
        if error is not None:
            fields.append("error=?")
            values.append(error)
        if result is not None:
            fields.append("result=?")
            values.append(json.dumps(result))
        values.extend([pipeline, slot])
        with self.db:
            self.db.execute(
                "UPDATE jobs SET " + ", ".join(fields)
                + " WHERE pipeline=? AND slot=?",
                values,
            )

    def close(self):
        self.db.close()
