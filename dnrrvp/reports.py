"""Recover the site's seven-column Excel report without inventing API fields."""

import hashlib
import html
import io
import json
import zipfile
from pathlib import Path

import xlrd

from dnrrvp.parsing import fold
from dnrrvp.storage import now

FIELDS = (
    "dtnt_ten",
    "so_qdinh",
    "ngay_quyetdinh",
    "ngay_dung_su_dung",
    "ngay_thong_bao",
    "tthai_bcao",
)


def identity(row):
    return tuple(" ".join(html.unescape(str(row.get(k) or "")).split()) for k in FIELDS)


def parse_report(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files = [x for x in archive.infolist() if x.filename.endswith(".xls")]
            if len(files) != 1 or files[0].file_size > 50_000_000:
                raise ValueError("report_archive_invalid")
            sheet = xlrd.open_workbook(file_contents=archive.read(files[0])).sheet_by_index(0)
        if sheet.ncols != 7:
            raise ValueError("report_columns_invalid")
        header = next(
            (
                i
                for i in range(min(20, sheet.nrows))
                if fold(sheet.cell_value(i, 0)).strip() == "stt"
                and "to chuc" in fold(sheet.cell_value(i, 1))
                and "quyet dinh" in fold(sheet.cell_value(i, 2))
            ),
            None,
        )
        if header is None:
            raise ValueError("report_header_missing")
        records = []
        for i in range(header + 1, sheet.nrows):
            values = sheet.row_values(i)
            if all(str(x).strip().removesuffix(".0") == str(j) for j, x in enumerate(values, 1)):
                continue  # Printed column-number guide, not a business record.
            if not any(str(v).strip() for v in values):
                continue
            try:
                ordinal = float(values[0])
            except (ValueError, TypeError) as exc:
                raise ValueError("report_ordinal_invalid") from exc
            if ordinal != len(records) + 1 or not str(values[1]).strip():
                raise ValueError("report_ordinal_invalid")
            records.append(dict(zip(FIELDS, (str(v).strip() for v in values[1:]))))
        return records
    except (zipfile.BadZipFile, xlrd.XLRDError, IndexError, KeyError) as exc:
        raise ValueError("report_format_invalid") from exc


def missing_reports(store):
    return [
        dict(r)
        for r in store.db.execute("""SELECT t.* FROM tasks t
        WHERE t.status NOT IN ('complete','source_unavailable') AND NOT EXISTS
        (SELECT 1 FROM report_results r WHERE r.task_id=t.id) ORDER BY t.parent,t.child""")
    ]


def save_report(store, task, path, records, error=None):
    raw = Path(path).read_bytes()
    with store.db:
        store.db.execute(
            "INSERT INTO report_results VALUES(?,?,?,?,?,?,?)",
            (
                task["id"],
                "failed" if error else "saved",
                len(records),
                str(Path(path).resolve()),
                hashlib.sha256(raw).hexdigest(),
                error,
                now(),
            ),
        )
        store.db.executemany(
            "INSERT INTO report_items VALUES(?,?,?)",
            [
                (task["id"], i, json.dumps(row, ensure_ascii=False))
                for i, row in enumerate(records, 1)
            ],
        )
    store.event(
        "report_recovered",
        {"task": task["id"], "records": len(records), "error": error, "raw": str(path)},
    )
