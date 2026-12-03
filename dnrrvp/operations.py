import csv
import hashlib
import json
import sqlite3
import tempfile
import uuid
from collections import Counter
from contextlib import closing
from pathlib import Path

from dnrrvp.files import atomic_bytes, atomic_json
from dnrrvp.parsing import results, verify_empty
from dnrrvp.storage import digest, now


def audit(store):
    errors = []
    checked = 0
    if store.db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        errors.append("sqlite_integrity")
    for page in store.db.execute(
        "SELECT p.*,t.rows,t.parent,t.child FROM pages p JOIN tasks t ON t.id=p.task_id ORDER BY p.task_id,p.page"
    ):
        try:
            raw = Path(page["raw_path"]).read_bytes()
            parsed = results(
                raw.decode(),
                page["page"],
                page["rows"],
                (page["parent"], page["child"]),
                allow_short=True,
            )
            if parsed["empty_candidate"]:
                verify_empty(json.loads(page["verification"] or "null"), dict(page), raw.decode())
            saved = [
                json.loads(r[0])
                for r in store.db.execute(
                    "SELECT payload FROM items WHERE task_id=? AND page=? ORDER BY ordinal",
                    (page["task_id"], page["page"]),
                )
            ]
            if (
                saved != parsed["items"]
                or len(saved) != page["count"]
                or digest(saved) != page["fingerprint"]
                or hashlib.sha256(raw).hexdigest() != page["raw_sha256"]
            ):
                errors.append(
                    {"task": page["task_id"], "page": page["page"], "error": "content_mismatch"}
                )
            checked += 1
        except (ValueError, OSError) as exc:
            errors.append({"task": page["task_id"], "page": page["page"], "error": str(exc)})
    for task in store.db.execute("SELECT * FROM tasks WHERE status='complete'"):
        pages = [
            r[0]
            for r in store.db.execute(
                "SELECT page FROM pages WHERE task_id=? ORDER BY page", (task["id"],)
            )
        ]
        expected = list(range(1, (task["expected_total"] or 1) + 1))
        count = store.db.execute(
            "SELECT COUNT(*) FROM items WHERE task_id=?", (task["id"],)
        ).fetchone()[0]
        if pages != expected or count != task["expected_records"]:
            errors.append({"task": task["id"], "error": "incomplete_query"})
    from dnrrvp.reports import parse_report

    for report in store.db.execute("SELECT * FROM report_results WHERE status='saved'"):
        try:
            raw = Path(report["raw_path"]).read_bytes()
            saved = [
                json.loads(r[0])
                for r in store.db.execute(
                    "SELECT payload FROM report_items WHERE task_id=? ORDER BY ordinal",
                    (report["task_id"],),
                )
            ]
            if (
                hashlib.sha256(raw).hexdigest() != report["raw_sha256"]
                or saved != parse_report(raw)
                or len(saved) != report["count"]
            ):
                errors.append({"task": report["task_id"], "error": "report_content_mismatch"})
        except (ValueError, OSError) as exc:
            errors.append({"task": report["task_id"], "error": str(exc)})
    from dnrrvp.recovery import parse_window, payloads, reconcile

    for history in store.db.execute("SELECT task_id,detail FROM recovery_query_history"):
        original = json.loads(history["detail"])
        try:
            if (
                hashlib.sha256(Path(original["raw_path"]).read_bytes()).hexdigest()
                != original["raw_sha256"]
            ):
                raise ValueError("recovery_history_checksum_mismatch")
        except (ValueError, OSError) as exc:
            errors.append({"task": history["task_id"], "error": str(exc)})
    for query in store.db.execute(
        "SELECT q.*,t.parent,t.child FROM recovery_queries q JOIN tasks t ON t.id=q.task_id"
    ):
        try:
            raw = Path(query["raw_path"]).read_bytes()
            if hashlib.sha256(raw).hexdigest() != query["raw_sha256"]:
                raise ValueError("recovery_checksum_mismatch")
            items = (
                []
                if query["error"]
                else parse_window(
                    raw.decode(), dict(query), query["page"], query["rows"], query["tax_hint"]
                )
            )
            for saved in store.db.execute(
                "SELECT * FROM recovery_items WHERE query_id=?", (query["id"],)
            ):
                payload = json.loads(saved["payload"])
                if (
                    not 1 <= saved["ordinal"] <= len(items)
                    or payload != items[saved["ordinal"] - 1]
                    or digest(payload) != saved["fingerprint"]
                ):
                    raise ValueError("recovery_content_mismatch")
        except (ValueError, OSError) as exc:
            errors.append({"task": query["task_id"], "error": str(exc)})
    for task in store.db.execute("SELECT id FROM tasks WHERE status='reconciled'"):
        tid = task["id"]
        proof = store.db.execute(
            "SELECT * FROM unit_reconciliations WHERE task_id=?", (tid,)
        ).fetchone()
        report = store.db.execute(
            "SELECT raw_sha256 FROM report_results WHERE task_id=?", (tid,)
        ).fetchone()
        rows = payloads(store, tid)
        if (
            not proof
            or not report
            or not reconcile(store, tid, commit=False)
            or proof["api_digest"] != digest(sorted(digest(r) for r in rows))
            or proof["report_sha256"] != report[0]
            or proof["count"] != len(rows)
        ):
            errors.append({"task": tid, "error": "unit_reconciliation_invalid"})
    return {"generated_at": now(), "checked_pages": checked, "passed": not errors, "errors": errors}


