from __future__ import annotations
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
 id TEXT PRIMARY KEY, workflow_name TEXT NOT NULL, workflow_version TEXT NOT NULL,
 user_request TEXT NOT NULL, status TEXT NOT NULL, current_stage TEXT NOT NULL,
 task_dir TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
 event_type TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL,
 FOREIGN KEY(task_id) REFERENCES tasks(id)
);
CREATE TABLE IF NOT EXISTS stage_runs (
 id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, stage_id TEXT NOT NULL,
 attempt INTEGER NOT NULL, status TEXT NOT NULL, input_path TEXT NOT NULL,
 output_path TEXT, error TEXT, started_at TEXT NOT NULL, finished_at TEXT,
 FOREIGN KEY(task_id) REFERENCES tasks(id), UNIQUE(task_id, stage_id, attempt)
);
CREATE TABLE IF NOT EXISTS verification_reports (
 id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, stage_id TEXT NOT NULL,
 attempt INTEGER NOT NULL, status TEXT NOT NULL, configured INTEGER NOT NULL,
 blocking INTEGER NOT NULL, required_count INTEGER NOT NULL, optional_count INTEGER NOT NULL,
 report_path TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
 created_at TEXT NOT NULL,
 FOREIGN KEY(task_id) REFERENCES tasks(id), UNIQUE(task_id, stage_id, attempt)
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_task_events_task_id ON task_events(task_id);
CREATE INDEX IF NOT EXISTS idx_stage_runs_task_id ON stage_runs(task_id);
CREATE INDEX IF NOT EXISTS idx_verification_reports_task_id ON verification_reports(task_id);
CREATE INDEX IF NOT EXISTS idx_verification_reports_task_stage ON verification_reports(task_id, stage_id);
"""

class Database:
 def __init__(self, path: Path):
  self.path=path; self.path.parent.mkdir(parents=True,exist_ok=True)
  self.connection=sqlite3.connect(self.path, timeout=30)
  self.connection.row_factory=sqlite3.Row
  self.connection.execute("PRAGMA foreign_keys = ON")
  self.connection.execute("PRAGMA journal_mode = WAL")
  self.connection.executescript(SCHEMA); self.connection.commit()
 def execute(self, sql: str, parameters: tuple=()): return self.connection.execute(sql,parameters)
 def commit(self): self.connection.commit()
 def close(self): self.connection.close()
