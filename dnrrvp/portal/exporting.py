"""Export saved records, detail headers and detail rows as snapshots."""

import json

from dnrrvp.files import atomic_json
from dnrrvp.storage import now


def export_outputs(db, output, reason):
    output.mkdir(parents=True, exist_ok=True)
    dest = output / "lookup_records.jsonl"
    temporary = dest.with_suffix(".tmp")
    with temporary.open("w") as f:
        for r in db.execute(
            "SELECT j.section,j.params,i.* FROM portal_items i JOIN portal_jobs j ON j.id=i.job ORDER BY j.seq,i.page,i.ordinal"
        ):
            value = {
                "section": r["section"],
                "query": json.loads(r["params"]),
                "source_page": r["page"],
                "source_ordinal": r["ordinal"],
                "payload": json.loads(r["payload"]),
            }
            f.write(json.dumps(value, ensure_ascii=False) + "\n")
    temporary.replace(dest)
    summary = [
        dict(r)
        for r in db.execute(
            "SELECT section,status,count(*) jobs FROM portal_jobs GROUP BY section,status"
        )
    ]
    atomic_json(
        output / "lookup_coverage.json",
        {
            "generated_at": now(),
            "reason": reason,
            "complete": False,
            "scope": "Known tax IDs and tax-office catalog; date bounds are explicit in each query. This is not an exhaustive invoice universe.",
            "jobs": summary,
            "records": db.execute("SELECT count(*) FROM portal_items").fetchone()[0],
            "saved_lookup_responses": db.execute(
                "SELECT (SELECT count(*) FROM portal_pages)+(SELECT count(*) FROM portal_attempts)"
            ).fetchone()[0],
            "details": [
                dict(r)
                for r in db.execute(
                    "SELECT status,count(*) count FROM portal_details GROUP BY status"
                )
            ],
            "detail_grids": [
                dict(r)
                for r in db.execute(
                    "SELECT status,count(*) count FROM portal_nested GROUP BY status"
                )
            ],
            "errors": [
                dict(r)
                for r in db.execute(
                    "SELECT section,id,error FROM portal_jobs WHERE error IS NOT NULL"
                )
            ],
            "requires_document_identifiers": ["tc1hd", "tcnhd", "tc1blai", "tcnblai"],
        },
    )
    atomic_json(
        output / "lookup_details.json",
        [
            dict(r) | {"data": json.loads(r["data"]) if r["data"] else None}
            for r in db.execute("SELECT * FROM portal_details")
        ],
    )
    nested = output / "lookup_detail_rows.jsonl"
    temporary = nested.with_suffix(".tmp")
    with temporary.open("w") as f:
        for page in db.execute(
            "SELECT p.*,n.parent_url,n.root FROM portal_nested_pages p JOIN portal_nested n ON n.url=p.url ORDER BY p.url,p.page"
        ):
            for ordinal, item in enumerate(json.loads(page["data"])[page["root"]], 1):
                f.write(
                    json.dumps(
                        {
                            "source_detail_url": page["parent_url"],
                            "source_api_url": page["url"],
                            "source_page": page["page"],
                            "source_ordinal": ordinal,
                            "payload": item,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
    temporary.replace(nested)
