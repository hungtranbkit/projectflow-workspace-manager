import sqlite3
import unittest
from unittest.mock import Mock

from app.services.cleanup_worker import CleanupWorker


class ScriptedStop:
    def __init__(self):
        self.waits = []
        self.stopped = False

    def wait(self, seconds):
        self.waits.append(seconds)
        return self.stopped

    def set(self):
        self.stopped = True


class CleanupWorkerTickTest(unittest.TestCase):
    def test_failed_tick_waits_and_next_tick_reconciles(self):
        for failure in ("due query", "state query", "event write"):
            with self.subTest(failure=failure):
                db = Mock()
                manager = Mock()
                worker = CleanupWorker(db, manager, poll_seconds=17)
                worker._stop = stop = ScriptedStop()
                queries = []

                def all_rows(sql, *_):
                    queries.append((len(stop.waits), sql))
                    if len(stop.waits) == 1:
                        if failure == "due query" or (
                            failure == "state query" and "status IN" in sql
                        ):
                            raise sqlite3.OperationalError("database locked")
                        if failure == "event write" and "CLEANUP_ELIGIBLE" in sql:
                            return [{"id": 1}, {"id": 2}]
                    return []

                db.all.side_effect = all_rows
                if failure == "event write":
                    manager.cleanup.side_effect = RuntimeError("cleanup failed")
                    db.event.side_effect = sqlite3.OperationalError("database locked")

                def recovered():
                    self.assertEqual(stop.waits, [17, 17])
                    worker.stop()

                worker.on_reconcile = Mock(side_effect=recovered)
                with self.assertLogs("app.services.cleanup_worker", level="ERROR") as logs:
                    worker._loop()

                self.assertEqual(len(logs.records), 1)
                self.assertEqual(stop.waits, [17, 17, 17])
                worker.on_reconcile.assert_called_once_with()
                self.assertEqual(
                    sum("CLEANUP_ELIGIBLE" in sql for _, sql in queries), 2
                )
                if failure == "event write":
                    manager.cleanup.assert_called_once_with(1)
                    db.event.assert_called_once()
                else:
                    manager.cleanup.assert_not_called()
                    db.event.assert_not_called()
                manager.health_check.assert_not_called()

    def test_repeated_start_keeps_one_worker_and_stop_interrupts_wait(self):
        db = Mock()
        db.all.return_value = []
        worker = CleanupWorker(db, Mock(), poll_seconds=60)
        worker.start()
        thread = worker._thread
        try:
            worker.start()
            self.assertIs(worker._thread, thread)
            self.assertTrue(thread.is_alive())
        finally:
            worker.stop()
            thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
