"""Persist portal pages and checkpoints in atomic SQLite transactions."""

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from dnrrvp.files import atomic_bytes
from dnrrvp.parsing import decode, integer, source_error_page
from dnrrvp.storage import digest, now

from .audit import audit_outputs
from .constants import DEFAULT_ROWS
from .exporting import export_outputs
from .parsing import (
    declared_unpaginated_limit,
    detail_grids,
    detail_urls,
    parse_grid,
    verify_scope,
)
from .schema import initialize_schema


class PortalJobs:
    """Durable work queue, source artifacts and page persistence."""

    def __init__(self, store, output="data/portal_menu"):
        self.db = store.db
        self.output = Path(output)
        initialize_schema(self.db)

    def add(self, section, params):
        ident = digest({"section": section, "params": params})
        self.db.execute(
            "INSERT OR IGNORE INTO portal_jobs(id,section,params) VALUES(?,?,?)",
            (ident, section, json.dumps(params, ensure_ascii=False)),
        )

    def archive(self, body):
        sha = hashlib.sha256(body).hexdigest()
        path = self.output / "lookup_raw" / (sha + ".bin")
        atomic_bytes(path, body)
        return str(path), sha

    def verify_empty(self, proof, rows, params=None):
        if not isinstance(proof, dict) or set(proof) != {"witness", "authentication"}:
            raise ValueError("empty_result_not_confirmed")
        artifacts = {}
        for kind, artifact in proof.items():
            raw = Path(artifact["path"]).read_bytes()
            if hashlib.sha256(raw).hexdigest() != artifact["sha256"]:
                raise ValueError("empty_proof_checksum_mismatch")
            artifacts[kind] = raw
        value, items = parse_grid(artifacts["witness"], 1, rows)
        if params is not None:
            verify_scope(value, params)
        auth = decode(artifacts["authentication"].decode())
        if (
            integer(value["records"])
            or items
            or not auth.get("captchaCode")
            or "strMess" not in auth
            or any(
                auth.get(k)
                for k in ("strMess", "actionErrors", "fieldErrors", "errors", "errorMessages")
            )
        ):
            raise ValueError("empty_result_not_confirmed")

    def save(self, job, body, rows, proof=None):
        value, items = parse_grid(body, job["next_page"], rows)
        params = json.loads(job["params"])
        verify_scope(value, params)
        path, sha = self.archive(body)
        count, total = integer(value["records"]), integer(value["total"])
        if job["expected_records"] is not None and (
            count != job["expected_records"] or total != job["expected_pages"]
        ):
            raise ValueError("source_count_changed")
        if count == 0:
            self.verify_empty(proof, rows, params)
        page = job["next_page"]
        with self.db:
            if count == 0:
                self.db.execute(
                    "INSERT OR REPLACE INTO portal_empty_checks VALUES(?,?)",
                    (job["id"], json.dumps(proof)),
                )
            self.db.execute(
                "INSERT INTO portal_pages VALUES(?,?,?,?,?,?,?,?)",
                (job["id"], page, path, sha, count, total, len(items), now()),
            )
            self.db.executemany(
                "INSERT INTO portal_items VALUES(?,?,?,?)",
                [
                    (job["id"], page, i, json.dumps(r, ensure_ascii=False))
                    for i, r in enumerate(items, 1)
                ],
            )
            self.db.execute(
                "UPDATE portal_jobs SET expected_records=?,expected_pages=?,next_page=?,status=?,error=NULL WHERE id=?",
                (
                    count,
                    total,
                    page + 1,
                    "complete" if not count or page == total else "pending",
                    job["id"],
                ),
            )
            for row in items:
                for url in detail_urls(job["section"], row):
                    self.db.execute(
                        "INSERT OR IGNORE INTO portal_details(url,status) VALUES(?,'pending')",
                        (url,),
                    )
        return items

    def error(self, job, reason, body=b""):
        path, sha = self.archive(body) if body else (None, None)
        with self.db:
            self.db.execute(
                "INSERT INTO portal_attempts(job,page,error,raw_path,sha256,fetched_at) VALUES(?,?,?,?,?,?)",
                (job["id"], job["next_page"], reason, path, sha, now()),
            )
            self.db.execute(
                "UPDATE portal_jobs SET status='error',error=?,attempts=attempts+1 WHERE id=?",
                (reason, job["id"]),
            )

    def discover_grids(self, parent_url=None):
        for row in list(
            self.db.execute(
                "SELECT d.* FROM portal_details d LEFT JOIN portal_nested_discovered x ON x.parent_url=d.url WHERE d.status='saved' AND x.parent_url IS NULL"
                + (" AND d.url=?" if parent_url else ""),
                (parent_url,) if parent_url else (),
            )
        ):
            grids = detail_grids(Path(row["raw_path"]).read_text())
            with self.db:
                for url, root, method in grids:
                    self.db.execute(
                        "INSERT OR IGNORE INTO portal_nested(url,parent_url,root,method) VALUES(?,?,?,?)",
                        (url, row["url"], root, method),
                    )
                self.db.execute("INSERT INTO portal_nested_discovered VALUES(?)", (row["url"],))

    def unpaginated_limit(self, parent_url, url):
        parent = self.db.execute(
            "SELECT raw_path FROM portal_details WHERE url=? AND status='saved'", (parent_url,)
        ).fetchone()
        try:
            text = Path(parent["raw_path"]).read_text() if parent else ""
        except OSError:
            return None
        return declared_unpaginated_limit(text, url)

    def reclassify_unpaginated(self):
        """Resolve grids saved as coverage_unknown using the page's own declaration.

        Only rows whose single saved response is below the declared load-once cap
        change; everything else keeps its status. Raw responses are untouched.
        """
        changed = 0
        for row in list(
            self.db.execute(
                "SELECT url,parent_url FROM portal_nested WHERE status='coverage_unknown' "
                "AND error='detail_pagination_not_declared'"
            )
        ):
            counts = [
                r[0]
                for r in self.db.execute(
                    "SELECT count FROM portal_nested_pages WHERE url=?", (row["url"],)
                )
            ]
            limit = self.unpaginated_limit(row["parent_url"], row["url"])
            if len(counts) == 1 and limit is not None and counts[0] < limit:
                with self.db:
                    self.db.execute(
                        "UPDATE portal_nested SET status='complete',error=NULL WHERE url=?",
                        (row["url"],),
                    )
                changed += 1
        return changed

    def save_nested(self, job, body, rows=DEFAULT_ROWS):
        if source_error_page(body):
            raise ValueError("source_error_html")
        value = decode(body.decode())
        if any(
            value.get(k)
            for k in ("strMess", "actionErrors", "errorMessages", "fieldErrors", "errors")
        ):
            raise ValueError("detail_grid_source_error")
        items = value.get(job["root"])
        if not isinstance(items, list) or any(not isinstance(r, dict) for r in items):
            raise ValueError("detail_grid_rows_missing")
        expected_id = parse_qs(urlsplit(job["url"]).query).get("id", [None])[0]
        if expected_id and value.get("id") is not None and str(value["id"]) != expected_id:
            raise ValueError("detail_grid_scope_mismatch")
        status, error = "coverage_unknown", "detail_pagination_not_declared"
        if not all(k in value for k in ("page", "total", "records")) and "parent_url" in job.keys():
            limit = self.unpaginated_limit(job["parent_url"], job["url"])
            if limit is not None and len(items) < limit:
                status, error = "complete", None
        if all(k in value for k in ("page", "total", "records")):
            normalized = {**value, "list": items}
            try:
                parsed, _ = parse_grid(json.dumps(normalized).encode(), job["next_page"], rows)
                status = "pending" if job["next_page"] < integer(parsed["total"]) else "complete"
                error = None
            except ValueError as exc:
                error = str(exc)
        path, sha = self.archive(body)
        with self.db:
            self.db.execute(
                "INSERT INTO portal_nested_pages VALUES(?,?,?,?,?,?)",
                (
                    job["url"],
                    job["next_page"],
                    path,
                    sha,
                    json.dumps(value, ensure_ascii=False),
                    len(items),
                ),
            )
            self.db.execute(
                "UPDATE portal_nested SET status=?,error=?,next_page=next_page+1 WHERE url=?",
                (status, error, job["url"]),
            )
        return status

    def export(self, reason):
        self.reclassify_unpaginated()
        export_outputs(self.db, self.output, reason)

    def audit(self, rows=DEFAULT_ROWS):
        return audit_outputs(self, rows)
