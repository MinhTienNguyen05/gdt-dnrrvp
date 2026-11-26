import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


class Store:
    def __init__(self, path="data/dnrrvp.sqlite3"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""PRAGMA journal_mode=WAL; PRAGMA busy_timeout=10000;
        CREATE TABLE IF NOT EXISTS catalog(parent TEXT,code TEXT,payload TEXT,
          PRIMARY KEY(parent,code));
        CREATE TABLE IF NOT EXISTS discoveries(parent TEXT PRIMARY KEY,status TEXT,count INTEGER);
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,parent TEXT,child TEXT,
          status TEXT DEFAULT 'pending',next_page INTEGER DEFAULT 1,rows INTEGER,
          expected_records INTEGER,expected_total INTEGER,error TEXT,updated_at TEXT);
        CREATE TABLE IF NOT EXISTS pages(task_id TEXT,page INTEGER,count INTEGER,
          fingerprint TEXT,raw_sha256 TEXT,raw_path TEXT,session TEXT,fetched_at TEXT,
          PRIMARY KEY(task_id,page));
        CREATE TABLE IF NOT EXISTS items(task_id TEXT,page INTEGER,ordinal INTEGER,payload TEXT,
          PRIMARY KEY(task_id,page,ordinal));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,kind TEXT,detail TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS report_results(task_id TEXT PRIMARY KEY,status TEXT,
          count INTEGER,raw_path TEXT,raw_sha256 TEXT,error TEXT,fetched_at TEXT);
        CREATE TABLE IF NOT EXISTS report_items(task_id TEXT,ordinal INTEGER,payload TEXT,
          PRIMARY KEY(task_id,ordinal));
        CREATE TABLE IF NOT EXISTS recovery_queries(id INTEGER PRIMARY KEY,task_id TEXT,page INTEGER,
          rows INTEGER,raw_path TEXT,raw_sha256 TEXT,error TEXT,fetched_at TEXT,
          tax_hint TEXT NOT NULL DEFAULT '',UNIQUE(task_id,page,rows,tax_hint));
        CREATE TABLE IF NOT EXISTS recovery_items(task_id TEXT,fingerprint TEXT,query_id INTEGER,
          ordinal INTEGER,payload TEXT,PRIMARY KEY(task_id,fingerprint));
        CREATE TABLE IF NOT EXISTS unit_reconciliations(task_id TEXT PRIMARY KEY,
          api_digest TEXT,report_sha256 TEXT,count INTEGER,verified_at TEXT);
        CREATE TABLE IF NOT EXISTS recovery_quarantine(task_id TEXT,fingerprint TEXT,
          query_id INTEGER,ordinal INTEGER,payload TEXT,reason TEXT,quarantined_at TEXT);
        CREATE TABLE IF NOT EXISTS recovery_query_history(original_id INTEGER PRIMARY KEY,
          task_id TEXT,detail TEXT,requeued_at TEXT);
        """)
        columns = {r["name"] for r in self.db.execute("PRAGMA table_info(tasks)")}
        for name, definition in {
            "attempts": "INTEGER DEFAULT 0",
            "retry_at": "REAL DEFAULT 0",
        }.items():
            if name not in columns:
                self.db.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")
        page_columns = {r["name"] for r in self.db.execute("PRAGMA table_info(pages)")}
        if "verification" not in page_columns:
            self.db.execute("ALTER TABLE pages ADD COLUMN verification TEXT")
        self.db.execute("CREATE INDEX IF NOT EXISTS tasks_ready ON tasks(status,retry_at,attempts)")
        self.db.commit()
        if "tax_hint" not in {
            r["name"] for r in self.db.execute("PRAGMA table_info(recovery_queries)")
        }:
            try:
                self.db.executescript("""BEGIN IMMEDIATE;
                CREATE TABLE recovery_queries_v2(id INTEGER PRIMARY KEY,task_id TEXT,page INTEGER,
                  rows INTEGER,raw_path TEXT,raw_sha256 TEXT,error TEXT,fetched_at TEXT,
                  tax_hint TEXT NOT NULL DEFAULT '',UNIQUE(task_id,page,rows,tax_hint));
                INSERT INTO recovery_queries_v2(id,task_id,page,rows,raw_path,raw_sha256,error,fetched_at)
                  SELECT id,task_id,page,rows,raw_path,raw_sha256,error,fetched_at FROM recovery_queries;
                DROP TABLE recovery_queries;
                ALTER TABLE recovery_queries_v2 RENAME TO recovery_queries;
                COMMIT;""")
            except Exception:
                self.db.rollback()
                raise

    def event(self, kind, detail):
        with self.db:
            self.db.execute(
                "INSERT INTO events(kind,detail,created_at) VALUES(?,?,?)",
                (kind, json.dumps(detail, ensure_ascii=False), now()),
            )

    def catalog(self, parent, items):
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO catalog VALUES(?,?,?)",
                [(parent, str(x["ma"]), json.dumps(x, ensure_ascii=False)) for x in items],
            )
            self.db.execute(
                "INSERT OR REPLACE INTO discoveries VALUES(?,?,?)",
                (parent, "complete" if items else "empty_unverified", len(items)),
            )

    def plan(self, rows):
        with self.db:
            for row in self.db.execute(
                "SELECT parent,code FROM catalog WHERE parent!=''"
            ).fetchall():
                if (
                    self.db.execute(
                        "SELECT status FROM discoveries WHERE parent=?", (row["parent"],)
                    ).fetchone()[0]
                    != "complete"
                ):
                    continue
                self.db.execute(
                    "INSERT OR IGNORE INTO tasks(id,parent,child,rows,updated_at) VALUES(?,?,?,?,?)",
                    (row["parent"] + "/" + row["code"], row["parent"], row["code"], rows, now()),
                )
            # Upgrade only tasks with no committed pages. Existing pagination
            # remains pinned to its original size, including interrupted tasks.
            self.db.execute(
                """UPDATE tasks SET rows=? WHERE expected_records IS NULL
              AND status IN ('pending','retry') AND NOT EXISTS
              (SELECT 1 FROM pages WHERE task_id=tasks.id)""",
                (rows,),
            )

    def tasks(self, parent=None):
        query = "SELECT * FROM tasks WHERE status IN ('pending','running','retry') AND retry_at<=?"
        ready = [
            dict(x)
            for x in self.db.execute(
                query
                + (" AND parent=?" if parent else "")
                + " ORDER BY attempts, CASE WHEN expected_records IS NULL THEN 0 ELSE 1 END,parent,child",
                (time.time(), parent) if parent else (time.time(),),
            )
        ]
        from dnrrvp.resilience import TRANSIENT_REASONS

        urgent = []
        fresh = []
        retry = []
        pause_errors = {"hourly_budget", "server_cooldown", "request_budget", "page_budget"}
        for task in ready:
            if (
                task["status"] == "running"
                or task["status"] == "retry"
                and task["error"] in (TRANSIENT_REASONS | pause_errors)
            ):
                urgent.append(task)
            elif task["status"] == "retry":
                retry.append(task)
            else:
                fresh.append(task)
        # Resume interrupted transport work first; then alternate 3 fresh units
        # with one due retry so neither group can starve the other.
        ordered = list(urgent)
        for offset in range(max((len(fresh) + 2) // 3, len(retry))):
            ordered.extend(fresh[offset * 3 : offset * 3 + 3])
            ordered.extend(retry[offset : offset + 1])
        return ordered

    def requeue_failed(self):
        targets = [
            dict(r)
            for r in self.db.execute(
                "SELECT id,status,next_page,error,attempts,retry_at FROM tasks WHERE status IN ('retry','blocked')"
            )
        ]
        with self.db:
            self.db.execute(
                "UPDATE tasks SET status='retry',attempts=0,retry_at=MAX(retry_at,?),updated_at=? WHERE status IN ('retry','blocked')",
                (time.time(), now()),
            )
        self.event("operator_retry_round", {"count": len(targets), "units": targets})
        return len(targets)

    def defer(self, task, error, max_attempts=3):
        row = self.db.execute("SELECT attempts FROM tasks WHERE id=?", (task["id"],)).fetchone()
        attempts = row[0] + 1
        status = "retry" if attempts < max_attempts else "blocked"
        due = time.time() + min(900 * 2 ** (attempts - 1), 3600)
        with self.db:
            self.db.execute(
                "UPDATE tasks SET status=?,attempts=?,retry_at=?,error=?,updated_at=? WHERE id=?",
                (status, attempts, due, error, now(), task["id"]),
            )
        self.event(
            "unit_deferred",
            {
                "task": task["id"],
                "error": error,
                "attempts": attempts,
                "retry_at": due,
                "status": status,
            },
        )
        return status

    def mark_source_unavailable(self, unit_ids, reason):
        """Operator decision: unit stays blocked at the source after retries.

        Only 'blocked' or 'retry' units can be marked. Saved pages/items are kept and the unit
        is reported as an explicit exception, never as complete.
        """
        if not reason or not reason.strip():
            raise ValueError("reason_required")
        marked = []
        with self.db:
            for unit in unit_ids:
                row = self.db.execute("SELECT * FROM tasks WHERE id=?", (unit,)).fetchone()
                if row is None:
                    raise ValueError(f"unknown_unit:{unit}")
                if row["status"] not in ("blocked", "retry"):
                    raise ValueError(f"unit_not_blocked:{unit}:{row['status']}")
                saved = self.db.execute(
                    "SELECT COUNT(*) FROM items WHERE task_id=?", (unit,)
                ).fetchone()[0]
                self.db.execute(
                    "UPDATE tasks SET status='source_unavailable',error=?,updated_at=? WHERE id=?",
                    (f"{row['error']}: {reason.strip()}", now(), unit),
                )
                marked.append(
                    {
                        "task": unit,
                        "last_error": row["error"],
                        "next_page": row["next_page"],
                        "expected_records": row["expected_records"],
                        "saved_records": saved,
                        "reason": reason.strip(),
                    }
                )
        for detail in marked:
            self.event("unit_source_unavailable", detail)
        return marked

    def status(self, task, status, error=None):
        with self.db:
            self.db.execute(
                "UPDATE tasks SET status=?,error=?,updated_at=? WHERE id=?",
                (status, error, now(), task["id"]),
            )

    def save(self, task, parsed, path, session):
        current = self.db.execute("SELECT * FROM tasks WHERE id=?", (task["id"],)).fetchone()
        page = parsed["page"]
        if current["expected_records"] is not None and (
            current["expected_records"] != parsed["records"]
            or current["expected_total"] != parsed["total"]
        ):
            raise ValueError("source_changed_during_query")
        if page != current["next_page"]:
            raise ValueError("checkpoint_mismatch")
        fingerprint = digest(parsed["items"])
        if parsed.get("empty_candidate"):
            from dnrrvp.parsing import verify_empty

            verify_empty(parsed.get("verification"), task, Path(path).read_text())
        if (
            parsed["items"]
            and self.db.execute(
                "SELECT 1 FROM pages WHERE task_id=? AND fingerprint=? AND page!=?",
                (task["id"], fingerprint, page),
            ).fetchone()
        ):
            raise ValueError("duplicate_page_content")
        raw = Path(path).read_bytes()
        mismatch = parsed.get("count_mismatch", False)
        if not parsed["next_page"]:
            previous = self.db.execute(
                "SELECT COALESCE(SUM(count),0) FROM pages WHERE task_id=? AND page!=?",
                (task["id"], page),
            ).fetchone()[0]
            mismatch = mismatch or previous + len(parsed["items"]) != parsed["records"]
        old = self.db.execute(
            "SELECT count,fingerprint FROM pages WHERE task_id=? AND page=?", (task["id"], page)
        ).fetchone()
        if old and old["fingerprint"] != fingerprint:
            previous_payloads = {
                digest(json.loads(r[0]))
                for r in self.db.execute(
                    "SELECT payload FROM items WHERE task_id=? AND page=?", (task["id"], page)
                )
            }
            if not previous_payloads.issubset({digest(x) for x in parsed["items"]}):
                raise ValueError("page_content_changed")
        progressed = old is None or len(parsed["items"]) > old[0]
        with self.db:
            self.db.execute(
                """INSERT OR REPLACE INTO pages
                (task_id,page,count,fingerprint,raw_sha256,raw_path,session,fetched_at,verification)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    task["id"],
                    page,
                    len(parsed["items"]),
                    fingerprint,
                    hashlib.sha256(raw).hexdigest(),
                    str(Path(path).resolve()),
                    session,
                    now(),
                    json.dumps(parsed.get("verification")),
                ),
            )
            self.db.execute("DELETE FROM items WHERE task_id=? AND page=?", (task["id"], page))
            self.db.executemany(
                "INSERT INTO items VALUES(?,?,?,?)",
                [
                    (task["id"], page, i, json.dumps(x, ensure_ascii=False))
                    for i, x in enumerate(parsed["items"], 1)
                ],
            )
            self.db.execute(
                """UPDATE tasks SET status=?,next_page=?,expected_records=?,expected_total=?,
              error=NULL,updated_at=?,attempts=CASE WHEN ? THEN 0 ELSE attempts END,retry_at=0 WHERE id=?""",
                (
                    "running" if parsed["next_page"] or mismatch else "complete",
                    page if mismatch else (parsed["next_page"] or page),
                    parsed["records"],
                    parsed["total"],
                    now(),
                    progressed,
                    task["id"],
                ),
            )
        return mismatch

    def summary(self):
        statuses = dict(self.db.execute("SELECT status,COUNT(*) FROM tasks GROUP BY status"))
        provinces = self.db.execute("SELECT COUNT(*) FROM catalog WHERE parent='' ").fetchone()[0]
        done = self.db.execute(
            "SELECT COUNT(*) FROM discoveries WHERE parent!='' AND status='complete'"
        ).fetchone()[0]
        covered = (
            bool(provinces)
            and done == provinces
            and bool(statuses)
            and sum(statuses.values())
            == self.db.execute("SELECT COUNT(*) FROM catalog WHERE parent!=''").fetchone()[0]
        )
        exceptions = [
            dict(r)
            for r in self.db.execute(
                """SELECT t.id,t.next_page,t.expected_records,t.error,t.updated_at,
                (SELECT COUNT(*) FROM items i WHERE i.task_id=t.id) AS saved_records
                FROM tasks t WHERE t.status='source_unavailable' ORDER BY t.id"""
            )
        ]
        return {
            "generated_at": now(),
            "provinces": provinces,
            "catalogs_complete": done,
            "units": self.db.execute("SELECT COUNT(*) FROM catalog WHERE parent!=''").fetchone()[0],
            "tasks": statuses,
            "pages": self.db.execute("SELECT COUNT(*) FROM pages").fetchone()[0],
            "records": self.db.execute(
                "SELECT (SELECT COUNT(*) FROM items)+(SELECT COUNT(*) FROM recovery_items)"
            ).fetchone()[0],
            "primary_records": self.db.execute("SELECT COUNT(*) FROM items").fetchone()[0],
            "recovered_records": self.db.execute("SELECT COUNT(*) FROM recovery_items").fetchone()[
                0
            ],
            "report_records": self.db.execute("SELECT COUNT(*) FROM report_items").fetchone()[0],
            "report_units": self.db.execute(
                "SELECT COUNT(*) FROM report_results WHERE status='saved'"
            ).fetchone()[0],
            "next_unit_retry_at": self.db.execute(
                "SELECT MIN(retry_at) FROM tasks WHERE status='retry'"
            ).fetchone()[0],
            "unfinished_units": [
                dict(r)
                for r in self.db.execute("""SELECT id,next_page,attempts,retry_at,error,status
             FROM tasks WHERE status IN ('retry','blocked') ORDER BY retry_at LIMIT 50""")
            ],
            "complete": covered
            and all(k in ("complete", "reconciled") for k in statuses),
            "complete_with_exceptions": covered
            and bool(statuses.get("source_unavailable"))
            and all(k in ("complete", "reconciled", "source_unavailable") for k in statuses),
            "exceptions": exceptions,
        }
