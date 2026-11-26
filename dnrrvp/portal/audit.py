"""Check saved pages against raw responses, counts and checksums."""

import hashlib
import json
from pathlib import Path

from dnrrvp.parsing import integer
from dnrrvp.storage import now

from .constants import DEFAULT_ROWS
from .parsing import parse_grid, verify_scope


def audit_outputs(jobs, rows=DEFAULT_ROWS):
    errors = []
    pages = 0
    for page in jobs.db.execute(
        "SELECT p.*,j.params FROM portal_pages p JOIN portal_jobs j ON j.id=p.job ORDER BY job,page"
    ):
        try:
            body = Path(page["raw_path"]).read_bytes()
            if hashlib.sha256(body).hexdigest() != page["sha256"]:
                raise ValueError("raw_checksum_mismatch")
            value, items = parse_grid(body, page["page"], rows)
            verify_scope(value, json.loads(page["params"]))
            saved = [
                json.loads(r[0])
                for r in jobs.db.execute(
                    "SELECT payload FROM portal_items WHERE job=? AND page=? ORDER BY ordinal",
                    (page["job"], page["page"]),
                )
            ]
            if (
                saved != items
                or len(saved) != page["count"]
                or integer(value["records"]) != page["records"]
                or integer(value["total"]) != page["total"]
            ):
                raise ValueError("saved_content_mismatch")
            if not page["records"]:
                proof = jobs.db.execute(
                    "SELECT proof FROM portal_empty_checks WHERE job=?", (page["job"],)
                ).fetchone()
                jobs.verify_empty(
                    json.loads(proof[0]) if proof else None, rows, json.loads(page["params"])
                )
            pages += 1
        except (OSError, ValueError) as exc:
            errors.append({"job": page["job"], "page": page["page"], "error": str(exc)})
    for job in jobs.db.execute("SELECT * FROM portal_jobs WHERE status='complete'"):
        found = [
            r[0]
            for r in jobs.db.execute(
                "SELECT page FROM portal_pages WHERE job=? ORDER BY page", (job["id"],)
            )
        ]
        count = jobs.db.execute(
            "SELECT count(*) FROM portal_items WHERE job=?", (job["id"],)
        ).fetchone()[0]
        if (
            found != list(range(1, max(1, job["expected_pages"]) + 1))
            or count != job["expected_records"]
        ):
            errors.append({"job": job["id"], "error": "incomplete_job"})
    for detail in jobs.db.execute("SELECT * FROM portal_details WHERE status='saved'"):
        try:
            if (
                hashlib.sha256(Path(detail["raw_path"]).read_bytes()).hexdigest()
                != detail["sha256"]
            ):
                raise ValueError("detail_checksum_mismatch")
        except (OSError, ValueError) as exc:
            errors.append({"url": detail["url"], "error": str(exc)})
    for page in jobs.db.execute(
        "SELECT p.*,n.root FROM portal_nested_pages p JOIN portal_nested n ON n.url=p.url"
    ):
        try:
            raw = Path(page["raw_path"]).read_bytes()
            if (
                hashlib.sha256(raw).hexdigest() != page["sha256"]
                or json.loads(raw) != json.loads(page["data"])
                or len(json.loads(raw)[page["root"]]) != page["count"]
            ):
                raise ValueError("detail_grid_content_mismatch")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({"url": page["url"], "page": page["page"], "error": str(exc)})
    return {
        "generated_at": now(),
        "passed": not errors,
        "checked_pages": pages,
        "errors": errors,
    }
