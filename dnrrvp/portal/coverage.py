"""Report functional coverage separately from record and field completeness."""

import csv
import html
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from scrapy.http import HtmlResponse

from dnrrvp.files import atomic_bytes, atomic_json
from dnrrvp.portal.constants import SECTIONS
from dnrrvp.portal.documents import FORMS
from dnrrvp.spiders.portal_menu import form_fields, result_columns


def snapshot(path):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as source:
        source.backup(db)
    return db


def observe(fields, record):
    for name, value in record.items():
        stats = fields.setdefault(name, {"observed": 0, "non_null": 0, "types": Counter()})
        stats["observed"] += 1
        stats["non_null"] += value is not None
        stats["types"][type(value).__name__] += 1


def coverage_data(root):
    portal = root / "data/portal_menu"
    db = snapshot(portal / "lookups.sqlite3")
    pages = json.loads((portal / "pages.json").read_text())
    groups = {}
    forms_by_path = {v[0]: k for k, v in FORMS.items()}
    for page in pages:
        section = urlsplit(page["url"]).path.rsplit("/", 1)[-1].removesuffix(".html") or page["url"]
        fields = []
        declared = {}
        if page.get("raw_path"):
            path = Path(page["raw_path"])
            path = path if path.is_absolute() else root / path
            response = HtmlResponse(page["url"], body=path.read_bytes(), encoding="utf-8")
            fields = form_fields(response)
            for columns in result_columns(response).values():
                for col in columns:
                    name = col.get("jsonmap") or col.get("name")
                    if name:
                        declared[name] = col.get("label")
            if section in ("tc1hd", "tc1blai"):
                for row in response.css("#ketqua").xpath(".//tr"):
                    cells = row.xpath("./td")
                    if len(cells) == 2:
                        name = " ".join(
                            " ".join(
                                cells[0].xpath(".//text()[not(ancestor::script)]").getall()
                            ).split()
                        )
                        if name:
                            declared[name] = name
        doc_kind = forms_by_path.get(section + ".html")
        host = urlsplit(page["url"]).netloc
        external_target = None
        if host != "tracuuhoadon.gdt.gov.vn":
            external_target = page["url"]
        elif page.get("raw_path") and not fields:
            redirect = re.search(
                r'location\.href\s*=\s*"(https?://[^"]+)"',
                path.read_text(encoding="utf-8", errors="ignore"),
            )
            external_target = redirect[1] if redirect else None
        groups[section] = {
            "url": page["url"],
            "menu": page.get("menu", []),
            "implemented": section in SECTIONS or doc_kind is not None,
            "external_target": external_target,
            "input_fields": fields,
            "declared_fields": declared,
            "observed_fields": {},
            "queries": {},
            "records": 0,
            "document_kind": doc_kind,
            "initial_http_status": page.get("http_status"),
            "initial_error": page.get("error"),
        }
    groups["dnrrvp"] = {
        "url": "https://tracuuhoadon.gdt.gov.vn/dnrrvp.html",
        "menu": ["Danh sách doanh nghiệp rủi ro, vi phạm"],
        "implemented": True,
        "input_fields": [],
        "declared_fields": {},
        "observed_fields": {},
        "queries": {},
        "records": 0,
    }
    inventory = json.loads((portal / "coverage.json").read_text())
    main_snapshot = Path(inventory.get("menu_snapshot") or "")
    main_snapshot = main_snapshot if main_snapshot.is_absolute() else root / main_snapshot
    if main_snapshot.is_file():
        response = HtmlResponse(
            groups["dnrrvp"]["url"], body=main_snapshot.read_bytes(), encoding="utf-8"
        )
        groups["dnrrvp"]["input_fields"] = form_fields(response)
        for columns in result_columns(response).values():
            for col in columns:
                field = col.get("jsonmap") or col.get("name")
                if field:
                    groups["dnrrvp"]["declared_fields"][field] = col.get("label")
    with (root / "data/records_all.jsonl").open() as stream:
        classes = Counter()
        for line in stream:
            row = json.loads(line)
            groups["dnrrvp"]["records"] += 1
            classes[row["record_completeness"]] += 1
            observe(groups["dnrrvp"]["observed_fields"], row["payload"])
    base = snapshot(root / "data/dnrrvp.sqlite3")
    groups["dnrrvp"]["queries"] = dict(
        base.execute("SELECT status,count(*) FROM tasks GROUP BY status")
    )
    base.close()
    for row in db.execute(
        "SELECT section,status,count(*) count FROM portal_jobs GROUP BY section,status"
    ):
        groups[row["section"]]["queries"][row["status"]] = row["count"]
    for row in db.execute(
        "SELECT j.section,i.payload FROM portal_items i JOIN portal_jobs j ON j.id=i.job"
    ):
        group = groups[row["section"]]
        group["records"] += 1
        observe(group["observed_fields"], json.loads(row["payload"]))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='document_queries'").fetchone():
        path_by_kind = {kind: spec[0].removesuffix(".html") for kind, spec in FORMS.items()}
        for row in db.execute("SELECT * FROM document_queries"):
            group = groups[path_by_kind[row["kind"]]]
            group["queries"][row["status"]] = group["queries"].get(row["status"], 0) + 1
            result = json.loads(row["result"]) if row["result"] else None
            if row["status"] not in ("saved", "empty_result") or not result:
                continue
            if row["kind"].endswith("_batch"):
                for page in result.get("pages", []):
                    for item in page.get("list") or []:
                        group["records"] += 1
                        observe(group["observed_fields"], item)
            else:
                group["records"] += bool(result.get("has_values"))
                observe(
                    group["observed_fields"],
                    {field["label"]: field["value"] for field in result.get("fields", [])},
                )
    for group in groups.values():
        stats = group["queries"]
        success = (
            stats.get("complete", 0)
            + stats.get("reconciled", 0)
            + stats.get("saved", 0)
            + stats.get("empty_result", 0)
        )
        if group.get("external_target") and not group["implemented"]:
            group["coverage_status"] = "external_system"
        elif group.get("initial_error"):
            group["coverage_status"] = "unavailable"
        elif success and group["records"]:
            group["coverage_status"] = "data_observed"
        elif success:
            group["coverage_status"] = "validated_empty"
        elif stats.get("unconfirmed_empty"):
            group["coverage_status"] = "unconfirmed_empty"
        elif stats.get("error") or stats.get("blocked"):
            group["coverage_status"] = "error"
        elif group["implemented"]:
            group["coverage_status"] = "not_yet_exercised"
        else:
            group["coverage_status"] = "not_implemented_or_redirect"
        group["declared_not_observed"] = sorted(
            set(group["declared_fields"]) - set(group["observed_fields"])
        )
        group["null_only_fields"] = sorted(
            k for k, v in group["observed_fields"].items() if not v["non_null"]
        )
    nested_fields = {}
    for page in db.execute(
        "SELECT p.data,n.root,n.url FROM portal_nested_pages p JOIN portal_nested n ON n.url=p.url"
    ):
        endpoint = urlsplit(page["url"]).path
        fields = nested_fields.setdefault(endpoint, {})
        for row in json.loads(page["data"]).get(page["root"], []):
            observe(fields, row)
    audit_path = portal / "lookup_audit.json"
    result = {
        "generated_at": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat(),
        "scope": "functional_and_field_coverage",
        "complete_website_records": False,
        "groups": groups,
        "summary": {
            "menu_destinations_including_dnrrvp": len(groups),
            "implemented_groups": sum(g["implemented"] for g in groups.values()),
            "groups_with_actual_data": sum(
                g["coverage_status"] == "data_observed" for g in groups.values()
            ),
            "groups_validated_empty": sum(
                g["coverage_status"] == "validated_empty" for g in groups.values()
            ),
            "dnrrvp_record_classes": dict(classes),
            "functional_and_field_coverage_complete": all(
                g["coverage_status"] == "data_observed" and not g["declared_not_observed"]
                for g in groups.values()
            ),
        },
        "connection_checks": inventory.get("latest_connection_check"),
        "nested_fields": nested_fields,
        "detail_page_statuses": dict(
            db.execute("SELECT status,count(*) FROM portal_details GROUP BY status")
        ),
        "detail_grid_statuses": dict(
            db.execute("SELECT status,count(*) FROM portal_nested GROUP BY status")
        ),
        "detail_rows": db.execute("SELECT sum(count) FROM portal_nested_pages").fetchone()[0],
        "latest_menu_audit": json.loads(audit_path.read_text()) if audit_path.exists() else None,
        "limitations": [
            "Đủ nhóm/trường không đồng nghĩa đã lấy mọi bản ghi trên website.",
            "Trường khai báo trong giao diện được tách khỏi trường quan sát được trong dữ liệu thực.",
            "Giá trị null được giữ nguyên; không tự suy luận hoặc điền thêm.",
            "Các đầu vào chứng từ chọn từ dải phát hành không chứng minh chứng từ đã được sử dụng.",
            "Không dò số hóa đơn/biên lai chưa công bố: tra cứu một/nhiều chứng từ chỉ phủ chức năng và trường.",
            "Trang ngoài (xmhd → laphoadon.gdt.gov.vn, hotrohienthihddt.gdt.gov.vn) là hệ thống khác, cần đầu vào chứng từ cụ thể hoặc chỉ là trang hỗ trợ; chỉ ghi nhận đích đến.",
        ],
    }
    db.close()
    return result


