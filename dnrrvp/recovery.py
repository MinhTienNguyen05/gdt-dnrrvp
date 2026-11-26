"""Full JSON recovery with separate pagination provenance and Excel reconciliation."""

import hashlib
import json
import math
from collections import Counter
from pathlib import Path

from dnrrvp.parsing import decode, empty_scope, fold, integer
from dnrrvp.reports import identity
from dnrrvp.storage import digest, now

EXPECTED_FIELDS = frozenset(
    (
        "checkTthai12thang",
        "cqt_id",
        "doi_tuong",
        "dsDtnt_tin",
        "ds_Cqt",
        "dtnt_dchi",
        "dtnt_ten",
        "dtnt_tin",
        "dtnt_tin_ten",
        "from_Date",
        "ghi_chu",
        "hieungayso",
        "id",
        "link",
        "ma_cqt",
        "ngayQdinh",
        "ngay_dung_sdung",
        "ngay_dung_su_dung",
        "ngay_quyetdinh",
        "ngay_tbao",
        "ngay_thong_bao",
        "search",
        "so_qdinh",
        "ten_cqt",
        "thu_truong",
        "to_Date",
        "tthai_bcao",
    )
)


def payloads(store, task_id):
    primary = [
        json.loads(r[0])
        for r in store.db.execute(
            "SELECT payload FROM items WHERE task_id=? ORDER BY page,ordinal", (task_id,)
        )
    ]
    return primary + [
        json.loads(r[0])
        for r in store.db.execute(
            "SELECT payload FROM recovery_items WHERE task_id=? ORDER BY fingerprint", (task_id,)
        )
    ]


def coverage(store, task_id):
    rows = payloads(store, task_id)
    actual = Counter(identity(r) for r in rows)
    expected = Counter(
        identity(json.loads(r[0]))
        for r in store.db.execute("SELECT payload FROM report_items WHERE task_id=?", (task_id,))
    )
    return rows, actual, expected


def reconcile(store, task_id, commit=True):
    report = store.db.execute(
        "SELECT * FROM report_results WHERE task_id=? AND status='saved'", (task_id,)
    ).fetchone()
    if not report:
        return False
    rows, actual, expected = coverage(store, task_id)
    child = task_id.split("/")[1]
    if (
        not rows
        or not expected
        or expected - actual
        or not all(EXPECTED_FIELDS.issubset(r) and str(r.get("ma_cqt")) == child for r in rows)
    ):
        return False
    extras = actual - expected
    if extras:
        # Excel omits the tax ID column. Two distinct taxpayers can have the
        # same six displayed values; retain both full API records, never merge.
        for key in extras:
            matching = [r for r in rows if identity(r) == key]
            tax_ids = [r.get("dtnt_tin") for r in matching]
            if key not in expected or not all(tax_ids) or len(set(tax_ids)) != len(matching):
                return False
    # The report raw checksum and every API payload are independently audited.
    if commit:
        with store.db:
            store.db.execute(
                "INSERT OR REPLACE INTO unit_reconciliations VALUES(?,?,?,?,?)",
                (
                    task_id,
                    digest(sorted(digest(r) for r in rows)),
                    report["raw_sha256"],
                    len(rows),
                    now(),
                ),
            )
            store.db.execute(
                "UPDATE tasks SET status='reconciled',error=NULL,updated_at=? WHERE id=?",
                (now(), task_id),
            )
        store.event(
            "unit_reconciled",
            {
                "task": task_id,
                "records": len(rows),
                "basis": "full_api_covers_report_distinct_tax_ids"
                if extras
                else "full_api_multiset_matches_official_excel",
                "additional_distinct_taxpayers": sum(extras.values()),
            },
        )
    return True


def missing_ordinals(store, task_id):
    _, actual, _ = coverage(store, task_id)
    missing = []
    for r in store.db.execute(
        "SELECT ordinal,payload FROM report_items WHERE task_id=? ORDER BY ordinal", (task_id,)
    ):
        key = identity(json.loads(r["payload"]))
        if actual[key]:
            actual[key] -= 1
        else:
            missing.append(r["ordinal"])
    return missing


