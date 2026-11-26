"""Seed idempotent search jobs from known tax IDs and tax offices."""

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from dnrrvp.files import atomic_json
from dnrrvp.storage import digest, now


def source_identity(source_db):
    path = Path(source_db).resolve()
    parts = {}
    for file in (path, Path(str(path) + "-wal")):
        # SQLite can create an empty WAL during a read-only connection; it does
        # not change source data and must not invalidate the cached plan.
        if file.exists() and (file == path or file.stat().st_size):
            with file.open("rb") as f:
                parts[str(file)] = hashlib.file_digest(f, "sha256").hexdigest()
    return parts


def plan_jobs(jobs, source_db, sections, date_from, date_to):
    key = digest(
        {
            "source": source_identity(source_db),
            "sections": sections,
            "date_from": date_from,
            "date_to": date_to,
        }
    )
    marks = ",".join("?" for _ in sections)
    count_query = f"SELECT count(*) FROM portal_jobs WHERE section IN ({marks})"
    cached = jobs.db.execute(
        "SELECT job_count,summary FROM portal_plan_cache WHERE key=?", (key,)
    ).fetchone()
    if cached and jobs.db.execute(count_query, sections).fetchone()[0] == cached["job_count"]:
        atomic_json(
            jobs.output / "lookup_plan.json",
            {**json.loads(cached["summary"]), "generated_at": now(), "cached": True},
        )
        return
    with sqlite3.connect(f"file:{Path(source_db).resolve()}?mode=ro", uri=True) as source:
        source.row_factory = sqlite3.Row
        catalog = [dict(r) for r in source.execute("SELECT parent,code,payload FROM catalog")]
        offices = [r for r in catalog if r["parent"]]
        provinces = [r for r in catalog if not r["parent"]]
        taxes = set()
        for row in source.execute(
            "SELECT payload FROM items UNION ALL SELECT payload FROM recovery_items"
        ):
            value = str(json.loads(row[0]).get("dtnt_tin") or "").strip()
            if re.fullmatch(r"\d{10}(?:-?\d{3})?", value):
                taxes.add(value)
    dates = {"ngayTu": date_from, "ngayDen": date_to}
    # Interleave the first job of each section so one large grid cannot hide
    # validation failures in all the other search forms.
    plans = {}
    for section in sections:
        if section == "dmnhain":
            plans[section] = [
                {"idCqtCapTren": r["parent"], "idCqtQuanLy": r["code"], "mstNhaIn": ""}
                for r in offices
            ]
        elif section in ("tbphcqt", "tbphblaicqt"):
            plans[section] = [
                {"kind": "cqt", "tin": str(json.loads(r["payload"])["tin"]), **dates}
                for r in provinces
            ]
        elif section in ("hgtsdcqt", "tbkqhblcqt"):
            plans[section] = [
                {
                    "kind": "cqt",
                    "cqtTbao": str(json.loads(r["payload"])["id"]),
                    "loaiTbao": "*",
                    **dates,
                }
                for r in offices
            ]
        else:
            plans[section] = [
                {
                    "kind": "tc",
                    "tin": tax,
                    **dates,
                    **({"loaiTbao": "*"} if section in ("hgtsdtc", "tbkqhbltc") else {}),
                }
                for tax in sorted(taxes)
            ]
    with jobs.db:
        for index in range(max((len(p) for p in plans.values()), default=0)):
            for section, params in plans.items():
                if index < len(params):
                    jobs.add(section, params[index])
    summary = {
        "generated_at": now(),
        "tax_id_count": len(taxes),
        "office_count": len(offices),
        "date_from": date_from,
        "date_to": date_to,
        "sections": {s: len(p) for s, p in plans.items()},
        "invoice_lookup_requires": ["tin", "mau", "kyhieu", "so"],
    }
    with jobs.db:
        jobs.db.execute(
            "INSERT OR REPLACE INTO portal_plan_cache VALUES(?,?,?)",
            (
                key,
                jobs.db.execute(count_query, sections).fetchone()[0],
                json.dumps(summary, ensure_ascii=False),
            ),
        )
    atomic_json(jobs.output / "lookup_plan.json", summary)