def write_coverage(root=".", output=None):
    root = Path(root).resolve()
    report = coverage_data(root)
    output = (
        Path(output)
        if output
        else root
        / "reports"
        / ("submission-" + datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat())
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(output.with_suffix(".json"), report)
    field_path = output.parent / "field_dictionary.csv"
    with field_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "group",
                "field",
                "label",
                "declared_in_ui",
                "observed_records",
                "non_null_records",
                "types",
            ]
        )
        for name, group in report["groups"].items():
            for field in sorted(set(group["declared_fields"]) | set(group["observed_fields"])):
                obs = group["observed_fields"].get(field, {})
                writer.writerow(
                    [
                        name,
                        field,
                        group["declared_fields"].get(field, ""),
                        field in group["declared_fields"],
                        obs.get("observed", 0),
                        obs.get("non_null", 0),
                        json.dumps(obs.get("types", {}), ensure_ascii=False),
                    ]
                )
        for name, fields in report["nested_fields"].items():
            for field, obs in sorted(fields.items()):
                writer.writerow(
                    [
                        name,
                        field,
                        "",
                        False,
                        obs["observed"],
                        obs["non_null"],
                        json.dumps(obs["types"], ensure_ascii=False),
                    ]
                )
    e = lambda value: html.escape(str(value))
    rows = []
    details = []
    status_labels = {
        "data_observed": "Đã có dữ liệu thực",
        "validated_empty": "Đã truy vấn, trả rỗng có kiểm tra",
        "unconfirmed_empty": "Đã gọi API, kết quả rỗng chưa xác minh đọc Excel",
        "external_system": "Hệ thống/trang ngoài cổng tra cứu (chuyển hướng hoặc tên miền khác), không crawl",
        "unavailable": "Chưa truy cập được",
        "error": "Có lỗi chưa xử lý xong",
        "not_yet_exercised": "Chưa có truy vấn thành công",
        "not_implemented_or_redirect": "Chuyển hướng/chưa triển khai",
    }
    for name, g in report["groups"].items():
        rows.append(
            f'<tr><td><a href="{e(g["url"])}">{e(name)}</a></td><td>{e(status_labels[g["coverage_status"]])}</td><td>{g["records"]:,}</td><td>{len(g["declared_fields"])}</td><td>{len(g["observed_fields"])}</td><td>{e(json.dumps(g["queries"], ensure_ascii=False))}</td></tr>'
        )
        fields = []
        for field in sorted(set(g["declared_fields"]) | set(g["observed_fields"])):
            obs = g["observed_fields"].get(field, {})
            fields.append(
                f"<tr><td>{e(field)}</td><td>{e(g['declared_fields'].get(field) or '')}</td><td>{obs.get('observed', 0)}</td><td>{obs.get('non_null', 0)}</td></tr>"
            )
        inputs = "; ".join(f"{f['name']}: {f['label']}" for f in g["input_fields"])
        details.append(
            f"<details><summary>{e(name)} — danh sách trường</summary><p>Đầu vào: {e(inputs or 'Xem bằng chứng nguồn')}</p><table><tr><th>Trường</th><th>Nhãn giao diện</th><th>Lần quan sát</th><th>Khác null</th></tr>{''.join(fields)}</table></details>"
        )
    summary = report["summary"]
    body = f'''<!doctype html><html lang="vi"><meta charset="utf-8"><title>Báo cáo độ phủ dữ liệu GDT</title><style>body{{font:15px/1.6 Arial,sans-serif;max-width:1200px;margin:28px auto;padding:0 20px;color:#203044}}table{{border-collapse:collapse;width:100%;margin:16px 0}}td,th{{border:1px solid #d5dde5;padding:9px;text-align:left;vertical-align:top}}th{{background:#eef3f9}}.notice{{padding:16px;background:#fff2d9;border-left:5px solid #b87800}}details{{margin:14px 0}}summary{{cursor:pointer;font-weight:bold}}a{{color:#075da8}}@media print{{body{{font-size:10px}}tr{{break-inside:avoid}}details>*{{display:block}}}}</style><h1>Báo cáo độ phủ nhóm dữ liệu và trường — GDT</h1><p>Chốt số liệu: <strong>{e(report["generated_at"])}</strong>. Phạm vi được chọn: các nhóm dữ liệu/trường trên menu.</p><div class="notice">Báo cáo này phân biệt: đã triển khai luồng, đã có dữ liệu thực, trường chỉ khai báo ở giao diện, và trường đã quan sát. <strong>Không tuyên bố đã lấy mọi bản ghi/mọi chứng từ của website.</strong></div><p>Kiểm kê {summary["menu_destinations_including_dnrrvp"]} đích menu (kể cả DNRRVP); triển khai {summary["implemented_groups"]} nhóm; {summary["groups_with_actual_data"]} nhóm có dữ liệu thực; {summary["groups_validated_empty"]} nhóm chỉ có kết quả rỗng đã kiểm tra.</p><h2>1. Độ phủ từng nhóm</h2><table><tr><th>Nhóm / trang</th><th>Trạng thái</th><th>Bản ghi</th><th>Trường khai báo</th><th>Trường quan sát</th><th>Truy vấn</th></tr>{"".join(rows)}</table><h2>2. Trường đầu vào và kết quả</h2><p>Trường “khác null” bằng 0 có thể là trường nguồn luôn trả null hoặc chưa có dữ liệu. Nhãn (*) trong biểu mẫu không thay thế điều kiện JavaScript như MST hoặc mã đơn vị sử dụng.</p>{"".join(details)}<h2>3. Dữ liệu và bằng chứng để đối chiếu</h2><ul><li>DNRRVP: data/records_all.jsonl, data/records_all.csv.</li><li>Menu: data/portal_menu/lookup_records.jsonl, lookup_details.json, lookup_detail_rows.jsonl.</li><li>Tra cứu chứng từ mới: data/portal_menu/document_lookups.jsonl; đầu vào và nguồn gốc: document_inputs.json; HTML/JSON/Excel gốc: document_raw/.</li><li>Bảng trường để mở bằng Excel: <a href="{field_path.name}">{field_path.name}</a>.</li><li>Số liệu máy đọc: <a href="{output.with_suffix(".json").name}">{output.with_suffix(".json").name}</a>.</li></ul><h2>4. Giới hạn</h2><ul>{"".join("<li>" + e(v) + "</li>" for v in report["limitations"])}</ul><p>Các số bản ghi là số dòng dữ liệu, không được cộng thành số doanh nghiệp hoặc số giao dịch. Một doanh nghiệp có nhiều thông báo, mỗi thông báo có nhiều dải số.</p></html>'''
    atomic_bytes(output.with_suffix(".html"), body.encode())
    return {
        "html": str(output.with_suffix(".html")),
        "json": str(output.with_suffix(".json")),
        "field_dictionary": str(field_path),
        "summary": summary,
    }
