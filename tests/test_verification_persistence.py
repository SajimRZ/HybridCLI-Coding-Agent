import json
import os
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from core.verification.models import (
    StageVerificationReport,
    VerificationCheck,
    VerificationResult,
    VerificationStatus,
)
from core.verification.persistence import (
    VerificationPersistenceError,
    deserialize_report,
    get_report_for_attempt,
    get_report_row_for_attempt,
    list_report_rows_for_stage,
    list_report_rows_for_task,
    list_reports_for_stage,
    list_reports_for_task,
    load_report,
    report_artifact_path,
    save_report,
    serialize_report,
)


def _sample_report(*, task_id="task-1", stage_id="implement", attempt=1, status=VerificationStatus.PASSED, configured=True, blocking=False):
    return StageVerificationReport(
        task_id=task_id,
        stage_id=stage_id,
        attempt=attempt,
        status=status,
        results=(
            VerificationResult(
                verifier="artifact_exists",
                status=VerificationStatus.PASSED,
                checks=(
                    VerificationCheck(
                        name="file_exists",
                        status=VerificationStatus.PASSED,
                        message="Found",
                        details={"path": "out.json", "exists": True},
                    ),
                ),
                summary="artifact exists",
                error=None,
                metadata={"duration_ms": 1},
            ),
            VerificationResult(
                verifier="json_schema",
                status=VerificationStatus.FAILED,
                checks=(
                    VerificationCheck(
                        name="schema",
                        status=VerificationStatus.FAILED,
                        message="bad",
                        details={"error_count": 1, "errors": [{"path": "name", "message": "missing"}]},
                    ),
                ),
                summary="schema failed",
                error=None,
                metadata={"validator": "Draft202012Validator"},
            ),
        ),
        started_at="2026-01-01T00:00:00+00:00",
        finished_at="2026-01-01T00:00:01+00:00",
        configured=configured,
        required_count=1,
        optional_count=1,
        blocking=blocking,
    )


def _make_db(root: Path) -> Database:
    db = Database(root / "brain.db")
    db.execute(
        "INSERT INTO tasks(id,workflow_name,workflow_version,user_request,status,current_stage,task_dir,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        ("task-1", "demo", "1.0", "req", "QUEUED", "implement", str(root / "task-1"), "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
    )
    db.commit()
    return db


