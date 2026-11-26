import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from dnrrvp.operations import audit, export
from dnrrvp.reports import identity, missing_reports, parse_report, save_report
from dnrrvp.storage import Store
from tests.helpers import outputs


def fixture(monkeypatch, rows=None):
    values = [
        [
            "STT",
            "Tổ chức, đơn vị",
            "Số quyết định",
            "Ngày quyết định",
            "Ngày dừng",
            "Ngày thông báo",
            "Trạng thái",
        ],
        ["1", "2", "3", "4", "5", "6", 7.0],
    ]
    values += (
        rows
        if rows is not None
        else [[1.0, "Example", "QD-1", "01/01/2020", "01/01/2020", "", "Active"]]
    )
    sheet = SimpleNamespace(
        ncols=7,
        nrows=len(values),
        row_values=lambda i: values[i],
        cell_value=lambda i, j: values[i][j],
    )
    monkeypatch.setattr(
        "dnrrvp.reports.xlrd.open_workbook",
        lambda **kw: SimpleNamespace(sheet_by_index=lambda _: sheet),
    )
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("report.xls", b"fake-xls-reader-input")
    return stream.getvalue()


def test_report_skips_printed_column_guide_and_maps_all_data_columns(monkeypatch):
    rows = parse_report(fixture(monkeypatch))
    assert len(rows) == 1 and rows[0]["dtnt_ten"] == "Example" and rows[0]["so_qdinh"] == "QD-1"
    assert "dtnt_tin" not in rows[0]  # Excel does not provide a tax ID column.


@pytest.mark.parametrize("ordinal", [0, 2, 1.5, "bad"])
def test_report_rejects_nonsequential_or_invalid_numbering(monkeypatch, ordinal):
    with pytest.raises(ValueError, match="report_ordinal_invalid"):
        parse_report(fixture(monkeypatch, [[ordinal, "Example", "", "", "", "", ""]]))


def test_report_rejects_html_and_multiple_workbooks():
    with pytest.raises(ValueError):
        parse_report(b"<html>error</html>")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("one.xls", b"")
        z.writestr("two.xls", b"")
    with pytest.raises(ValueError, match="report_archive_invalid"):
        parse_report(stream.getvalue())


def test_report_storage_export_and_audit_preserve_api_checkpoint(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    raw = fixture(monkeypatch)
    rows = parse_report(raw)
    path = tmp_path / "raw.zip"
    path.write_bytes(raw)
    store = Store()
    store.catalog("", [{"ma": "10100", "ten": "Parent"}])
    store.catalog("10100", [{"ma": "10101", "ten": "Child"}])
    store.plan(15)
    task = store.tasks()[0]
    store.db.execute(
        "UPDATE tasks SET status='retry',next_page=3,error='null_result_rows',attempts=1"
    )
    store.db.commit()
    before = tuple(store.db.execute("SELECT * FROM tasks").fetchone())
    assert len(missing_reports(store)) == 1
    save_report(store, task, path, rows)
    assert not missing_reports(store)
    assert tuple(store.db.execute("SELECT * FROM tasks").fetchone()) == before
    assert store.summary()["records"] == 0 and store.summary()["report_records"] == 1
    assert not store.summary()["complete"] and audit(store)["passed"]
    manifest = export(store)
    assert manifest["report_records"] == 1 and manifest["report_rows_not_matched_to_api"] == 1
    row = json.loads((tmp_path / "data/records_report.jsonl").read_text())
    assert row["dtnt_ten"] == "Example" and not row["matched_api_row"]
    path.write_bytes(b"tampered")
    assert not audit(store)["passed"]


def test_report_identity_matches_api_without_adding_a_person_relationship():
    assert identity({"dtnt_ten": "A &amp; B"}) == identity({"dtnt_ten": "A & B"})


def test_report_spider_saves_report_without_mutating_api_task(tmp_path, monkeypatch):
    from scrapy.http import Response

    from dnrrvp.spiders.reports import ReportRecoverySpider

    monkeypatch.chdir(tmp_path)
    raw = fixture(monkeypatch)
    spider = ReportRecoverySpider()
    spider.store.catalog("", [{"ma": "10100", "ten": "Parent"}])
    spider.store.catalog("10100", [{"ma": "10101", "ten": "Child"}])
    spider.store.plan(15)
    task = spider.store.tasks()[0]
    spider.active = task
    spider.task_queue = iter([])
    spider.session = {"code": "abc123", "epoch": "test"}
    monkeypatch.setattr(spider, "save_session", lambda: None)
    before = tuple(spider.store.db.execute("SELECT * FROM tasks").fetchone())
    request = spider.search()
    assert request.method == "GET" and "/searchdnrrvp-report.html?" in request.url
    assert not outputs(spider, spider.report_results(Response(request.url, body=raw)))
    assert spider.store.summary()["report_records"] == 1
    assert tuple(spider.store.db.execute("SELECT * FROM tasks").fetchone()) == before
