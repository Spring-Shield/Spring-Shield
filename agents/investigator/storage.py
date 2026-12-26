"""Persist immutable, scoped inputs and versioned investigation reports."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from contract import ContractError, validate_message

ROOT = Path(__file__).resolve().parent


class MissingRecord(RuntimeError):
    """A case or rule version has not arrived yet."""


def encode(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def scope_key(scope):
    return scope["application"], scope["company"]


class Store:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS input_records (
                    kind TEXT NOT NULL, application TEXT NOT NULL, company TEXT NOT NULL,
                    id TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY (kind, application, company, id, revision)
                );
                CREATE TABLE IF NOT EXISTS admin_inbox (
                    investigation_id TEXT PRIMARY KEY, application TEXT NOT NULL, company TEXT NOT NULL,
                    incident_id TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL,
                    sent INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(application, company, incident_id, revision)
                );
                CREATE TABLE IF NOT EXISTS case_reports (
                    application TEXT NOT NULL, company TEXT NOT NULL, incident_id TEXT NOT NULL,
                    revision INTEGER NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY (application, company, incident_id, revision)
                );
            """)

    def put(self, message):
        validate_message(message)
        kind = message["type"]
        if kind == "alert":
            raise ContractError("Alerts are work requests and cannot be stored as input records.")
        record = message[kind]
        version = record["version" if kind == "rule" else "revision"]
        key = (kind, *scope_key(message["scope"]), record["id"], version)
        data = encode(record)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO input_records VALUES (?, ?, ?, ?, ?, ?)", (*key, data))
            existing = db.execute("""SELECT data FROM input_records
                WHERE kind = ? AND application = ? AND company = ? AND id = ? AND revision = ?""",
                                  key).fetchone()[0]
            if existing != data:
                raise ContractError("This record already has different data at that revision.")

    def record(self, kind, scope, record_id, revision):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT data FROM input_records
                WHERE kind = ? AND application = ? AND company = ? AND id = ? AND revision = ?""",
                             (kind, *scope_key(scope), record_id, revision)).fetchone()
        if row is None:
            raise MissingRecord(f"Waiting for {kind} {record_id} revision {revision}.")
        return json.loads(row[0])

    def latest(self, kind, scope, record_id):
        with closing(self.connect()) as db:
            return db.execute("""SELECT MAX(revision) FROM input_records
                WHERE kind = ? AND application = ? AND company = ? AND id = ?""",
                              (kind, *scope_key(scope), record_id)).fetchone()[0]

    def report(self, scope, incident_id, revision):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT data FROM case_reports
                WHERE application = ? AND company = ? AND incident_id = ? AND revision = ?""",
                             (*scope_key(scope), incident_id, revision)).fetchone()
        return json.loads(row[0]) if row else None

    def save_report(self, scope, incident_id, revision, report):
        key = (*scope_key(scope), incident_id, revision)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO case_reports VALUES (?, ?, ?, ?, ?)", (*key, encode(report)))
            row = db.execute("""SELECT data FROM case_reports
                WHERE application = ? AND company = ? AND incident_id = ? AND revision = ?""",
                             key).fetchone()
        return json.loads(row[0])

    def reviewed(self, scope, incident_id, revision):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT data FROM admin_inbox WHERE application=? AND company=?
                                AND incident_id=? AND revision=?""",
                             (*scope_key(scope), incident_id, revision)).fetchone()
        return json.loads(row[0]) if row else None

    def finish_review(self, report):
        """Commit the final result and local administrator handoff together."""
        key = (*scope_key(report["scope"]), report["incident_id"], report["revision"])
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM admin_inbox WHERE investigation_id=?",
                             (report["investigation_id"],)).fetchone()
            if row:
                return json.loads(row[0])
            draft = report.get("rule_draft")
            if draft:
                latest = db.execute("""SELECT MAX(revision) FROM input_records
                    WHERE kind='rule' AND application=? AND company=? AND id=?""",
                                    (*key[:2], draft["id"])).fetchone()[0]
                if latest != draft["base_version"]:
                    report = {**report, "rule_draft": None, "status": "stale_draft",
                              "outcome": "manual_review",
                              "recommendation": "Rule changed during review. Recheck the latest version."}
            data = encode(report)
            db.execute("INSERT INTO admin_inbox VALUES (?, ?, ?, ?, ?, ?, 0)",
                       (report["investigation_id"], *key, data))
            db.execute("INSERT OR REPLACE INTO case_reports VALUES (?, ?, ?, ?, ?)", (*key, data))
            return report

    def pending(self, investigation_id):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM admin_inbox WHERE investigation_id=? AND sent=0",
                              (investigation_id,)).fetchone() is not None

    def mark_sent(self, investigation_id):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE admin_inbox SET sent=1 WHERE investigation_id=?", (investigation_id,))

    def inbox(self, scope):
        with closing(self.connect()) as db:
            rows = db.execute("""SELECT data, sent FROM admin_inbox WHERE application=? AND company=?
                                 ORDER BY rowid DESC""", scope_key(scope)).fetchall()
        keys = ("incident_id", "revision", "status", "corrections", "investigation_id")
        return [{**{k: report[k] for k in keys}, "published": bool(sent)}
                for data, sent in rows for report in [json.loads(data)]]