class VerificationPersistenceTests(unittest.TestCase):
    def test_serialize_deserialize_round_trip_preserves_full_report(self):
        report = _sample_report(status=VerificationStatus.FAILED, blocking=True)
        payload = serialize_report(report)
        loaded = deserialize_report(payload)
        self.assertEqual(loaded, report)
        self.assertEqual(payload["results"][0]["checks"][0]["details"]["path"], "out.json")
        self.assertEqual(payload["results"][1]["metadata"]["validator"], "Draft202012Validator")
        self.assertEqual(payload["status"], "FAILED")

    def test_save_and_retrieve_complete_report(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = _make_db(root)
            try:
                report = _sample_report(status=VerificationStatus.FAILED, blocking=True)
                path = report_artifact_path(root / "task-1", "implement", 1)
                meta = save_report(db, report, path)
                self.assertTrue(path.is_file())
                self.assertEqual(meta["task_id"], "task-1")
                row = get_report_row_for_attempt(db, "task-1", "implement", 1)
                self.assertIsNotNone(row)
                self.assertTrue(row["configured"])
                self.assertTrue(row["blocking"])
                loaded = get_report_for_attempt(db, "task-1", "implement", 1)
                self.assertEqual(loaded, report)
            finally:
                db.close()

    def test_preserves_unconfigured_skipped_and_empty_reports(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = _make_db(root)
            try:
                unconfigured = StageVerificationReport(
                    task_id="task-1", stage_id="analyze", attempt=1, status=VerificationStatus.SKIPPED,
                    results=(), started_at="2026-01-01T00:00:00+00:00", finished_at="2026-01-01T00:00:01+00:00",
                    configured=False, required_count=0, optional_count=0, blocking=False,
                )
                empty = StageVerificationReport(
                    task_id="task-1", stage_id="analyze", attempt=2, status=VerificationStatus.PASSED,
                    results=(), started_at="2026-01-01T00:00:02+00:00", finished_at="2026-01-01T00:00:03+00:00",
                    configured=True, required_count=0, optional_count=0, blocking=False,
                )
                save_report(db, unconfigured, report_artifact_path(root / "task-1", "analyze", 1))
                save_report(db, empty, report_artifact_path(root / "task-1", "analyze", 2))
                r1 = get_report_for_attempt(db, "task-1", "analyze", 1)
                r2 = get_report_for_attempt(db, "task-1", "analyze", 2)
                self.assertTrue(r1.is_unconfigured)
                self.assertFalse(r2.is_unconfigured)
                self.assertTrue(r2.configured)
                self.assertEqual(r2.results, ())
            finally:
                db.close()

    def test_history_lookup_by_task_stage_attempt(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = _make_db(root)
            try:
                for attempt in (1, 2):
                    report = _sample_report(stage_id="implement", attempt=attempt, status=VerificationStatus.FAILED if attempt == 1 else VerificationStatus.PASSED, blocking=attempt == 1)
                    save_report(db, report, report_artifact_path(root / "task-1", "implement", attempt))
                other = _sample_report(stage_id="verify", attempt=1, status=VerificationStatus.PASSED)
                save_report(db, other, report_artifact_path(root / "task-1", "verify", 1))

                task_rows = list_report_rows_for_task(db, "task-1")
                stage_rows = list_report_rows_for_stage(db, "task-1", "implement")
                self.assertEqual(len(task_rows), 3)
                self.assertEqual([r["attempt"] for r in stage_rows], [1, 2])
                self.assertIsNone(get_report_for_attempt(db, "task-1", "implement", 99))
                reports = list_reports_for_stage(db, "task-1", "implement")
                self.assertEqual([r.attempt for r in reports], [1, 2])
                self.assertEqual(list_reports_for_task(db, "task-1")[-1].stage_id, "verify")
            finally:
                db.close()

    def test_duplicate_attempt_rejected_and_original_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = _make_db(root)
            try:
                report = _sample_report(attempt=1)
                path = report_artifact_path(root / "task-1", "implement", 1)
                save_report(db, report, path)
                with self.assertRaises(VerificationPersistenceError):
                    save_report(db, report, path)
                loaded = get_report_for_attempt(db, "task-1", "implement", 1)
                self.assertEqual(loaded, report)
            finally:
                db.close()

    def test_malformed_json_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text("{nope", encoding="utf-8")
            with self.assertRaises(VerificationPersistenceError) as ctx:
                load_report(p)
            self.assertIn("Malformed verification report JSON", str(ctx.exception))

    def test_invalid_report_shape_rejected(self):
        with self.assertRaises(VerificationPersistenceError):
            deserialize_report({"task_id": "t"})  # missing fields

    def test_db_write_failure_does_not_leave_artifact(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = _make_db(root)
            try:
                report = _sample_report(attempt=1)
                path = report_artifact_path(root / "task-1", "implement", 1)
                db.close()  # force DB failure
                with self.assertRaises(VerificationPersistenceError):
                    save_report(db, report, path)
                self.assertFalse(path.exists())
                self.assertFalse(path.with_suffix('.json.tmp').exists())
            finally:
                try:
                    db.close()
                except Exception:
                    pass

    def test_artifact_write_failure_raises(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = _make_db(root)
            try:
                report = _sample_report(attempt=1)
                # make parent a file to force write failure
                blocker = root / "task-1" / "stages" / "implement"
                blocker.parent.mkdir(parents=True, exist_ok=True)
                blocker.write_text("not a dir", encoding="utf-8")
                path = blocker / "attempt_1_verification.json"
                with self.assertRaises(VerificationPersistenceError):
                    save_report(db, report, path)
                self.assertIsNone(get_report_row_for_attempt(db, "task-1", "implement", 1))
            finally:
                db.close()

    def test_fresh_db_init_has_verification_table(self):
        with tempfile.TemporaryDirectory() as td:
            db = Database(Path(td) / "fresh.db")
            try:
                rows = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='verification_reports'").fetchall()
                self.assertEqual(len(rows), 1)
            finally:
                db.close()

    def test_existing_old_schema_db_migrates_additively_and_preserves_data(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "old.db"
            conn = __import__('sqlite3').connect(db_path)
            conn.executescript("""
            CREATE TABLE tasks (
                id TEXT PRIMARY KEY, workflow_name TEXT NOT NULL, workflow_version TEXT NOT NULL,
                user_request TEXT NOT NULL, status TEXT NOT NULL, current_stage TEXT NOT NULL,
                task_dir TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, event_type TEXT NOT NULL,
                details TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(task_id) REFERENCES tasks(id)
            );
            CREATE TABLE stage_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, stage_id TEXT NOT NULL,
                attempt INTEGER NOT NULL, status TEXT NOT NULL, input_path TEXT NOT NULL,
                output_path TEXT, error TEXT, started_at TEXT NOT NULL, finished_at TEXT,
                FOREIGN KEY(task_id) REFERENCES tasks(id), UNIQUE(task_id, stage_id, attempt)
            );
            INSERT INTO tasks VALUES('t1','demo','1.0','req','QUEUED','s1','/tmp/t1','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00');
            INSERT INTO task_events(task_id,event_type,details,created_at) VALUES('t1','TASK_CREATED','ok','2026-01-01T00:00:00+00:00');
            """)
            conn.commit(); conn.close()

            db = Database(db_path)
            try:
                # old data preserved
                task = db.execute("SELECT * FROM tasks WHERE id='t1'").fetchone()
                self.assertIsNotNone(task)
                ev = db.execute("SELECT * FROM task_events WHERE task_id='t1'").fetchall()
                self.assertEqual(len(ev), 1)
                # new table exists
                rows = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='verification_reports'").fetchall()
                self.assertEqual(len(rows), 1)
            finally:
                db.close()

    def test_repeated_initialization_safe(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "rep.db"
            db1 = Database(db_path)
            db1.execute("INSERT INTO tasks(id,workflow_name,workflow_version,user_request,status,current_stage,task_dir,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        ("task-1", "demo", "1.0", "req", "QUEUED", "s1", "t", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"))
            db1.commit(); db1.close()
            db2 = Database(db_path)
            try:
                task = db2.execute("SELECT * FROM tasks WHERE id='task-1'").fetchone()
                self.assertIsNotNone(task)
            finally:
                db2.close()
            db3 = Database(db_path)
            db3.close()

    def test_persisted_report_survives_database_reload(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "brain.db"
            db = _make_db(root)
            report = _sample_report(status=VerificationStatus.ERROR, blocking=True)
            path = report_artifact_path(root / "task-1", "implement", 1)
            save_report(db, report, path)
            db.close()

            reloaded = Database(db_path)
            try:
                self.assertEqual(get_report_for_attempt(reloaded, "task-1", "implement", 1), report)
                self.assertEqual(len(list_reports_for_task(reloaded, "task-1")), 1)
                self.assertTrue(path.is_file())
                self.assertEqual(load_report(path), report)
            finally:
                reloaded.close()


if __name__ == "__main__":
    unittest.main()