def export(store):
    generation = Path("data/exports") / uuid.uuid4().hex
    generation.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="dnrr-export-") as directory:
        with closing(sqlite3.connect(str(Path(directory) / "snapshot.db"))) as db:
            store.db.backup(db)
            db.row_factory = sqlite3.Row
            fields = []
            for row in db.execute("SELECT payload FROM items"):
                for key in json.loads(row[0]):
                    if key not in fields:
                        fields.append(key)
            query = """SELECT i.task_id,i.page,i.ordinal,i.payload,t.parent,t.child,
                      t.rows source_rows,'primary' source_method FROM items i JOIN tasks t ON i.task_id=t.id
                      UNION ALL SELECT i.task_id,q.page,i.ordinal,i.payload,t.parent,t.child,
                      q.rows,CASE WHEN q.tax_hint='' THEN 'alternate_window' ELSE 'tax_filter' END
                      FROM recovery_items i JOIN tasks t ON i.task_id=t.id
                      JOIN recovery_queries q ON q.id=i.query_id ORDER BY task_id,page,ordinal"""
            count = 0
            with (
                (generation / "records.jsonl").open("w", encoding="utf-8") as js,
                (generation / "records.csv").open("w", encoding="utf-8-sig", newline="") as cs,
            ):
                for row in db.execute("SELECT payload FROM recovery_items"):
                    for key in json.loads(row[0]):
                        if key not in fields:
                            fields.append(key)
                writer = csv.DictWriter(
                    cs,
                    fieldnames=[
                        "source_parent",
                        "source_child",
                        "source_page",
                        "source_ordinal",
                        "source_rows",
                        "source_method",
                    ]
                    + fields,
                )
                writer.writeheader()
                for row in db.execute(query):
                    item = {
                        "source_parent": row["parent"],
                        "source_child": row["child"],
                        "source_page": row["page"],
                        "source_ordinal": row["ordinal"],
                        "source_rows": row["source_rows"],
                        "source_method": row["source_method"],
                    }
                    payload = json.loads(row["payload"])
                    js.write(json.dumps({**item, "payload": payload}, ensure_ascii=False) + "\n")
                    writer.writerow(
                        {
                            **item,
                            **{
                                key: json.dumps(value, ensure_ascii=False)
                                if isinstance(value, (dict, list))
                                else value
                                for key, value in payload.items()
                            },
                        }
                    )
                    count += 1
            with (generation / "catalog.jsonl").open("w", encoding="utf-8") as out:
                for row in db.execute("SELECT * FROM catalog ORDER BY parent,code"):
                    out.write(
                        json.dumps(
                            {
                                "parent": row["parent"],
                                "code": row["code"],
                                "payload": json.loads(row["payload"]),
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            from dnrrvp.reports import FIELDS, identity

            report_count = report_new = 0
            api_identities = {}
            report_fields = [
                "source_parent",
                "source_child",
                "source_ordinal",
                "matched_api_row",
            ] + list(FIELDS)
            with (
                (generation / "records_report.jsonl").open("w", encoding="utf-8") as js,
                (generation / "records_report.csv").open(
                    "w", encoding="utf-8-sig", newline=""
                ) as cs,
            ):
                writer = csv.DictWriter(cs, fieldnames=report_fields)
                writer.writeheader()
                for row in db.execute("SELECT * FROM report_items ORDER BY task_id,ordinal"):
                    task = row["task_id"]
                    if task not in api_identities:
                        api_identities[task] = {
                            identity(json.loads(r[0]))
                            for r in db.execute(
                                "SELECT payload FROM items WHERE task_id=? UNION ALL SELECT payload FROM recovery_items WHERE task_id=?",
                                (task, task),
                            )
                        }
                    payload = json.loads(row["payload"])
                    matched = identity(payload) in api_identities[task]
                    parent, child = task.split("/")
                    item = {
                        "source_parent": parent,
                        "source_child": child,
                        "source_ordinal": row["ordinal"],
                        "matched_api_row": matched,
                        **payload,
                    }
                    writer.writerow(item)
                    js.write(json.dumps(item, ensure_ascii=False) + "\n")
                    report_count += 1
                    report_new += not matched
            from dnrrvp.recovery import EXPECTED_FIELDS

            missing_count = 0
            remaining = {}
            extra_meta = [
                "record_completeness",
                "missing_api_fields",
                "source_report_raw",
                "last_api_error",
                "last_api_error_raw",
            ]
            base_meta = [
                "source_parent",
                "source_child",
                "source_page",
                "source_ordinal",
                "source_rows",
                "source_method",
            ]
            combined_fields = (
                base_meta + extra_meta + list(dict.fromkeys(fields + sorted(EXPECTED_FIELDS)))
            )
            with (
                (generation / "records_all.csv").open("w", encoding="utf-8-sig", newline="") as cs,
                (generation / "records_all.jsonl").open("w", encoding="utf-8") as js,
                (generation / "records_missing_api.csv").open(
                    "w", encoding="utf-8-sig", newline=""
                ) as ms,
                (generation / "records_missing_api.jsonl").open("w", encoding="utf-8") as mj,
            ):
                writer = csv.DictWriter(cs, fieldnames=combined_fields)
                writer.writeheader()
                missing_writer = csv.DictWriter(ms, fieldnames=combined_fields)
                missing_writer.writeheader()

                def emit(record, partial=False):
                    payload = {**dict.fromkeys(record["missing_api_fields"]), **record["payload"]}
                    record = {**record, "payload": payload}
                    flat = {**{k: v for k, v in record.items() if k != "payload"}, **payload}
                    flat = {
                        k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                        for k, v in flat.items()
                    }
                    encoded = json.dumps(record, ensure_ascii=False) + "\n"
                    writer.writerow(flat)
                    js.write(encoded)
                    if partial:
                        missing_writer.writerow(flat)
                        mj.write(encoded)

                with (generation / "records.jsonl").open(encoding="utf-8") as source:
                    for line in source:
                        record = json.loads(line)
                        missing_fields = sorted(EXPECTED_FIELDS - set(record["payload"]))
                        emit(
                            {
                                **record,
                                "record_completeness": "api_payload_partial"
                                if missing_fields
                                else "full_api",
                                "missing_api_fields": missing_fields,
                                "source_report_raw": "",
                                "last_api_error": "",
                                "last_api_error_raw": "",
                            }
                        )
                for row in db.execute(
                    "SELECT i.*,r.raw_path FROM report_items i JOIN report_results r ON r.task_id=i.task_id ORDER BY i.task_id,i.ordinal"
                ):
                    task = row["task_id"]
                    if task not in remaining:
                        remaining[task] = Counter(
                            identity(json.loads(r[0]))
                            for r in db.execute(
                                "SELECT payload FROM items WHERE task_id=? UNION ALL SELECT payload FROM recovery_items WHERE task_id=?",
                                (task, task),
                            )
                        )
                    payload = json.loads(row["payload"])
                    key = identity(payload)
                    if remaining[task][key]:
                        remaining[task][key] -= 1
                        continue
                    error = db.execute(
                        "SELECT error,raw_path FROM recovery_queries WHERE task_id=? AND error IS NOT NULL ORDER BY fetched_at DESC LIMIT 1",
                        (task,),
                    ).fetchone()
                    parent, child = task.split("/")
                    emit(
                        {
                            "source_parent": parent,
                            "source_child": child,
                            "source_page": None,
                            "source_ordinal": row["ordinal"],
                            "source_rows": None,
                            "source_method": "excel_fallback",
                            "record_completeness": "report_only",
                            "missing_api_fields": sorted(EXPECTED_FIELDS - set(payload)),
                            "source_report_raw": row["raw_path"],
                            "last_api_error": error["error"] if error else "api_not_available",
                            "last_api_error_raw": error["raw_path"] if error else "",
                            "payload": payload,
                        },
                        partial=True,
                    )
                    missing_count += 1
    from dnrrvp.excel import export_workbook

    workbook_rows = export_workbook(generation / "records_all.jsonl", generation / "dnrrvp.xlsx")
    manifest = {
        "generated_at": now(),
        "records": count,
        "report_records": report_count,
        "report_rows_not_matched_to_api": report_new,
        "missing_api_records": missing_count,
        "combined_records": count + missing_count,
        "workbook_rows": workbook_rows,
        "files": {},
    }
    for path in generation.iterdir():
        raw = path.read_bytes()
        manifest["files"][path.name] = {
            "path": str(path),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        atomic_bytes(Path("data") / path.name, raw)
    atomic_json("data/export-manifest.json", manifest)
    return manifest
