"""A store of the test's own: a new SQLite file, or (BPM_STORE=firestore) the emulator emptied."""
from unittest import mock

import db

sqlite_only = db.STORE != "sqlite"  # for unittest.skipIf: tests of SQLite itself


def use_fresh_store(test, sqlite_path):
    patcher = mock.patch.object(db, "DB_PATH", sqlite_path)
    patcher.start()
    test.addCleanup(patcher.stop)
    if db.STORE == "firestore":
        import db_firestore
        db_firestore.clear_emulator()
