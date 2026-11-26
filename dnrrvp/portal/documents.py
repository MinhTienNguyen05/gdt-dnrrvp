"""Inputs and evidence for document lookups, distinct from issued ranges."""

import hashlib
import io
import json
import re
import uuid
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from parsel import Selector

from dnrrvp.files import atomic_bytes, atomic_json
from dnrrvp.parsing import fold, source_error_page
from dnrrvp.storage import digest, now

FORMS = {
    "invoice": ("tc1hd.html", "search1hd.html", "tc1hdform"),
    "receipt": ("tc1blai.html", "search1blai.html", "tc1blaiform"),
    "invoice_batch": ("tcnhd.html", "searchnhieuhoadon.html", "dktcform"),
    "receipt_batch": ("tcnblai.html", "searchnhieubienlai.html", "dktcform"),
}
ERROR_FIELDS = ("actionErrors", "errorMessages", "fieldErrors", "errors", "strMess")


def candidates(db, per_kind=3):
    """Select declared range starts as test inputs, never as verified invoices."""
    found = {"invoice": [], "receipt": []}
    seen = set()
    for page in db.execute(
        "SELECT p.data,n.root,n.parent_url,n.url FROM portal_nested_pages p JOIN portal_nested n ON n.url=p.url ORDER BY n.parent_url"
    ):
        endpoint = urlsplit(page["url"]).path
        kind = {"gettbphdtl.html": "invoice", "gettbphbldtl.html": "receipt"}.get(endpoint)
        if not kind or len(found[kind]) >= per_kind:
            continue
        tax = parse_qs(urlsplit(page["parent_url"]).query).get("dtnt_tin", [""])[0]
        if not re.fullmatch(r"\d{10}(?:-?\d{3})?", tax):
            continue
        for row in json.loads(page["data"]).get(page["root"], []):
            template = str(row.get("ach_ma") or row.get("ach_mau") or "").strip()
            serial = str(row.get("kyhieu") or "").strip()
            number = str(row.get("tu_so") or "").strip()
            end = str(row.get("den_so") or "").strip()
            if not (
                template
                and serial
                and number.isdigit()
                and end.isdigit()
                and 0 < int(number) <= int(end)
            ):
                continue
            params = {"tin": tax, "mau": template, "kyhieu": serial, "so": number}
            key = (kind, digest(params))
            if key in seen:
                continue
            seen.add(key)
            found[kind].append(
                {
                    "kind": kind,
                    "query": params,
                    "provenance": {
                        "source_detail_url": page["parent_url"],
                        "source_api_url": page["url"],
                        "range_start": number,
                        "range_end": end,
                        "selection": "declared_range_start",
                        "used_document_verified": False,
                    },
                }
            )
            if len(found[kind]) >= per_kind:
                break
        if all(len(rows) >= per_kind for rows in found.values()):
            break
    return [row for rows in found.values() for row in rows]