def uncovered_positions(store, task_id, count):
    uncovered = set(range(1, count + 1))
    for page in store.db.execute(
        "SELECT p.page,p.count,t.rows FROM pages p JOIN tasks t ON t.id=p.task_id WHERE p.task_id=?",
        (task_id,),
    ):
        start = (page["page"] - 1) * page["rows"] + 1
        uncovered.difference_update(range(start, start + page["count"]))
    for query in store.db.execute(
        "SELECT * FROM recovery_queries WHERE task_id=? AND error IS NULL AND tax_hint=''",
        (task_id,),
    ):
        try:
            value = json.loads(Path(query["raw_path"]).read_text())
            items = value.get("list") or []
            # Some responses echo new rows but reuse a previous page's data.
            # Such inconsistent headers cannot prove which positions were read.
            if (
                integer(value["total"]) != math.ceil(integer(value["records"]) / query["rows"])
                or len(items) > query["rows"]
            ):
                continue
            start = (query["page"] - 1) * query["rows"] + 1
            uncovered.difference_update(range(start, start + len(items)))
        except (ValueError, OSError, KeyError):
            continue
    return sorted(uncovered)


def next_window(store, task_id):
    tried = {
        (r[0], r[1])
        for r in store.db.execute(
            "SELECT page,rows FROM recovery_queries WHERE task_id=? AND tax_hint=''", (task_id,)
        )
    }
    missing = missing_ordinals(store, task_id)
    count = store.db.execute(
        "SELECT count FROM report_results WHERE task_id=?", (task_id,)
    ).fetchone()[0]
    collected, actual, expected = coverage(store, task_id)
    # Excel can collapse identical displayed values from distinct tax IDs.
    # Search far enough to include all collected taxpayers plus missing rows.
    count = max(count, len(collected) + sum((expected - actual).values()))
    positions = uncovered_positions(store, task_id, count) or missing
    errors = [
        ((q["page"] - 1) * q["rows"] + 1, q["page"] * q["rows"], max(1, q["rows"] // 2))
        for q in store.db.execute(
            "SELECT page,rows FROM recovery_queries WHERE task_id=? AND error='source_error_html'",
            (task_id,),
        )
    ]
    last = store.db.execute(
        "SELECT page FROM recovery_queries WHERE task_id=? ORDER BY id DESC LIMIT 1", (task_id,)
    ).fetchone()
    # Maximize expected missing-row coverage per request. Prefer full windows:
    # the source has repeatedly omitted partial final pages. Small windows can
    # cover a prime-numbered last row without increasing the 50-row maximum.
    for neighbors in (False, True):
        candidates = []
        for rows in range(1, 51):
            counts = Counter((ordinal - 1) // rows + 1 for ordinal in positions)
            pages = set(counts)
            if neighbors:
                pages |= {p + delta for p in counts for delta in (-1, 1)}
            for page in pages:
                if page < 1 or page * rows > count or (page, rows) in tried:
                    continue
                start = (page - 1) * rows + 1
                end = page * rows
                if any(start <= b and end >= a and rows > maximum for a, b, maximum in errors):
                    continue
                candidates.append(
                    (-counts[page], bool(last and page == last[0]), -rows, page, rows)
                )
        if candidates:
            best = min(candidates)
            return best[3], best[4]
    return None


def parse_window(body, task, page, rows, tax_hint=""):
    value = decode(body)
    if not all(k in value for k in ("page", "rows", "records", "total", "list")):
        message = fold(json.dumps(value, ensure_ascii=False))
        if "captcha" in message or "ma xac" in message:
            raise ValueError("captcha_rejected")
        if "token" in message:
            raise ValueError("token_rejected")
        raise ValueError("recovery_schema_missing")
    if not empty_scope(value, (task["parent"], task["child"])):
        raise ValueError("recovery_scope_mismatch")
    if integer(value.get("page")) != page or integer(value.get("rows")) != rows:
        raise ValueError("recovery_window_mismatch")
    params = value["paramSearch"]
    if (
        integer(params.get("page")) != page
        or integer(params.get("rows")) != rows
        or str(params.get("tin") or "") != tax_hint
    ):
        raise ValueError("recovery_window_mismatch")
    # Preserve inconsistent published totals; do not infer a false last page.
    integer(value.get("records"))
    integer(value.get("total"))
    items = value.get("list")
    if items is None:
        return []
    if (
        not isinstance(items, list)
        or len(items) > 50
        or any(
            not isinstance(r, dict) or not EXPECTED_FIELDS.issubset(r) or not r.get("dtnt_tin")
            for r in items
        )
    ):
        raise ValueError("recovery_rows_invalid")
    if any(str(r.get("ma_cqt")) != str(task["child"]) for r in items):
        raise ValueError("recovery_row_scope_mismatch")
    if tax_hint and any(str(r.get("dtnt_tin")) != tax_hint for r in items):
        raise ValueError("recovery_tax_scope_mismatch")
    return items


def save_window(store, task, page, rows, path, error=None, tax_hint=""):
    raw = Path(path).read_bytes()
    items = [] if error else parse_window(raw.decode("utf-8"), task, page, rows, tax_hint)
    known = {digest(r) for r in payloads(store, task["id"])}
    added = 0
    with store.db:
        query = store.db.execute("""SELECT MAX(value)+1 FROM (
            SELECT COALESCE(MAX(id),0) value FROM recovery_queries UNION ALL
            SELECT COALESCE(MAX(original_id),0) FROM recovery_query_history)""").fetchone()[0]
        store.db.execute(
            "INSERT INTO recovery_queries(id,task_id,page,rows,raw_path,raw_sha256,error,fetched_at,tax_hint) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                query,
                task["id"],
                page,
                rows,
                str(Path(path).resolve()),
                hashlib.sha256(raw).hexdigest(),
                error,
                now(),
                tax_hint,
            ),
        )
        for i, item in enumerate(items, 1):
            fingerprint = digest(item)
            if fingerprint in known:
                continue
            store.db.execute(
                "INSERT INTO recovery_items VALUES(?,?,?,?,?)",
                (task["id"], fingerprint, query, i, json.dumps(item, ensure_ascii=False)),
            )
            known.add(fingerprint)
            added += 1
    store.event(
        "api_window_recovered",
        {
            "task": task["id"],
            "page": page,
            "rows": rows,
            "tax_hint": tax_hint,
            "added": added,
            "error": error,
            "raw": str(path),
        },
    )
    return added


def requeue_cached_windows(store):
    """Explicit retry round after a cache-flow fix; retain every old response."""
    targets = []
    for (
        query
    ) in store.db.execute("""SELECT q.* FROM recovery_queries q JOIN tasks t ON t.id=q.task_id
        WHERE t.status NOT IN ('complete','reconciled','source_unavailable') AND NOT EXISTS
        (SELECT 1 FROM recovery_items i WHERE i.query_id=q.id)"""):
        value = None
        if not query["error"]:
            try:
                value = json.loads(Path(query["raw_path"]).read_text()).get("list")
            except (ValueError, OSError):
                continue
        if query["error"] or value is None:
            targets.append(dict(query))
    with store.db:
        for query in targets:
            store.db.execute(
                "INSERT INTO recovery_query_history VALUES(?,?,?,?)",
                (query["id"], query["task_id"], json.dumps(query, ensure_ascii=False), now()),
            )
            store.db.execute("DELETE FROM recovery_queries WHERE id=?", (query["id"],))
    store.event(
        "recovery_cache_retry_round",
        {"windows": len(targets), "preserved_in": "recovery_query_history"},
    )
    return len(targets)
