"""Bounded retry policies that preserve source errors and server cooldowns."""

import json
import sqlite3
import time

from dnrrvp.resilience import TRANSIENT_REASONS
from dnrrvp.storage import now


def requeue_transient_errors(db):
    """Keep successful pages; restore only transport failures to the frontier."""
    changed = 0
    with db:
        for table, key in (
            ("portal_jobs", "id"),
            ("portal_details", "url"),
            ("portal_nested", "url"),
        ):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                continue
            for ident, error in db.execute(
                f"SELECT {key},error FROM {table} WHERE status='error'"
            ).fetchall():
                if error not in TRANSIENT_REASONS:
                    continue
                db.execute(
                    "INSERT INTO events(kind,detail,created_at) VALUES('portal_transport_requeued',?,?)",
                    (json.dumps({"table": table, "key": ident, "error": error}), now()),
                )
                db.execute(
                    f"UPDATE {table} SET status='pending',error=NULL WHERE {key}=?", (ident,)
                )
                changed += 1
    return changed


def recovery_progress(database):
    if not database.exists():
        return 0
    with sqlite3.connect(database) as db:
        return (
            sum(
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("portal_pages", "portal_nested_pages")
            )
            + db.execute("SELECT count(*) FROM portal_details WHERE status='saved'").fetchone()[0]
        )


def requeue_detail_source_errors(db):
    """One further attempt per failed detail URL; keep original evidence."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='portal_nested'").fetchone():
        return 0
    retried = {
        json.loads(r[0])["url"]
        for r in db.execute("SELECT detail FROM events WHERE kind='portal_detail_source_retry'")
    }
    changed = 0
    with db:
        for url, error in db.execute(
            "SELECT url,error FROM portal_nested WHERE status='error'"
        ).fetchall():
            if url in retried or not (error or "").split(":", 1)[0] in (
                "detail_grid_rows_missing",
                "detail_grid_source_error",
                "source_error_html",
            ):
                continue
            db.execute(
                "INSERT INTO events(kind,detail,created_at) VALUES('portal_detail_source_retry',?,?)",
                (json.dumps({"url": url, "error": error}), now()),
            )
            db.execute("UPDATE portal_nested SET status='pending',error=NULL WHERE url=?", (url,))
            changed += 1
    return changed


def release_local_hourly_wait(db, limit, clock=time.time):
    """A raised local budget must never cancel a server-directed cooldown."""
    event = db.execute(
        "SELECT detail FROM events WHERE kind='traffic_stop' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    state = db.execute(
        "SELECT until,failures FROM traffic_state WHERE domain='tracuuhoadon.gdt.gov.vn'"
    ).fetchone()
    if not event or not state or state[1] or not state[0]:
        return False
    detail = json.loads(event[0])
    if detail.get("reason") != "hourly_budget" or detail.get("retry_after_epoch") != state[0]:
        return False
    count = db.execute(
        "SELECT count(*) FROM traffic_requests WHERE domain='tracuuhoadon.gdt.gov.vn' AND ts>?",
        (clock() - 3600,),
    ).fetchone()[0]
    if count >= limit:
        return False
    with db:
        db.execute("UPDATE traffic_state SET until=0 WHERE domain='tracuuhoadon.gdt.gov.vn'")
    return True