def xlsx_bytes(rows, invoice=False):
    """Create a small OOXML workbook without changing identifiers to numbers."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", ns)
    sheet = ET.Element("{" + ns + "}worksheet")
    data = ET.SubElement(sheet, "{" + ns + "}sheetData")
    values = [["MST", "Mẫu số", "Ký hiệu", "Số chứng từ"]] + [
        [r["tin"], r["mau"], r["kyhieu"], r["so"]] for r in rows
    ]
    if invoice:
        values[0].extend(["Hóa đơn Invoice", "Hóa đơn bưu chính"])
        for row in values[1:]:
            row.extend(["0", "0"])
    for index, values_row in enumerate(values, 1):
        row = ET.SubElement(data, "{" + ns + "}row", r=str(index))
        for column, value in enumerate(values_row):
            if index > 1 and column >= 3:
                cell = ET.SubElement(row, "{" + ns + "}c", r=chr(65 + column) + str(index), t="n")
                ET.SubElement(cell, "{" + ns + "}v").text = str(int(value))
                continue
            cell = ET.SubElement(
                row, "{" + ns + "}c", r=chr(65 + column) + str(index), t="inlineStr"
            )
            ET.SubElement(ET.SubElement(cell, "{" + ns + "}is"), "{" + ns + "}t").text = str(value)
    files = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Inputs" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": ET.tostring(sheet, encoding="utf-8", xml_declaration=True),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    return buf.getvalue()


def xls_bytes(rows, invoice=False):
    from xlwt import Workbook

    book = Workbook()
    sheet = book.add_sheet("Inputs")
    headers = ["MST", "Mẫu số", "Ký hiệu", "Số chứng từ"] + (
        ["Hóa đơn Invoice", "Hóa đơn bưu chính"] if invoice else []
    )
    for col, value in enumerate(headers):
        sheet.write(0, col, value)
    for index, row in enumerate(rows, 1):
        for col, value in enumerate((row["tin"], row["mau"], row["kyhieu"], int(row["so"]))):
            sheet.write(index, col, value)
        if invoice:
            sheet.write(index, 4, 0)
            sheet.write(index, 5, 0)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def multipart(
    fields,
    filename,
    content,
    content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
):
    boundary = "gdt-" + uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="fileUpload"; filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode()
        + content
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def batch_input_echo(pages, query):
    """True when the server echoed every uploaded row in ``paramSearch``.

    The batch endpoint returns the rows it parsed from the workbook. Seeing each
    input there proves the file was read, so an empty ``list`` is a real "no
    match" instead of an unreadable upload. The header row is echoed as well.
    """
    echoed = set()
    for page in pages or []:
        for item in ((page.get("paramSearch") or {}).get("dktc")) or []:
            try:
                echoed.add(
                    (
                        str(item.get("tin")).strip(),
                        str(item.get("mauHoaDon")).strip(),
                        str(item.get("kyHieu")).strip(),
                        int(str(item.get("soHoaDon")).strip()),
                        str(item.get("tthai")).strip(),
                    )
                )
            except (TypeError, ValueError):
                continue
    try:
        expected = {
            (r["tin"], r["mau"], r["kyhieu"], int(r["so"]), str(query["status"]))
            for r in query["rows"]
        }
    except (KeyError, TypeError, ValueError):
        return False
    return bool(expected) and expected <= echoed


def single_result(body, query):
    if source_error_page(body):
        raise ValueError("source_error_html")
    page = Selector(text=body.decode("utf-8"))
    errors = [
        " ".join(node.xpath(".//text()").getall()).strip()
        for node in page.css(".errorMessage,.actionError,.fieldError")
    ]
    if any(errors):
        text = fold(" ".join(errors))
        raise ValueError(
            "captcha_rejected"
            if "captcha" in text or "ma xac" in text
            else "document_validation_error"
        )
    target = page.css("#ketqua")
    if not target:
        raise ValueError("document_result_container_missing")
    for name, value in query.items():
        actual = page.xpath("//input[@name=$name]/@value", name=name).get()
        if actual is not None and str(actual).strip() != value:
            raise ValueError("document_query_echo_mismatch:" + name)
    fields = []
    for row in target.xpath(".//tr"):
        cells = row.xpath("./td")
        if len(cells) != 2:
            continue
        label = " ".join(
            " ".join(cells[0].xpath(".//text()[not(ancestor::script)]").getall()).split()
        )
        value = " ".join(
            " ".join(cells[1].xpath(".//text()[not(ancestor::script)]").getall()).split()
        )
        if label:
            fields.append(
                {
                    "label": label,
                    "value": value or None,
                    "links": cells[1].css("a::attr(href)").getall(),
                }
            )
    if not fields:
        raise ValueError("document_result_fields_missing")
    return {
        "fields": fields,
        "messages": [
            " ".join(node.xpath(".//text()").getall()).strip()
            for node in page.css(".actionMessage")
        ],
        "has_values": any(f["value"] for f in fields),
    }


class DocumentStore:
    def __init__(self, db, output="data/portal_menu"):
        self.db = db
        self.output = Path(output)
        db.executescript("""CREATE TABLE IF NOT EXISTS document_queries(id TEXT PRIMARY KEY,kind TEXT,query TEXT,provenance TEXT,status TEXT DEFAULT 'pending',result TEXT,error TEXT,updated_at TEXT);
        CREATE TABLE IF NOT EXISTS document_artifacts(id INTEGER PRIMARY KEY,query_id TEXT,stage TEXT,path TEXT,sha256 TEXT,created_at TEXT);""")

    def plan(self, per_kind):
        inputs = candidates(self.db, per_kind)
        jobs = list(inputs)
        for kind in ("invoice", "receipt"):
            rows = [row for row in inputs if row["kind"] == kind]
            if rows:
                for status in ("1", "2"):
                    jobs.append(
                        {
                            "kind": kind + "_batch",
                            "query": {"status": status, "rows": [row["query"] for row in rows]},
                            "provenance": [row["provenance"] for row in rows],
                        }
                    )
        with self.db:
            for job in jobs:
                ident = digest({"kind": job["kind"], "query": job["query"]})
                self.db.execute(
                    "INSERT OR IGNORE INTO document_queries(id,kind,query,provenance) VALUES(?,?,?,?)",
                    (
                        ident,
                        job["kind"],
                        json.dumps(job["query"], ensure_ascii=False),
                        json.dumps(job["provenance"], ensure_ascii=False),
                    ),
                )
        atomic_json(self.output / "document_inputs.json", jobs)
        return len(jobs)

    def archive(self, body, job_id, stage, suffix=".bin"):
        sha = hashlib.sha256(body).hexdigest()
        path = self.output / "document_raw" / (sha + suffix)
        atomic_bytes(path, body)
        with self.db:
            self.db.execute(
                "INSERT INTO document_artifacts(query_id,stage,path,sha256,created_at) VALUES(?,?,?,?,?)",
                (job_id, stage, str(path), sha, now()),
            )
        return str(path)

    def finish(self, job, status, result=None, error=None):
        with self.db:
            self.db.execute(
                "UPDATE document_queries SET status=?,result=?,error=?,updated_at=? WHERE id=?",
                (status, json.dumps(result, ensure_ascii=False), error, now(), job["id"]),
            )

    def reclassify_batch_empty(self):
        """Promote unconfirmed_empty batches whose saved responses echo every input."""
        changed = 0
        for row in list(
            self.db.execute("SELECT * FROM document_queries WHERE status='unconfirmed_empty'")
        ):
            result = json.loads(row["result"]) if row["result"] else None
            query = json.loads(row["query"])
            if result and batch_input_echo(result.get("pages"), query):
                result["input_echo_confirmed"] = True
                with self.db:
                    self.db.execute(
                        "UPDATE document_queries SET status='empty_result',result=?,updated_at=? WHERE id=?",
                        (json.dumps(result, ensure_ascii=False), now(), row["id"]),
                    )
                changed += 1
        return changed

    def export(self, reason):
        self.reclassify_batch_empty()
        rows = []
        for row in self.db.execute("SELECT * FROM document_queries ORDER BY kind,id"):
            r = dict(row)
            for key in ("query", "provenance", "result"):
                r[key] = json.loads(r[key]) if r[key] else None
            rows.append(r)
        path = self.output / "document_lookups.jsonl"
        atomic_bytes(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode())
        atomic_json(
            self.output / "document_coverage.json",
            {
                "generated_at": now(),
                "reason": reason,
                "scope": "Functional and field coverage using declared range inputs; not every document on the website.",
                "complete_website_data": False,
                "jobs": [
                    dict(r)
                    for r in self.db.execute(
                        "SELECT kind,status,count(*) count FROM document_queries GROUP BY kind,status"
                    )
                ],
                "artifacts": self.db.execute("SELECT count(*) FROM document_artifacts").fetchone()[
                    0
                ],
            },
        )
